"""The reconcile net — OFF BY DEFAULT. These tests run it explicitly.

It was built to catch darts that MOTION never noticed ("I had to press Detect now", Around the Clock;
the decision log showed 91 seconds with no motion events while two darts were thrown). Within hours
it was inventing darts nobody threw, on BOTH rigs — it fires on any board DIFFERENCE, and lighting
drift or a stale reference is difference enough.

It is off because the report, over weeks of play, is that motion-based new-dart and
pull-out detection was **always 100% correct**. A net that second-guesses a detector that is already
right can only ADD darts, never remove them. And the bug it was actually built for was specifically
"after a CORRECTION" — but /correct does not touch detection state at all ("frames are unchanged"),
so it was never the cause. The same session also had a KNOWN culprit: the destructive /poll read, two
browsers racing for the same throw event, which looks exactly like "darts not detected".

These tests keep it honest for the day it is switched back on (DT_RECONCILE=1), including the guard
that a dart cannot land without moving.
"""
from trainer.monitor_port import MonitorBase
import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer import params
from trainer.server import create_app
from trainer.throw_source import Proposal


@pytest.fixture(autouse=True)
def _reconcile_on(monkeypatch):
    """The net is opt-in (DT_RECONCILE=1). These tests are ABOUT the net, so turn it on."""
    monkeypatch.setattr(params, "RECONCILE_ON", True)


def blank():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


def with_darts(n):
    """n bright patches on cam0 -> a real board_change vs the previous frame set."""
    d = blank()
    for i in range(n):
        d[0][100:200, 100 + i * 220:250 + i * 220] = 255
    return d


class Model:
    source = "model"

    def __init__(self):
        self.n = 0

    def propose(self, frames, prev=None):
        self.n += 1
        return Proposal(contact_mm={"x": 0.0, "y": 50.0 + self.n}, source="model", confidence=0.9)


class DeafMonitor(MonitorBase):
    """A monitor whose MOTION trigger never fires — exactly the failure. Its frames still show the
    darts, because the darts are really there."""
    last_peak = 0

    def __init__(self):
        self.darts = 0
        self.motion = 0          # dead still: no hand in the way

    def poll_event(self):
        return None              # <- the bug: the throw is never triggered

    def latest(self, c=0):
        return {c: with_darts(self.darts)[c]}

    def snapshot(self):
        return with_darts(self.darts)

    def fps(self):
        return {0: 18.9, 1: 18.9, 2: 18.9}

    def suppress(self, seconds):
        pass

    def calibration_frames(self, n=30, timeout_s=6.0, period_s=0.01):
        return blank()


@pytest.fixture
def rig(tmp_path):
    mon = DeafMonitor()
    app = create_app(str(tmp_path), capture_fn=mon.snapshot, ts_fn=lambda: "1",
                     throw_source=Model(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "around_the_clock"})
    return cl, mon


def _reconcile_now(cl, mon):
    """Bypass the 1.5s rate limit the way real time would."""
    import time as _t
    for _ in range(3):
        r = cl.get("/poll").json()
        if r.get("event"):
            return r
        _t.sleep(params.RECONCILE_EVERY_S + 0.05)
    return cl.get("/poll").json()


def test_a_dart_motion_never_saw_is_still_detected(rig):
    """The whole bug: no motion event, ever — and the dart must still land in the visit."""
    cl, mon = rig
    assert cl.get("/status").json()["held"] == []

    mon.darts = 1                                   # a dart is thrown; motion misses it entirely
    r = _reconcile_now(cl, mon)
    assert r.get("event") is True, "the dart was never detected — this is the reported bug"
    assert len(r["held"]) == 1

    mon.darts = 2                                   # and the next one
    r = _reconcile_now(cl, mon)
    assert len(r["held"]) == 2


def test_it_does_not_invent_darts_on_a_still_board(rig):
    """The board hasn't changed since the last dart -> nothing new. A reconcile that fires here would
    manufacture phantom darts on every poll, which is far worse than missing one."""
    cl, mon = rig
    mon.darts = 1
    assert _reconcile_now(cl, mon)["event"] is True

    for _ in range(4):                              # board unchanged: must stay quiet
        r = cl.get("/poll").json()
        assert not r.get("event")
    assert len(cl.get("/status").json()["held"]) == 1


def test_it_will_not_fire_while_a_hand_is_in_the_board(rig):
    """Motion means someone is reaching in (pulling darts). Reading THAT as a dart would score a
    hand. The reconcile only runs on a still board."""
    cl, mon = rig
    mon.darts = 1
    mon.motion = 500                                # a hand, mid-reach
    for _ in range(3):
        assert not cl.get("/poll").json().get("event")
    assert cl.get("/status").json()["held"] == []

    mon.motion = 0                                  # hand gone, board still -> now it may look
    assert _reconcile_now(cl, mon)["event"] is True


def test_a_full_visit_is_left_to_the_pull(rig):
    """With 3 darts held, a board change is the PULL, not a 4th dart — that path already exists and
    must keep owning it."""
    cl, mon = rig
    for n in (1, 2, 3):
        mon.darts = n
        _reconcile_now(cl, mon)
    assert len(cl.get("/status").json()["held"]) == 3

    mon.darts = 0                                   # darts pulled: board back to empty
    r = _reconcile_now(cl, mon)                     # (respects the reconcile rate limit)
    assert r.get("takeout") is True                 # ...and a MISSED pull self-heals as well
    assert cl.get("/status").json()["held"] == []   # committed + new visit, not a phantom 4th dart
