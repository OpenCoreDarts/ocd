"""Where the board thinks the 20 is after a calibration: from the numbers around it, and from the calibration before."""
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from calibration.frames import apply_rotation
from calibration.tests.synthetic_rig import pictures, ring
from calibration.tests.test_number_ring import numbered

AZIMUTHS = (90, 210, 330)
CAMS = ring(*AZIMUTHS)
READABLE = {c: numbered(cam) for c, cam in CAMS.items()}
WITHOUT_NUMBERS = pictures(CAMS)


def _write(root, k_wanted, source=None):
    """A calibration whose right answer is `k_wanted` per camera; confirmed when `source` says so."""
    for c, cam in CAMS.items():
        d = root / ("cam%d" % c)
        d.mkdir(parents=True, exist_ok=True)
        ori = {"k": k_wanted[c], "source": source} if source else {"k": 0, "confidence": 0.0, "resolved": False}
        (d / "calibration.json").write_text(json.dumps(
            {"camera": c, "homography": apply_rotation(cam.H, (20 - k_wanted[c]) % 20).ravel().tolist(),
             "reproj_error_mm": 2.0, "orientation": ori, "wires": {"n_detected": 20, "n_interpolated": 0}}))


@pytest.fixture
def board(tmp_path, mk_app):
    def make(frames, now=(4, 9, 17), before=None):
        cal = tmp_path / "calibration"
        _write(cal, dict(enumerate(now)))
        if before is not None:
            _write(tmp_path / "calibration.confirmed", dict(enumerate(before)), source="confirmed")
        app = mk_app(lambda: frames, calibrate_fn=lambda: frames, calibrate_out_root=cal)
        return TestClient(app), app.state.ctx, cal
    return make


def _suggested(cl):
    r = cl.post("/calibrate/orientation/autodetect", json={})
    assert r.status_code == 200, r.text
    return r.json()["proposed"]


def test_the_numbers_are_read_on_the_board_itself(board):
    cl, _, _ = board(READABLE)
    assert _suggested(cl) == {str(c): {"k": k, "from": "numbers", "sure": True} for c, k in enumerate((4, 9, 17))}


def test_the_calibration_before_and_the_numbers_agree(board):
    cl, _, _ = board(READABLE, before=(4, 9, 17))
    assert all(p["from"] == "both" and p["sure"] for p in _suggested(cl).values())


def test_without_readable_numbers_the_20_is_where_it_was(board):
    cl, _, _ = board(WITHOUT_NUMBERS, before=(4, 9, 17))
    assert _suggested(cl) == {str(c): {"k": k, "from": "before", "sure": False} for c, k in enumerate((4, 9, 17))}


def test_a_board_that_was_turned_says_that_the_two_differ(board, tmp_path):
    """The numbers count: they are what the camera sees now."""
    cl, _, _ = board(READABLE, before=(4, 9, 17))
    root = tmp_path / "calibration.confirmed" / "cam1" / "calibration.json"
    was = json.loads(root.read_text())
    was["orientation"]["k"] = 10
    root.write_text(json.dumps(was))
    p = _suggested(cl)
    assert p["1"] == {"k": 9, "from": "numbers", "sure": False, "before": 10}
    assert p["0"]["sure"] and p["2"]["sure"]


def test_a_camera_nothing_is_known_about_gets_no_suggestion(board):
    cl, _, _ = board(WITHOUT_NUMBERS)
    assert _suggested(cl) == {}


def test_what_was_suggested_and_what_was_confirmed_is_logged(board):
    cl, ctx, _ = board(READABLE)
    _suggested(cl)
    assert cl.post("/calibrate/orientation", json={"cams": {"0": 4, "1": 9, "2": 16}}).status_code == 200
    with open(ctx.elog_path) as f:
        got = [r for r in map(json.loads, f) if r["type"] == "orientation"][-1]
    assert got["applied"] == {"0": 4, "1": 9, "2": 16}
    assert got["suggested"]["2"]["k"] == 17


def test_a_new_calibration_keeps_the_last_confirmed_one(tmp_path, mk_app, monkeypatch):
    """Two calibrations in a row: the one in between was never confirmed and says nothing about the 20."""
    cal, kept = tmp_path / "calibration", tmp_path / "calibration.confirmed"
    _write(cal, {0: 4, 1: 9, 2: 17}, source="confirmed")

    def solve(img, cam, out_root, overlay_root=None):
        from pathlib import Path
        d = Path(out_root) / ("cam%d" % cam)
        d.mkdir(parents=True, exist_ok=True)
        good = {"flips": 20, "same": 0, "mean_score": 0.5}
        res = {"homography": CAMS[cam].H.ravel().tolist(), "reproj_error_mm": 2.0,
               "orientation": {"k": 0, "confidence": 0.0, "resolved": False},
               "wires": {"n_detected": 20, "n_interpolated": 0},
               "rings_gate": {"triple_outer": good, "double_outer": good}}
        (d / "calibration.json").write_text(json.dumps(res))
        return res
    monkeypatch.setattr("calibration.autocalibrate.calibrate_camera_from_image", solve)
    empty = {c: np.zeros((720, 1280, 3), np.uint8) for c in CAMS}
    cl = TestClient(mk_app(lambda: empty, calibrate_fn=lambda: empty, calibrate_out_root=cal))
    for _ in range(2):
        assert cl.post("/calibrate").status_code == 200
    assert {c: json.loads((kept / ("cam%d" % c) / "calibration.json").read_text())["orientation"]["k"]
            for c in CAMS} == {0: 4, 1: 9, 2: 17}
    assert {p["k"] for p in _suggested(cl).values()} == {0}


def test_the_preview_shows_the_whole_printed_number_ring(board):
    """The player compares the printed 20 with the drawn one: cut off at the edge there is nothing to compare."""
    import base64

    import cv2
    from calibration.number_ring import RING_MM
    cl, _, _ = board(READABLE)
    d = cl.get("/calibrate/orientation/preview?k0=4").json()
    picture = cv2.imdecode(np.frombuffer(base64.b64decode(d["cams"]["0"]["jpeg_b64"]), np.uint8), 1)
    assert picture is not None and picture.shape == (d["size_px"], d["size_px"], 3)
    assert 228 <= d["extent_mm"] <= RING_MM[1]
