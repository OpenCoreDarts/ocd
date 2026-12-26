"""After-pull shadow: a quiet dart the check saw is scored and logged, never held.

The trigger uses the same numbers as the after-pull check and the confirm-wait dart
rule. The board still records nothing. A later normal detection of that same dart
pairs with the shadow row; it does not log a second would-be dart.
"""
import json

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import trainer.params as params
from trainer.monitor_port import MonitorBase
from trainer.pipeline import decide as pipeline_decide
from trainer.pipeline.pull_window_shadow import (lost_dart, pair_outcome, replay_counts,
                                                 replay_windows, trigger)
from trainer.server import create_app
from trainer.tests._clock import FakeClock
from trainer.throw_source import Proposal


def test_trigger_fires_on_a_dart_sized_change_on_two_cameras():
    hit = trigger({0: 320, 1: 280, 2: 90}, 320, median=None, darts_down=0)
    assert hit is not None
    assert hit["drift"] == 320 and hit["cams"] >= 2


def test_trigger_silent_on_an_empty_board():
    assert trigger({0: 0, 1: 2, 2: 1}, 2, median=None, darts_down=0) is None
    assert trigger({0: 40, 1: 38, 2: 20}, 40, median=None, darts_down=0) is None


def test_trigger_silent_on_a_hand():
    assert trigger({0: 5000, 1: 4800, 2: 4100}, 5000, median=None, darts_down=0) is None


def test_trigger_silent_on_one_camera():
    assert trigger({0: 320, 1: 10, 2: 8}, 320, median=None, darts_down=0) is None


def test_trigger_silent_when_a_dart_is_already_down():
    assert trigger({0: 320, 1: 280, 2: 90}, 320, median=None, darts_down=1) is None


def test_pair_same_dart_is_a_double_two_darts_are_not():
    same = pair_outcome(320, 320)
    assert same["would_double"] is True and same["multi_dart"] is False
    two = pair_outcome(623, 320)
    assert two["multi_dart"] is True and two["would_double"] is False
    assert two["ratio"] == pytest.approx(1.95)


def _board(n, fat=False):
    f = {c: np.full((720, 1280, 3), 200, np.uint8) for c in (0, 1, 2)}
    for i in range(n):
        for c in (0, 1, 2):
            w = 60 if (fat and i == n - 1) else 40
            cv2.rectangle(f[c], (200 + 300 * i, 300), (200 + w + 300 * i, 420), (20, 20, 20), -1)
    return f


def _hand():
    f = {c: np.full((720, 1280, 3), 200, np.uint8) for c in (0, 1, 2)}
    for c in (0, 1, 2):
        cv2.rectangle(f[c], (40, 40), (1200, 680), (20, 20, 20), -1)
    return f


def _one_cam():
    f = _board(0)
    cv2.rectangle(f[0], (200, 300), (240, 420), (20, 20, 20), -1)
    return f


class _Mon(MonitorBase):
    motion = 0
    last_peak = 0

    def __init__(self):
        self.board_now = _board(0)
        self.pending = None

    def recent_board(self):
        return self.board_now

    def land(self, frames):
        self.board_now = frames
        self.pending = {"frames": frames, "flight": None, "peak": 900}

    def poll_event_bundle(self):
        b, self.pending = self.pending, None
        return b

    def poll_event(self):
        return None

    def pop_near_misses(self):
        return []

    def pop_flight(self):
        return None

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}

    def suppress(self, seconds):
        pass

    def snapshot(self):
        return self.board_now

    def signals(self, emitted):
        return {}

    def states(self):
        return []

    def reset_states(self):
        pass

    def reset_peak(self):
        pass


class _Model:
    source = "model"

    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")


