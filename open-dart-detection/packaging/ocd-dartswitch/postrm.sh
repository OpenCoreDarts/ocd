#!/bin/bash
set -e
# On real removal (not an upgrade), drop the sudoers file. prerm took the unit out of the start-up.
if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then
    rm -f /etc/sudoers.d/ocd-dartswitch
    systemctl daemon-reload 2>/dev/null || true
fi
