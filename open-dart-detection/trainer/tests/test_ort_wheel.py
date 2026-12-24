"""scripts/ort_wheel.py: a developer machine can install OUR onnxruntime and check the bytes.
Public CI uses PyPI's onnxruntime==1.31.1, which scores identically; the packaged board uses ours.
Pure — no network, no pip, no real onnxruntime."""
from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import ort_wheel  # noqa: E402
import pydeps  # noqa: E402  (ort_wheel put packaging/pydeps on the path)

TRAINER_LOCK, DEV_LOCK = ort_wheel.LOCKS


def _targets(lock: Path) -> dict:
    return json.loads(lock.read_text())["targets"]


@pytest.mark.parametrize("cp", ["cp311", "cp312", "cp313"])
@pytest.mark.parametrize("arch", ["aarch64", "x86_64"])
def test_the_rig_interpreters_resolve_from_the_deps_lock(cp, arch):
    key = "%s-%s" % (cp, arch)
    assert ort_wheel.resolve(key) == _targets(TRAINER_LOCK)[key]["onnxruntime"]


def test_cp314_x86_64_is_a_dev_only_target():
    entry = ort_wheel.resolve("cp314-x86_64")
    assert entry["file"].startswith("onnxruntime-1.31.1-cp314-cp314-") and entry["file"].endswith("x86_64.whl")
    assert entry["sha256"] == "1cb4cc5309512460a0100aed8dc9794d56039bd56f11c349b8ba7205a6c5cb57"
    assert "cp314-x86_64" not in _targets(TRAINER_LOCK)


def test_the_dev_lock_never_overlaps_the_deps_lock_and_keeps_its_version():
    dev = _targets(DEV_LOCK)
    assert not set(dev) & set(_targets(TRAINER_LOCK))
    assert all(t["onnxruntime"]["version"] == pydeps.ORT_VERSION for t in dev.values())


def test_an_unlocked_interpreter_is_refused():
    with pytest.raises(SystemExit, match="no onnxruntime"):
        ort_wheel.resolve("cp315-x86_64")


def test_target_key_is_the_running_interpreter():
    assert ort_wheel.target_key((3, 11, 9), "x86_64") == "cp311-x86_64"
    assert ort_wheel.target_key((3, 14, 0), "aarch64") == "cp314-aarch64"


def test_the_install_fix_line_parses():
    a = ort_wheel.parser().parse_args(ort_wheel.FIX.split()[2:])
    assert a.cmd == "install" and a.user and a.pip_args == ["--break-system-packages"]


# ---- the cache and the sha256 ------------------------------------------------------------

def _entry(data: bytes, file="onnxruntime-1.31.1-cp311-cp311-test_x86_64.whl") -> dict:
    return {"name": "onnxruntime", "version": "1.31.1", "file": file, "sha256": hashlib.sha256(data).hexdigest()}


def test_a_download_with_the_wrong_sha256_is_refused_and_not_cached(tmp_path, monkeypatch):
    monkeypatch.setenv("OCD_ORT_CACHE", str(tmp_path))
    monkeypatch.setattr(pydeps, "_download_public", lambda url, path: path.write_bytes(b"tampered"))
    with pytest.raises(SystemExit, match="sha256 mismatch"):
        ort_wheel.fetch(_entry(b"ours"))
    assert list(tmp_path.iterdir()) == []


def test_a_good_download_is_cached_and_reused(tmp_path, monkeypatch):
    monkeypatch.setenv("OCD_ORT_CACHE", str(tmp_path))
    calls = []

    def download(url, path):
        calls.append(url)
        path.write_bytes(b"ours")
    monkeypatch.setattr(pydeps, "_download_public", download)
    entry = _entry(b"ours")
    assert ort_wheel.fetch(entry) == tmp_path / entry["file"]
    assert ort_wheel.fetch(entry) == tmp_path / entry["file"]
    assert calls == ["https://ocdarts.com/ocd/wheels/" + entry["file"]]
    assert [p.name for p in tmp_path.iterdir()] == [entry["file"]]


def test_the_cp314_dev_wheel_comes_from_the_public_base(tmp_path, monkeypatch):
    monkeypatch.setenv("OCD_ORT_CACHE", str(tmp_path))
    calls = []

    def download(url, path):
        calls.append(url)
        path.write_bytes(b"dev")
    monkeypatch.setattr(pydeps, "_download_public", download)
    entry = ort_wheel.resolve("cp314-x86_64")
    entry = dict(entry, sha256=hashlib.sha256(b"dev").hexdigest())
    assert ort_wheel.fetch(entry) == tmp_path / entry["file"]
    assert calls == ["https://ocdarts.com/ocd/wheels/" + entry["file"]]


def test_a_tampered_cached_wheel_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("OCD_ORT_CACHE", str(tmp_path))
    entry = _entry(b"ours")
    (tmp_path / entry["file"]).write_bytes(b"not ours")
    with pytest.raises(SystemExit, match="refusing"):
        ort_wheel.fetch(entry)


# ---- check: is the imported onnxruntime the build inside the wheel? ----------------------

LIBS = {"onnxruntime/capi/libonnxruntime.so.1.31.1": b"core-ours",
        "onnxruntime/capi/onnxruntime_pybind11_state.cpython-311-x86_64-linux-gnu.so": b"pybind-ours"}


def _wheel(tmp_path: Path) -> Path:
    w = tmp_path / "ort.whl"
    with zipfile.ZipFile(w, "w") as z:
        z.writestr("onnxruntime/__init__.py", "__version__ = '1.31.1'\n")
        for name, data in LIBS.items():
            z.writestr(name, data)
    return w


def _site(tmp_path: Path, libs: dict) -> Path:
    site = tmp_path / "site"
    for name, data in libs.items():
        (site / name).parent.mkdir(parents=True, exist_ok=True)
        (site / name).write_bytes(data)
    return site / "onnxruntime"


def test_check_passes_only_for_byte_identical_libraries(tmp_path):
    assert ort_wheel.problems(_wheel(tmp_path), ("1.31.1", _site(tmp_path, LIBS))) == []


def test_check_fails_an_official_build_of_the_same_version(tmp_path):
    official = dict(LIBS, **{"onnxruntime/capi/onnxruntime_pybind11_state.cpython-311-x86_64-linux-gnu.so": b"pypi"})
    bad = ort_wheel.problems(_wheel(tmp_path), ("1.31.1", _site(tmp_path, official)))
    assert len(bad) == 1 and "pybind11_state" in bad[0] and "not our build" in bad[0]


def test_check_fails_another_version_and_a_missing_library(tmp_path):
    old = {"onnxruntime/capi/onnxruntime_pybind11_state.cpython-311-x86_64-linux-gnu.so": b"pybind-ours"}
    bad = ort_wheel.problems(_wheel(tmp_path), ("1.28.0", _site(tmp_path, old)))
    assert any("1.28.0" in b for b in bad) and any("libonnxruntime.so.1.31.1 is missing" in b for b in bad)


def test_check_fails_when_onnxruntime_is_not_importable(tmp_path):
    assert ort_wheel.problems(_wheel(tmp_path), None) == ["onnxruntime is not importable"]


def test_check_says_3_when_the_wheel_cannot_be_had(monkeypatch):
    def no_wheel(entry):
        raise SystemExit("could not fetch")
    monkeypatch.setattr(ort_wheel, "fetch", no_wheel)
    monkeypatch.setattr(ort_wheel, "target_key", lambda: "cp311-x86_64")
    assert ort_wheel.main(["check"]) == 3
