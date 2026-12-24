#!/usr/bin/env bash
# Build ocd-core, ocd-core-offline and ocd-dartswitch from a clean copy of the tree.
# CI and a source checkout run this same script.
#
# Usage:
#   build-debs.sh [--version V] [--distro D ...] [--out DIR] PACKAGE...
#
# PACKAGE is ocd-core, ocd-core-offline or ocd-dartswitch.
# Default distros: bookworm trixie noble. Default output directory: ./dist
# ocd-core-offline is packed for one CPU: PKG_ARCH, arm64 if unset.
#
# nfpm 2.41.1 is required. NFPM_ALLOW_OTHER_VERSION=1 accepts a different nfpm
# already on PATH.
set -euo pipefail

NFPM_PIN=2.41.1
HERE=$(unset CDPATH && cd -- "$(dirname "$0")" && pwd)
OCD=$(unset CDPATH && cd -- "$HERE/.." && pwd)
REPO=$(unset CDPATH && cd -- "$OCD/.." && pwd)

usage() {
    echo "usage: build-debs.sh [--version V] [--distro D ...] [--out DIR] PACKAGE..." >&2
    echo "PACKAGE is ocd-core, ocd-core-offline or ocd-dartswitch" >&2
}

VERSION_OVERRIDE=""
OUT="./dist"
DISTROS=()
PACKAGES=()

while [ $# -gt 0 ]; do
    case "$1" in
        --version)
            [ $# -ge 2 ] || { usage; exit 2; }
            VERSION_OVERRIDE=$2
            shift 2
            ;;
        --out)
            [ $# -ge 2 ] || { usage; exit 2; }
            OUT=$2
            shift 2
            ;;
        --distro)
            shift
            if [ $# -eq 0 ]; then
                echo "build-debs.sh: --distro needs at least one name" >&2
                exit 2
            fi
            while [ $# -gt 0 ]; do
                case "$1" in
                    --version|--out|--distro|--help|-h|ocd-core|ocd-core-offline|ocd-dartswitch)
                        break
                        ;;
                    --*)
                        echo "build-debs.sh: unknown argument: $1" >&2
                        usage
                        exit 2
                        ;;
                    *)
                        DISTROS+=("$1")
                        shift
                        ;;
                esac
            done
            ;;
        --help|-h)
            usage
            exit 0
            ;;
        ocd-core|ocd-core-offline|ocd-dartswitch)
            PACKAGES+=("$1")
            shift
            ;;
        *)
            echo "build-debs.sh: unknown argument: $1" >&2
            usage
            exit 2
            ;;
    esac
done

if [ ${#PACKAGES[@]} -eq 0 ]; then
    usage
    exit 2
fi

if [ ${#DISTROS[@]} -eq 0 ]; then
    DISTROS=(bookworm trixie noble)
fi

# ocd-core-offline is ocd-core under another name: same folder, same VERSION, its own nfpm file.
pkg_dir() {
    case "$1" in
        ocd-core-offline) echo packaging/ocd-core ;;
        *) echo "packaging/$1" ;;
    esac
}
pkg_config() {
    case "$1" in
        ocd-core-offline) echo packaging/ocd-core/nfpm-offline.yaml ;;
        *) echo "packaging/$1/nfpm.yaml" ;;
    esac
}

need_models=0
for pkg in "${PACKAGES[@]}"; do
    case "$pkg" in
        ocd-core|ocd-core-offline) need_models=1 ;;
    esac
done

STAGE=$(mktemp -d "${TMPDIR:-/tmp}/ocd-build-debs.XXXXXX")
cleanup() {
    rm -rf "$STAGE"
}
trap cleanup EXIT
trap 'exit 129' HUP INT TERM

# Copy the open tree without caches or the UI toolchain. The board serves the
# committed trainer/static bundle, so trainer/ui is dropped after the copy.
mkdir -p "$STAGE/open-dart-detection"
tar -C "$OCD" \
    --exclude='__pycache__' \
    --exclude='.pytest_cache' \
    --exclude='node_modules' \
    --exclude='*.pyc' \
    --exclude='./data' \
    -cf - . | tar -C "$STAGE/open-dart-detection" -xf -

# Model files live under data/, which is otherwise left out of the copy.
mkdir -p "$STAGE/open-dart-detection/data"
for f in tipnet.onnx MODEL.json wire_refiner.onnx percam_tipnet.onnx MODEL_LICENSE.md SHA256SUMS; do
    if [ -f "$OCD/data/$f" ]; then
        cp "$OCD/data/$f" "$STAGE/open-dart-detection/data/$f"
    fi
