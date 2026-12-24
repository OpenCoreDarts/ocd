"""a say WHY a calibration was rejected when reproj looks fine.

The 422 used to dump a generic "need reproj ≤ 12 mm and all 20 wires" even
when reproj was 1.6 mm and the actual fail was wire count / ring gate. The
review's question ("why 20 wires? we have 3 cameras") needs a per-cam
reason from the shipped gate, not a new threshold.
"""
from pathlib import Path
import json

import numpy as np
from fastapi.testclient import TestClient

import trainer.routes.calibrate as calmod
from trainer import params


def _cam(reproj, wires=20, interp=0, triple=None, double=None, ok=True, error=None):
    triple = triple or (20, 0)
    double = double or (20, 0)
    return {
        "cam": 0, "ok": ok, "reproj_mm": reproj, "wires": wires, "interp": interp,
        "error": error,
        "rings_gate": {
            "triple_outer": {"flips": triple[0], "colored_same": triple[1], "mean_score": 0.5},
            "double_outer": {"flips": double[0], "colored_same": double[1], "mean_score": 0.5},
        },
    }


def test_good_camera_has_no_reject_reason():
    c = _cam(1.6, triple=(19, 0), double=(17, 0))
    assert calmod._camera_acceptable(c) is True
    assert calmod.camera_reject_reason(c) is None


def test_wires_short_with_fine_reproj_is_the_feedback_23_sentence():
    """Geometrically excellent residual, missing spokes."""
    c = _cam(1.6, wires=params._CAL_MIN_WIRES - 1)
    assert calmod._camera_acceptable(c) is False
    why = calmod.camera_reject_reason(c)
    assert why is not None
    assert why["code"] == "wires"
    assert why["cam"] == 0
    text = why["text"]
    # Must admit reproj is fine AND that the other cameras cannot fill this one in.
    assert "1.6" in text
    assert str(params._CAL_MIN_WIRES - 1) in text
    assert str(params._CAL_MIN_WIRES) in text
    assert "camera" in text.lower()
    assert "wire" in text.lower()


def test_high_reproj_is_not_blamed_on_wires():
    c = _cam(25.0, wires=20)
    why = calmod.camera_reject_reason(c)
    assert why["code"] == "reproj"
    assert "25" in why["text"]
    assert "wire" not in why["text"].lower() or "reproj" in why["text"].lower()


def test_interpolated_wire_with_fine_reproj_is_named():
    c = _cam(8.5, wires=19, interp=1)
    why = calmod.camera_reject_reason(c)
    assert why["code"] == "interp"
    assert "guess" in why["text"].lower() or "invent" in why["text"].lower() or "interpolat" in why["text"].lower()


def test_off_metal_ring_is_named_not_wires():
    c = _cam(2.0, triple=(2, 0), double=(12, 0))
    why = calmod.camera_reject_reason(c)
    assert why["code"] == "ring_flips"
    assert "ring" in why["text"].lower()


def test_solver_failure_surfaces_the_engine_error():
    c = _cam(0, ok=False, error="ring detection failed")
    why = calmod.camera_reject_reason(c)
    assert why["code"] == "solver_failed"
    assert "ring detection failed" in why["text"]


def test_calibrate_422_carries_per_cam_why_on_the_real_route(tmp_path, mk_app, monkeypatch):
    """POST /calibrate must attach the shipped reason to the 422 body the UI reads."""
    cal_root = tmp_path / "calib"
    for c in (0, 1, 2):
        d = cal_root / f"cam{c}"
        d.mkdir(parents=True)
        (d / "calibration.json").write_text(json.dumps({"camera": c, "good": True}))

    def fake(img, cam, out_root=None, overlay_root=None):
        wires = 14 if cam == 1 else 20
        res = {
            "camera": cam, "reproj_error_mm": 1.6,
            "orientation": {"k": 0, "confidence": 0.9, "resolved": True},
            "wires": {"n_detected": wires, "n_interpolated": 0},
            "rings": {},
            "rings_gate": {
                "triple_outer": {"flips": 20, "same": 0, "mean_score": 0.5},
                "double_outer": {"flips": 20, "same": 0, "mean_score": 0.5},
            },
        }
        d = Path(out_root) / f"cam{cam}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "calibration.json").write_text(json.dumps(res))
        return res

    monkeypatch.setattr("calibration.autocalibrate.calibrate_camera_from_image", fake)
    f = np.zeros((720, 1280, 3), np.uint8)
    frames = {0: f.copy(), 1: f.copy(), 2: f.copy()}
    app = mk_app(lambda: frames, calibrate_fn=lambda: frames, calibrate_out_root=cal_root)
    r = TestClient(app).post("/calibrate")
    assert r.status_code == 422
    detail = r.json()["detail"]
    cams = {c["cam"]: c for c in detail["cams"]}
    assert cams[0].get("why") is None
    assert cams[2].get("why") is None
    why = cams[1]["why"]
    assert why["code"] == "wires"
    recomputed = calmod.camera_reject_reason({k: v for k, v in cams[1].items() if k != "why"})
    assert recomputed is not None and recomputed["code"] == why["code"]
    assert "1.6" in why["text"]
    assert "14" in why["text"]
    # Headline error also carries the specific sentence, not only the generic 20-wires line.
    assert "14" in detail["error"]
    assert why["text"] in detail["error"]


