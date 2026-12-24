#!/bin/bash
set -e
# postinst restarts ocd-dartswitch on upgrade. Stop it here so swapped-in files never run against a
# live old process.
systemctl stop ocd-dartswitch 2>/dev/null || true
# Here and not in postrm: systemctl needs the unit file, which is gone by then.
if [ "$1" = "remove" ]; then systemctl disable ocd-dartswitch 2>/dev/null || true; fi
