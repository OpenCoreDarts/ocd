# Packaging

Debian packages are built from a checkout that includes the repository root.
`packaging/build-debs.sh` builds the two packages of a board: `ocd-core`, the board
software, and `ocd-dartswitch`, the Dart Switcher page that hands the cameras to Open
Core Darts or to Autodarts. Each package has its folder under `packaging/` by the same name.
The maintainers' release build runs the same script. The public CI does not build packages.

`nfpm` itself is run with `open-dart-detection/` as the working directory;
the `src:` paths in the package files are relative to that directory.

The build reads `NOTICE` and `LICENSING.md` from the repository root, and
`MODEL_LICENSE.md` from `open-dart-detection/`.
`packaging/ocd-core/link-shipped-licenses.sh` checks that those files are
in place.

A build needs the repository root, because the package files read the licence
texts from the parent of `open-dart-detection/`.

The Python libraries ship in `ocd-core-deps`. An `ocd-core` install
depends on that package. Install it from the APT repository, or build it from
[`pydeps/README.md`](pydeps/README.md). How that package is locked and built,
and how the onnxruntime wheel is produced, is in that same file.

## Fetch the published models

The official packages ship the three trained model files. A source build of
`ocd-core` needs the same files. They are published at
<https://ocdarts.com/ocd/models/>. From `open-dart-detection/`:

```bash
mkdir -p data
(cd data
for f in tipnet.onnx wire_refiner.onnx percam_tipnet.onnx MODEL.json MODEL_LICENSE.md SHA256SUMS; do
    curl -fsSLO https://ocdarts.com/ocd/models/$f
done
sha256sum -c SHA256SUMS)
```

The package files read `tipnet.onnx`, `MODEL.json`, `wire_refiner.onnx` and
`percam_tipnet.onnx` from `data/`.

## Node 22

Node is only needed to rebuild the tablet UI. The committed
`trainer/static/index.html` is already built, so a package build does not
need Node.

To rebuild the UI, install Node 22 from the
[Node.js release tarball](https://nodejs.org/dist/latest-v22.x/) or from the
distribution's backports, then from `trainer/ui/`:

```bash
npm ci && npm run check && npm test && npm run build
```

## nfpm 2.41.1

Install [nfpm 2.41.1](https://github.com/goreleaser/nfpm/releases/tag/v2.41.1)
for this machine's CPU. Check the tarball against `checksums.txt` from that
release, then put the `nfpm` binary on `PATH`.

`build-debs.sh` refuses any other version. Set `NFPM_ALLOW_OTHER_VERSION=1`
to use a newer nfpm already on `PATH`.

## Build ocd-core and ocd-dartswitch

From the repository root, after the model files are in place:

```bash
bash open-dart-detection/packaging/build-debs.sh ocd-core ocd-dartswitch
```

The script copies the tree to a temporary directory, leaves out caches,
`node_modules`, `trainer/ui`, and every `tests/` and `testdata/` directory
under the packed trees, then runs nfpm once per distribution. Default
distributions are `bookworm`, `trixie` and `noble`. Packages are written to
`./dist`. `--version`, `--distro` and `--out` override those defaults.

`ocd-core` is `arch: all`. The same script builds the air-gap package
`ocd-core-offline`, which is packed for one CPU: set `PKG_ARCH=amd64` for a
PC, the default is `arm64`.

```bash
PKG_ARCH=amd64 bash open-dart-detection/packaging/build-debs.sh ocd-core-offline
```

`ocd-core` and `ocd-core-offline` ship the same files, so only one of them can
be installed.

A local `dpkg-deb` build of `ocd-core`, without `nfpm`, from
`open-dart-detection/`:

```bash
bash packaging/ocd-core/build-deb.sh
```

That local build leaves out `trainer/ui` and the building board's
`data/calibration/cam*/calibration.json`. Set `DT_BUNDLE_CALIBRATION=1` to pack
those calibration files.

## Build ocd-sfx

`nfpm` is run from `open-dart-detection/ocd-sfx/`. The package lists
`build/dist-info`; write that directory before packaging:

```bash
cd ocd-sfx
PKG_VERSION=$(tr -d '\r\n' < VERSION)
mkdir -p build/dist-info
printf '[ocd_core.plugins]\nsfx = ocd_sfx:register\n' > build/dist-info/entry_points.txt
printf 'Metadata-Version: 2.1\nName: ocd-sfx\nVersion: %s\n' "$PKG_VERSION" > build/dist-info/METADATA
DISTRO=trixie   # bookworm | trixie | noble
PKG_VERSION=$PKG_VERSION DISTRO=$DISTRO nfpm package -p deb -f packaging/nfpm.yaml
```

## Build ocd-wled

`nfpm` is run from `open-dart-detection/ocd-wled/`:

```bash
cd ocd-wled
PKG_VERSION=$(tr -d '\r\n' < VERSION)
DISTRO=trixie   # bookworm | trixie | noble
PKG_VERSION=$PKG_VERSION DISTRO=$DISTRO nfpm package -p deb -f packaging/nfpm.yaml
```