def test_calib_pane_renders_server_why_not_only_the_generic_line():
    """Structural: the shipped pane must print the per-cam why the route now sends."""
    from pathlib import Path
    src = (Path(calmod.__file__).resolve().parents[1] / "ui" / "src" / "panes" / "calibrate.ts").read_text()
    assert "c.why" in src
    assert "why.text" in src
    assert "whys.map" in src


def _good():
    return _cam(1.6, triple=(19, 0), double=(17, 0))


def _drop(c, *path):
    """A copy of c with the field at `path` removed."""
    c = json.loads(json.dumps(c))
    d = c
    for k in path[:-1]:
        d = d[k]
    d.pop(path[-1], None)
    return c


def _set(c, value, *path):
    c = json.loads(json.dumps(c))
    d = c
    for k in path[:-1]:
        d = d[k]
    d[path[-1]] = value
    return c


# (case, expected code or None). Missing and None fields must fail CLOSED in both functions.
_TABLE = [
    (_good(), None),
    (_set(_good(), False, "ok"), "solver_failed"),
    (_drop(_good(), "ok"), "solver_failed"),
    (_drop(_good(), "reproj_mm"), "reproj"),
    (_set(_good(), None, "reproj_mm"), "reproj"),
    (_set(_good(), params._CAL_MAX_REPROJ_MM + 0.1, "reproj_mm"), "reproj"),
    (_set(_good(), params._CAL_MAX_REPROJ_MM, "reproj_mm"), None),
    (_drop(_good(), "wires"), "wires"),
    (_set(_good(), None, "wires"), "wires"),
    (_drop(_good(), "interp"), "interp"),
    (_set(_good(), None, "interp"), "interp"),
    (_set(_good(), params._CAL_MAX_INTERP + 1, "interp"), "interp"),
    (_drop(_good(), "rings_gate"), "no_ring_report"),
    (_set(_good(), None, "rings_gate"), "no_ring_report"),
    (_set(_good(), {}, "rings_gate"), "no_ring_report"),
    (_drop(_good(), "rings_gate", "double_outer"), "no_ring_report"),
    (_drop(_good(), "rings_gate", "triple_outer", "flips"), "ring_flips"),
    (_set(_good(), None, "rings_gate", "triple_outer", "flips"), "ring_flips"),
    (_drop(_good(), "rings_gate", "double_outer", "colored_same"), "ring_in_bed"),
    (_set(_good(), None, "rings_gate", "double_outer", "colored_same"), "ring_in_bed"),
    (_set(_good(), params._CAL_MAX_COLORED_SAME + 1,
          "rings_gate", "triple_outer", "colored_same"), "ring_in_bed"),
    # an older report: no colored_same, falls back to raw "same"
    (_set(_drop(_good(), "rings_gate", "double_outer", "colored_same"), 0,
          "rings_gate", "double_outer", "same"), None),
]


def test_acceptable_and_reject_reason_agree_on_every_case():
    """One source of truth: reject_reason is None <=> acceptable, and neither raises on a
    report with missing or None fields (a TypeError mid-/calibrate would skip the rollback)."""
    for case, code in _TABLE:
        why = calmod.camera_reject_reason(case)
        assert calmod._camera_acceptable(case) is (why is None), case
        assert (why or {}).get("code") == code, (case, why)


def test_a_none_field_rejects_and_rolls_back_instead_of_500(tmp_path, mk_app, monkeypatch):
    """A solver report with interp=None used to raise TypeError in the gate — a 500 AFTER the
    new files overwrote the live calibration, with no rollback. It must be a clean 422."""
    cal_root = tmp_path / "calib"
    for c in (0, 1, 2):
        d = cal_root / f"cam{c}"
        d.mkdir(parents=True)
        (d / "calibration.json").write_text(json.dumps({"camera": c, "good": True}))

    def fake(img, cam, out_root=None, overlay_root=None):
        res = {"camera": cam, "reproj_error_mm": 1.6,
               "orientation": {"k": 0, "confidence": 0.9, "resolved": True},
               "wires": {"n_detected": 20, "n_interpolated": None if cam == 1 else 0},
               "rings": {},
               "rings_gate": {"triple_outer": {"flips": 20, "same": 0},
                              "double_outer": {"flips": 20, "same": 0}}}
        d = Path(out_root) / f"cam{cam}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "calibration.json").write_text(json.dumps(res))
        return res

    monkeypatch.setattr("calibration.autocalibrate.calibrate_camera_from_image", fake)
    f = np.zeros((720, 1280, 3), np.uint8)
    frames = {0: f.copy(), 1: f.copy(), 2: f.copy()}
    app = mk_app(lambda: frames, calibrate_fn=lambda: frames, calibrate_out_root=cal_root)
    r = TestClient(app).post("/calibrate")
    assert r.status_code == 422
    assert {c["cam"]: c for c in r.json()["detail"]["cams"]}[1]["why"]["code"] == "interp"
    for c in (0, 1, 2):     # rolled back to the previous calibration
        assert json.loads((cal_root / f"cam{c}" / "calibration.json").read_text())["good"] is True
