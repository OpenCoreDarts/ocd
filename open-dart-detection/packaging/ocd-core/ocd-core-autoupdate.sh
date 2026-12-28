#!/bin/bash
# Scoped auto-update for the board packages. The daily timer calls this.
#
# It will not restart the trainer under a live game. The guard lives here, not in
# prerm/postinst: a maintainer script that sleeps holds the dpkg lock and turns a
# manual install into a hang. The timer is the actor that upgrades with nobody
# present, so the timer's wrapper is where "is anyone playing?" belongs.
#
# Scoped: refreshes ONLY the ocdarts.com APT list and upgrades ONLY our packages. It never
# upgrades the rest of the system and never reboots.
#
# Tunables (env, e.g. via /etc/ocd-core/config.env — the unit loads it):
#   DT_AUTOUPDATE_PKGS      replaces the base package (default: ocd-core, or
#                           ocd-core-offline on a board that has that build).
#                           apt installs that package's Depends with it.
#                           Drop-ins still append after this (see DT_AUTOUPDATE_D).
#   DT_AUTOUPDATE_D         directory of *.list drop-ins
#                           (default: /etc/ocd-core/autoupdate.d).
#                           One Debian package name per line, # comments allowed.
#                           The file is read, not sourced. An add-on that is not in
#                           OPTIONAL below gets onto the list through the drop-in its
#                           own package ships, not through this default.
#   DT_UPDATE_DEFER_CAP_S   hard cap on total deferral seconds (default: 2700 = 45 min;
#                           a deferred update must not become a never-update)
#   DT_UPDATE_DEFER_POLL_S  first re-check interval, doubles to 300s max (default: 30)
#   DT_UPDATE_SAFE_CAP_S    past the defer cap, how long to wait for a moment between visits
#                           (nothing held, not this board's turn) before upgrading anyway
#                           (default: 600 = 10 min; checked every DT_UPDATE_SAFE_POLL_S, 5)
#   DT_PORT                 trainer port to probe              (default: 8788)
#
# No --only-upgrade: a name a drop-in adds must be installable the day it
# appears. The default list is ocd-core plus those of our optional packages the
# board already has, so a board with no drop-in does not gain anything else. A
# hold on ocd-core keeps every package where it is: one log line, no error. A hold
# on any other package keeps that one.
set -u

GATE=/usr/lib/ocd-core/autoupdate_gate.py
LIST=/etc/apt/sources.list.d/ocdarts.list
# --- tunables ---
# A positive whole number, or the default: a bad env value (empty, 0, "30s", -5) must not make
# a hot loop (poll 0) or skip a cap (cap 0 upgrades at once; garbage breaks the arithmetic).
posint() { case "$1" in ''|*[!0-9]*) echo "$2" ;; *) if [ "$1" -gt 0 ]; then echo "$1"; else echo "$2"; fi ;; esac; }
CAP=$(posint "${DT_UPDATE_DEFER_CAP_S:-}" 2700)
POLL=$(posint "${DT_UPDATE_DEFER_POLL_S:-}" 30)
SAFE_CAP=$(posint "${DT_UPDATE_SAFE_CAP_S:-}" 600)
SAFE_POLL=$(posint "${DT_UPDATE_SAFE_POLL_S:-}" 5)
# --- end tunables ---

log() { echo "ocd-core-autoupdate: $*"; }   # journald via the service unit

# Trainer port: env wins (the unit loads the settings file); fall back to reading DT_PORT out
# of that file for a by-hand run. Never print the file — it can hold the board's central token.
port=${DT_PORT:-}
if [ -z "$port" ]; then
    port=$(sed -n 's/^DT_PORT=//p' /etc/ocd-core/config.env 2>/dev/null | tail -n1)
fi
port=${port:-8788}

# Refresh ONLY our repo's package list. Harmless mid-game: list metadata, no restart.
if [ -e "$LIST" ]; then
    apt-get update \
        -o Dir::Etc::SourceList="$LIST" \
        -o Dir::Etc::SourceParts="/dev/null" \
        -o APT::Get::List-Cleanup="0" >/dev/null 2>&1 \
        || log "WARNING: apt-get update failed (offline?) — will try with the stale list"
fi

# "installed", not "known to dpkg": a removed package that left its settings behind must not
# come back.
installed() { dpkg-query -W -f='${Status}\n' "$1" 2>/dev/null | grep -q ' installed$'; }

# Base, then the optional packages the board has, then every *.list drop-in, deduped, in that
# order. DT_AUTOUPDATE_PKGS replaces the base only. An empty drop-in directory adds nothing.
# The two builds of the board replace each other: naming the other one here would swap them.
BOARD=ocd-core
if installed ocd-core-offline; then
    BOARD=ocd-core-offline
fi
BASE=${DT_AUTOUPDATE_PKGS:-$BOARD}
# Nothing depends on these, so apt does not bring them along with the base.
OPTIONAL="ocd-dartswitch ocd-sfx ocd-wled"
EXTRA=""
for p in $OPTIONAL; do
    installed "$p" && EXTRA="$EXTRA $p"
