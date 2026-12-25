#!/bin/bash
# Open Core Darts (OCD) installer — adds the ocdarts.com APT repo and installs the board
# software: Trainer, Play and Tournaments, in the package ocd-core.
#
# Usage:
#   curl -sSL https://ocdarts.com/ocd/install.sh | sudo bash
#   curl -sSL https://ocdarts.com/ocd/install.sh | sudo bash -s -- --online   # non-interactive opt-in
#   curl -sSL https://ocdarts.com/ocd/install.sh | sudo bash -s -- --offline  # non-interactive offline
#
# It installs two packages: ocd-core (the board software; the service and the start
# command have the same name) and ocd-dartswitch (the Dart Switcher page).
set -euo pipefail

# The braces make bash read the whole script before it runs a line, so a download that breaks off
# does nothing instead of half an install.
{

# With curl | sudo bash this script itself is the standard input, so no apt-get call may read it: a
# package that asks a question would take the lines below as the answer. A settings file the owner
# changed is kept without asking.
apt-get() {
    command apt-get -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "$@" </dev/null
}

# --- optional flags ---
ONLINE_MODE=""
for arg in "$@"; do
    case "$arg" in
        --online)  ONLINE_MODE="yes" ;;
        --offline) ONLINE_MODE="no" ;;
        -h|--help)
            echo "Usage: $0 [--online | --offline]"
            exit 0
            ;;
        *)
            echo "Unknown option: $arg (supported: --online, --offline)" >&2
            exit 1
            ;;
    esac
done

# --- detect OS target (bookworm | trixie = Raspberry Pi OS; noble = Ubuntu 24.04 LTS) ---
CODENAME=""
if [ -f /etc/os-release ]; then . /etc/os-release; CODENAME="${VERSION_CODENAME:-}"; fi
[ -z "$CODENAME" ] && CODENAME=$(lsb_release -cs 2>/dev/null || true)
case "$CODENAME" in
    bookworm|trixie|noble) ;;
    *) echo "Unsupported OS: ${CODENAME:-unknown}. Need Raspberry Pi OS bookworm/trixie (Debian 12/13) or Ubuntu 24.04 LTS (noble)."; exit 1 ;;
esac
# the deb is architecture-independent (pure Python); installs on the Pi (arm64) or a PC (amd64)
ARCH=$(dpkg --print-architecture)
case "$ARCH" in
    arm64|amd64) ;;
    *) echo "Unsupported arch: $ARCH (need arm64 or amd64)"; exit 1 ;;
esac

echo "Installing Open Core Darts (ocd-core) for ${CODENAME} (${ARCH})..."

# --- add the ocdarts.com APT repo ---
echo "[1/3] Adding the ocdarts.com APT repo + key..."
# gpg turns the downloaded key into the keyring; a minimal image may not have it.
if ! command -v gpg >/dev/null 2>&1; then
    echo "Installing gnupg (needed for the repository key)..."
    apt-get update -qq || true   # a failing source of someone else must not stop the install
    apt-get install -y -qq gnupg
fi
command -v gpg >/dev/null 2>&1 || { echo "Error: gpg is required (apt-get install gnupg)."; exit 1; }
mkdir -p /usr/share/keyrings
# Pin the repository signing key. Download to a temp file so a mismatch never writes the keyring.
APT_KEY_FPR="49E8C5B69E66A9545B662DB66EA16D4F8E302BCE"
KEY_TMP=$(mktemp)
trap 'rm -f "$KEY_TMP"' EXIT
curl -fsSL https://ocdarts.com/apt/gpg.key -o "$KEY_TMP"
# Every primary key in the file is installed, so the file must hold exactly one, with the pin.
PUB_COUNT=$(gpg --show-keys --with-colons "$KEY_TMP" | awk -F: '$1 == "pub" { n++ } END { print n+0 }')
GOT_FPR=$(gpg --show-keys --with-colons "$KEY_TMP" | awk -F: '$1 == "pub" { want=1; next } want && $1 == "fpr" { print $10; exit }')
if [ "$PUB_COUNT" != 1 ] || [ "$GOT_FPR" != "$APT_KEY_FPR" ]; then
    echo "Error: the downloaded APT signing key does not match the expected fingerprint."
    exit 1
