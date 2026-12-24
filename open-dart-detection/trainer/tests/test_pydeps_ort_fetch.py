"""onnxruntime wheel fetch: public URL, --ort-dir first, sha256 required.

No network.
"""
from __future__ import annotations

import hashlib
import io
import sys
from pathlib import Path

import pytest

ODD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ODD / "packaging" / "pydeps"))
import pydeps  # noqa: E402


FILE = "onnxruntime-1.31.1-cp311-cp311-test_x86_64.whl"
DATA = b"ours"


def _entry(data: bytes = DATA) -> dict:
    return {"name": "onnxruntime", "version": "1.31.1", "file": FILE,
            "sha256": hashlib.sha256(data).hexdigest()}


class _Resp:
    def __init__(self, data: bytes):
        self._buf = io.BytesIO(data)

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_fetch_downloads_the_public_wheel_url(tmp_path, monkeypatch):
    seen = []

    def urlopen(url, timeout=60):
        seen.append(url)
        return _Resp(DATA)

    monkeypatch.delenv("PYDEPS_ORT_URL", raising=False)
    monkeypatch.setattr(pydeps.urllib.request, "urlopen", urlopen)
    got = pydeps.fetch_ort(_entry(), tmp_path, None)
    assert got == tmp_path / FILE
    assert got.read_bytes() == DATA
    assert seen == ["https://ocdarts.com/ocd/wheels/" + FILE]


def test_ort_dir_wins_over_the_download(tmp_path, monkeypatch):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    (wheels / FILE).write_bytes(DATA)
    dest = tmp_path / "dest"
    dest.mkdir()

    def urlopen(url, timeout=60):
        raise AssertionError("download ran while --ort-dir held the file: %s" % url)

    monkeypatch.setattr(pydeps.urllib.request, "urlopen", urlopen)
    got = pydeps.fetch_ort(_entry(), dest, wheels)
    assert got.read_bytes() == DATA


def test_a_sha256_mismatch_is_refused(tmp_path, monkeypatch):
    def urlopen(url, timeout=60):
        return _Resp(b"tampered")

    monkeypatch.setattr(pydeps.urllib.request, "urlopen", urlopen)
    with pytest.raises(SystemExit, match="sha256 mismatch"):
        pydeps.fetch_ort(_entry(), tmp_path, None)


def test_pydeps_ort_url_overrides_the_public_base(tmp_path, monkeypatch):
    seen = []

    def urlopen(url, timeout=60):
        seen.append(url)
        return _Resp(DATA)

    monkeypatch.setenv("PYDEPS_ORT_URL", "https://example.test/wheels")
    monkeypatch.setattr(pydeps.urllib.request, "urlopen", urlopen)
    pydeps.fetch_ort(_entry(), tmp_path, None)
    assert seen == ["https://example.test/wheels/" + FILE]
