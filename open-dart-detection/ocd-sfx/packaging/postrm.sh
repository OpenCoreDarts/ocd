#!/bin/bash
# Only a real removal restarts the trainer. On an upgrade dpkg also runs this script
# ("upgrade"), and postinst restarts once the new files are in place.
set -e
case "$1" in
    remove|purge) ;;
    *) exit 0 ;;
esac
GATE=/usr/lib/ocd-core/autoupdate_gate.py
if [ -f "$GATE" ] && ! python3 "$GATE"; then
    echo "ocd-sfx removed — left ocd-core running (a game is live, or the check failed). Restart it when the board is idle."
    exit 0
fi
systemctl try-restart ocd-core 2>/dev/null || true
echo "ocd-sfx removed — ocd-core restarted"
