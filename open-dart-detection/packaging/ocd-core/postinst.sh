#!/bin/bash
set -e

# ---------------------------------------------------------------------------------------------
# The board software runs as its own service user, not as a login account, so the host's login
# name is not an input to anything. It needs the `video` group (the cameras are root:video 0660)
# and one scoped sudoers grant (pausing the autodarts service).
# ---------------------------------------------------------------------------------------------
DATA_DIR=/var/lib/ocd-core

if ! id opendarts >/dev/null 2>&1; then
    adduser --system --group --home "$DATA_DIR" --no-create-home \
            --gecos "Open Darts rig" opendarts >/dev/null
fi
usermod -aG video opendarts 2>/dev/null || true      # /dev/video* is root:video 0660

mkdir -p "$DATA_DIR"
# The helper walks with directory file descriptors and never follows a symlink.
# A hard-linked regular file is left alone so a name outside this tree is unchanged.
if [ -x /usr/lib/ocd-core/data-owner ]; then
    /usr/lib/ocd-core/data-owner "$DATA_DIR" || true
fi
chmod 2750 "$DATA_DIR"          # setgid keeps the group; group may read and traverse, not write

# Let the human who owns the Pi keep reading/rsyncing the data over SSH. Enumerate real login
# users via getent/passwd — `ls /home` also picks up lost+found and any stray non-user directory,
# misses humans whose home isn't under /home, and unquoted `$(ls ...)` word-splits and globs.
for u in $(getent passwd | awk -F: '$3>=1000 && $3<65534 {print $1}'); do
    usermod -aG opendarts "$u" 2>/dev/null || true
done

# The board software must pause autodarts to own the cameras — the one thing it needs root for.
# Check the source first: a malformed file never lands in sudoers.d.
visudo -cf /opt/ocd-core/sudoers >/dev/null || {
    rm -f /etc/sudoers.d/ocd-core          # never leave a broken sudoers file behind
    echo "ocd-core: refusing to install a malformed sudoers file" >&2
    exit 1
}
install -m 0440 -o root -g root /opt/ocd-core/sudoers /etc/sudoers.d/ocd-core

# /opt/ocd-core is deliberately NOT chowned. It is the package tree and the service must never
# write to it — the code already assumes that ("the deb's /opt calibration is root-owned").
# A writable package tree lets a stray overlay write succeed. Root-owned means
# the next such bug fails everywhere, loudly.

# ---------------------------------------------------------------------------
# Settings live in /etc/ocd-core/config.env. The package does not own that file: it is
# seeded from the template on the first install and never written again, so an upgrade
# cannot replace what the admin (or the enrolled token) put there.
# ---------------------------------------------------------------------------
install -d -m 0755 /etc/ocd-core
if [ ! -e /etc/ocd-core/config.env ]; then
    cp /usr/lib/ocd-core/config.env.template /etc/ocd-core/config.env
    echo "config: /etc/ocd-core/config.env created from template"
fi
# Holds the central token once configured: root-only. systemd reads EnvironmentFile as root before
# dropping to the service user, so the service never needs to read it itself.
chmod 0600 /etc/ocd-core/config.env 2>/dev/null || true
# The speaker unit runs as a login user and cannot read the root-only config. DT_PORT alone
# is written where that unit can read it.
_port=""
if [ -r /etc/ocd-core/config.env ]; then
    _port=$(sed -n 's/^DT_PORT=//p' /etc/ocd-core/config.env | tail -n1)
fi
printf 'DT_PORT=%s\n' "${_port:-8788}" > /etc/ocd-core/port.env
chmod 0644 /etc/ocd-core/port.env

# Python libraries are NOT installed here. They arrive unpacked in the ocd-core-deps package
# (/usr/lib/ocd-core/pydeps, on the unit's PYTHONPATH): no pip, no network, the same versions
# on bookworm / noble / trixie. This only SAYS what the board software will find, so a broken
# install is loud at install time.
DEPS=/usr/lib/ocd-core/pydeps
if PYTHONPATH=$DEPS python3 - "$DEPS" >/dev/null 2>&1 <<'PY'
import sys
import onnxruntime, coincurve, pydantic, fastapi, uvicorn, httpx  # noqa: F401,E401
sys.exit(0 if all(m.__file__.startswith(sys.argv[1]) for m in (onnxruntime, pydantic, uvicorn)) else 1)
PY
then
    deps_ver=$(dpkg-query -W -f='${Version}' ocd-core-deps 2>/dev/null || true)
    echo "libraries: ocd-core-deps ${deps_ver} — auto-detection, player IDs and the web stack are in place"