fi
# --batch --yes: a re-run (an OS upgrade, a second install) finds the keyring there already, and
# gpg would ask "Overwrite?" on a terminal that curl | sudo bash does not have, then fail.
gpg --batch --yes --dearmor -o /usr/share/keyrings/ocdarts.gpg "$KEY_TMP"
rm -f "$KEY_TMP"
trap - EXIT
# A board that opted into beta keeps it: this file is rewritten on every run (so an OS upgrade
# moves the codename), and a plain "main" here would quietly stop its beta updates.
# Another file may name this repository from an earlier install. apt refuses every command while
# two entries for one repository name different keyrings, so that entry is switched off.
COMPONENTS="main"
declare -A BEFORE=()   # each source file this script changes, as it was

# Prints the sed commands that switch off this repository's entries in one source file, and
# "# beta" when such an entry asks for beta. A .sources file has paragraphs of "Field: value" lines,
# any other file has one entry per line.
own_entries() {
    awk -v paragraphs="$([[ "$1" == *.sources ]] && echo 1)" '
        function is_own(uri) { return uri ~ /:\/\/ocdarts\.com\/apt\/*$/ }
        function end_paragraph() {
            if (own && !disabled) {
                if (others) printf "%s", cut   # shared with another repository: only this address goes
                else {
                    at = enabled ? enabled : first
                    print at "i # replaced by ocdarts.list"
                    print at (enabled ? "s/.*/Enabled: no/" : "i Enabled: no")
                }
                if (beta) print "# beta"
            }
            first = own = others = enabled = disabled = beta = 0; cut = field = ""
        }
        { gsub(/\r/, "") }
        !paragraphs {
            sub(/#.*/, ""); sub(/\[[^]]*\]/, "")
            if ($1 !~ /^deb(-src)?$/ || !is_own($2)) next
            print NR "s/^/# replaced by ocdarts.list: /"
            for (i = 4; i <= NF; i++) if ($i == "beta") print "# beta"
            next
        }
        /^$/ { end_paragraph(); next }
        /^#/ { next }
        !first { first = NR }
        /^[^ \t]/ { colon = index($0, ":"); field = tolower(substr($0, 1, colon - 1)); $0 = substr($0, colon + 1) }
        field == "enabled" { enabled = NR; disabled = tolower($1) ~ /^(no|false|without|off|disable|0)$/ }
        field == "components" { for (i = 1; i <= NF; i++) if ($i == "beta") beta = 1 }
        field == "uris" {
            for (i = 1; i <= NF; i++) if (is_own($i)) own = 1; else others = 1
            cut = cut NR "s,[^[:space:]:]+://ocdarts\\.com/apt/*([[:space:]]+|$),,g\n"
        }
        END { end_paragraph() }' "$1"
}

put_sources_back() {
    trap - ERR HUP INT TERM
    local file
    for file in "${!BEFORE[@]}"; do printf '%s' "${BEFORE[$file]%.}" > "$file"; done
    [ -n "${BEFORE[/etc/apt/sources.list.d/ocdarts.list]:-}" ] || rm -f /etc/apt/sources.list.d/ocdarts.list
    echo "Error: apt could not use the ocdarts.com package list, so your apt settings are back as they were and nothing was installed." >&2
    exit 1
}
trap put_sources_back ERR HUP INT TERM

for list in /etc/apt/sources.list /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources; do
    [ -f "$list" ] || continue
    entries=$(own_entries "$list")
    if [[ "$entries" == *"# beta"* ]]; then COMPONENTS="main beta"; fi
    if [ "$list" = /etc/apt/sources.list.d/ocdarts.list ]; then
        BEFORE[$list]=$(cat "$list"; echo .)   # the dot keeps the line breaks at the end
    elif [ -n "$entries" ]; then
        BEFORE[$list]=$(cat "$list"; echo .)
        sed -i --follow-symlinks -E "$entries" "$list"
    fi
