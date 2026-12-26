"""Content-delta bounce on the THROW path (0.7.66).

After maxcam (0.3.79), mid-visit bounces land as THROW (high `inc`) instead of IGNORE.
Signal: big motion + board content did not rise. Auto-records onto the batch card (same as
IGNORE auto-bounce) when AUTO_BOUNCE is on; DT_AUTO_BOUNCE=0 falls back to a hint.
"""
from trainer.monitor_port import MonitorBase
import numpy as np
from fastapi.testclient import TestClient

from trainer.gate import bounce_advisory
from trainer.server import create_app
from trainer.throw_source import Proposal
import trainer.params as params


# ---------------------------------------------------------------------------
# Pure function
# ---------------------------------------------------------------------------

def test_bounce_advisory_motion_and_flat_content():
    assert bounce_advisory(peak=500, content_before=1200, content_after=1150,
                           peak_thresh=120, content_delta_max=100) is True


def test_bounce_advisory_rejects_small_peak():
    assert bounce_advisory(peak=50, content_before=1200, content_after=1150,
                           peak_thresh=120, content_delta_max=100) is False


def test_bounce_advisory_rejects_content_gain():
    """A stuck dart raises content by hundreds — must not look like a bounce."""
    assert bounce_advisory(peak=500, content_before=1200, content_after=2000,
                           peak_thresh=120, content_delta_max=100) is False


def test_bounce_advisory_allows_small_positive_noise():
    """Research bounces had deltas −129…+69; cut is 70 (was 100; field FP at Δ=98)."""
    assert bounce_advisory(peak=500, content_before=1600, content_after=1660,
                           peak_thresh=120, content_delta_max=70) is True
    assert bounce_advisory(peak=500, content_before=1600, content_after=1690,
                           peak_thresh=120, content_delta_max=70) is False
    # empty-board noise Δ=98 was auto-bounced with nothing thrown
    assert bounce_advisory(peak=356, content_before=0, content_after=98,
                           peak_thresh=120, content_delta_max=70) is False


def test_bounce_advisory_rejects_pull_settling_drop():
    """A large negative delta is the pull still leaving, not a bounce.

    (this session): leftover motion after a dirty takeout
    auto-bounced at Δ=-409 / -513 / -562, peak 161–267. Research bounces
    bottomed at −129; a lighting change measured Δ=-433 on a real T20.
    """
    assert bounce_advisory(peak=177, content_before=1105, content_after=696,
                           peak_thresh=120, content_delta_max=70,
                           content_delta_min=-180) is False
    # Research bounce min still counts as a bounce.
    assert bounce_advisory(peak=500, content_before=1200, content_after=1071,
                           peak_thresh=120, content_delta_max=70,
                           content_delta_min=-180) is True


def test_bounce_content_delta_min_default():
    assert params._BOUNCE_CONTENT_DELTA_MIN == -180
    assert params._BOUNCE_CONTENT_DELTA_MIN < -129  # below research bounce floor


def test_bounce_advisory_missing_numbers_are_not_bounces():
    assert bounce_advisory(peak=500, content_before=None, content_after=0,
                           peak_thresh=120, content_delta_max=100) is False
    assert bounce_advisory(peak=None, content_before=0, content_after=0,
                           peak_thresh=120, content_delta_max=100) is False


def test_bounce_content_delta_default():
    assert params._BOUNCE_CONTENT_DELTA == 70


def test_bounce_peak_auto_is_stricter_than_hint():
    """Residual settle after a stuck dart (peak ~163) must not auto-record."""
    assert params._BOUNCE_PEAK_AUTO > params._BOUNCE_PEAK
    assert params._BOUNCE_PEAK_AUTO > 166  # field false positives 163/166


# ---------------------------------------------------------------------------
# Integration: THROW path holds a dart AND flags bounce_candidate
# ---------------------------------------------------------------------------

def _blank():
    return {c: np.zeros((720, 1280, 3), np.uint8) for c in (0, 1, 2)}


def _dart_at(x, y, r=30):
    """A solid white disk — enough changed pixels vs empty for content to register."""
    out = {}
    for c in (0, 1, 2):
        f = np.zeros((720, 1280, 3), np.uint8)
        yy, xx = np.ogrid[:720, :1280]
        f[(xx - x) ** 2 + (yy - y) ** 2 <= r ** 2] = 255
        out[c] = f
    return out


class _Model:
    source = "model"
    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model", confidence=0.3)


