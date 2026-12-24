#!/usr/bin/env bash
# Proves check-signed.sh rejects a debug-signed APK and a missing path.
# Builds nothing: the debug APK comes from a prior ./gradlew assembleDebug.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
check="$root/ci/check-signed.sh"
debug="$root/app/build/outputs/apk/debug/app-debug.apk"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

if [[ ! -f "$debug" ]]; then
  fail "debug apk missing (run ./gradlew assembleDebug): $debug"
fi

set +e
"$check" "$debug"
debug_code=$?
set -e
if [[ "$debug_code" -ne 1 ]]; then
  fail "debug-signed apk should exit 1, got $debug_code"
fi

set +e
"$check" "$root/ci/does-not-exist.apk"
missing_code=$?
set -e
if [[ "$missing_code" -ne 1 ]]; then
  fail "missing path should exit 1, got $missing_code"
fi

echo "test_check_signed: ok"
