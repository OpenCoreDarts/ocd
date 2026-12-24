"""Calibration drift check (/calibrate/drift + the /status "calibration" block).

Answers "do I need to recalibrate?" WITHOUT recalibrating: re-derive the geometry from the
live empty board into a TEMP dir and compare the composed frame against the calibration
currently in use. A camera that got bumped shows up as a per-cam degree delta; the live
calibration is never written (that is the whole point — checking must be side-effect free).
"""
import hashlib
import json
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f.copy(), 1: f.copy(), 2: f.copy()}


def _seed_cal(cal_root, k=0):
    """The calibration currently in use on the rig (confirmed orientation)."""
    for c in (0, 1, 2):
        d = cal_root / f"cam{c}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "calibration.json").write_text(json.dumps(
            {"camera": c, "homography": [1, 0, 0, 0, 1, 0, 0, 0, 1],
             "reproj_error_mm": 8.0,
             "orientation": {"k": k, "confidence": 0.9, "resolved": True, "source": "confirmed"},
             "wires": {"n_detected": 20, "n_interpolated": 0}}))


def _fake_solve(monkeypatch, moved_deg=0.0, k=0, reproj=8.0, wires=20, interp=0, confirmed=False):
    """Patch the solver: the live board re-derives with its GEOMETRY rotated by `moved_deg`
    (a bumped camera) and auto-detected orientation `k`. A fresh solve is NOT human-confirmed,
    which is exactly the case that used to produce a bogus 18°·n drift reading."""
    def fake(img, cam, out_root=None):
        a = np.deg2rad(moved_deg)
        H = np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1.0]])
        ori = {"k": k, "confidence": 0.9, "resolved": True}
        if confirmed:
            ori["source"] = "confirmed"
        res = {"camera": cam, "homography": [float(v) for v in H.ravel()],
               "reproj_error_mm": reproj, "orientation": ori,
               "wires": {"n_detected": wires, "n_interpolated": interp}, "rings": {}}
        d = Path(out_root) / f"cam{cam}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "calibration.json").write_text(json.dumps(res))
        return res
    monkeypatch.setattr("calibration.autocalibrate.calibrate_camera_from_image", fake)


def _cal_digest(cal_root):
    h = hashlib.sha256()
    for c in (0, 1, 2):
        h.update((cal_root / f"cam{c}" / "calibration.json").read_bytes())
    return h.hexdigest()


def _app(tmp_path, cal):
    return create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                      calibrate_fn=_frames, calibrate_out_root=cal)


def test_drift_check_clean_rig_reports_no_drift(tmp_path, monkeypatch):
    cal = tmp_path / "calibration"
    _seed_cal(cal, k=0)
    _fake_solve(monkeypatch, moved_deg=0.0)             # board re-derives to the same geometry
    cl = TestClient(_app(tmp_path, cal))

    d = cl.post("/calibrate/drift").json()
    assert d["ok"] is True
    assert d["needs_recalibration"] is False
    assert d["max_deg"] < 0.01
    assert set(d["per_cam_deg"]) == {"0", "1", "2"}


def test_a_fresh_solves_auto_orientation_is_NOT_reported_as_drift(tmp_path, monkeypatch):
    """REGRESSION (caught on the real rig): the live cal has a human-CONFIRMED orientation; a
    fresh solve only has an auto-detected one. Comparing composed frames reported +18°/−36° of
    "drift" on a perfectly healthy rig. Orientation is a discrete label — it does not drift.
    Same geometry + different sector index must read as NO drift."""
    cal = tmp_path / "calibration"
    _seed_cal(cal, k=0)          # confirmed k=0
    _fake_solve(monkeypatch, moved_deg=0.0, k=2, confirmed=False)  # auto-detected k=2, same geometry
    cl = TestClient(_app(tmp_path, cal))

    d = cl.post("/calibrate/drift").json()
    assert d["ok"] is True
    assert d["needs_recalibration"] is False, d          # would have been 36° before the fix
    assert d["max_deg"] < 0.01


def test_drift_check_detects_a_moved_camera(tmp_path, monkeypatch):
    """A camera physically bumped: the GEOMETRY rotates continuously -> recalibrate."""
    cal = tmp_path / "calibration"
    _seed_cal(cal, k=0)
    _fake_solve(monkeypatch, moved_deg=5.0)             # 5° camera move (> the 2.5° warn)
    cl = TestClient(_app(tmp_path, cal))

    d = cl.post("/calibrate/drift").json()
    assert d["ok"] is True
    assert d["needs_recalibration"] is True
    assert abs(d["max_deg"] - 5.0) < 0.01


