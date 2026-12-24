#!/usr/bin/env python3
"""Our no-telemetry onnxruntime on a developer machine.

    ort_wheel.py install [--user] [--pip-args ARG...]   pip-install the verified wheel, then `check`
    ort_wheel.py check                                  exit 0 only if `import onnxruntime` is OUR build
    ort_wheel.py path                                   print the cached, verified wheel's path

A rig runs our own onnxruntime 1.31.1 with telemetry off, unpacked from
ocd-core-deps. Public CI installs PyPI's onnxruntime==1.31.1, which scores identically.
The packaged board uses ours. Developer machines that want the packaged bytes install
the packaged wheel so `check` can compare: the file and its sha256 come from
packaging/pydeps/trainer.lock.json for the interpreters the rigs run (cp311/312/313), else from
ort_wheel.dev.json for development-only interpreters (cp314 x86_64 — no rig distro runs 3.14, so it must
never enter the deps lock). Every locked wheel downloads from
https://ocdarts.com/ocd/wheels/ (PYDEPS_ORT_URL overrides that base). The sha256 in the
lock is checked on every download. Wheels are cached in ~/.cache/ocd-ort/ (OCD_ORT_CACHE)
and re-hashed on every use.

`check` proves the build, not just the version: every native library in the locked wheel must
be byte-identical to the one the interpreter imports. An official 1.31.1 wheel fails it.
Exit codes: 0 ours, 1 not ours (or not importable), 3 the wheel to compare with is unavailable.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ODD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ODD / "packaging" / "pydeps"))
import pydeps  # noqa: E402  (public download, sha256 — one copy of each)

LOCKS = (ODD / "packaging" / "pydeps" / "trainer.lock.json", Path(__file__).with_name("ort_wheel.dev.json"))
NATIVE = re.compile(r"\.so(\.[0-9.]+)?$")
FIX = "python3 open-dart-detection/scripts/ort_wheel.py install --user --pip-args --break-system-packages"


def cache_dir() -> Path:
    return Path(os.environ.get("OCD_ORT_CACHE") or Path.home() / ".cache" / "ocd-ort")


def target_key(version_info=sys.version_info, machine: str | None = None) -> str:
    return "cp%d%d-%s" % (version_info[0], version_info[1], machine or platform.machine())


def resolve(key: str, locks=LOCKS) -> dict:
    """{file, sha256, version} of our wheel for `key`, from the first lock that has it."""
    for lock in locks:
        entry = (json.loads(lock.read_text()).get("targets", {}).get(key) or {}).get("onnxruntime")
        if entry:
            if entry["version"] != pydeps.ORT_VERSION:
                raise SystemExit("%s locks onnxruntime %s for %s, pydeps.py says %s"
                                 % (lock.name, entry["version"], key, pydeps.ORT_VERSION))
            return entry
    raise SystemExit("no onnxruntime %s wheel is locked for %s (%s) — build one and add it to "
                     "scripts/ort_wheel.dev.json"
                     % (pydeps.ORT_VERSION, key, ", ".join(p.name for p in locks)))


def fetch(entry: dict) -> Path:
    """The verified wheel in the cache, downloaded first if it is not there."""
    cache = cache_dir()
    path = cache / entry["file"]
    if path.exists():
        got = pydeps.sha256(path)
        if got != entry["sha256"]:
            raise SystemExit("cached %s has sha256 %s, the lock says %s — refusing it (delete the file "
                             "to download it again)" % (path, got, entry["sha256"]))
        return path
    cache.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=cache, prefix=".part-"))
    try:
        got = pydeps.fetch_ort(entry, tmp, None)       # raises SystemExit on a sha256 mismatch
        os.replace(got, path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return path


def _imported(python: str = sys.executable) -> tuple[str, Path] | None:
    """(version, package dir) of the onnxruntime that `python` imports, in a fresh process run
    outside the repo so no checkout shadows site-packages."""
    with tempfile.TemporaryDirectory() as cwd:
        out = subprocess.run([python, "-c", "import onnxruntime as o; print(o.__version__); print(o.__file__)"],
                             capture_output=True, text=True, cwd=cwd)
    if out.returncode != 0:
        return None
    version, init = out.stdout.strip().splitlines()[-2:]
    return version, Path(init).parent


def problems(wheel: Path, imported: tuple[str, Path] | None) -> list[str]:
    """Why the imported onnxruntime is not the build inside `wheel` ([] = it is)."""
    if imported is None:
        return ["onnxruntime is not importable"]
    version, pkg = imported
    out = []
    if version != pydeps.ORT_VERSION:
        out.append("imported onnxruntime is %s, ours is %s" % (version, pydeps.ORT_VERSION))
    site = pkg.parent
    with zipfile.ZipFile(wheel) as z:
        native = [n for n in z.namelist() if NATIVE.search(n)]
        if not native:
            out.append("%s holds no native library to compare" % wheel.name)
        for name in native:
            installed = site / name
            if not installed.exists():
                out.append("%s is missing (imported from %s)" % (name, pkg))
            elif z.read(name) != installed.read_bytes():
                out.append("%s differs from the one in %s — not our build" % (name, wheel.name))
    return out


def cmd_path(_a) -> int:
    print(fetch(resolve(target_key())))
    return 0


def cmd_check(_a) -> int:
    try:
        wheel = fetch(resolve(target_key()))
    except SystemExit as e:
        print("ort_wheel check: cannot get the wheel to compare with: %s" % e, file=sys.stderr)
        return 3
    bad = problems(wheel, _imported())
    if bad:
        for b in bad:
            print("ort_wheel check: " + b, file=sys.stderr)
        return 1
    print("onnxruntime %s: our no-telemetry build (%s)" % (pydeps.ORT_VERSION, wheel.name))
    return 0


def pip_install(args: list[str]) -> None:
    subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", "install", *args], check=True)


def cmd_install(a) -> int:
    wheel = fetch(resolve(target_key()))
    extra = (["--user"] if a.user else []) + list(a.pip_args)
    pip_install([*extra, str(wheel)])                      # with its dependencies (flatbuffers, protobuf…)
    if problems(wheel, _imported()):
        # pip keeps an installed onnxruntime of the same version, e.g. PyPI's 1.31.1.
        pip_install(["--force-reinstall", "--no-deps", *extra, str(wheel)])
    return cmd_check(a)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("install")
    p.add_argument("--user", action="store_true")
    p.add_argument("--pip-args", nargs=argparse.REMAINDER, default=[],
                   help="everything after it goes to pip, e.g. --break-system-packages")
    p.set_defaults(fn=cmd_install)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    sub.add_parser("path").set_defaults(fn=cmd_path)
    return ap


def main(argv=None) -> int:
    a = parser().parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
