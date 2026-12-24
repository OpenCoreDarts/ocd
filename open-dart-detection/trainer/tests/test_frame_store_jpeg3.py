"""The rig stores a throw as the camera's own three JPEGs (storage plan, DT_FRAME_STORE=jpeg3,
off by default) — and falls back to the picture, per camera, whenever the original frames are not
all there. Nothing is ever half-stored for the sake of the new form."""
import json

import cv2
import numpy as np
import pytest

from trainer import burst_ledger, frames_io, monitor, params, throw_store
from trainer.burst_ledger import BurstLedger
from trainer.tests.test_burst_ledger import _jpeg


@pytest.fixture
def jpeg3(monkeypatch):
    monkeypatch.setattr(params, "FRAME_STORE", "jpeg3")


def _cams(seed, extra=()):
    """{cam: median} made by the real producer from raw camera JPEGs, and the JPEG bytes used."""
    raws = {c: [_jpeg(seed + 10 * c + i) for i in range(3)] for c in (0, 1, 2)}
    return {c: monitor._median_of(c, raws[c], list(extra)) for c in raws}, raws


def _round(tmp_path, ref):
    return throw_store.new_round(throw_store.new_session(str(tmp_path / "data"), "1"), 1, ref)


def test_a_raw_camera_throw_is_stored_as_three_jpegs_and_no_picture(tmp_path, jpeg3):
    ref, _ = _cams(0)
    cur, raws = _cams(100)
    rd = _round(tmp_path, ref)
    td, label = throw_store.save_throw(rd, 1, cur, {"x": 0.0, "y": 103.0}, 1, "reference", "1")
    names = sorted(p.name for p in td.iterdir())
    assert names == sorted(["cam%d.burst.%d.jpg" % (c, k) for c in range(3) for k in range(3)] + ["label.json"])
    assert (td / "cam1.burst.2.jpg").read_bytes() == raws[1][2].tobytes()         # the camera's bytes
    e = json.loads((td / "label.json").read_text())["frames"]["cam1"]
    assert e["form"] == "jpeg3" and e["agg"] == "median3" and len(e["jpeg_sha256"]) == 3
    assert sorted(p.name for p in (rd / "reference").iterdir()) == sorted(
        ["cam%d.burst.%d.jpg" % (c, k) for c in range(3) for k in range(3)] + ["frames.json"])


def test_the_stored_burst_reads_back_as_the_picture_the_rig_scored_on(tmp_path, jpeg3):
    ref, _ = _cams(0)
    cur, _ = _cams(100)
    rd = _round(tmp_path, ref)
    td, _label = throw_store.save_throw(rd, 1, cur, {"x": 0.0, "y": 103.0}, 1, "reference", "1")
    for c in (0, 1, 2):
        assert frames_io.read_cam_verified(td, c)[1] == "ok"
        assert np.array_equal(frames_io.read_cam(td, c), cur[c])
        assert frames_io.read_cam_verified(rd / "reference", c)[1] == "ok"
        assert np.array_equal(frames_io.read_cam(rd / "reference", c), ref[c])


def test_a_decoded_camera_keeps_the_picture(tmp_path, jpeg3):
    cur, _ = _cams(100)
    decoded = [cv2.imdecode(_jpeg(900 + i), cv2.IMREAD_COLOR) for i in range(3)]
    cur[2] = monitor._median_of(2, decoded)                        # this camera hands over pixels
    rd = _round(tmp_path, _cams(0)[0])
    td, label = throw_store.save_throw(rd, 1, cur, {"x": 0.0, "y": 103.0}, 1, "reference", "1")
    assert (td / "cam2.png").is_file() and not list(td.glob("cam2.burst.*"))
    assert set(label["frames"]) == {"cam0", "cam1"}                # the mix is per camera
    assert np.array_equal(frames_io.read_cam(td, 2), cur[2])


def test_a_picture_the_ledger_does_not_know_keeps_the_picture(tmp_path, jpeg3):
    cur, _ = _cams(100)
    cur[0] = cur[0].copy()                                         # a copy is another picture
    rd = _round(tmp_path, _cams(0)[0])
    td, label = throw_store.save_throw(rd, 1, cur, {"x": 0.0, "y": 103.0}, 1, "reference", "1")
    assert (td / "cam0.png").is_file() and "cam0" not in label["frames"]


def test_a_burst_of_fewer_than_three_frames_keeps_the_picture(tmp_path, jpeg3):
    cur, _ = _cams(100)
    cur[1] = monitor._median_of(1, [_jpeg(7)])                     # one post-landing frame only
    rd = _round(tmp_path, _cams(0)[0])
    td, label = throw_store.save_throw(rd, 1, cur, {"x": 0.0, "y": 103.0}, 1, "reference", "1")
    assert (td / "cam1.png").is_file() and "cam1" not in label["frames"]


