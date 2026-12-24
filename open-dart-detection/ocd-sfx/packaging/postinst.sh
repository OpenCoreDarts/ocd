#!/bin/bash
# Install the files either way. Restart the trainer only when the board is idle,
# so a live game is not cut off.
set -e
GATE=/usr/lib/ocd-core/autoupdate_gate.py
if [ -f "$GATE" ] && ! python3 "$GATE"; then
    echo "ocd-sfx installed — left ocd-core running (a game is live, or the check failed). Restart it when the board is idle."
    exit 0
fi
systemctl try-restart ocd-core 2>/dev/null || true
echo "ocd-sfx installed — ocd-core restarted"
