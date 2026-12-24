"""A LAN photo is refused from its header before OpenCV decodes any pixels."""
import base64
import io
import struct
import zlib

import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.tests.test_identity_endpoints import _CentralStub, _frames, _qr_png_b64


def _png_ihdr(width: int, height: int) -> bytes:
    """PNG signature plus an IHDR chunk. No pixel data: a decoder that reads the
    header can refuse this; one that allocates the frame cannot."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)


def _client(tmp_path):
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                 submitter=_CentralStub(), telemetry_start=False))


def test_header_only_png_of_30000_is_refused_without_imdecode(monkeypatch):
    import cv2
    from trainer.image_limits import image_too_large

    monkeypatch.setattr(cv2, "imdecode", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("imdecode was called")))
    raw = _png_ihdr(30000, 30000)
    assert image_too_large(raw) is True


def test_a_small_png_header_is_within_the_limit():
    from trainer.image_limits import image_size, image_too_large

    raw = _png_ihdr(64, 48)
    assert image_size(raw) == (64, 48)
    assert image_too_large(raw) is False


def test_unknown_bytes_are_refused_without_imdecode(monkeypatch):
    import cv2
    from trainer.image_limits import image_too_large

    monkeypatch.setattr(cv2, "imdecode", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("imdecode was called")))
    assert image_too_large(b"not an image") is True


def test_identity_scan_refuses_a_30000_png_without_imdecode(tmp_path, monkeypatch):
    import cv2

    called = []
    monkeypatch.setattr(cv2, "imdecode", lambda *a, **k: called.append(1))
    c = _client(tmp_path)
    r = c.post("/identity/scan", json={
        "player": "ann",
        "image_b64": base64.b64encode(_png_ihdr(30000, 30000)).decode(),
    })
    assert called == []
    assert r.status_code in (413, 422)
    assert r.json().get("detail")


def test_guest_answer_scan_refuses_a_30000_png_without_imdecode(tmp_path, monkeypatch):
    import cv2
    from trainer import identity
    from trainer.tests.test_guest_endpoints import _open

    if not identity.AVAILABLE:
        pytest.skip("crypto libraries not installed")
    called = []
    monkeypatch.setattr(cv2, "imdecode", lambda *a, **k: called.append(1))
    c = _client(tmp_path)
    o, _ch = _open(c)
    r = c.post("/guest/answer-scan", json={
        "nonce": o["nonce"],
        "image_b64": base64.b64encode(_png_ihdr(30000, 30000)).decode(),
    })
    assert called == []
    assert r.status_code in (413, 422)
    assert r.json().get("detail")


def test_identity_scan_still_reads_a_small_qr_photo(tmp_path):
    pytest.importorskip("segno")
    c = _client(tmp_path)
    words = c.post("/identity/new", json={"player": "owner"}).json()["words"]
    c2 = _client(tmp_path / "rig2")
    r = c2.post("/identity/scan", json={"player": "Guest", "image_b64": _qr_png_b64(words)})
    assert r.status_code == 200, r.text


def test_guest_answer_scan_still_reads_a_small_qr_photo(tmp_path):
    import cv2
    import numpy as np
    from trainer import identity
    from trainer.tests.test_guest_endpoints import _open, phone

    if not identity.AVAILABLE:
        pytest.skip("crypto libraries not installed")
    segno = pytest.importorskip("segno")
    c = _client(tmp_path)
    o, ch = _open(c)
    evt = phone(ch)
    import json
    reply = json.dumps({"pubkey": evt["pubkey"], "created_at": evt["created_at"],
                        "exp": int(evt["tags"][3][1]), "name": "Jöhn", "sig": evt["sig"]},
                       separators=(",", ":"))
    buf = io.BytesIO()
    segno.make(reply).save(buf, kind="png", scale=6, border=4)
    img = cv2.imdecode(np.frombuffer(buf.getvalue(), np.uint8), cv2.IMREAD_COLOR)
    assert img is not None
    ok, jpg = cv2.imencode(".jpg", img)
    assert ok
    r = c.post("/guest/answer-scan", json={
        "nonce": o["nonce"],
        "image_b64": base64.b64encode(jpg.tobytes()).decode(),
    })
    assert r.status_code == 200, r.text


def test_the_unit_and_the_entry_point_cap_opencv_pixels():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    unit = (root / "packaging" / "ocd-core" / "ocd-core.service").read_text()
    assert "OPENCV_IO_MAX_IMAGE_PIXELS=50000000" in unit
    main = (root / "trainer" / "__main__.py").read_text()
    env_at = main.index("OPENCV_IO_MAX_IMAGE_PIXELS")
    cap_at = main.index("from trainer import capture")
    assert env_at < cap_at


def test_security_md_says_a_lan_device_cannot_make_the_board_decode_an_oversized_photo():
    from pathlib import Path

    from trainer.tests._paths import exported_or_private

    here = Path(__file__).resolve()
    # The published tree keeps this file at the repository root.
    doc = exported_or_private(here.parents[2] / "SECURITY.md", here.parents[3] / "SECURITY.md")
    text = doc.read_text()
    section = text.split("## The limit of a PIN", 1)[1].split("## ", 1)[0]
    assert "oversized" in section.lower()