class _Mon(MonitorBase):
    motion = 0
    last_peak = 0
    def __init__(self):
        self.next_ev = None
    def poll_event(self):
        ev, self.next_ev = self.next_ev, None
        return ev
    def pop_flight(self): return None
    def fps(self): return {0: 30.0, 1: 30.0, 2: 30.0}
    def suppress(self, seconds): pass
    def snapshot(self): return _blank()
    def signals(self, emitted): return {}
    def states(self): return []
    def reset_states(self): pass
    def reset_peak(self): pass


def test_throw_path_auto_records_bounce_when_content_flat(tmp_path):
    """Mid-visit: motion + content flat → BOUNCE on the card (auto), not a scored model hold."""
    mon = _Mon()
    mon.last_peak = 800  # well above _BOUNCE_PEAK
    app = create_app(str(tmp_path), capture_fn=_blank, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})

    # Dart 1 sticks — board gains content.
    mon.next_ev = _dart_at(400, 360)
    d1 = cl.get("/poll").json()
    assert d1.get("event") is True
    assert d1.get("auto_bounce") is not True, "a real stuck dart must not look like a bounce"
    assert len(d1["held"]) == 1
    assert d1["held"][0].get("bounce") is not True

    # Dart 2 "bounces": same disk, shifted a few pixels so frame-to-frame absdiff (inc) is high,
    # but content vs empty stays roughly one disk → THROW + auto bounce on the card.
    mon.next_ev = _dart_at(430, 360)
    mon.last_peak = 1500
    d2 = cl.get("/poll").json()
    assert d2.get("event") is True
    assert d2.get("auto_bounce") is True
    assert d2.get("bounce_candidate") is True
    assert len(d2["held"]) == 2
    assert d2["held"][1].get("bounce") is True
    assert d2["held"][1].get("source") == "auto-bounce"
    assert d2["held"][1].get("confirmed_mm") is None


def test_throw_path_hint_only_when_auto_bounce_disarmed(tmp_path, monkeypatch):
    """DT_AUTO_BOUNCE=0: still detect, hold a model score, flag bounce_candidate for the UI."""
    monkeypatch.setattr(params, "AUTO_BOUNCE", False)
    mon = _Mon()
    mon.last_peak = 800
    app = create_app(str(tmp_path), capture_fn=_blank, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    mon.next_ev = _dart_at(400, 360)
    cl.get("/poll")
    mon.next_ev = _dart_at(430, 360)
    mon.last_peak = 1500
    d2 = cl.get("/poll").json()
    assert d2.get("auto_bounce") is not True
    assert d2.get("bounce_candidate") is True
    assert len(d2["held"]) == 2
    assert d2["held"][1].get("bounce") is not True


def test_throw_path_no_advisory_when_content_rises(tmp_path):
    """A real second dart raises content — no bounce hint."""
    mon = _Mon()
    mon.last_peak = 800
    app = create_app(str(tmp_path), capture_fn=_blank, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})

    mon.next_ev = _dart_at(400, 360)
    assert cl.get("/poll").json().get("event") is True

    # Second dart in a different place — content roughly doubles.
    mon.next_ev = _dart_at(400, 360)  # keep first
    # actually need BOTH disks
    both = _dart_at(400, 360)
    extra = _dart_at(700, 360)
    for c in both:
        both[c] = np.maximum(both[c], extra[c])
    mon.next_ev = both
    mon.last_peak = 1500
    d2 = cl.get("/poll").json()
    assert d2.get("event") is True
    assert len(d2["held"]) == 2
    assert d2.get("bounce_candidate") is not True


def test_throw_path_no_auto_bounce_on_pull_settling_drop(tmp_path):
    """Post-takeout leftover: content DROPS a lot → not a bounce."""
    mon = _Mon()
    mon.last_peak = 800
    app = create_app(str(tmp_path), capture_fn=_blank, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})

    mon.next_ev = _dart_at(400, 360, r=80)
    assert cl.get("/poll").json().get("event") is True

    # Next settle is nearly empty — pull still leaving, peak looks like a hit.
    mon.next_ev = _dart_at(400, 360, r=8)
    mon.last_peak = 177
    d2 = cl.get("/poll").json()
    assert d2.get("auto_bounce") is not True
    assert d2.get("bounce_candidate") is not True


def test_throw_path_no_advisory_without_peak(tmp_path):
    mon = _Mon()
    mon.last_peak = 0
    app = create_app(str(tmp_path), capture_fn=_blank, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    mon.next_ev = _dart_at(400, 360)
    cl.get("/poll")
    mon.next_ev = _dart_at(430, 360)
    mon.last_peak = 10  # below _BOUNCE_PEAK
    d2 = cl.get("/poll").json()
    assert d2.get("event") is True
    assert d2.get("bounce_candidate") is not True
