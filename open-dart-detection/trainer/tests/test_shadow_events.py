"""Phase-1 shadow collector: the monitor's composite is wired from THIS rig's board-frame calibration
at startup, and the decision log gains detect_forced + review_add signal payloads. A FakeMonitor
stands in for the threaded CameraMonitor so these run without cameras."""
from trainer.monitor_port import MonitorBase
import json

import numpy as np
from fastapi.testclient import TestClient



def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f.copy(), 1: f.copy(), 2: f.copy()}


class FakeMonitor(MonitorBase):
    """Minimal monitor: records set_composite, answers signals(), supports the endpoints' hasattr
    probes. Not threaded."""
    def __init__(self):
        self.composite_calls = []
        self._sig = {"motion_a": 7, "motion_b": 300, "peak_a": 55, "peak_b": 420,
                     "thresh_a": 40, "thresh_b": 139, "driver": "maxcam"}

    def set_composite(self, Hc, order=(0, 1, 2)):
        self.composite_calls.append((sorted(Hc.keys()), order))

    def signals(self, emitted):
        return dict(self._sig, _emitted=emitted)

    # endpoint hasattr probes / capture path:
    def snapshot(self):
        return _frames()

    def reset_peak(self):
        pass

    def suppress(self, seconds):
        pass

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}


class FakeModelSource:
    source = "model"
    cal_dir = None                                  # -> load_homographies(None) reads the repo CAL

    def propose(self, frames, prev):
        from trainer.throw_source import Proposal
        return Proposal(contact_mm=None, source="model")


def test_startup_wires_composite_from_board_frame_calibration(tmp_path, mk_app):
    import pytest
    try:
        from model.infer import load_homographies
        load_homographies()                         # skip if no calibration in this checkout
    except Exception:
        pytest.skip("no calibration available")
    mon = FakeMonitor()
    mk_app(_frames, monitor=mon,
               throw_source=FakeModelSource(), telemetry_start=False)
    assert mon.composite_calls, "set_composite must be called at startup"
    keys, order = mon.composite_calls[0]
    assert keys == [0, 1, 2] and order == (0, 1, 2)


def test_detect_forced_logs_both_arms(tmp_path, mk_app):
    mon = FakeMonitor()
    app = mk_app(_frames, monitor=mon,
                     batch_review=True, telemetry_start=False)
    c = TestClient(app)
    c.post("/game/new", json={"mode": "count_up", "player": "z"})
    c.post("/detect")
    ev = _events(tmp_path)
    forced = [e for e in ev if e["type"] == "detect_forced"]
    assert forced and forced[-1]["peak_b"] == 420 and forced[-1]["driver"] == "maxcam"
    assert forced[-1]["_emitted"] is False          # detect path uses running peaks


def test_review_add_carries_signals(tmp_path, mk_app):
    mon = FakeMonitor()
    app = mk_app(_frames, monitor=mon,
                     batch_review=True, telemetry_start=False)
    c = TestClient(app)
    c.post("/game/new", json={"mode": "count_up", "player": "z"})
    c.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 0.0}})
    add = [e for e in _events(tmp_path) if e["type"] == "review_add"]
    assert add and add[-1]["peak_a"] == 55 and add[-1]["_emitted"] is False


def _events(out_dir):
    import glob
    import os
    paths = glob.glob(os.path.join(str(out_dir), "**", "events-*.jsonl"), recursive=True)
    rows = []
    for p in paths:
        with open(p) as f:
            rows += [json.loads(line) for line in f if line.strip()]
    return rows
