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
from trainer.pipeline.pull_window_shadow import (pair_outcome, replay_counts, replay_windows,
                                                 trigger)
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


def _mk(tmp_path, monkeypatch):
    monkeypatch.setenv("DT_STEP3", "off")
    mon = _Mon()
    app = create_app(str(tmp_path), capture_fn=lambda: mon.board_now, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=mon, batch_review=True)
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
