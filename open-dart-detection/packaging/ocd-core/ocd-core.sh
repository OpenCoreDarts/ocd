#!/bin/bash
# One command to start the board software: stops autodarts, serves the tablet UI.
set -e
# Only the DT_PORT and DT_RIG_ID lines are read: the settings file can hold the board's central token.
DT_CONF="${DT_CONF:-/etc/ocd-core/config.env}"
DT_SUDO="${DT_SUDO-sudo}"
read_port() { $DT_SUDO sh -c '[ -r "$1" ] && sed -n "s/^DT_PORT=//p" "$1" | tail -n1' _ "$1" 2>/dev/null || true; }
read_rig() { $DT_SUDO sh -c '[ -r "$1" ] && sed -n "s/^DT_RIG_ID=//p" "$1" | tail -n1' _ "$1" 2>/dev/null || true; }
# Runs one of the board's own modules as opendarts with the unit's PYTHONPATH (pydeps included:
# without the identity module the owner pick would read "no owner").
# python -m puts the working directory ahead of PYTHONPATH. Start in the install tree
# so a trainer package in the caller's directory cannot be imported as opendarts.
as_board() {
  exec sudo -u opendarts env -C /opt/ocd-core PYTHONPATH=/opt/ocd-core:/opt/ocd-core/plugins:/usr/lib/ocd-core/pydeps "$@"
}
need_root() {
  if [ "$(id -u)" != "0" ]; then
    echo "Run it as root: sudo ocd-core $*" >&2
    exit 1
  fi
}
case "${1:-}" in
  "") ;;
  # sudo ocd-core admin-reset --show | --clear-pins | --owner <name|npub> | --clear
  # Recovery on the Pi only, on the data dir.
  admin-reset)
    need_root "$@"
    shift
    # the board id, as the unit sees it
    rig=$(read_rig "$DT_CONF")
    as_board python3 -m trainer.admin_reset --out-dir /var/lib/ocd-core ${rig:+--rig-id "$rig"} "$@"
    ;;
  # sudo ocd-core export-results > results.jsonl
  # The signed results of this board, for lists somebody builds from them (docs/INDEX_FORMAT.md).
  export-results)
    need_root "export-results > results.jsonl"
    as_board python3 -m trainer.indexer export --data /var/lib/ocd-core
    ;;
  *)
    echo "ocd-core starts the board software. It also knows: admin-reset, export-results" >&2
    exit 2
    ;;
esac
sudo systemctl start ocd-core
ip=$(hostname -I | awk '{print $1}')
port=$(read_port "$DT_CONF")
port=${port:-8788}
echo "Open Core Darts starting on this Pi (autodarts paused)."
echo "  Tablet:  http://${ip}:${port}"
echo "  Stop (back to autodarts):  sudo systemctl stop ocd-core"
echo "  Logs:    journalctl -u ocd-core -f"
