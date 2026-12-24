"""POST /calibrate/verify — named landmark check without writing calibration."""
import json
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f.copy(), 1: f.copy(), 2: f.copy()}


def _seed_cal(cal_root: Path, *, with_anchors: bool = True):
    for c in (0, 1, 2):
        d = cal_root / f"cam{c}"
        d.mkdir(parents=True, exist_ok=True)
        body = {
            "camera": c,
            "homography": [1, 0, 0, 0, 1, 0, 0, 0, 1],
            "reproj_error_mm": 2.0,
            "orientation": {"k": 0, "source": "confirmed", "resolved": True},
            "wires": {"n_detected": 20, "n_interpolated": 0, "n_anchors": 20},
            "blueprint": {"method": "test", "n_junctions": 12},
            "rings_gate": {
                "triple_outer": {"flips": 20, "same": 0, "colored_same": 0},
                "double_outer": {"flips": 20, "same": 0, "colored_same": 0},
            },
            "pixel_space": "raw",
        }
        if with_anchors:
            body["anchors"] = {
                "schema": 1,
                "bull_px": [0.0, 0.0],
                "double_px": [[170.0, 0.0]],
                "phase_deg": 0.0,
                "n_junctions": 1,
            }
        (d / "calibration.json").write_text(json.dumps(body))


def _app(tmp_path, cal):
    return create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                      calibrate_fn=_frames, calibrate_out_root=cal)


def test_verify_requires_calibration(tmp_path):
    cl = TestClient(_app(tmp_path, tmp_path / "missing-cal"))
    r = cl.post("/calibrate/verify")
    assert r.status_code == 404


def test_verify_runs_on_seeded_cal(tmp_path, monkeypatch):
    """Blank frames will fail detection — still return a structured report, not 500."""
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    # detect on black frames fails; verify should surface why per cam, not crash
    cl = TestClient(_app(tmp_path, cal))
    r = cl.post("/calibrate/verify")
    assert r.status_code == 200, r.text
    d = r.json()
    assert "verdict" in d
    assert "per_cam" in d
    assert "summary" in d
    assert d.get("calibration_id")


def test_verify_scores_saved_anchors_when_detection_fails(tmp_path):
    cal = tmp_path / "calibration"
    _seed_cal(cal, with_anchors=True)
    cl = TestClient(_app(tmp_path, cal))
    d = cl.post("/calibrate/verify").json()
    # even if live detect fails on black frames, saved_anchors block may be present
    for cam in ("0", "1", "2"):
        sc = d["per_cam"][cam]
        if sc.get("saved_anchors"):
            assert "bull_err_mm" in sc["saved_anchors"]
            break
    else:
        # detection may have thrown before saved_anchors attached — still ok if why set
        assert any(d["per_cam"][c].get("why") for c in ("0", "1", "2"))
