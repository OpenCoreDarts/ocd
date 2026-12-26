"""The decoder canary: synthetic board JPEGs with the pixels they must decode to.
With only JPEGs stored, the JPEG decoder is part of the data — a library update that changed
decoding by one grey level would make every burst throw fail its fingerprint at once."""
import cv2
import numpy as np

from trainer import frames_io


def test_this_machines_decoder_matches_the_canary():
    ok, detail = frames_io.decoder_ok()
    assert ok, detail
    assert len(list(frames_io.CANARY_DIR.glob("*.jpg"))) >= 6


def test_the_canary_ships_outside_tests_folders():
    assert "tests" not in frames_io.CANARY_DIR.parts          # build-deb.sh deletes every tests/ folder


def test_a_changed_decode_is_reported_with_the_decoder_identity(monkeypatch):
    real = cv2.imdecode

    def off_by_one(buf, flags):
        img = real(buf, flags)
        assert img is not None
        img[0, 0, 0] = np.uint8((int(img[0, 0, 0]) + 1) % 256)
        return img
    monkeypatch.setattr(cv2, "imdecode", off_by_one)
    ok, detail = frames_io.decoder_ok()
    assert not ok and "decode differently" in detail and "OpenCV" in detail


def test_a_changed_canary_file_is_not_blamed_on_the_decoder(tmp_path, monkeypatch):
    import shutil
    d = tmp_path / "canary"
    shutil.copytree(frames_io.CANARY_DIR, d)
    first = sorted(d.glob("*.jpg"))[0]
    first.write_bytes(first.read_bytes() + b"\x00")
    monkeypatch.setattr(frames_io, "CANARY_DIR", d)
    ok, detail = frames_io.decoder_ok()
    assert not ok and "canary file changed" in detail


def test_the_identity_names_opencv_and_its_jpeg_library():
    ident = frames_io.decoder_identity()
    assert ident.startswith("OpenCV ") and "JPEG" in ident


def test_the_trainer_logs_the_canary_and_starts_anyway(monkeypatch):
    said = []
    assert frames_io.log_canary(said.append) is True and "decoder canary ok" in said[0]

    def boom():
        raise RuntimeError("no cv2 today")
    monkeypatch.setattr(frames_io, "decoder_ok", boom)
    said.clear()
    assert frames_io.log_canary(said.append) is False             # reported, never raised
    assert "decoder canary FAILED" in said[0] and "no cv2 today" in said[0]
