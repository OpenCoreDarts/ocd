"""v11: no bounce within the takeout lockout — the pull-hand's tail is not a fallen dart.

Field fixtures from two sessions:
six fake auto_bounces all at 2.05-2.13s post-takeout (two with NO dart thrown); real first
darts p5=3.5s (n=271); real bounces 7.6-20s. The lockout (2.5s, DT_BOUNCE_TAKEOUT_LOCKOUT_S)
splits them cleanly.
"""
from trainer.monitor_port import MonitorBase
import time

import trainer.params as params
from trainer.pipeline.decide import bounce_blocked_by_takeout


class _St:
    last_takeout_ts = None          # SessionState's default: no takeout yet this process


# observed false takeouts: (seconds-after-takeout, peak, content_delta)
FAKES = [(2.13, 278, 57), (2.07, 280, 60), (2.07, 393, 57),
         (2.05, 262, 60), (2.07, 169, 53), (2.12, 260, 54)]
# every real bounce from the same sessions
REALS = [(7.6, 409), (8.65, 282), (11.49, 2201), (20.0, 139), (8.6, 1132), (9.94, 699)]


def test_every_field_fake_is_inside_the_lockout():
    st = _St()
    now = time.time()
    for dt, peak, delta in FAKES:
        st.last_takeout_ts = now - dt
        assert bounce_blocked_by_takeout(st, now), (dt, peak)


def test_every_field_real_bounce_is_outside_the_lockout():
    st = _St()
    now = time.time()
    for dt, peak in REALS:
        st.last_takeout_ts = now - dt
        assert not bounce_blocked_by_takeout(st, now), (dt, peak)


def test_no_takeout_ever_means_no_lockout():
    assert not bounce_blocked_by_takeout(_St(), time.time())


def test_real_first_darts_p5_clears_the_default_lockout():
    """3.5s (the same-day p5 of 271 real first darts) must be outside the default window —
    the lockout may only eat the mechanical 2.1s pull-tail, never a fast human."""
    st = _St()
    now = time.time()
    st.last_takeout_ts = now - 3.5
    assert not bounce_blocked_by_takeout(st, now)


def test_lockout_is_tunable(monkeypatch):
    st = _St()
    now = time.time()
    st.last_takeout_ts = now - 3.0
    assert not bounce_blocked_by_takeout(st, now)
    monkeypatch.setattr(params, "_BOUNCE_TAKEOUT_LOCKOUT_S", 4.0)
    assert bounce_blocked_by_takeout(st, now)


def test_ignore_path_bounce_is_suppressed_inside_the_lockout(tmp_path, monkeypatch):
    """E2E on the IGNORE path, same harness as the celebrate-revert pin: a big peak right
    after a takeout must neither record nor hint a bounce."""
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
        last_peak = 393          # the field fake, verbatim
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

    st.last_takeout_ts = time.time() - 2.1     # inside the lockout (the field timing)
    mon.next_ev = cap()
    d = cl.get("/poll").json()
    assert d.get("auto_bounce") is not True
    assert d.get("bounce_candidate") is not True
    assert not d.get("held"), "no phantom entry on the card"

    st.last_takeout_ts = time.time() - 8.6     # a real-bounce timing: path works again
    mon.last_peak = 1132
    mon.next_ev = cap()
    d = cl.get("/poll").json()
    assert d.get("auto_bounce") is True, "outside the lockout the bounce path still records"
