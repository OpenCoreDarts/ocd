"""Drift monitor observe() wiring at COMMIT time (on by default, DT_DRIFT_MONITOR=0 off).

The live pipeline feeds drift_monitor.observe() post-commit from the in-memory
frames (cur vs the throw's prev frames), through the SAME blob+line core the
offline reclassify gate uses (model.infer.cam_tip_board_mm, mapped with
map_pixel_to_board over the composed H — same contract as inference).

Synthetic geometry: identity homographies with confirmed k=0 make board-mm ==
camera pixels, so a drawn dart blob's tip end (the one closer to the bull at
board (0,0)) is directly checkable against the drawn coordinates.
"""
import json
from typing import Any

import cv2
import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app


def _seed_identity_cal(cal_root):
    """Identity H, human-confirmed k=0 -> composed H is identity: mm == px."""
    for c in (0, 1, 2):
        d = cal_root / f"cam{c}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "calibration.json").write_text(json.dumps(
            {"camera": c, "homography": [1, 0, 0, 0, 1, 0, 0, 0, 1],
             "reproj_error_mm": 8.0,
             "orientation": {"k": 0, "confidence": 0.9, "resolved": True,
                             "source": "confirmed"},
             "wires": {"n_detected": 20, "n_interpolated": 0}}))


def _blank():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f.copy(), 1: f.copy(), 2: f.copy()}


def _dart_frames(p_tip=(100, 100), p_tail=(220, 220)):
    """A bright shaft-like line on every camera; tip end closer to (0,0)."""
    out = {}
    for c in (0, 1, 2):
        f = np.zeros((720, 1280, 3), np.uint8)
        cv2.line(f, p_tip, p_tail, (255, 255, 255), 3)
        out[c] = f
    return out


def test_cam_tip_board_mm_lands_near_truth_under_known_h(tmp_path):
    """The shared core: blob on cam frame -> tip in board-mm via the composed H."""
    from model.infer import cam_tip_board_mm

    _seed_identity_cal(tmp_path)
    cur = _dart_frames()[0]
    prev = np.zeros((720, 1280, 3), np.uint8)
    tip = cam_tip_board_mm(cur, prev, str(tmp_path), 0)
    assert tip is not None
    # identity H: board mm == pixels; tip = the (100,100) end (closer to bull)
    assert abs(tip[0] - 100) < 6 and abs(tip[1] - 100) < 6


def test_tips_from_frames_agree_across_identical_cameras(tmp_path):
    """Same frames + same H on all three cams -> three tips, ~zero residuals."""
    from trainer.drift_monitor import DriftMonitor, tips_from_frames

    _seed_identity_cal(tmp_path)
    tips = tips_from_frames(_dart_frames(), _blank(), str(tmp_path))
    assert set(tips) == {0, 1, 2}
    obs = DriftMonitor().observe(tips)
    assert obs["flagged"] is None
    assert max(float(v) for v in obs["per_cam_mm"].values()) < 1.0


def test_tips_from_frames_omits_a_blobless_camera(tmp_path):
    """A camera that saw no change is omitted, not invented."""
    from trainer.drift_monitor import tips_from_frames

    _seed_identity_cal(tmp_path)
    frames = _dart_frames()
    frames[1] = np.zeros((720, 1280, 3), np.uint8)      # cam1: nothing moved
    tips = tips_from_frames(frames, _blank(), str(tmp_path))
    assert set(tips) == {0, 2}


def test_commit_feeds_the_armed_monitor_and_status_shows_live_data(tmp_path, monkeypatch):
    """Integration: DT_DRIFT_MONITOR=1 + one committed throw -> snapshot non-empty
    and /status.calibration.agreement carries live rolling data."""
    import trainer.params as params
    monkeypatch.setattr(params, "DRIFT_MONITOR", True, raising=False)

    _seed_identity_cal(tmp_path / "calibration")        # the default cal root: out_dir/calibration
    holder = {"frames": _blank()}
    app = create_app(str(tmp_path), capture_fn=lambda: holder["frames"], ts_fn=lambda: "1")
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    holder["frames"] = _dart_frames()                   # dart appears after the blank reference
    r = cl.post("/throw", json={"confirmed_mm": {"x": 100.0, "y": 100.0},
                                "source": "model"})
    assert r.status_code == 200
    from trainer.pipeline.score import drift_idle
    assert drift_idle()                                 # observe() runs off the commit path
    agr = (cl.get("/status").json().get("calibration") or {}).get("agreement")
    assert agr is not None and agr.get("enabled") is True
    assert agr.get("rolling_median_mm")                 # non-empty: observe() really ran
    assert set(agr["rolling_median_mm"]) == {"0", "1", "2"}
    assert agr.get("flagged") is None                   # agreeing cameras never nudge


