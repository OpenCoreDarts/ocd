#!/usr/bin/env bash
# Backend on :8000 (DESIGN_PORT overridable) + trainer UI vite HMR on :5173.
# Never point this at a rig — POST /game/new hijacks live games.
set -euo pipefail
OCD="$(cd "$(dirname "$0")/.." && pwd)"
cd "$OCD"
PORT="${DESIGN_PORT:-8000}"
VITE_PORT="${VITE_PORT:-5173}"
API="${TRAINER_API:-http://127.0.0.1:${PORT}}"
export DESIGN_PORT="$PORT"
export TRAINER_API="$API"
export DESIGN_HOST="${DESIGN_HOST:-0.0.0.0}"

# The link is not in git. Vite needs it to resolve the harness config.
if [ ! -e "$OCD/design/node_modules" ]; then
  ln -sfn ../trainer/ui/node_modules "$OCD/design/node_modules"
fi

# Refuse to start while either port is taken. Otherwise the UI comes up and proxies
# at the previous server. Fail instead, so a restart is unambiguous.
busy() {
  python3 -c 'import socket,sys
s=socket.socket()
sys.exit(0 if s.connect_ex(("127.0.0.1", int(sys.argv[1]))) == 0 else 1)' "$1"
}
for p in "$PORT" "$VITE_PORT"; do
  if busy "$p"; then
    echo "port $p is already in use — refusing to start a half harness." >&2
    # `pkill -x vite` does NOT work: vite runs as `node .../node_modules/.bin/vite`,
    # so -x (exact comm) matches nothing. Ctrl-C is cleanest — the EXIT trap above
    # takes the backend down with it.
    # Character classes so the pattern cannot match the shell you paste it into
    # (a pgrep/pkill pattern matches its own command line otherwise).
    echo "stop the running one first: Ctrl-C its terminal, or" >&2
    echo "  pkill -f 'design[.]design_server'; pkill -f 'node.*[/]vite'" >&2
    echo "or run a second one beside it:" >&2
    echo "  DESIGN_PORT=8010 TRAINER_API=http://127.0.0.1:8010 VITE_PORT=5174 $0" >&2
    exit 1
  fi
done

BACK_PID=""
cleanup() {
  if [[ -n "$BACK_PID" ]]; then
    kill "$BACK_PID" 2>/dev/null || true
    wait "$BACK_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

python3 -m design.design_server &
BACK_PID=$!

ok=0
for _ in $(seq 1 80); do
  if python3 -c "import socket;s=socket.create_connection(('127.0.0.1', $PORT), 0.2);s.close()" 2>/dev/null; then
    ok=1
    break
  fi
  sleep 0.1
done
if [[ "$ok" -ne 1 ]]; then
  echo "design backend did not start on :$PORT" >&2
  exit 1
fi

echo "backend  0.0.0.0:${PORT}   switcher http://<this-host>:${PORT}/__design"
echo "frontend http://<this-host>:${VITE_PORT}   (LAN / loopback)"
echo "local    http://127.0.0.1:${VITE_PORT}  +  http://127.0.0.1:${PORT}/__design"
cd "$OCD/trainer/ui"
# --strictPort: never drift to the next port. A vite on a port you did not ask for is
# the same half-start trap wearing a different hat.
# --config: the harness wrapper (real config + dev-serve-only picker watchdog, so a
# tab parked on the start picker reloads itself when a scenario switch starts a game).
# NOT `exec`: exec replaces this shell and kills the cleanup trap, so a vite that
# fails to boot orphans the backend on :8000 (seen live — the next start
# then refuses the port and the leftover backend looks like a running harness).
env TRAINER_API="$API" npm run dev -- --port "$VITE_PORT" --strictPort \
  --config "$OCD/design/vite.config.ts"
