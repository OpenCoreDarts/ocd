#!/bin/sh
# Ensure the license texts the package files read exist at the repository root.
# nfpm runs with open-dart-detection/ as its working directory and reads
# ../NOTICE, ../LICENSING.md and MODEL_LICENSE.md.
# LICENSE_LINK_ROOT  open-dart-detection/ (default: the directory above this script)
# LICENSE_SRC_ROOT   repository root (default: the parent of LICENSE_LINK_ROOT)
set -eu
HERE=$(unset CDPATH && cd -- "$(dirname "$0")" && pwd) || exit 1
ROOT=$(unset CDPATH && cd -- "$HERE/../.." && pwd) || exit 1
DEST=${LICENSE_LINK_ROOT:-$ROOT}
SRC=${LICENSE_SRC_ROOT:-$DEST/..}
missing=0
need() {
    name=$1
    if [ -f "$SRC/$name" ]; then
        return 0
    fi
    echo "link-shipped-licenses: missing $name (looked for $SRC/$name)" >&2
    missing=1
}
need NOTICE
need LICENSING.md
if [ ! -f "$DEST/MODEL_LICENSE.md" ] && [ ! -f "$SRC/MODEL_LICENSE.md" ]; then
    echo "link-shipped-licenses: missing MODEL_LICENSE.md" >&2
    missing=1
fi
exit "$missing"