def test_small_wobble_stays_under_the_warn_threshold(tmp_path, monkeypatch):
    """A sub-threshold nudge is reported but must not nag (noise/solver jitter lives here)."""
    cal = tmp_path / "calibration"
    _seed_cal(cal, k=0)
    _fake_solve(monkeypatch, moved_deg=1.0)
    cl = TestClient(_app(tmp_path, cal))

    d = cl.post("/calibrate/drift").json()
    assert d["needs_recalibration"] is False and abs(d["max_deg"] - 1.0) < 0.01


def test_drift_check_never_writes_the_live_calibration(tmp_path, monkeypatch):
    """THE safety property: checking must not mutate the calibration in use (a bad/odd solve
    during a check can never brick the board — unlike /calibrate, nothing is written)."""
    cal = tmp_path / "calibration"
    _seed_cal(cal, k=0)
    before = _cal_digest(cal)
    _fake_solve(monkeypatch, moved_deg=7.0)             # a wildly different solve
    cl = TestClient(_app(tmp_path, cal))

    assert cl.post("/calibrate/drift").json()["needs_recalibration"] is True
    assert _cal_digest(cal) == before                    # live calibration byte-identical


def test_drift_check_poor_fit_is_inconclusive_not_a_false_alarm(tmp_path, monkeypatch):
    """Darts still in the board (or bad light) -> the solve is poor. Report inconclusive rather
    than a bogus drift number that would nag the user into a needless recalibration."""
    cal = tmp_path / "calibration"
    _seed_cal(cal, k=0)
    _fake_solve(monkeypatch, moved_deg=7.0, wires=10)    # too few wires = untrustworthy solve
    cl = TestClient(_app(tmp_path, cal))

    d = cl.post("/calibrate/drift").json()
    assert d["ok"] is False
    assert "needs_recalibration" not in d or d.get("needs_recalibration") is None
    assert "board" in d["reason"].lower() or "fit" in d["reason"].lower()


def test_drift_check_bad_solver_mode_is_inconclusive_not_drift(tmp_path, monkeypatch):
    """A re-solve that lands in the solver's bad mode (interpolated wire, rotated geometry) says
    nothing about the rig — judging drift from it produced the 6.5° false alarm that started the
    anchor incident. It must report inconclusive, never needs_recalibration."""
    cal = tmp_path / "calibration"
    _seed_cal(cal, k=0)
    _fake_solve(monkeypatch, moved_deg=6.5, reproj=8.5, wires=19, interp=1)   # bad-mode fingerprint
    cl = TestClient(_app(tmp_path, cal))

    d = cl.post("/calibrate/drift").json()
    assert d["ok"] is False and "interpolated" in d["reason"]
    assert d.get("needs_recalibration") is None


def test_drift_check_refused_mid_visit(tmp_path, monkeypatch):
    """Needs an empty board, same as /calibrate — darts on the board would wreck the solve."""
    cal = tmp_path / "calibration"
    _seed_cal(cal, k=0)
    _fake_solve(monkeypatch, moved_deg=0.0)
    cl = TestClient(_app(tmp_path, cal))
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    cl.post("/throw", json={"confirmed_mm": {"x": 100.0, "y": 0.0}})     # a dart is in the board

    r = cl.post("/calibrate/drift")
    assert r.status_code == 409 and "board not empty" in r.json()["detail"].lower()


def test_status_exposes_calibration_block(tmp_path, monkeypatch):
    """/status carries the calibration id + the last drift result (null until first checked)."""
    cal = tmp_path / "calibration"
    _seed_cal(cal, k=0)
    _fake_solve(monkeypatch, moved_deg=5.0)
    cl = TestClient(_app(tmp_path, cal))

    c = cl.get("/status").json()["calibration"]
    assert c["id"] is not None and c["drift"] is None            # not checked yet

    cl.post("/calibrate/drift")
    c = cl.get("/status").json()["calibration"]
    assert c["drift"]["needs_recalibration"] is True             # surfaced without re-running
    assert abs(c["drift"]["max_deg"] - 5.0) < 0.01
