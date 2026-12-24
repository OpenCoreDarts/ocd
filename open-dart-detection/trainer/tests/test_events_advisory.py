"""Realtime advisory cues on the trainer event bus (review 'as immediate as possible. faster than the tablet. realtime').

motion_start / impact publish from the monitor's FSM thread the moment the FSM
knows — BEFORE the decision path runs. They are ADVISORY: cosmetic cues for LEDs,
never scoring inputs (docs/EVENTS_API.md). visit_full publishes from the pipeline
when the third dart is on the card so the bridge can show wait-for-pull."""
import numpy as np
from fastapi.testclient import TestClient

from trainer.events import EventBus
from trainer.monitor import CameraMonitor
from trainer.motion_fsm import FsmState
from trainer.server import create_app
from trainer.throw_source import Proposal


def test_emit_publishes_impact_with_settle_time():
    bus = EventBus()
    m = CameraMonitor({})
    m.bus = bus
    m._emit({}, flight=None, peak=740, settled_s=0.4567)
    _, evs = bus.snapshot()
    assert [e["type"] for e in evs] == ["impact"]
    assert evs[0]["data"] == {"peak": 740, "settled_s": 0.457}


def test_motion_start_action_publishes_cue():
    bus = EventBus()
    m = CameraMonitor({})
    m.bus = bus
    m._apply_fsm_actions(FsmState(), [{"type": "motion_start", "a_now": 512,
                                       "b_now": None, "driver": "maxcam"}],
                         now=0.0, fps_snap={}, b_now=None)
    _, evs = bus.snapshot()
    assert [e["type"] for e in evs] == ["motion_start"]
    assert evs[0]["data"] == {"peak": 512}


def test_no_bus_attached_is_silent_and_safe():
    m = CameraMonitor({})
    m._emit({}, flight=None, peak=1, settled_s=None)          # must not raise
    m._apply_fsm_actions(FsmState(), [{"type": "motion_start", "a_now": 1,
                                       "b_now": None, "driver": "maxcam"}],
                         now=0.0, fps_snap={}, b_now=None)


# --- visit_full (pipeline) ---------------------------------------------------

def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class FakeModel:
    source = "model"

    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")


def _cl(tmp_path, batch):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=FakeModel(), batch_review=batch)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    return cl


def _types(cl):
    return [e["type"] for e in cl.get("/events/recent").json()["events"]]


def test_visit_full_on_third_held_dart(tmp_path):
    cl = _cl(tmp_path, batch=True)
    cl.post("/detect")
    cl.post("/detect")
    assert "visit_full" not in _types(cl)
    cl.post("/detect")
    types = _types(cl)
    assert types.count("visit_full") == 1
    assert types.index("visit_full") > types.index("dart_landed")


def test_visit_full_on_third_committed_dart_nonbatch(tmp_path):
    cl = _cl(tmp_path, batch=False)
    for _ in range(3):
        cl.post("/detect")
    types = _types(cl)
    assert types.count("visit_full") == 1


def test_batch_commit_does_not_duplicate_visit_full(tmp_path):
    """The held path already announced visit_full at dart 3; committing those same
    three darts must not announce it again."""
    cl = _cl(tmp_path, batch=True)
    for _ in range(3):
        cl.post("/detect")
    cl.post("/visit/commit")
    assert _types(cl).count("visit_full") == 1
