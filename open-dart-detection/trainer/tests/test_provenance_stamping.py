"""Calibration provenance on each throw:
- calibration snapshot is enqueued on /calibrate ACCEPT only — never on a 422 reject;
- _throw_meta AND ref_meta carry st.calibration_id (per-throw grain), and the id
  changes when the rig recalibrates mid-session.
"""
from pathlib import Path
import json

import numpy as np
from fastapi.testclient import TestClient

from calibration.frames import calibration_id
from trainer.server import create_app
from trainer.central_client import NullCentral


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f.copy(), 1: f.copy(), 2: f.copy()}


class RecordingSubmitter(NullCentral):
    """Real-submitter stand-in (NOT NullCentral, so the enqueue path runs) recording pushes."""
    configured = True               # stands in for a real central

    def __init__(self):
        self.throws = []
        self.calibs = []

    def submit_throw(self, meta, throw_dir):
        self.throws.append((meta, throw_dir))

    def post_calibration(self, payload):
        self.calibs.append(payload)

    def post_highscore(self, *a, **k): return None
    def post_elo(self, *a, **k): return None
    def post_events(self, *a, **k): return None
    def get_leaderboard(self, *a, **k): return []
    def get_insights(self, *a, **k): return {}
    def get_profile(self, *a, **k): return {}
    def get_elo(self, *a, **k): return []
    def read_orientation(self, *a, **k): return {}
    def flush(self, now=None): return 0
    def pending(self): return 0


def test_recording_submitter_post_events_is_callable():
    """Telemetry retry calls submitter.post_events; a missing method prints
    AttributeError into every suite run that wires this double."""
    sub = RecordingSubmitter()
    assert callable(sub.post_events)
    assert sub.post_events({"events": []}) is None


def _seed_cal(cal_root):
    for c in (0, 1, 2):
        d = cal_root / f"cam{c}"
        d.mkdir(parents=True)
        (d / "calibration.json").write_text(json.dumps(
            {"camera": c, "homography": [1, 0, 0, 0, 1, 0, 0, 0, 1],
             "orientation": {"k": 0, "source": "confirmed", "resolved": True}}))


def _fake_calibrate(monkeypatch, reproj_mm: float):
    """Patch the engine: writes a stub calibration.json (distinct content per reproj value)."""
    def fake(img, cam, out_root, overlay_root=None):
        res = {"camera": cam, "homography": [2, 0, 0, 0, 2, 0, 0, 0, 1.0],
               "reproj_error_mm": reproj_mm,
               "orientation": {"k": 0, "confidence": 0.9, "resolved": True},
               "wires": {"n_detected": 20, "n_interpolated": 0}, "rings": {},
               # the real solver always reports this; the fit gate rejects a camera without it
               "rings_gate": {"triple_outer": {"flips": 20, "same": 0, "mean_score": 0.5},
                              "double_outer": {"flips": 20, "same": 0, "mean_score": 0.5}}}
        d = Path(out_root) / f"cam{cam}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "calibration.json").write_text(json.dumps(res))
        return res
    monkeypatch.setattr("calibration.autocalibrate.calibrate_camera_from_image", fake)


def _app(tmp_path, sub, cal):
    return create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                      submitter=sub, rig_id="rig-x", calibrate_fn=_frames,
                      calibrate_out_root=cal)


def test_calibrate_accept_enqueues_snapshot_with_content_id(tmp_path, monkeypatch):
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    _fake_calibrate(monkeypatch, reproj_mm=5.0)          # good fit -> accepted
    sub = RecordingSubmitter()
    cl = TestClient(_app(tmp_path, sub, cal))

    r = cl.post("/calibrate")
    assert r.status_code == 200
    expected = calibration_id(cal)                       # content id of the freshly written cal
    assert r.json()["calibration_id"] == expected
    assert len(sub.calibs) == 1
    snap = sub.calibs[0]
    assert snap["rig_id"] == "rig-x" and snap["calibration_id"] == expected
    assert set(snap["cams"]) == {"0", "1", "2"} and "homography" in snap["cams"]["0"]


