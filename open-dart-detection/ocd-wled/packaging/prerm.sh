#!/bin/bash
set -e
# Swapped-in files must not run against a live old process. postinst starts the
# new unit after an upgrade.
if [ -z "${OCD_WLED_ROOT:-}" ]; then
    systemctl stop ocd-wled.service 2>/dev/null || true
    # Upgrade leaves the shim running: postinst does not start it again, so
    # stopping it here would turn the strip off until someone enables it.
    if [ "${1:-}" = "remove" ]; then
        systemctl stop ocd-wled-shim.service 2>/dev/null || true
        # Here and not in postrm: the unit files are gone by then, and disabling needs them.
        systemctl disable ocd-wled.service 2>/dev/null || true
        systemctl disable ocd-wled-shim.service 2>/dev/null || true
    fi
fi
