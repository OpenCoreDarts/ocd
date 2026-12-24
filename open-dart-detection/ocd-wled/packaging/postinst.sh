#!/bin/bash
# Create the service users, enable the bridge, and give the shim its first
# presets file. OCD_WLED_ROOT prefixes every path so a test can use a temporary
# tree; an empty value is a real install.
set -e

ROOT="${OCD_WLED_ROOT:-}"
prefix() { printf '%s%s' "$ROOT" "$1"; }

# Standalone install: ocd-core is not a dependency, so create the same
# system user the trainer package creates. The unit runs as that user.
if [ -z "$ROOT" ]; then
    if ! id opendarts >/dev/null 2>&1; then
        adduser --system --group --home /var/lib/ocd-core --no-create-home \
                --gecos "Open Darts rig" opendarts >/dev/null
    fi
    if [ -f /etc/ocd-wled.conf ]; then
        chmod 0644 /etc/ocd-wled.conf
    fi
    # The shim unit runs as its own user, not the trainer's. Create it here so a
    # board without ocd-core still has it. Groups that are absent are skipped.
    if ! id ocd-led >/dev/null 2>&1; then
        adduser --system --group --home /var/lib/ocd-wled-shim --no-create-home \
                --gecos "OCD LED shim" ocd-led >/dev/null
    fi
    if getent group spi >/dev/null; then
        usermod -aG spi ocd-led || true
    fi
    if getent group gpio >/dev/null; then
        usermod -aG gpio ocd-led || true
    fi
    install -d -o ocd-led -g ocd-led -m 0750 /var/lib/ocd-wled-shim
    if [ -f /etc/ocd-wled-shim.conf ]; then
        chmod 0644 /etc/ocd-wled-shim.conf
    fi
fi

# daemon-reload and enable. Start the bridge only while ocd-core is
# active: in autodarts or off mode the trainer is down, and a started bridge
# would poll :8788 until the next mode switch. The unit is WantedBy
# ocd-core, so a later trainer start also pulls the bridge in.
if [ -z "$ROOT" ]; then
    systemctl daemon-reload 2>/dev/null || true
    systemctl enable ocd-wled.service 2>/dev/null || true
    if systemctl is-active --quiet ocd-core; then
        systemctl restart ocd-wled.service 2>/dev/null || true
    fi
fi

# The shim's presets: the shipped file on a first install. A file that is
# already there holds the board's own presets and stays.
SHIM_STATE="$(prefix /var/lib/ocd-wled-shim)"
SHIPPED_PRESETS="$(prefix /opt/ocd-wled/ocd_wled/shim/presets.json)"
if [ ! -f "$SHIM_STATE/presets.json" ] && [ -f "$SHIPPED_PRESETS" ]; then
    if [ -z "$ROOT" ]; then
        install -d -o ocd-led -g ocd-led -m 0750 "$SHIM_STATE"
        install -o ocd-led -g ocd-led -m 0640 "$SHIPPED_PRESETS" "$SHIM_STATE/presets.json"
    else
        mkdir -p "$SHIM_STATE"
        cp "$SHIPPED_PRESETS" "$SHIM_STATE/presets.json"
    fi
fi

# try-restart only if the unit is already running, so an upgrade picks up a fix.
if [ -z "$ROOT" ]; then
    systemctl try-restart ocd-wled-shim 2>/dev/null || true
fi

echo "ocd-wled installed. Logs: journalctl -u ocd-wled -f"