def _mk(tmp_path, monkeypatch, source=None):
    monkeypatch.setenv("DT_STEP3", "off")
    mon = _Mon()
    app = create_app(str(tmp_path), capture_fn=lambda: mon.board_now, ts_fn=lambda: "1",
                     throw_source=source or _Model(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    pipe = cl.app.state.test_hooks["pipe"]
    return cl, pipe, mon, FakeClock(monkeypatch)


def _log(tmp_path, kind):
    rows = []
    for p in sorted(tmp_path.glob("events-*.jsonl")):
        rows += [json.loads(line) for line in open(p)]
    return [r for r in rows if r["type"] == kind]


def _pull_then_check(pipe, mon, clock, board_at_check):
    mon.board_now = _board(0)
    pipe.do_takeout(_board(0), "test_pull", {"empty_change": 0})
    mon.board_now = board_at_check
    clock.advance(pipeline_decide._RECHECK_AFTER_S + 0.05)
    pipe.decide_once()


def test_shadow_logs_a_would_be_dart_and_holds_nothing(tmp_path, monkeypatch):
    cl, pipe, mon, clock = _mk(tmp_path, monkeypatch)
    _pull_then_check(pipe, mon, clock, _board(1))
    rows = _log(tmp_path, "pull_window_shadow")
    recheck = [r for r in rows if r.get("phase") == "recheck"]
    assert len(recheck) == 1
    assert recheck[0]["reason"] == "quiet_dart"
    assert recheck[0]["field"] and recheck[0]["score"]
    assert recheck[0]["inc_cams"] and recheck[0]["drift"] >= params._REF_ADOPT_MAX
    assert recheck[0]["since_pull_s"] is not None
    assert pipe.st.held == []
    assert pipe.ctx.stats.throws(pipe.st.run_id) == []
    assert cl.get("/status").json().get("held") in (None, [], 0) or not pipe.st.held


def test_shadow_silent_on_an_empty_board(tmp_path, monkeypatch):
    _, pipe, mon, clock = _mk(tmp_path, monkeypatch)
    _pull_then_check(pipe, mon, clock, _board(0))
    assert _log(tmp_path, "pull_window_shadow") == []
    assert pipe.st.held == []


def test_shadow_silent_on_a_hand(tmp_path, monkeypatch):
    _, pipe, mon, clock = _mk(tmp_path, monkeypatch)
    _pull_then_check(pipe, mon, clock, _hand())
    assert [r for r in _log(tmp_path, "pull_window_shadow") if r.get("phase") == "recheck"] == []


def test_shadow_does_not_double_log_when_dart_1_is_detected(tmp_path, monkeypatch):
    _, pipe, mon, clock = _mk(tmp_path, monkeypatch)
    _pull_then_check(pipe, mon, clock, _board(1))
    clock.advance(0.25)
    mon.land(_board(1))
    pipe.decide_once()
    rows = _log(tmp_path, "pull_window_shadow")
    recheck = [r for r in rows if r.get("phase") == "recheck"]
    pair = [r for r in rows if r.get("phase") == "pair"]
    assert len(recheck) == 1
    assert len(pair) == 1
    assert pair[0]["would_double"] is True and pair[0]["multi_dart"] is False
    assert len(pipe.st.held) == 1
    assert pipe.st.pull_window_shadow is None


def test_shadow_pairs_a_later_two_dart_detection(tmp_path, monkeypatch):
    _, pipe, mon, clock = _mk(tmp_path, monkeypatch)
    _pull_then_check(pipe, mon, clock, _board(1))
    clock.advance(1.9)
    mon.land(_board(2))
    pipe.decide_once()
    pair = [r for r in _log(tmp_path, "pull_window_shadow") if r.get("phase") == "pair"]
    assert len(pair) == 1
    assert pair[0]["multi_dart"] is True and pair[0]["would_double"] is False
    assert len(pipe.st.held) == 1


NOTED = {"x": 0.0, "y": 50.0}       # what _Read answers for the dart that lay there at the check
SECOND = {"x": 60.0, "y": -40.0}     # ... and for the one that came after it


class _Read(_Model):
    """Answers by what is NEW between the two pictures it is given: the right-hand dart alone is the
    second one; anything that includes the left-hand dart reads as the noted one."""

    def propose(self, frames, prev=None):
        assert prev is not None
        new = np.abs(frames[0].astype(int) - prev[0].astype(int)).max(axis=2) > 50
        return Proposal(contact_mm=dict(NOTED if new[:, :400].any() else SECOND), source="model")


def _two_darts(tmp_path, monkeypatch):
    _, pipe, mon, clock = _mk(tmp_path, monkeypatch, _Read())
    _pull_then_check(pipe, mon, clock, _board(1))
    clock.advance(1.9)
    mon.land(_board(2))
    pipe.decide_once()
    return pipe, mon, clock


def _second(tmp_path):
    return [r for r in _log(tmp_path, "pull_window_shadow") if r.get("phase") == "second"]


def test_the_other_dart_of_two_is_read_against_the_check_picture(tmp_path, monkeypatch):
    pipe, _, clock = _two_darts(tmp_path, monkeypatch)
    assert _second(tmp_path) == []                        # the recorded dart does not wait for it
    clock.advance(0.1)
    pipe.decide_once()
    (row,) = _second(tmp_path)
    assert (row["x_mm"], row["y_mm"]) == (SECOND["x"], SECOND["y"])
    assert row["lost"] == "second"                        # the detection scored the noted dart
    assert len(pipe.st.held) == 1                         # still nothing added to the visit
    assert pipe.st.pull_window_second is None
    pipe.decide_once()
    assert len(_second(tmp_path)) == 1


def test_a_pull_before_the_quiet_tick_drops_the_second_reading(tmp_path, monkeypatch):
    pipe, mon, clock = _two_darts(tmp_path, monkeypatch)
    pipe.do_takeout(_board(0), "test_pull", {"empty_change": 0})
    mon.board_now = _board(0)
    clock.advance(0.1)
    pipe.decide_once()
    assert _second(tmp_path) == [] and pipe.st.pull_window_second is None


def test_two_darts_without_a_position_are_not_read_with_the_next_dart(tmp_path, monkeypatch):
    class _NoTipOnce(_Read):
        tips = iter([True, False, True])         # the check, the two darts, the dart after them

        def propose(self, frames, prev=None):
            p = super().propose(frames, prev)
            return p if next(self.tips, True) else Proposal(contact_mm=None, source="model")

    _, pipe, mon, clock = _mk(tmp_path, monkeypatch, _NoTipOnce())
    _pull_then_check(pipe, mon, clock, _board(1))
    clock.advance(1.9)
    mon.land(_board(2))
    pipe.decide_once()
    assert pipe.st.held == []
    clock.advance(1.9)
    mon.land(_board(3))
    pipe.decide_once()
    assert len(pipe.st.held) == 1
    clock.advance(0.1)
    pipe.decide_once()
    assert _second(tmp_path) == []


def test_one_dart_leaves_nothing_to_read(tmp_path, monkeypatch):
    _, pipe, mon, clock = _mk(tmp_path, monkeypatch, _Read())
    _pull_then_check(pipe, mon, clock, _board(1))
    clock.advance(0.25)
    mon.land(_board(1))
    pipe.decide_once()
    clock.advance(0.1)
    pipe.decide_once()
    assert _second(tmp_path) == [] and pipe.st.pull_window_second is None


@pytest.mark.parametrize("scored, lost", [
    ({"x": 1.0, "y": 51.0}, "second"),       # the detection scored the noted dart
    ({"x": 58.0, "y": -41.0}, "noted"),      # it scored the other one
    (None, None),                            # it had no position: nothing to compare
])
def test_the_lost_dart_is_the_one_the_detection_did_not_score(scored, lost):
    assert lost_dart(scored, NOTED, SECOND) == lost
    assert lost_dart(scored, NOTED, None) is None


def test_switch_off_logs_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(params, "PULL_WINDOW_SHADOW", False)
    _, pipe, mon, clock = _mk(tmp_path, monkeypatch)
    _pull_then_check(pipe, mon, clock, _board(1))
    assert _log(tmp_path, "pull_window_shadow") == []


def _r(t, typ, **p):
    return {"ts": 1000.0 + t, "type": typ, **p}


def test_replay_counts_recovery_double_and_miss_on_a_synthetic_log():
    rows = [
        _r(0.0, "takeout"),
        _r(2.2, "takeout_recheck", drift=320),
        _r(2.2, "recheck_dart", drift=320, floor=150),
        _r(2.8, "poll_throw", inc=623, recheck_ratio=1.95, recheck_drift=320),
        _r(2.9, "multi_dart_suspect", arm="recheck", throw_in_visit=1, ratio=1.95),
        _r(10.0, "takeout"),
        _r(12.2, "takeout_recheck", drift=310),
        _r(12.2, "recheck_dart", drift=310, floor=150),
        _r(12.5, "poll_throw", inc=305, recheck_ratio=0.98, recheck_drift=310),
        _r(20.0, "takeout"),
        _r(22.2, "takeout_recheck", drift=0),
        _r(24.0, "poll_throw", inc=300, recheck_ratio=None),
        _r(24.1, "multi_dart_suspect", arm="recheck", throw_in_visit=1, ratio=1.8),
        _r(30.0, "takeout"),
        _r(32.2, "takeout_recheck", drift=347),
        _r(32.2, "recheck_dart", drift=347, floor=150),
        _r(40.0, "game_new"),
    ]
    recs = replay_windows(rows)
    counts = replay_counts(recs)
    assert counts["shadow_fires"] == 3
    assert counts["recovered"] == 1
    assert counts["double"] == 1
    assert counts["missed"] == 1
    assert counts["unconfirmed"] == 1
    assert counts["lost"] == 2
    assert counts["second_read"] == 0


def test_replay_counts_which_of_the_two_darts_was_lost():
    def visit(t, lost):
        return [_r(t, "takeout"),
                _r(t + 2.0, "pull_window_shadow", phase="recheck", drift=320, field="S9"),
                _r(t + 2.6, "pull_window_shadow", phase="pair", inc=640, drift=320, multi_dart=True,
                   would_double=False, reason="multi_dart"),
                _r(t + 2.7, "pull_window_shadow", phase="second", field="T20", lost=lost)]
    counts = replay_counts(replay_windows(
        visit(0.0, "second") + visit(10.0, "second") + visit(20.0, "noted") + [_r(30.0, "game_new")]))
    assert counts["recovered"] == counts["second_read"] == 3
    assert (counts["lost_second"], counts["lost_noted"]) == (2, 1)


def test_two_darts_the_visit_did_not_take_are_not_read(tmp_path, monkeypatch):
    """The card was closed in the same moment: there is no recorded dart to compare with."""
    _, pipe, mon, clock = _mk(tmp_path, monkeypatch, _Read())
    _pull_then_check(pipe, mon, clock, _board(1))
    clock.advance(1.9)
    monkeypatch.setattr(pipe, "hold", lambda *a, **k: {"event": False})
    mon.land(_board(2))
    pipe.decide_once()
    clock.advance(0.1)
    pipe.decide_once()
    assert _second(tmp_path) == []