else
    echo "WARNING: the libraries in $DEPS do not load — reinstall ocd-core-deps; ocd-core may not start"
fi

systemctl daemon-reload 2>/dev/null || true

# The Pi caller is a user unit. A system daemon-reload does not reload a user
# manager, so the process from the previous package would keep running. prerm
# does not stop it on upgrade: try-restart only acts when the unit is already
# active, and a failure here must not fail the install.
if command -v loginctl >/dev/null 2>&1; then
    loginctl list-users --no-legend 2>/dev/null | while read -r _ user _; do
        [ -n "$user" ] || continue
        systemctl --user -M "$user@" daemon-reload 2>/dev/null || true
        systemctl --user -M "$user@" try-restart ocd-core-caller.service 2>/dev/null || true
    done
fi

# --- the units ---
# ocd-core and ocd-core-offline replace each other, and apt removes the one before it installs the
# other. prerm noted what it switched off, so the board is put back as it was. The note counts only
# for the other package and only for a while: a board removed on purpose is a new install later.
note=/run/ocd-core-removed
swapped=""
if [ -n "$(find "$note" -mmin -30 2>/dev/null)" ] \
    && ! grep -qxF "package ${DPKG_MAINTSCRIPT_PACKAGE:-ocd-core}" "$note"; then
    swapped=1
    while read -r unit; do
        case "$unit" in
            running) mkdir -p /run/ocd-core && touch /run/ocd-core/was-running ;;
            ocd-core.service) systemctl enable ocd-core.service 2>/dev/null || true ;;
            ocd-core-autoupdate.timer) systemctl enable --now ocd-core-autoupdate.timer 2>/dev/null || true ;;
            caller\ ?*) systemctl --user -M "${unit#caller }@" enable --now ocd-core-caller.service 2>/dev/null || true ;;
        esac
    done < "$note"
    grep -qxF ocd-core-backup.timer "$note" || { mkdir -p /run/ocd-core && touch /run/ocd-core/backup-timer-off; }
fi
rm -f "$note"

# Daily local backup. Writes nothing until Settings has a folder, so enabling on install
# is safe. --now starts the timer, not the backup: without it nothing runs before the next restart
# of the machine. opendarts cannot enable a system timer itself.
if [ -e /run/ocd-core/backup-timer-off ]; then
    rm -f /run/ocd-core/backup-timer-off
else
    systemctl enable --now ocd-core-backup.timer 2>/dev/null || true
fi

# The game-aware auto-update units ship in the package and are NOT enabled here: following
# a channel is a deliberate act (systemctl enable --now ocd-core-autoupdate.timer).

# NOT enabled at boot, and never STARTED by the package: ocd-core pauses autodarts to own the
# cameras, so that has to be a deliberate act. Start on demand with `ocd-core`.
#
# But if it was RUNNING when the upgrade began, the upgrade must bring it back — or the new
# files sit on disk while nothing runs, and the board is dark until somebody notices.
# prerm STOPPED the unit (it has to, to swap the files), so an is-active check here would always
# be false. prerm leaves a flag when it was running; honour it, so an upgrade puts the board back
# exactly as it found it, on the new code. The flag is the only thing that starts the service
# here: a board that was deliberately stopped stays stopped and autodarts keeps the cameras.
if [ -e /run/ocd-core/was-running ]; then
    rm -f /run/ocd-core/was-running
    if [ -z "$swapped" ]; then echo "ocd-core was running — starting it again on the new version"; fi
    systemctl start ocd-core 2>/dev/null || true
fi

echo "ocd-core installed.  Configure /etc/ocd-core/config.env, then start:  ocd-core"
