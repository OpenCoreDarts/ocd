"""Orientation must never be silently unconfirmed.

/calibrate re-solves the geometry and overwrites calibration.json — the solver writes an
AUTO-detected orientation with no `source`, so composed() falls back to the stale global OFF
table. On the real rig that is 1-2 whole sectors wrong (measured: +18° cam0, -36° cam1 vs the
live confirmed frame), i.e. the board mis-scores silently.

Board rotated for wear? The geometry is unchanged (same plane, same rings) — only the sector
labels move, and the auto-detector can't be trusted to read them. So the human must confirm.
These tests pin the guard rail: the rig SAYS SO, loudly, until orientation is confirmed.
"""
from pathlib import Path
import json

import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.throw_source import Proposal


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f.copy(), 1: f.copy(), 2: f.copy()}


class FakeModelSource:
    """A model source with an observable reload() (the geometry hot-reload after calibrate)."""
    source = "model"

    def __init__(self):
        self.reloads = 0

    def propose(self, frames, prev_frames=None):
        return Proposal(contact_mm={"x": 1.0, "y": 2.0}, source="model")

    def reload(self):
        self.reloads += 1


def _seed_cal(cal_root, confirmed=True, k=5):
    for c in (0, 1, 2):
        d = cal_root / f"cam{c}"
        d.mkdir(parents=True, exist_ok=True)
        ori = {"k": k, "confidence": 0.9, "resolved": True}
        if confirmed:
            ori["source"] = "confirmed"
        (d / "calibration.json").write_text(json.dumps(
            {"camera": c, "homography": [1, 0, 0, 0, 1, 0, 0, 0, 1],
             "reproj_error_mm": 8.0, "orientation": ori,
             "wires": {"n_detected": 20, "n_interpolated": 0}}))


def _fake_calibrate(monkeypatch):
    """The real solver: writes an AUTO orientation — note NO 'source' key (that's the trap)."""
    def fake(img, cam, out_root=None, overlay_root=None):
        res = {"camera": cam, "homography": [1, 0, 0, 0, 1, 0, 0, 0, 1],
               "reproj_error_mm": 8.0,
               "orientation": {"k": 3, "confidence": 0.4, "resolved": False},
               "wires": {"n_detected": 20, "n_interpolated": 0}, "rings": {},
               # the real solver always reports this; the fit gate rejects a camera without it
               "rings_gate": {"triple_outer": {"flips": 20, "same": 0, "mean_score": 0.5},
                              "double_outer": {"flips": 20, "same": 0, "mean_score": 0.5}}}
        d = Path(out_root) / f"cam{cam}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "calibration.json").write_text(json.dumps(res))
        return res
    monkeypatch.setattr("calibration.autocalibrate.calibrate_camera_from_image", fake)


def _app(tmp_path, cal):
    return create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                      calibrate_fn=_frames, calibrate_out_root=cal)


def test_status_reports_orientation_confirmed_on_a_healthy_rig(tmp_path):
    cal = tmp_path / "calibration"
    _seed_cal(cal, confirmed=True)
    cl = TestClient(_app(tmp_path, cal))
    assert cl.get("/status").json()["calibration"]["orientation_confirmed"] is True


def test_calibrate_leaves_orientation_unconfirmed_and_says_so(tmp_path, monkeypatch):
    """The regression that matters: after /calibrate the confirmed orientation is GONE, so the
    response + /status must flag it — otherwise the board silently scores a sector off."""
    cal = tmp_path / "calibration"
    _seed_cal(cal, confirmed=True)
    _fake_calibrate(monkeypatch)
    cl = TestClient(_app(tmp_path, cal))

    r = cl.post("/calibrate").json()
    assert r["ok"] is True
    assert r["orientation_confirmed"] is False
    assert "orientation" in r["next"].lower()               # tells the user what to do next

    c = cl.get("/status").json()["calibration"]
    assert c["orientation_confirmed"] is False              # and it keeps saying so


def test_confirming_orientation_clears_the_warning(tmp_path, monkeypatch):
    cal = tmp_path / "calibration"
    _seed_cal(cal, confirmed=True)
    _fake_calibrate(monkeypatch)
    cl = TestClient(_app(tmp_path, cal))
    cl.post("/calibrate")
    assert cl.get("/status").json()["calibration"]["orientation_confirmed"] is False

    r = cl.post("/calibrate/orientation", json={"cams": {"0": 7, "1": 7, "2": 7}})
    assert r.status_code == 200 and r.json()["orientation_confirmed"] is True
    assert cl.get("/status").json()["calibration"]["orientation_confirmed"] is True


def test_one_unconfirmed_camera_is_enough_to_warn(tmp_path):
    """Per-camera: a single cam without a confirmed k rotates that view's warp by 18°·n."""
    cal = tmp_path / "calibration"
    _seed_cal(cal, confirmed=True)
    c1 = json.loads((cal / "cam1" / "calibration.json").read_text())
    c1["orientation"].pop("source")                          # cam1 only
    (cal / "cam1" / "calibration.json").write_text(json.dumps(c1))

    cl = TestClient(_app(tmp_path, cal))
    c = cl.get("/status").json()["calibration"]
    assert c["orientation_confirmed"] is False
    assert c["orientation_unconfirmed_cams"] == [1]


def test_orientation_refuses_mid_visit(tmp_path, mk_app):
    """Confirming orientation mid-visit moves every sector label under darts that
    are already scored. /calibrate and /calibrate/drift both refuse; so must this."""
    cal_root = tmp_path / "calib"
    _seed_cal(cal_root)

    src = FakeModelSource()
    app = mk_app(_frames,
                 throw_source=src, calibrate_fn=lambda: _frames(), calibrate_out_root=cal_root)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    cl.post("/throw", json={"confirmed_mm": {"x": 100, "y": 0}})   # a dart on the board -> not empty

    r = cl.post("/calibrate/orientation", json={"cams": {"0": 5, "1": 5, "2": 5}})
    assert r.status_code == 409
    assert "visit in progress" in r.json()["detail"]


def test_orientation_allowed_on_an_empty_board(tmp_path, mk_app):
    """Empty board must allow orientation confirm."""
    cal_root = tmp_path / "calib"
    _seed_cal(cal_root)

    src = FakeModelSource()
    app = mk_app(_frames,
                 throw_source=src, calibrate_fn=lambda: _frames(), calibrate_out_root=cal_root)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})

    r = cl.post("/calibrate/orientation", json={"cams": {"0": 5, "1": 5, "2": 5}})
    assert r.status_code == 200
    assert r.json()["applied"] == {"0": 5, "1": 5, "2": 5}
