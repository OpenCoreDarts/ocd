#!/bin/bash
# Build a local ocd-core .deb with dpkg-deb (native).
# Optional ONNX weights (data/tipnet.onnx) can be downloaded from https://ocdarts.com/ocd/models/
# before packaging; source builders do not need this script (see INSTALL.md for running from source).
# The Python libraries come from ocd-core-deps (packaging/pydeps) — no pip, no wheelhouse.
# Run on the Pi (aarch64) from a tree with trainer/ calibration/ model/ data/ packaging/:
#   bash packaging/ocd-core/build-deb.sh [output-dir]
# The building board's data/calibration/cam*/calibration.json is left out unless
# DT_BUNDLE_CALIBRATION=1. trainer/ui sources are removed from the package.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"     # open-dart-detection root
OUT="${1:-$ROOT}"
PKG="$ROOT/packaging/ocd-core"
VERSION="$(tr -d '\r\n' < "$PKG/VERSION")"
ARCH="$(dpkg --print-architecture)"             # arm64 on the Pi
# /var/tmp, NOT /tmp: on trixie /tmp is a 2G RAM tmpfs and this staging tree is ~145M —
# repeated/killed builds filled it. /var/tmp is SD-backed and survives leaks.
BUILD="$(mktemp -d -p /var/tmp)"
trap 'rm -rf "$BUILD"' EXIT
trap 'exit 129' HUP INT TERM    # convert signals to a clean exit so the EXIT trap runs

install -d "$BUILD/opt/ocd-core" "$BUILD/opt/ocd-core/model" "$BUILD/usr/lib/systemd/system" "$BUILD/usr/bin" "$BUILD/DEBIAN"
for d in trainer calibration; do
    cp -R "$ROOT/$d" "$BUILD/opt/ocd-core/$d"
done
# Runtime ONNX serving closure only (the same list as nfpm.yaml).
for f in __init__.py constants.py paths.py infer.py geometry_tip.py ring_fit.py wire_crops.py; do
    cp "$ROOT/model/$f" "$BUILD/opt/ocd-core/model/$f"
done
find "$BUILD/opt/ocd-core" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
find "$BUILD/opt/ocd-core" \( -name '*.pyc' -o -name tests \) -prune -exec rm -rf {} + 2>/dev/null || true
find "$BUILD/opt/ocd-core" -name node_modules -type d -prune -exec rm -rf {} + 2>/dev/null || true
rm -rf "$BUILD/opt/ocd-core/trainer/ui"

# /status.version + the UI's auto-reload key read this file; the nfpm path ships it and
# the local path must too, or the board reports the version of the build before.
printf '%s\n' "$VERSION" > "$BUILD/opt/ocd-core/VERSION"

# rig data: optional ONNX models. Per-rig calibration only when DT_BUNDLE_CALIBRATION=1.
install -d "$BUILD/opt/ocd-core/data"
if [ -f "$ROOT/data/tipnet.onnx" ]; then
    cp "$ROOT/data/tipnet.onnx" "$BUILD/opt/ocd-core/data/tipnet.onnx"
else
    echo "note: tipnet.onnx not found (download from https://ocdarts.com/ocd/models/ to bundle it)" >&2
fi
if [ -f "$ROOT/data/MODEL.json" ]; then
    cp "$ROOT/data/MODEL.json" "$BUILD/opt/ocd-core/data/MODEL.json"
fi
for opt_onnx in wire_refiner.onnx percam_tipnet.onnx; do
    [ -f "$ROOT/data/$opt_onnx" ] && cp "$ROOT/data/$opt_onnx" "$BUILD/opt/ocd-core/data/$opt_onnx"
done
# License texts: read from open-dart-detection/ or its parent without dirtying the checkout.
MODEL_LICENSE="$ROOT/MODEL_LICENSE.md"
[ -f "$MODEL_LICENSE" ] || MODEL_LICENSE="$ROOT/../MODEL_LICENSE.md"
install -Dm644 "$MODEL_LICENSE" "$BUILD/opt/ocd-core/data/MODEL_LICENSE.md"
install -Dm644 "$ROOT/LICENSE-MIT" "$BUILD/opt/ocd-core/LICENSE-MIT"
install -Dm644 "$ROOT/LICENSE-APACHE" "$BUILD/opt/ocd-core/LICENSE-APACHE"
LICENSING_FILE="$ROOT/../LICENSING.md"
[ -f "$LICENSING_FILE" ] && install -Dm644 "$LICENSING_FILE" "$BUILD/opt/ocd-core/LICENSING.md"
NOTICE_FILE="$ROOT/../NOTICE"
[ -f "$NOTICE_FILE" ] && install -Dm644 "$NOTICE_FILE" "$BUILD/opt/ocd-core/NOTICE"
install -Dm644 "$PKG/licenses/tailwindcss-MIT.txt" "$BUILD/opt/ocd-core/licenses/tailwindcss-MIT.txt"
install -Dm644 "$PKG/licenses/vite-MIT.txt" "$BUILD/opt/ocd-core/licenses/vite-MIT.txt"
install -Dm644 "$PKG/licenses/OFL-Bungee.txt" "$BUILD/opt/ocd-core/licenses/OFL-Bungee.txt"
install -Dm644 "$PKG/licenses/OFL-AtkinsonHyperlegible.txt" "$BUILD/opt/ocd-core/licenses/OFL-AtkinsonHyperlegible.txt"
if [ "${DT_BUNDLE_CALIBRATION:-}" = 1 ]; then
    for n in 0 1 2; do
        if [ -f "$ROOT/data/calibration/cam$n/calibration.json" ]; then
            install -d "$BUILD/opt/ocd-core/data/calibration/cam$n"
            cp "$ROOT/data/calibration/cam$n/calibration.json" "$BUILD/opt/ocd-core/data/calibration/cam$n/"
        fi
    done
