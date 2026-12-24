#!/usr/bin/env bash
# Diagnose a design harness that has stopped regenerating Tailwind — WITHOUT restarting it.
#
# Why this exists: a vite dev server silently stopped compiling new Tailwind
# classes. Restarting cured it and destroyed the only evidence, so the cause is still
# unknown. Restarting is a reflex; this script exists so INSPECTING is the easier option.
# It never kills anything and never writes to the repo permanently.
#
#   ./design/diagnose-stale.sh              # inspect the harness on :5173 / :8000
#   VITE_PORT=5174 DESIGN_PORT=8010 ./design/diagnose-stale.sh
#
# Ruled out already — do not spend time re-testing (README "live reload"):
#   * crossing a live vite.config.ts edit (60 edits / 5 config restarts all regenerated)
#   * upstream vite+Tailwind watcher bugs (those are about NEWLY CREATED files)
set -uo pipefail

OCD="$(cd "$(dirname "$0")/.." && pwd)"
cd "$OCD" || exit 1

VITE_PORT="${VITE_PORT:-5173}"
DESIGN_PORT="${DESIGN_PORT:-8000}"
WAIT_S="${WAIT_S:-15}"
REPORT="${TMPDIR:-/tmp}/ocd-stale-$(date -u +%Y%m%dT%H%M%SZ).txt"

HTML="trainer/ui/index.html"
CSS="trainer/ui/styles/custom.css"
TOKEN="ocdstale$$"                       # unique per run: a leftover can never collide
HTML_PROBE=$'\n<!-- ocd-probe [--'"$TOKEN"$':13px] -->\n'
CSS_PROBE=$'\n/* ocd-probe '"$TOKEN"$' */\n'
BAK="$(mktemp -d "${TMPDIR:-/tmp}/ocd-stale-bak.XXXXXX")"

say() { echo "$@" | tee -a "$REPORT"; }

# ── restore is not optional ────────────────────────────────────────────────────────────
# The probes edit two REAL tracked files (they must: the bug is about the watcher's view
# of existing files). Restore from byte copies, on every exit path including Ctrl-C.
restore() {
  local rc=$?
  for f in "$HTML" "$CSS"; do
    local b
    b="$BAK/$(basename "$f")"
    [ -f "$b" ] && cp -p "$b" "$f"
  done
  for f in "$HTML" "$CSS"; do
    local b
    b="$BAK/$(basename "$f")"
    if [ -f "$b" ] && ! cmp -s "$b" "$f"; then
      echo "‼ RESTORE FAILED for $f — original bytes are at $b" >&2
      rc=1
    fi
  done
  if grep -q "$TOKEN" "$HTML" "$CSS" 2>/dev/null; then
    echo "‼ probe text still present in the working tree — inspect $HTML / $CSS" >&2
    rc=1
  fi
  exit "$rc"
}

pid_on_port() { ss -ltnp 2>/dev/null | grep ":${1}\b" | grep -oP 'pid=\K[0-9]+' | head -1; }

# Poll a URL until it contains the needle, or WAIT_S elapses. Echoes seconds, or "-".
wait_for() {
  local url="$1" needle="$2" waited=0
  while [ "$waited" -lt "$WAIT_S" ]; do
    sleep 1; waited=$((waited + 1))
    if grep -q "$needle" <<<"$(curl -sf -m 5 "$url" 2>/dev/null)"; then echo "$waited"; return 0; fi
  done
  echo "-"; return 1
}

: > "$REPORT"
say "# design harness — stale-watcher diagnosis"
say "date      : $(date -u +%Y-%m-%dT%H:%M:%SZ)"
say "repo HEAD : $(git rev-parse --short HEAD 2>/dev/null || echo '?')"
say ""

VPID="$(pid_on_port "$VITE_PORT")"
BPID="$(pid_on_port "$DESIGN_PORT")"

# Bail BEFORE touching any file if there is nothing to inspect.
if [ -z "$VPID" ]; then
  say "no vite listening on :$VITE_PORT — nothing to diagnose."
  say "(if you already restarted, the evidence is gone; see README 'live reload')"
  exit 2
fi

say "## processes"
say "vite    pid=$VPID  up=$(ps -o etime= -p "$VPID" | tr -d ' ')"
say "backend pid=${BPID:-none}${BPID:+  up=$(ps -o etime= -p "$BPID" | tr -d ' ')}"
say "vite cmdline: $(tr '\0' ' ' < "/proc/$VPID/cmdline" 2>/dev/null)"
say ""

say "## inotify (healthy baseline: 1 instance / ~80 watches)"
inst=0; watches=0
for f in /proc/"$VPID"/fdinfo/*; do
  if grep -qs inotify "$f"; then
    inst=$((inst + 1)); watches=$((watches + $(grep -c '^inotify' "$f")))
  fi
done
say "instances=$inst  watches=$watches  fds=$(ls /proc/"$VPID"/fd 2>/dev/null | wc -l)"
say "limits: max_user_watches=$(cat /proc/sys/fs/inotify/max_user_watches) \
max_user_instances=$(cat /proc/sys/fs/inotify/max_user_instances)"
say "user-wide inotify instances in use: \
$(find /proc/*/fdinfo -type f -exec grep -l inotify {} + 2>/dev/null | wc -l)"
[ "$watches" -lt 20 ] && say "⚠ watch count COLLAPSED vs baseline — the fs watcher is the suspect"
say ""

# ── probes ────────────────────────────────────────────────────────────────────────────
trap restore EXIT INT TERM
cp -p "$HTML" "$BAK/$(basename "$HTML")"
cp -p "$CSS"  "$BAK/$(basename "$CSS")"

say "## probes (token $TOKEN)"
printf '%s' "$CSS_PROBE"  >> "$CSS"
printf '%s' "$HTML_PROBE" >> "$HTML"

s1="$(wait_for "http://127.0.0.1:$VITE_PORT/styles/custom.css"  "$TOKEN")"
s2="$(wait_for "http://127.0.0.1:$VITE_PORT/$HTML"              "$TOKEN")"
s3="$(wait_for "http://127.0.0.1:$VITE_PORT/styles/tailwind.css" "$TOKEN")"

say "S1 custom.css re-served      : ${s1}s"
say "S2 index.html re-served      : ${s2}s"
say "S3 tailwind rule regenerated : ${s3}s"
say ""

say "## verdict"
if [ "$s3" != "-" ]; then
  say "HEALTHY — a new class compiles. This harness is not exhibiting the bug."
elif [ "$s2" != "-" ] || [ "$s1" != "-" ]; then
  say "TAILWIND side: vite still re-reads changed files, but the new class produced no rule."
  say "=> postcss/Tailwind content-dependency cache, NOT vite file watching."
  say "   Capture before restarting: this report, plus"
  say "     ls -l node_modules/.vite 2>/dev/null; kill -QUIT $VPID  # thread dump, then restart"
else
  say "VITE side: the server did not re-serve either changed file."
  say "=> the filesystem watcher is dead (see the inotify counts above)."
fi
say ""
say "report saved: $REPORT"
say "the working tree is restored on exit; probe token was $TOKEN"