done
cat > /etc/apt/sources.list.d/ocdarts.list <<EOF
deb [arch=${ARCH} signed-by=/usr/share/keyrings/ocdarts.gpg] https://ocdarts.com/apt ${CODENAME} ${COMPONENTS}
EOF

echo "[2/3] Updating package lists..."
# Only this repository's own list is loaded, so a failing source of someone else does not stop the
# install. Error-Mode=any: without it a list that is unreachable or has a bad signature is only a
# warning. After that apt must be able to read all its sources together.
{
    apt-get update -o APT::Update::Error-Mode=any -o Dir::Etc::sourcelist=/etc/apt/sources.list.d/ocdarts.list \
        -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0 \
        && apt-get indextargets >/dev/null
} || put_sources_back
trap - ERR HUP INT TERM

# What this repository installed here before. Without a name `apt-cache policy` lists files instead.
manual=$(apt-mark showmanual)
ours=
if [ -n "$manual" ]; then
    # shellcheck disable=SC2086  # a list of package names, one word each
    ours=$(apt-cache policy $manual \
        | awk '/^[^ ]/ { p = $1; sub(/:$/, "", p) } /https:\/\/ocdarts\.com\/apt / && p && !seen[p]++ { print p }')
fi

# shellcheck disable=SC2086
held=$(apt-mark showhold | grep -xF "$(printf '%s\n' ocd-core ocd-dartswitch $ours)" | tr '\n' ' ' || true)
# shellcheck disable=SC2086
if [ -n "$held" ] && ! apt-get -s install -y ocd-core ocd-dartswitch $ours >/dev/null 2>&1; then
    echo "Error: apt does not update a package that is on hold (${held% }). Run 'sudo apt-mark unhold ${held% }', then this installer again." >&2
    exit 1
fi

echo "[3/3] Installing ocd-core and ocd-dartswitch..."
# What is here already is updated first, one package at a time: an update may
# move an earlier install to these packages. Left as it is, it would run beside them, and the board
# would have two data folders.
for p in $ours; do
    apt-get install -y --only-upgrade "$p"
done
apt-get install -y ocd-core ocd-dartswitch

# --- optional ocdarts.com connection (interactive opt-in; fresh package is offline by default) ---
CONF="/etc/ocd-core/config.env"
ALREADY_CONFIGURED=0
# A line without a value is no address, quoted or not.
if [ -f "$CONF" ] && grep -qE "^[[:space:]]*(DT_CENTRAL_URL|DT_HUB_URL)=[[:space:]]*[\"']?[^\"'[:space:]]" "$CONF"; then
    ALREADY_CONFIGURED=1
fi

# The settings are read at start: a board that is running would go on as before.
restart_running_board() {
    if systemctl is-active --quiet ocd-core 2>/dev/null; then systemctl restart ocd-core; fi
}

enable_ocdarts_online() {
    if [ ! -f "$CONF" ]; then return 0; fi
    if grep -qE '^[[:space:]]*#?[[:space:]]*DT_CENTRAL_URL=' "$CONF"; then
        sed -i -E 's|^[[:space:]]*#?[[:space:]]*DT_CENTRAL_URL=.*|DT_CENTRAL_URL=https://ocdarts.com/dataset|' "$CONF"
    else
        printf '\nDT_CENTRAL_URL=https://ocdarts.com/dataset\n' >> "$CONF"
    fi
    if grep -qE '^[[:space:]]*#?[[:space:]]*DT_HUB_URL=' "$CONF"; then
        sed -i -E 's|^[[:space:]]*#?[[:space:]]*DT_HUB_URL=.*|DT_HUB_URL=https://ocdarts.com|' "$CONF"
    else
        printf 'DT_HUB_URL=https://ocdarts.com\n' >> "$CONF"
    fi
    sed -i '/^DT_DART_ROOM=0$/d' "$CONF"
    restart_running_board
}