done
DROP=${DT_AUTOUPDATE_D:-/etc/ocd-core/autoupdate.d}
if [ -d "$DROP" ]; then
    for f in "$DROP"/*.list; do
        [ -f "$f" ] || continue
        while IFS= read -r line || [ -n "$line" ]; do
            line=${line%%#*}
            line=$(printf '%s' "$line" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
            [ -n "$line" ] || continue
            printf '%s\n' "$line" | grep -q '^[a-z0-9][a-z0-9.+-]*$' || continue
            EXTRA="$EXTRA $line"
        done < "$f"
    done
fi
PKGS=""
# shellcheck disable=SC2086  # package names are split on purpose; -f stops a "*" from globbing
set -f
for p in $BASE $EXTRA; do
    printf '%s\n' "$p" | grep -q '^[a-z0-9][a-z0-9.+-]*$' || continue
    case " $PKGS " in
        *" $p "*) ;;
        *) PKGS="$PKGS $p" ;;
    esac
done
set +f
PKGS=${PKGS# }

# A package the list does not carry must not stop the others: `apt-get install a b` fails as a
# whole when b is unknown, and the check below would then read that as "nothing to do" for
# ever. Quiet on purpose.
# "Has a version to install", not "apt has heard the name": a name another package only
# Recommends is known to apt with no candidate, and `apt-cache show` exits 0 for it.
# A held package leaves the list for the same reason: asked for it by name, an unattended apt
# refuses the whole install. A hold on the board's own package is handled below.
held=$(apt-mark showhold 2>/dev/null)
known=""
for p in $PKGS; do
    [ "$p" != "$BOARD" ] && printf '%s\n' "$held" | grep -qxF "$p" && continue
    apt-cache policy "$p" 2>/dev/null | grep -q 'Candidate: [0-9]' && known="$known $p"
done
PKGS=${known# }
[ -n "$PKGS" ] || exit 0

# A hold on the board's package keeps the board where it is. apt would otherwise fail
# the install every night.
if printf '%s\n' "$held" | grep -qxF "$BOARD"; then
    log "held $BOARD — leaving packages as they are"
    exit 0
fi

# Anything to do at all? A no-op day must not gate, must not log, must not touch the service.
# No --only-upgrade: a drop-in name the board does not have yet must show up as Inst.
# shellcheck disable=SC2086  # $PKGS is a word-split package list on purpose
if ! apt-get -s install $PKGS 2>/dev/null | grep -q '^Inst '; then
    exit 0
fi

# An upgrade is pending: hold it while play is live. Only a RUNNING trainer can host a game —
# stopped/failed means autodarts owns the cameras and the upgrade cannot interrupt anything.
waited=0
while systemctl is-active --quiet ocd-core; do
    reason=$(python3 "$GATE" --port "$port" 2>&1); rc=$?
    if [ "$rc" -ne 1 ]; then
        # 0 = proceed; >=2 = the gate itself broke — proceed, never wedge on our own guard
        [ "$rc" -ge 2 ] && log "WARNING: gate crashed (rc=$rc, $reason) — proceeding"
        break
    fi
    if [ "$waited" -ge "$CAP" ]; then
        # Past the cap the update lands — but never mid-visit (a restart 1 s
        # after dart 3 lost the pull of an online match). Wait for a moment between visits,
        # polled often because such a moment can be short, and bounded by its own hard cap.
        log "DEFER CAP REACHED (${waited}s >= ${CAP}s) — upgrading at the next moment between visits: $reason"
        safe_waited=0
        while systemctl is-active --quiet ocd-core; do
            reason=$(python3 "$GATE" --port "$port" --after-cap 2>&1); rc=$?
            if [ "$rc" -ne 1 ]; then
                [ "$rc" -ge 2 ] && log "WARNING: gate crashed (rc=$rc, $reason) — proceeding"
                log "upgrading now — $reason"
                break
            fi
            if [ "$safe_waited" -ge "$SAFE_CAP" ]; then
                log "SAFE MOMENT CAP REACHED (${safe_waited}s >= ${SAFE_CAP}s) — upgrading anyway: $reason"
                break
            fi
            sleep "$SAFE_POLL"
            safe_waited=$((safe_waited + SAFE_POLL))
        done
        break
    fi
    log "DEFERRING upgrade — $reason (waited ${waited}s of max ${CAP}s, next check in ${POLL}s)"
    sleep "$POLL"
    waited=$((waited + POLL))
    POLL=$((POLL * 2)); [ "$POLL" -gt 300 ] && POLL=300
done

# The upgrade itself: prerm stops the trainer (flagging was-running), postinst starts it again
# on the new code. The shutdown bound (2s graceful drain + TimeoutStopSec=15) limits how
# long the stop can take; nothing here changes that.
# No --only-upgrade, so a drop-in name the board does not have yet is newly installed.
# confold: a settings file its owner edited stays as it is. Without it dpkg asks, finds nobody
# there and leaves the package unpacked but not set up.
# shellcheck disable=SC2086
DEBIAN_FRONTEND=noninteractive apt-get install -y -o Dpkg::Options::=--force-confold $PKGS
rc=$?
[ "$rc" -eq 0 ] && log "upgrade complete" || log "WARNING: apt-get install failed (rc=$rc)"
exit "$rc"
