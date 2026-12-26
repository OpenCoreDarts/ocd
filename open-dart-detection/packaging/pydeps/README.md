# Python dependency packages

`ocd-core-deps` holds the Python libraries a board needs that apt cannot
supply at the same versions on every supported distribution. The libraries
are unpacked under `/usr/lib/ocd-core/pydeps`. Nothing in the package
runs at install time: no pip and no network.

## Lock and build

`trainer.in` pins every distribution of the trainer closure. `lock` asks pip
to download that closure once per target (CPython 3.11, 3.12 and 3.13, each on
aarch64 and x86_64), drops numpy and certifi (those stay apt packages), and
writes `trainer.lock.json`: file name, version and sha256 of each wheel.

A distribution that appears in the download and is not pinned in `trainer.in`
fails the lock.

`build` downloads exactly the locked files, checks each sha256, and unpacks
them into an output directory. A changed file fails the build.

The output directory must be empty or absent. `build` writes `PYDEPS.json`
with the package versions it unpacked.

onnxruntime is not listed in `trainer.in`.

Each lock target carries one onnxruntime wheel, pinned by file name and
sha256. `lock trainer --ort-dir DIR` reads that wheel from DIR. Without
`--ort-dir`, `lock` keeps the onnxruntime entry already in the lock.

`build` refuses a target whose lock has no onnxruntime wheel. With
`--ort-dir`, `build` copies the locked file from DIR when it is there;
otherwise it downloads `https://ocdarts.com/ocd/wheels/<file>` and checks the
sha256 in the lock.

`PYDEPS_ORT_URL` replaces that base address.

## The onnxruntime wheel

The packaged board uses our onnxruntime 1.31.1, built from the upstream 1.31.1
source release with telemetry switched off at build time. Public CI installs
PyPI's wheel of the same version. From the source tree, the build flag is:

```bash
build.sh --no_telemetry
```

That build sets telemetry off. After the build, `CMakeCache.txt` contains
`onnxruntime_USE_TELEMETRY:BOOL=OFF`.

To check a build, run `strings` on every `.so` in the wheel (or in the
unpacked libraries). Neither `events.data.microsoft.com` nor
`ORT_DISABLE_TELEMETRY` may appear.

The wheel keeps upstream's file name
(`onnxruntime-1.31.1-cpXY-cpXY-manylinux_…whl`). The sha256 in
`trainer.lock.json` is of this build, so it differs from the wheel on PyPI.
`build` records the version as `1.31.1+notelemetry` in `PYDEPS.json`.

## Getting the wheels

The six telemetry-free lock wheels and the cp314 development wheel are
published at <https://ocdarts.com/ocd/wheels/>, under the same file names as
`trainer.lock.json` and `scripts/ort_wheel.dev.json`. Their sha256 values
equal those files. `SHA256SUMS` and `README.txt` sit beside them.

Download a wheel from that address and check its sha256 against the lock (or
against `SHA256SUMS`) before using it.

An outside builder can also build the six lock wheels with the recipe above,
put them in one directory, and re-lock against that directory. From
`open-dart-detection/`:

```bash
python3 packaging/pydeps/pydeps.py lock trainer --ort-dir /path/to/wheels
python3 packaging/pydeps/pydeps.py build trainer cp311 aarch64 /path/to/out --ort-dir /path/to/wheels
```

Repeat `build` for `cp311`/`cp312`/`cp313` and `aarch64`/`x86_64`. Each output
directory must be empty or absent. The file names in `/path/to/wheels` must
match the names `lock` writes into `trainer.lock.json`. Without `--ort-dir`,
`build` downloads each locked wheel from the address above.

For development, the PyPI wheel works:

```bash
pip install onnxruntime==1.31.1
```

## Packing the deb

From `open-dart-detection/`, after `build` has unpacked one target into
`packaging/pydeps/build/trainer`:

```bash
python3 packaging/pydeps/pydeps.py build trainer cp313 aarch64 packaging/pydeps/build/trainer
PKG_ARCH=arm64 PKG_VERSION=$(tr -d '\r\n' < packaging/pydeps/VERSION) DISTRO=trixie \
  nfpm package -p deb -f packaging/pydeps/nfpm-trainer-deps.yaml
```

`PKG_ARCH` is `arm64` or `amd64`. `DISTRO` is `bookworm`, `noble` or `trixie`
and must match the Python the wheels were built for (`cp311`, `cp312`,
`cp313`; `aarch64` with `arm64`, `x86_64` with `amd64`).

`PKG_VERSION` is the deps package version in `packaging/pydeps/VERSION`. The
yaml reads those three values and packs `packaging/pydeps/build/trainer`.