fi

# No wheelhouse: the Python libraries are the ocd-core-deps package (packaging/pydeps),
# installed by apt as a dependency. This script bundles code, optional models, and config templates.

cp "$PKG/ocd-core.service" "$BUILD/usr/lib/systemd/system/ocd-core.service"
install -Dm644 "$PKG/ocd-core-caller.service" "$BUILD/usr/lib/systemd/user/ocd-core-caller.service"
install -Dm755 "$PKG/caller-user" "$BUILD/usr/lib/ocd-core/caller-user"
install -Dm644 "$PKG/env.default" "$BUILD/usr/lib/ocd-core/config.env.template"
install -m755 "$PKG/ocd-core.sh" "$BUILD/usr/bin/ocd-core"
# game-aware auto-update — same set as nfpm.yaml
install -m755 "$PKG/ocd-core-autoupdate.sh" "$BUILD/usr/bin/ocd-core-autoupdate"
install -Dm644 "$PKG/autoupdate_gate.py" "$BUILD/usr/lib/ocd-core/autoupdate_gate.py"
install -m644 "$PKG/ocd-core-autoupdate.service" "$BUILD/usr/lib/systemd/system/ocd-core-autoupdate.service"
install -m644 "$PKG/ocd-core-autoupdate.timer" "$BUILD/usr/lib/systemd/system/ocd-core-autoupdate.timer"
install -m644 "$PKG/ocd-core-backup.service" "$BUILD/usr/lib/systemd/system/ocd-core-backup.service"
install -m644 "$PKG/ocd-core-backup.timer" "$BUILD/usr/lib/systemd/system/ocd-core-backup.timer"
install -Dm755 "$PKG/data-owner.py" "$BUILD/usr/lib/ocd-core/data-owner"
# the unit's autodarts hand-off — ocd-dartswitch's script, at this package's own path (see nfpm.yaml)
install -Dm755 "$PKG/../ocd-dartswitch/autodarts-ctl" "$BUILD/usr/lib/ocd-core/autodarts-ctl"
install -m644 "$PKG/sudoers" "$BUILD/opt/ocd-core/sudoers"
install -m755 "$PKG/postrm.sh" "$BUILD/DEBIAN/postrm"

cat > "$BUILD/DEBIAN/control" <<EOF
Package: ocd-core
Version: $VERSION
Architecture: $ARCH
Maintainer: z3nlabs <hello@z3nlabs.net>
Section: misc
Priority: optional
Depends: python3, ocd-core-deps (>= 1.0.2), python3-opencv, python3-numpy, python3-scipy, python3-mnemonic, python3-segno, python3-cryptography, sudo, adduser
Conflicts: ocd-core-offline
Replaces: ocd-core-offline
Description: Open Core Darts, the board software: 25 game modes, from X01 and Cricket to Shanghai and Bob's 27
 Tablet board UI and tip-contact auto-detection. Uploading throws and highscores
 to a stats server happens only when DT_CENTRAL_URL is set (offline by default).
 Bundles the model (ONNX) when the build tree has it. Libraries: the ocd-core-deps package.
 Run on a 3-camera dartboard rig with: ocd-core
EOF
# No DEBIAN/conffiles on purpose: config is /etc/ocd-core/config.env, seeded by postinst and
# never packaged, so dpkg has nothing to argue with about a file holding the board's central token.
# An EMPTY conffiles file is not the same thing as no conffiles file — don't create one. See nfpm.yaml.
install -m755 "$PKG/postinst.sh" "$BUILD/DEBIAN/postinst"
install -m755 "$PKG/prerm.sh" "$BUILD/DEBIAN/prerm"

DEB="$OUT/ocd-core_${VERSION}_${ARCH}.deb"
dpkg-deb --root-owner-group --build "$BUILD" "$DEB"
echo "built: $DEB"
