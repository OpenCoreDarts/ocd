"""Auto bounce-out: armed 0.7.17."""
from typing import Any

from trainer.monitor_port import MonitorBase
import trainer.params as params


def test_auto_bounce_is_armed_by_default():
    """review: 'it never false triggered', correct on every bounce but one over months."""
    assert params.AUTO_BOUNCE is True


def test_auto_bounce_records_the_dart_on_the_card(tmp_path, monkeypatch):
    """A bounce belongs ON the card at 0 points. A visit silently one dart short makes every
    average built on it a lie — which is why hint-only was not enough."""
    from trainer.tests.test_batch_review import _cl
    monkeypatch.setattr(params, "_BOUNCE_PEAK", 1)      # any impact counts, for the test
    cl = _cl(tmp_path, True)
    # a poll that IGNOREs with a big peak is the bounce path; drive it via the review verb the
    # auto path mirrors, then assert the shape the card needs
    d = cl.post("/review/bounce", json={}).json()
    held = d["held"]
    assert len(held) == 1
    assert held[0].get("bounce") is True, "it must be marked a bounce, not a scored dart"
    assert held[0].get("confirmed") is None, "a bounce has NO resting position — honest absence"
    # late_add (the training exclusion) is asserted post-commit in test_review_add_missed_dart —
    # _preview() does not surface it. What matters here is the CARD shape.


def test_celebrate_revert_does_not_auto_bounce(tmp_path, monkeypatch):
    """start of next leg, nothing thrown, peak 1215 at rainbow+5.17s."""
    import time
    import numpy as np
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    from trainer.throw_source import Proposal

    monkeypatch.setattr(params, "_BOUNCE_PEAK", 120)
    monkeypatch.setattr(params, "_BOUNCE_PEAK_AUTO", 250)

    def cap():
        return {c: np.zeros((720, 1280, 3), np.uint8) for c in (0, 1, 2)}

    class PeakMonitor(MonitorBase):
        motion = 0
        last_peak = 1215
        def __init__(self):
            self.next_ev = None
        def poll_event(self):
            ev, self.next_ev = self.next_ev, None
            return ev
        def pop_flight(self): return None
        def fps(self): return {0: 30.0, 1: 30.0, 2: 30.0}
        def suppress(self, seconds): pass
        def snapshot(self): return cap()
        def reset_peak(self): pass
        def reset_states(self): pass

    class _Model:
        source = "model"
        def propose(self, frames, prev=None):
            return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")

    mon = PeakMonitor()
    app = create_app(str(tmp_path), capture_fn=cap, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    st = app.state.test_hooks["st"]
    st.celebrate_until = time.time() + 6.0
    mon.next_ev = cap()
    d = cl.get("/poll").json()
    assert d.get("auto_bounce") is not True
    assert cl.get("/status").json()["held"] == []


def test_auto_bounce_can_be_disarmed(monkeypatch):
    """DT_AUTO_BOUNCE=0 falls back to hint-only if the false-positive rate ever justifies it."""
    import importlib
    monkeypatch.setenv("DT_AUTO_BOUNCE", "0")
    importlib.reload(params)
    assert params.AUTO_BOUNCE is False
    monkeypatch.delenv("DT_AUTO_BOUNCE")
    importlib.reload(params)


def _held_stub(frames=None):
    return {"frames": frames, "proposed": None, "confirmed": None, "source": "model",
            "late_add": False, "bounce": False, "confidence": 1.0, "flight": None,
            "capture_source": "auto"}


def _bouncing_board(tmp_path, monkeypatch):
    """An app whose next /poll is a big impact with NO board change — the auto-bounce path."""
    import numpy as np
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    from trainer.throw_source import Proposal

    monkeypatch.setattr(params, "_BOUNCE_PEAK", 120)
    monkeypatch.setattr(params, "_BOUNCE_PEAK_AUTO", 250)

    def cap():
        return {c: np.zeros((720, 1280, 3), np.uint8) for c in (0, 1, 2)}

    class PeakMonitor(MonitorBase):
        motion = 0
        last_peak = 1215
        next_ev = None
        def poll_event(self):
            ev, self.next_ev = self.next_ev, None
            return ev
        def pop_flight(self): return None
        def fps(self): return {0: 30.0, 1: 30.0, 2: 30.0}
        def suppress(self, seconds): pass
        def snapshot(self): return cap()
        def reset_peak(self): pass
        def reset_states(self): pass

    class _Model:
        source = "model"
        def propose(self, frames, prev=None):
            return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")

    mon = PeakMonitor()
    app = create_app(str(tmp_path), capture_fn=cap, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    st = app.state.test_hooks["st"]
    # Darts are standing: the empty anchor differs from what the cameras see now, so an
    # unchanged board reads "no new dart" (IGNORE), not "board cleared" (takeout).
    st.empty_anchor = {c: np.full((720, 1280, 3), 200, np.uint8) for c in (0, 1, 2)}
    return cl, st, mon, cap


def test_auto_bounce_fills_a_three_dart_visit(tmp_path, monkeypatch):
    """Control for the cap test below: with room in the visit, the impact IS recorded."""
    cl, st, mon, cap = _bouncing_board(tmp_path, monkeypatch)
    st.held = [_held_stub(cap()), _held_stub(cap())]
    mon.next_ev = cap()
    assert cl.get("/poll").json().get("auto_bounce") is True
    assert len(st.held) == 3


def test_auto_bounce_respects_a_two_dart_bulloff_visit(tmp_path, monkeypatch):
    """A bull-off round holds TWO darts (st.visit_cap == 2). The guard used a literal 3, so a
    stray impact after both darts were down appended a third — and visit_full (== cap) had
    already fired, so nothing downstream expected it."""
    cl, st, mon, cap = _bouncing_board(tmp_path, monkeypatch)
    st.visit_cap = 2
    st.held = [_held_stub(cap()), _held_stub(cap())]
    mon.next_ev = cap()
    assert cl.get("/poll").json().get("auto_bounce") is not True
    assert len(st.held) == 2


def test_a_bounce_keeps_the_board_it_read_and_the_next_dart_diffs_against_it():
    """The bounce was held without frames, commit stored the
    board after the pull (empty), and dart 3's stored picture-before lacked dart 1. The bounce now
    keeps the settled board of its tick; prev_frames hands it to the next dart."""
    from types import SimpleNamespace
    from trainer.pipeline.anchor import prev_frames
    from trainer.pipeline.decide import _hold_auto_bounce
    after_dart1 = {0: "board with dart 1"}
    after_bounce = {0: "board after the bounce, dart 1 still in"}
    st = SimpleNamespace(held=[{"frames": after_dart1}], takeout_snapshot=None,
                         pending_out_of_turn=[], visit_frames=[], ref_frames={0: "empty"})
    pipe: Any = SimpleNamespace(st=st, ctx=SimpleNamespace(touch=lambda: None, elog=lambda *a, **k: None),
                           pub=lambda *a, **k: None, frozen_visit_cap=lambda: 3, game_view=lambda: {})
    _hold_auto_bounce(pipe, 400, {}, "bounce", frames=after_bounce)
    assert st.held[-1]["frames"] is after_bounce and st.held[-1]["bounce"] is True
    assert prev_frames(st) is after_bounce