def test_a_half_written_burst_is_not_fully_saved(tmp_path, jpeg3):
    """Frames on disk, no label yet: the uploader's gate (label.json, written last) holds."""
    from trainer.central_client import _is_saved
    cur, _ = _cams(100)
    td = tmp_path / "s" / "round-0001" / "throw-01"
    throw_store._write_cams(td, cur)                               # the save thread got this far
    job = {"kind": "throw", "payload": {"throw_dir": str(td), "meta": {"dart_index": 1}}}
    assert list(td.glob("cam0.burst.*")) and _is_saved(job) is False
    for c in (0, 1, 2):
        assert frames_io.read_cam(td, c) is None                   # files without an entry: not a picture


def test_a_reference_is_complete_the_moment_new_round_returns(tmp_path, jpeg3):
    """A reference counts as saved at once (no label.json by design), so frames.json must already
    be there — written atomically — when new_round returns."""
    ref, _ = _cams(0)
    rd = _round(tmp_path, ref)
    assert (rd / "reference" / "frames.json").is_file()
    assert not list((rd / "reference").glob("*.tmp"))
    assert all(frames_io.has_cam(rd / "reference", c) for c in (0, 1, 2))


def test_camera_jpegs_are_the_default_and_a_failed_canary_falls_back(monkeypatch):
    """Default since 0.11.15; a machine that decodes the canary differently stores the picture."""
    monkeypatch.delenv("DT_FRAME_STORE", raising=False)
    assert params.frame_store_from_env() == "jpeg3"
    assert params.resolve_frame_store("jpeg3", True) == "jpeg3"
    assert params.resolve_frame_store("jpeg3", False) == "picture"
    assert params.resolve_frame_store("picture", True) == "picture"


def test_switch_off_writes_exactly_what_0_11_7_wrote(tmp_path, monkeypatch):
    monkeypatch.setattr(params, "FRAME_STORE", "picture")
    ref, _ = _cams(0)
    cur, _ = _cams(100)
    rd = _round(tmp_path, ref)
    td, label = throw_store.save_throw(rd, 1, cur, {"x": 0.0, "y": 103.0}, 1, "reference", "1")
    assert sorted(p.name for p in td.iterdir()) == ["cam0.png", "cam1.png", "cam2.png", "label.json"]
    assert "frames" not in label and sorted(p.name for p in (rd / "reference").iterdir()) == [
        "cam0.png", "cam1.png", "cam2.png"]


def test_a_full_debug_capture_does_not_change_what_is_stored(tmp_path, jpeg3, monkeypatch):
    monkeypatch.setattr(burst_ledger, "LEDGER", BurstLedger(str(tmp_path / "debug"), max_bytes=0))
    cur, _ = _cams(100)
    rd = _round(tmp_path, _cams(0)[0])
    td, label = throw_store.save_throw(rd, 1, cur, {"x": 0.0, "y": 103.0}, 1, "reference", "1")
    assert set(label["frames"]) == {"cam0", "cam1", "cam2"} and not list(td.glob("*.png"))


def test_the_debug_capture_still_works_on_a_picture_rig(tmp_path, monkeypatch):
    monkeypatch.setattr(burst_ledger, "LEDGER", BurstLedger(str(tmp_path / "debug")))
    cur, _ = _cams(100)
    rd = _round(tmp_path, _cams(0)[0])
    td, _label = throw_store.save_throw(rd, 1, cur, {"x": 0.0, "y": 103.0}, 1, "reference", "1")
    assert (td / "cam0.png").is_file() and list((tmp_path / "debug").rglob("cam0-u0.jpg"))


def test_an_unknown_store_setting_is_the_picture(monkeypatch):
    monkeypatch.setenv("DT_FRAME_STORE", "jpeg9")
    assert params.frame_store_from_env() == "picture"
    monkeypatch.setenv("DT_FRAME_STORE", "JPEG3")
    assert params.frame_store_from_env() == "jpeg3"


def test_the_label_appears_whole_or_not_at_all(tmp_path, jpeg3, monkeypatch):
    """The uploader polls for label.json while the save thread writes it. A half-written label would
    read as 'no frames entry' and the burst as a legacy picture — so it is written to a temp file and
    renamed into place."""
    import os
    seen = []
    real = os.replace

    def spy(src, dst):
        if str(dst).endswith("label.json"):
            seen.append((os.path.basename(str(src)), json.loads(open(src).read())["score"]))
        return real(src, dst)
    monkeypatch.setattr(os, "replace", spy)
    cur, _ = _cams(100)
    rd = _round(tmp_path, _cams(0)[0])
    td, _label = throw_store.save_throw(rd, 1, cur, {"x": 0.0, "y": 103.0}, 1, "reference", "1")
    assert seen == [("label.json.tmp", "T20")] and not list(td.glob("*.tmp"))
