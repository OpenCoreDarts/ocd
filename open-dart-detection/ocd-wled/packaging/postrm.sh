#!/bin/bash
set -e
# prerm took the units out of the boot. Purge drops only package-owned leftovers.
ROOT="${OCD_WLED_ROOT:-}"
prefix() { printf '%s%s' "$ROOT" "$1"; }

case "$1" in
    remove|purge)
        if [ -z "$ROOT" ]; then
            systemctl daemon-reload 2>/dev/null || true
        fi
        ;;
esac

if [ "$1" = "purge" ]; then
    cache="$(prefix /opt/ocd-wled/ocd_wled/__pycache__)"
    if [ -d "$cache" ]; then
        rm -rf "$cache"
    fi
    shim_cache="$(prefix /opt/ocd-wled/ocd_wled/shim/__pycache__)"
    if [ -d "$shim_cache" ]; then
        rm -rf "$shim_cache"
    fi
fi
