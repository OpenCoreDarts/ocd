#!/usr/bin/env bash
# Exit 0 only when apksigner reports a certificate DN that is not the
# Android debug certificate. A missing file, a verify failure, no DN line,
# or CN=Android Debug all exit 1. This is for a release build with a keystore.
set -euo pipefail

apk="${1:-}"
if [[ -z "$apk" || ! -f "$apk" ]]; then
  echo "check-signed: apk missing: ${apk:-<none>}" >&2
  exit 1
fi

if [[ -z "${ANDROID_HOME:-}" ]]; then
  echo "check-signed: ANDROID_HOME is unset" >&2
  exit 1
fi

apksigner="$ANDROID_HOME/build-tools/35.0.0/apksigner"
if [[ ! -x "$apksigner" ]]; then
  echo "check-signed: apksigner missing: $apksigner" >&2
  exit 1
fi

out=$("$apksigner" verify --print-certs "$apk" 2>&1) || {
  echo "check-signed: apksigner verify failed" >&2
  exit 1
}

dns=$(printf '%s\n' "$out" | sed -n 's/.*certificate DN: //p')
if [[ -z "$dns" ]] || grep -q '^$' <<<"$dns"; then
  echo "check-signed: no certificate DN in apksigner output" >&2
  exit 1
fi

if grep -q 'CN=Android Debug' <<<"$dns"; then
  echo "check-signed: debug certificate refused" >&2
  exit 1
fi

exit 0