def test_calibrate_reject_422_does_not_enqueue(tmp_path, monkeypatch):
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    before = calibration_id(cal)
    _fake_calibrate(monkeypatch, reproj_mm=25.0)         # poor fit -> 422 + rollback
    sub = RecordingSubmitter()
    cl = TestClient(_app(tmp_path, sub, cal))

    assert cl.post("/calibrate").status_code == 422
    assert sub.calibs == []                              # rejected cal never reaches central
    assert calibration_id(cal) == before                 # rollback restored the previous cal


def test_throw_and_reference_metas_stamped_and_follow_recalibration(tmp_path, monkeypatch):
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    sub = RecordingSubmitter()
    cl = TestClient(_app(tmp_path, sub, cal))
    id_a = calibration_id(cal)                           # adopted at startup

    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    for _ in range(3):
        cl.post("/throw", json={"confirmed_mm": {"x": 10.0, "y": 0.0}})
    # game over (1 round) -> visit flushed: 1 reference + 3 throws
    metas = [m for m, _ in sub.throws]
    assert len(metas) == 4
    refs = [m for m in metas if m.get("ring") == "reference"]
    assert len(refs) == 1
    assert all(m.get("calibration_id") == id_a for m in metas), metas

    # recalibrate (accepted, different content) -> the NEXT game's metas carry the NEW id
    _fake_calibrate(monkeypatch, reproj_mm=5.0)
    assert cl.post("/calibrate").status_code == 200
    id_b = calibration_id(cal)
    assert id_b != id_a
    sub.throws.clear()
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    for _ in range(3):
        cl.post("/throw", json={"confirmed_mm": {"x": 10.0, "y": 0.0}})
    metas = [m for m, _ in sub.throws]
    assert len(metas) == 4 and all(m.get("calibration_id") == id_b for m in metas)


def test_model_channel_convention_travels_inside_the_onnx(tmp_path):
    """A model trained on azimuth-ordered cameras fed a USB-ordered rig (or vice versa) silently
    loses 18.6 points of exact score — no error, no log, just worse darts. So the convention is
    stamped INSIDE the .onnx and read back at load time. An old model (no metadata) must still get
    physical/USB order."""
    import onnx
    import torch
    from model.constants import CHANNEL_ORDER, CHANNEL_ORDER_LEGACY
    from model.net import TipNet
    from trainer.throw_source import ModelThrowSource

    cal = tmp_path / "calibration"
    _seed_cal(cal)                                    # 3 cams, confirmed orientation
    p = tmp_path / "m.onnx"
    torch.onnx.export(TipNet().eval(), (torch.zeros(1, 9, 448, 448),), str(p),
                      input_names=["input"], output_names=["pt"], opset_version=17, dynamo=False)

    # 1. no metadata = an older model -> physical camera order
    src = ModelThrowSource(str(p), cal_dir=str(cal))
    assert src.channel_order == CHANNEL_ORDER_LEGACY
    assert src.order == (0, 1, 2)

    # 2. stamped model -> cameras stacked counter-clockwise by azimuth
    m = onnx.load(str(p))
    e = m.metadata_props.add()
    e.key, e.value = "channel_order", CHANNEL_ORDER
    onnx.save(m, str(p))

    src2 = ModelThrowSource(str(p), cal_dir=str(cal))
    assert src2.channel_order == CHANNEL_ORDER
    from model.infer import camera_channels
    assert src2.order == camera_channels(str(cal))    # and it actually re-stacks


def test_denoise_convention_travels_inside_the_onnx(tmp_path):
    """Same contract as channel_order, same failure class: a model trained on denoised diffs served
    raw diffs degrades silently. The stamp rides the .onnx; the rig applies it at propose time.
    No stamp means a model published before denoise stamps existed: no denoise, exactly as before."""
    import onnx
    import torch
    from model.net import TipNet
    from trainer.throw_source import ModelThrowSource

    cal = tmp_path / "calibration"
    _seed_cal(cal)
    p = tmp_path / "m.onnx"
    torch.onnx.export(TipNet().eval(), (torch.zeros(1, 9, 448, 448),), str(p),
                      input_names=["input"], output_names=["pt"], opset_version=17, dynamo=False)

    assert ModelThrowSource(str(p), cal_dir=str(cal)).denoise == ""      # legacy: raw frames

    m = onnx.load(str(p))
    e = m.metadata_props.add()
    e.key, e.value = "denoise", "bilateral_d5"
    onnx.save(m, str(p))
    assert ModelThrowSource(str(p), cal_dir=str(cal)).denoise == "bilateral_d5"