def test_flag_off_never_touches_the_monitor(tmp_path, monkeypatch):
    """DT_DRIFT_MONITOR=0: no monitor object, no agreement block, zero per-commit cost."""
    import trainer.params as params
    monkeypatch.setattr(params, "DRIFT_MONITOR", False, raising=False)

    holder = {"frames": _blank()}
    app = create_app(str(tmp_path), capture_fn=lambda: holder["frames"], ts_fn=lambda: "1")
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    holder["frames"] = _dart_frames()
    assert cl.post("/throw", json={"confirmed_mm": {"x": 100.0, "y": 100.0},
                                   "source": "model"}).status_code == 200
    agr = (cl.get("/status").json().get("calibration") or {}).get("agreement")
    assert agr is None


def test_the_monitor_is_on_by_default(monkeypatch):
    """on by default from 0.11.82; DT_DRIFT_MONITOR=0 is the way back."""
    from trainer.params import env_flag
    assert env_flag("DT_DRIFT_MONITOR", default=True, env={}) is True
    assert env_flag("DT_DRIFT_MONITOR", default=True, env={"DT_DRIFT_MONITOR": "0"}) is False
    import trainer.params as params
    import importlib
    monkeypatch.delenv("DT_DRIFT_MONITOR", raising=False)
    try:
        assert importlib.reload(params).DRIFT_MONITOR is True
    finally:
        importlib.reload(params)


def test_the_commit_never_waits_for_an_observation(monkeypatch):
    """A slow observation must not hold the commit: it runs on its own thread, and a throw that
    arrives while one is running is skipped, not queued."""
    import threading
    from types import SimpleNamespace
    from trainer.pipeline import score

    gate, logs = threading.Event(), []

    def _slow(*_a):
        gate.wait(5)

    def _elog(kind, **_kw):
        logs.append(kind)

    monkeypatch.setattr(score, "drift_observe", _slow)
    p: Any = SimpleNamespace(ctx=SimpleNamespace(elog=_elog))          # a CommitHost stand-in
    assert score.drift_observe_async(p, None, {}, {}) is True      # returns at once
    assert score.drift_observe_async(p, None, {}, {}) is False     # busy: skipped
    assert logs == ["drift_observe_skipped"]
    gate.set()
    assert score.drift_idle()


def _one_throw(tmp_path, monkeypatch, monitor):
    """Commit one dart with `monitor` installed as the session's drift monitor (None = off)."""
    import trainer.params as params
    from trainer import drift_monitor
    from trainer.pipeline.score import drift_idle

    monkeypatch.setattr(params, "DRIFT_MONITOR", monitor is not None, raising=False)
    monkeypatch.setattr(drift_monitor, "maybe_build", lambda _enabled=None: monitor)
    _seed_identity_cal(tmp_path / "calibration")
    holder = {"frames": _blank()}
    app = create_app(str(tmp_path), capture_fn=lambda: holder["frames"], ts_fn=lambda: "1")
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    holder["frames"] = _dart_frames()
    r = cl.post("/throw", json={"confirmed_mm": {"x": 100.0, "y": 100.0}, "source": "model"})
    assert r.status_code == 200
    assert drift_idle()
    label = json.loads((tmp_path / "session-1" / "round-0001" / "throw-01" / "label.json")
                       .read_text())
    status = cl.get("/status").json()
    return r.json(), label, status


def test_a_flagged_monitor_never_changes_a_score_or_a_stored_label(tmp_path, monkeypatch):
    """The monitor only observes: with a camera already flagged, the dart's score, the game
    state, the notice and the stored label are what they are with the monitor off."""
    from trainer.drift_monitor import DriftMonitor

    flagged = DriftMonitor(window=8, warn_mm=8.0, min_hits=4)
    for _ in range(4):
        flagged.observe({0: (0.0, 0.0), 1: (0.5, 0.0), 2: (40.0, 0.0)})
    assert flagged.snapshot()["flagged"] == 2

    on, label_on, st_on = _one_throw(tmp_path / "on", monkeypatch, flagged)
    off, label_off, st_off = _one_throw(tmp_path / "off", monkeypatch, None)

    assert st_on["calibration"]["agreement"]["flagged"] == 2     # the flag is there ...
    assert st_off["calibration"]["agreement"] is None
    for k in ("score", "state", "events", "notice", "disputed", "anchor_suspect"):
        assert on[k] == off[k], k                                # ... and changes nothing
    volatile = {"ts", "captured_at", "t_ms", "timing", "perf", "latency_ms"}
    assert ({k: v for k, v in label_on.items() if k not in volatile}
            == {k: v for k, v in label_off.items() if k not in volatile})