disable_ocdarts_online() {
    if [ ! -f "$CONF" ]; then return 0; fi
    sed -i -E 's/^[[:space:]]*(DT_CENTRAL_URL|DT_HUB_URL)=/#&/; /^[[:space:]]*DT_DART_ROOM=/d' "$CONF"
    # Without an address the online add-on uses a built-in one, so it is switched off by name.
    printf '\nDT_DART_ROOM=0\n' >> "$CONF"
    restart_running_board
}

has_online_add_on() {
    [[ "$(dpkg-query -W -f='${Status}' dart-room-bridge 2>/dev/null)" == *"ok installed" ]]
}

ONLINE_NOTE="Offline mode (default): no throws or images leave your board. To connect later, uncomment DT_CENTRAL_URL and DT_HUB_URL in /etc/ocd-core/config.env."
if [ "$ONLINE_MODE" = "no" ]; then
    disable_ocdarts_online
    ONLINE_NOTE="Offline mode (--offline): no throws or images leave your board. Its connection to ocdarts.com is switched off in /etc/ocd-core/config.env."
elif [ "$ALREADY_CONFIGURED" -eq 1 ]; then
    ONLINE_NOTE="Your ocdarts.com settings stay as they are. To change them, edit /etc/ocd-core/config.env."
elif [ "$ONLINE_MODE" = "yes" ]; then
    enable_ocdarts_online
    ONLINE_NOTE="Connected to ocdarts.com (--online): Global leaderboards, OTA model updates, online play, and throw uploads enabled (enrolls automatically on first start)."
elif { : > /dev/tty; } 2>/dev/null; then
    echo ""
    echo "Optional: Connect this board to ocdarts.com?"
    echo "  Enables Global leaderboards, automatic model updates and online play."
    echo "  Each player is asked before their throws and board pictures are uploaded."
    echo "  They help improve detection quality and let us debug a board that misbehaves."
    echo "  You can change it later in /etc/ocd-core/config.env."
    printf "Connect to ocdarts.com? [y/N] " > /dev/tty
    REPLY=""
    if read -r REPLY < /dev/tty; then
        case "$REPLY" in
            [Yy]|[Yy][Ee][Ss])
                enable_ocdarts_online
                ONLINE_NOTE="Connected to ocdarts.com: Global leaderboards, OTA model updates, online play, and throw uploads enabled (enrolls automatically on first start)."
                ;;
            *)
                if has_online_add_on; then disable_ocdarts_online; fi
                ONLINE_NOTE="Offline mode selected: no throws or images leave your board."
                ;;
        esac
    fi
else
    ONLINE_NOTE="Non-interactive install — staying offline by default. Re-run with --online or edit /etc/ocd-core/config.env to connect to ocdarts.com."
fi

cat <<DONE

✅ Open Core Darts installed (package: ocd-core).
   ${ONLINE_NOTE}

Next steps:
  1. Configure your rig (optional — the defaults fit a standard 3-camera rig):
       sudo nano /etc/ocd-core/config.env
       DT_DEVICES=0:/dev/video0,1:/dev/video2,2:/dev/video4   # your 3 cameras
       DT_PLAYER=yourname                                    # DT_RIG_ID is auto-unique; rename only if you like
  2. Start it:             ocd-core            # pauses the autodarts service to use the cameras
  3. On a tablet/phone on the same network, open:   http://<this-pi-ip>:8788
  4. In the web UI, tap 🎯 Calibrate, then 🧭 Confirm orientation (one-time, empty board) — then play.

Online play against another board uses the online add-on (package dart-room-bridge). It is optional and
proprietary, not part of this repository. If the tablet says "offline only":
   sudo apt install dart-room-bridge && sudo systemctl restart ocd-core
Full guide: https://ocdarts.com/ocd/
DONE
}
