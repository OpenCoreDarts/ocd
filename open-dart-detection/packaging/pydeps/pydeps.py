#!/usr/bin/env python3
"""Vendored Python dependencies for the deps debs — no `pip` on a rig.

    pydeps.py lock  <name> [--ort-dir DIR]     resolve <name>.in for every target -> <name>.lock.json
    pydeps.py build <name> <cpXY> <arch> <out> [--ort-dir DIR]
                                                fetch exactly the locked files, check their
                                                sha256, unpack them into <out>

A target is a CPython version and a CPU: cp311 = bookworm, cp312 = noble, cp313 = trixie;
aarch64 = arm64 debs, x86_64 = amd64 debs. Everything is a wheel (no sdist is ever built), and
the same machine locks and builds all six: pip is told the target, it does not have to BE it.

The lock is the list of files with their sha256. `build` hands pip that list with
`--require-hashes --no-deps`, so a changed file on PyPI fails the build instead of shipping.
Our own onnxruntime wheel (no telemetry, built from the upstream source — see
packaging/pydeps/README.md) is pinned the same way. `build` copies it from
--ort-dir when that directory holds the locked file; otherwise it downloads
the file from https://ocdarts.com/ocd/wheels/ (PYDEPS_ORT_URL overrides that
base). The sha256 in the lock is checked either way.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PYTHONS = ("cp311", "cp312", "cp313")
ARCHES = ("aarch64", "x86_64")
#: Never vendored, whatever depends on it — these come from apt (the deps debs Depend on them):
#:   numpy    the board's numpy is apt's, and a second numpy on the path breaks apt's cv2 on
#:            bookworm.
#:   certifi  PyPI's certifi carries its own frozen list of certificate authorities. Debian's
#:            and Ubuntu's python3-certifi point at the SYSTEM list, which apt keeps current. A
#:            vendored copy would be found first and only change when we ship a new deps deb —
#:            a board left on an old one would one day fail its uploads.
NEVER_VENDOR = {"numpy", "certifi"}
#: Which lock carries our onnxruntime wheel.
ORT_IN = {"trainer"}
ORT_VERSION = "1.31.1"
#: Public wheels. PYDEPS_ORT_URL replaces this base.
ORT_URL = "https://ocdarts.com/ocd/wheels"


def ort_base() -> str:
    return (os.environ.get("PYDEPS_ORT_URL") or ORT_URL).rstrip("/")


def target_flags(cp: str, arch: str) -> list[str]:
    """pip's description of the target. manylinux_2_28 is the floor: bookworm's glibc is 2.36."""
    flags = ["--only-binary=:all:", "--python-version", cp[2] + "." + cp[3:], "--implementation", "cp",
             "--abi", cp, "--abi", "abi3", "--abi", "none"]
    for plat in ("manylinux_2_28", "manylinux_2_27", "manylinux_2_26", "manylinux_2_24",
                 "manylinux_2_17", "manylinux2014", "manylinux_2_12", "manylinux2010",
                 "manylinux_2_5", "manylinux1"):
        flags += ["--platform", "%s_%s" % (plat, arch)]
    return flags


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def wheel_name_version(filename: str) -> tuple[str, str]:
    name, version = filename.split("-")[:2]
    return name.lower().replace("_", "-"), version


def pip(*args: str) -> None:
    subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", *args], check=True)


def ort_wheel(ort_dir: Path | None, cp: str, arch: str) -> dict | None:
    """{file, sha256} of our onnxruntime wheel for a target, read from --ort-dir."""
    if ort_dir is None:
        return None
    hits = sorted(ort_dir.glob("onnxruntime-%s-%s-%s-*%s.whl" % (ORT_VERSION, cp, cp, arch)))
    if not hits:
        return None
    return {"name": "onnxruntime", "version": ORT_VERSION, "file": hits[-1].name, "sha256": sha256(hits[-1])}


def cmd_lock(a) -> int:
    src = HERE / (a.name + ".in")
    lock_path = HERE / (a.name + ".lock.json")
    old = json.loads(lock_path.read_text()) if lock_path.exists() else {}
    out: dict = {"source": src.name, "never_vendored": sorted(NEVER_VENDOR), "targets": {}}
    for cp in PYTHONS:
        for arch in ARCHES:
            key = "%s-%s" % (cp, arch)
            with tempfile.TemporaryDirectory() as tmp:
                pip("download", "-q", "-d", tmp, "-r", str(src), *target_flags(cp, arch))
                files = []
                named = {l.split("==")[0].strip().lower().replace("_", "-")
                         for l in src.read_text().splitlines() if "==" in l and not l.lstrip().startswith("#")}
                for f in sorted(Path(tmp).iterdir()):
                    name, version = wheel_name_version(f.name)
                    if name in NEVER_VENDOR:
                        continue
                    if name not in named:
                        # An unnamed package is a version nobody chose: whatever PyPI serves today.
                        raise SystemExit("%s: %s==%s is in the closure but not pinned in %s — add it"
                                         % (key, name, version, src.name))
                    files.append({"name": name, "version": version, "file": f.name, "sha256": sha256(f)})
            entry: dict = {"files": files}
            if a.name in ORT_IN:
                # A target whose wheel is not built yet keeps what the old lock said (or null:
                # `build` then refuses that target instead of shipping without onnxruntime).
                entry["onnxruntime"] = (ort_wheel(a.ort_dir, cp, arch)
                                        or (old.get("targets", {}).get(key) or {}).get("onnxruntime"))
            out["targets"][key] = entry
            print("%s: %d files%s" % (key, len(files),
                                      "" if a.name not in ORT_IN else
                                      (", onnxruntime " + ("ok" if entry["onnxruntime"] else "MISSING"))))
    lock_path.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    print("wrote", lock_path.name)
    return 0


def _download_public(url: str, path: Path) -> None:
    """GET a public wheel."""
    with urllib.request.urlopen(url, timeout=60) as resp, open(path, "wb") as f:
        shutil.copyfileobj(resp, f)


def fetch_ort(entry: dict, dest: Path, ort_dir: Path | None) -> Path:
    path = dest / entry["file"]
    if ort_dir is not None and (ort_dir / entry["file"]).exists():
        shutil.copy(ort_dir / entry["file"], path)
    else:
        url = "%s/%s" % (ort_base(), entry["file"])
        last = None
        for _ in range(5):             # a retry is a new connection
            try:
                _download_public(url, path)
                last = None
                break
            except OSError as e:
                last = e
        if last is not None:
            raise SystemExit("could not fetch %s: %s" % (entry["file"], last))
    got = sha256(path)
    if got != entry["sha256"]:
        raise SystemExit("sha256 mismatch for %s: locked %s, got %s" % (entry["file"], entry["sha256"], got))
    return path


def cmd_build(a) -> int:
    lock = json.loads((HERE / (a.name + ".lock.json")).read_text())
    key = "%s-%s" % (a.cp, a.arch)
    entry = lock["targets"][key]
    out = Path(a.out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit("%s is not empty" % out)
    out.mkdir(parents=True, exist_ok=True)
    flags = target_flags(a.cp, a.arch)
    with tempfile.TemporaryDirectory() as tmp:
        wheels = Path(tmp) / "wheels"
        wheels.mkdir()
        reqs = Path(tmp) / "locked.txt"
        reqs.write_text("".join("%s==%s --hash=sha256:%s\n" % (f["name"], f["version"], f["sha256"])
                                for f in entry["files"]))
        pip("download", "-q", "--no-deps", "--require-hashes", "-d", str(wheels), "-r", str(reqs), *flags)
        got = {f.name for f in wheels.iterdir()}
        want = {f["file"] for f in entry["files"]}
        if got != want:
            raise SystemExit("downloaded files differ from the lock: +%s -%s" % (sorted(got - want), sorted(want - got)))
        if a.name in ORT_IN:
            if not entry.get("onnxruntime"):
                raise SystemExit("no onnxruntime wheel is locked for %s — build and lock it first" % key)
            fetch_ort(entry["onnxruntime"], wheels, a.ort_dir)
        pip("install", "-q", "--target", str(out), "--no-deps", "--no-index", "--no-compile",
            *flags, *[str(w) for w in sorted(wheels.iterdir())])
    shutil.rmtree(out / "bin", ignore_errors=True)       # console scripts: nothing on a rig calls them
    manifest = {"name": a.name, "target": key,
                "packages": {f["name"]: f["version"] for f in entry["files"]}}
    if a.name in ORT_IN:
        manifest["packages"]["onnxruntime"] = entry["onnxruntime"]["version"] + "+notelemetry"
    (out / "PYDEPS.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    print("built %s for %s: %d packages -> %s" % (a.name, key, len(manifest["packages"]), out))
    return 0


def _lock_names() -> tuple[str, ...]:
    """Lock names that have an input file beside this script."""
    here = Path(__file__).resolve().parent
    return tuple(sorted(p.stem for p in here.glob("*.in")))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("lock")
    p.add_argument("name", choices=_lock_names())
    p.add_argument("--ort-dir", type=Path, default=None)
    p.set_defaults(fn=cmd_lock)
    p = sub.add_parser("build")
    p.add_argument("name", choices=_lock_names())
    p.add_argument("cp", choices=PYTHONS)
    p.add_argument("arch", choices=ARCHES)
    p.add_argument("out")
    p.add_argument("--ort-dir", type=Path, default=None)
    p.set_defaults(fn=cmd_build)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