done

# Licence texts the package files read sit at the repository root.
for f in NOTICE LICENSING.md MODEL_LICENSE.md; do
    if [ -f "$REPO/$f" ]; then
        cp "$REPO/$f" "$STAGE/$f"
    fi
done

COPY_OCD="$STAGE/open-dart-detection"

rm -rf "$COPY_OCD/trainer/ui"

# Tests and board photographs are not used at runtime. nfpm packs whole trees,
# so drop those directories (and pytest helpers) before packaging.
drop_under() {
    root=$1
    [ -d "$root" ] || return 0
    find "$root" \( -type d \( -name tests -o -name testdata \) \) -prune -exec rm -rf {} +
    find "$root" \( -name conftest.py -o -name pytest.ini \) -exec rm -f {} +
}
drop_under "$COPY_OCD/trainer"
drop_under "$COPY_OCD/calibration"
drop_under "$COPY_OCD/ocd_dartswitch"

LICENSE_LINK_ROOT="$COPY_OCD" LICENSE_SRC_ROOT="$STAGE" \
    sh "$COPY_OCD/packaging/ocd-core/link-shipped-licenses.sh"

if [ -n "$VERSION_OVERRIDE" ]; then
    for pkg in "${PACKAGES[@]}"; do
        printf '%s\n' "$VERSION_OVERRIDE" > "$COPY_OCD/$(pkg_dir "$pkg")/VERSION"
    done
fi

if [ "$need_models" -eq 1 ]; then
    missing=0
    for f in tipnet.onnx MODEL.json wire_refiner.onnx percam_tipnet.onnx; do
        if [ ! -s "$COPY_OCD/data/$f" ]; then
            echo "build-debs.sh: missing data/$f (download the published models into data/)" >&2
            missing=1
        fi
    done
    if [ ! -f "$COPY_OCD/MODEL_LICENSE.md" ] && [ ! -f "$COPY_OCD/data/MODEL_LICENSE.md" ]; then
        echo "build-debs.sh: missing MODEL_LICENSE.md" >&2
        missing=1
    fi
    if [ "$missing" -ne 0 ]; then
        exit 1
    fi
fi

if ! command -v nfpm >/dev/null 2>&1; then
    echo "build-debs.sh: nfpm $NFPM_PIN is required and was not found on PATH." >&2
    echo "Install it from https://github.com/goreleaser/nfpm/releases/tag/v$NFPM_PIN" >&2
    echo "and check the tarball against checksums.txt from that release." >&2
    echo "Set NFPM_ALLOW_OTHER_VERSION=1 to use a different nfpm already on PATH." >&2
    exit 1
fi

nfpm_ver=$(nfpm --version 2>/dev/null || true)
if ! grep -Eq "(^|[^0-9])${NFPM_PIN}([^0-9]|$)" <<< "$nfpm_ver"; then
    if [ "${NFPM_ALLOW_OTHER_VERSION:-}" != 1 ]; then
        echo "build-debs.sh: nfpm $NFPM_PIN is required (found: ${nfpm_ver:-unknown})." >&2
        echo "Install it from https://github.com/goreleaser/nfpm/releases/tag/v$NFPM_PIN" >&2
        echo "and check the tarball against checksums.txt from that release." >&2
        echo "Set NFPM_ALLOW_OTHER_VERSION=1 to use a different nfpm already on PATH." >&2
        exit 1
    fi
fi

mkdir -p "$OUT"
OUT=$(unset CDPATH && cd -- "$OUT" && pwd)

move_debs() {
    prefix=$1
    found=0
    for deb in "$COPY_OCD/${prefix}_"*.deb; do
        [ -f "$deb" ] || continue
        mv "$deb" "$OUT/"
        found=1
    done
    if [ "$found" -eq 0 ]; then
        echo "build-debs.sh: nfpm wrote no ${prefix} package for $DISTRO" >&2
        exit 1
    fi
}

for pkg in "${PACKAGES[@]}"; do
    PKG_VERSION=$(tr -d '\r\n' < "$COPY_OCD/$(pkg_dir "$pkg")/VERSION")
    config=$(pkg_config "$pkg")
    echo "Building $pkg v${PKG_VERSION}"
    for DISTRO in "${DISTROS[@]}"; do
        (
            cd "$COPY_OCD"
            DISTRO=$DISTRO PKG_VERSION=$PKG_VERSION PKG_ARCH=${PKG_ARCH:-arm64} \
                nfpm package -p deb -f "$config"
        )
        move_debs "$pkg"
    done
done

echo "wrote packages to $OUT"
