"""The player-colour flip must not outrun the baseline.

The pull-time `turn` publication can flip the player-zone light while the new visit's
reference still shows the old lighting. Drift then crosses the trigger and a phantom
is scored as dart 1. Two halves, both required and both tested here:

  first, pull-time turn publications are DEFERRED into the post-pull suppress window
      (mid-visit turns — bull-off oche changes — stay immediate);
  second, the post-takeout recheck ADOPTS a fresh reference under the final turn lighting
      when the drift is lighting-sized (0 < drift < _REF_ADOPT_MAX) and no darts are
      down, re-arming exactly once for the AE tail.
"""
from typing import Any

from trainer.monitor_port import MonitorBase
import json
import time
from types import SimpleNamespace

import cv2
import numpy as np
from fastapi.testclient import TestClient

from trainer import params
from trainer.monitor import board_change
from trainer.pipeline.events import pub_turn as _pub_turn
from trainer.server import create_app


def _host(**kw) -> Any:
    """The slice of the pipeline that the stage under test reads."""
    return SimpleNamespace(**kw)


def pub_turn(st, last_turn, pub, **kw):
    """The pure stage call with a stand-in TurnHost (the slice of Pipeline it reads)."""
    return _pub_turn(_host(st=st, last_turn=last_turn, pub=pub), **kw)
from trainer.pipeline import decide as pipeline_decide
from trainer.tests._clock import FakeClock
from trainer.throw_source import Proposal

# How far to move the clock so the post-takeout recheck is due (it fires once
# pipeline.decide._RECHECK_AFTER_S has passed), and so the re-armed second look is due
# (_RECHECK_REARM_S later than that). Read at call time from the module, never copied here.
_EPS = 0.05


def _recheck_due():
    return pipeline_decide._RECHECK_AFTER_S + _EPS


def _rearmed_due():
    return pipeline_decide._RECHECK_REARM_S + pipeline_decide._RECHECK_AFTER_S + _EPS


# --- pull-time pub_turn defers at the pull, and only at the pull -------------------------


def _st(**kw):
    d = dict(game=None, player="Ann", run_id="run-1", pull_started_ts=None)
    d.update(kw)
    return SimpleNamespace(**d)


def test_pub_turn_defers_within_the_pull_window():
    st = _st(pull_started_ts=time.time())
    events = []
    t0 = time.time()
    pub_turn(st, {"player": "Ann"}, lambda ev, **d: events.append((ev, d)),
             player="Bob")
    assert events == [], "the pull-time turn must not publish immediately"
    due, player, run_id = st.turn_pub_due
    assert player == "Bob" and run_id == "run-1"
    # due is measured from NOW, not from the pull stamp: the flush between them is not
    # free, and stamp+delay can already be in the past.
    assert t0 + params._TURN_FLIP_DELAY_S <= due <= time.time() + params._TURN_FLIP_DELAY_S


def test_due_is_in_the_future_even_after_a_slow_flush():
    """The regression the `now`-based due exists for: a flush that outlives the delay
    must NOT produce an already-past due time (that delivers outside the suppress
    window — v14 with extra steps)."""
    st = _st(pull_started_ts=time.time() - (params._TURN_FLIP_DELAY_S + 0.5))
    pub_turn(st, {"player": "Ann"}, lambda ev, **d: None, player="Bob")
    assert st.turn_pub_due[0] > time.time(), "due must still be ahead of now"


def test_pub_turn_immediate_without_recent_pull():
    # bull-off shape: the oche changes mid-visit, no pull anywhere near
    st = _st(pull_started_ts=time.time() - 10.0)
    events = []
    pub_turn(st, {"player": "Ann"}, lambda ev, **d: events.append(ev), player="Bob")
    assert events == ["turn"]
    assert getattr(st, "turn_pub_due", None) is None


def test_pub_turn_immediate_when_no_pull_ever():
    st = _st()          # no pull_started_ts attribute at all
    events = []
    pub_turn(st, {"player": "Ann"}, lambda ev, **d: events.append(ev), player="Bob")
    assert events == ["turn"]


def test_stash_overwrite_keeps_the_last_player():
    st = _st(pull_started_ts=time.time())
    pub_turn(st, {"player": "Ann"}, lambda ev, **d: None, player="Bob")
    pub_turn(st, {"player": "Bob"}, lambda ev, **d: None, player="Cid")
    assert st.turn_pub_due[1] == "Cid"


def test_delivery_never_destroys_a_racing_stash():
    """Routes reach commit_held -> pub_turn off the scoring lock, so a
    stash can land between the delivery read and its clear. Swallowing it is not merely
    late — pub_turn's dedup already moved, so that player's flip never publishes at all."""
    from trainer.pipeline.decide import _deliver_due_turn
    st = _st()
    published = []

    st.turn_pub_due = (time.time() - 1, "Bob", "run-1")
    newer = (time.time() + 99, "Cid", "run-1")

    def _pub(ev, **d):
        published.append(d.get("player"))

    # simulate: a route stashes a newer one before the clear
    st.turn_pub_due = newer                      # the racing stash
    _deliver_due_turn(st, _pub)                  # must not clobber `newer`
    assert st.turn_pub_due is newer, "a newer stash must survive delivery of an older one"


def test_stash_bound_to_its_game_is_dropped_after_a_rematch():
    """decide_once_body early-returns while game.is_over, so a stash
    made by the winning pull pends into the rematch. A wall-clock guard let a fast
    rematch through; identity does not."""
    from trainer.pipeline.decide import _deliver_due_turn
    st = _st(run_id="run-NEW")
    st.turn_pub_due = (time.time() - 1, "GhostOfOldGame", "run-OLD")
    published = []
    _deliver_due_turn(st, lambda ev, **d: published.append(d.get("player")))
    assert published == [], "a stash from a finished game must never repaint the new one"
    assert st.turn_pub_due is None


def test_flip_delay_sits_inside_the_suppress_window():
    """A flip outside the post-pull suppress re-creates v14 at a
    different timestamp. Pins the DEFAULTS; an env override past the window
    accepts that risk."""
    assert params._TURN_FLIP_DELAY_S < params._POST_PULL_SUPPRESS_S


def test_the_two_pull_clocks_stay_separate(monkeypatch):
    """The turn gate needs a clock already running by
    flush time (commit_held is what publishes `turn`), but v11's bounce lockout must NOT
    start early: the flush calls capture_fn() per auto-bounce dart (~0.3s each on the Pi),
    and v11's fakes sit at 2.05-2.13s against a 2.5s window — moving that stamp pre-flush
    hands phantom auto-bounces back. So: pull_started_ts before the flush, last_takeout_ts
    after it."""
    from types import SimpleNamespace

    import time as _time

    from trainer.pipeline import takeout as pipeline_takeout
    from trainer.pipeline.takeout import do_takeout

    clock = [1000.0]
    # only this module's clock: the global time.time is left alone
    monkeypatch.setattr(pipeline_takeout, "time",
                        SimpleNamespace(time=lambda: clock[0], monotonic=_time.monotonic))
    st = SimpleNamespace(
        game=None, history=[], ref_frames=None, empty_anchor=None,
        held=[{"frames": None}], round_dir=None, round_idx=0, visit_buf=[], visit_frames=[],
        throw_in_visit=1, finished=False, throws_in_session=0, run_id="r",
        dirty_takeout_residuals=[], anchor_suspect=False, offset_heal_pending=False,
        disputed=False, dispute_reads=0, takeout_recheck=None,
        last_takeout_ts=None, pull_started_ts=None, takeout_snapshot=None,
    )
    at_flush = {}

    def commit_held(frames_at_pull=None):
        at_flush.update(pull=st.pull_started_ts, lockout=st.last_takeout_ts)
        clock[0] += 0.9                      # the flush is not free (capture_fn per auto-bounce)
        st.held = []
        return []

    host: Any = SimpleNamespace(
        st=st, ctx=SimpleNamespace(elog=lambda *_a, **_k: None),
        commit_held=commit_held, pub=lambda *_a, **_k: None, takeout_stats={"n": 0},
        begin_visit=lambda *_a: None, request_transition_anchor=lambda *_a, **_k: None,
        game_view=lambda: {},
    )
    do_takeout(host, {}, "test_pull", {"empty_change": 0})
    assert at_flush["pull"] == 1000.0, "the turn gate's clock must be running before the flush"
    assert at_flush["lockout"] is None, "v11's bounce lockout must not be stamped before the flush"
    assert st.last_takeout_ts == 1000.9, "v11's bounce lockout must start AFTER the flush"
    assert st.pull_started_ts == 1000.0


# --- integration harness (chroma-residual pattern) ---------------------------------


def _board(bg=200):
    f = np.full((720, 1280, 3), bg, np.uint8)
    return {c: f.copy() for c in (0, 1, 2)}


def _patched(base, size):
    """base + one dark square per cam -> a controlled board_change drift."""
    out = {c: f.copy() for c, f in base.items()}
    for c in out:
        cv2.rectangle(out[c], (600, 300), (600 + size, 300 + size), (10, 10, 10), -1)
    return out


class _Mon(MonitorBase):
    motion = 0
    last_peak = 0

    def __init__(self, board_now):
        self.board_now = board_now

    def recent_board(self):
        return self.board_now

    def poll_event_bundle(self):
        return None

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
        return _board()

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


def _app(tmp_path, mon):
    app = create_app(str(tmp_path), capture_fn=lambda: _board(), ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    return cl, cl.app.state.test_hooks["pipe"]


def _elog_rows(tmp_path, typ):
    rows = []
    for f in tmp_path.glob("events-*.jsonl"):
        rows += [json.loads(l) for l in f.read_text().splitlines()]
    return [r for r in rows if r["type"] == typ]


# --- recheck adoption ----------------------------------------------------------


def test_recheck_adopts_lighting_sized_drift_and_rearms_once(tmp_path, monkeypatch):
    ref = _board()
    drifted = _patched(ref, 40)                      # lighting-sized change
    d = board_change(drifted, ref)
    assert 0 < d < params._REF_ADOPT_MAX, "fixture must sit in the adopt band (got %d)" % d

    mon = _Mon(drifted)
    cl, pipe = _app(tmp_path, mon)
    clock = FakeClock(monkeypatch)
    pipe.do_takeout(ref, "test_pull", {"empty_change": 0})
    clock.advance(_recheck_due())
    pipe.decide_once()                               # first recheck -> adopt + re-arm

    adopts = _elog_rows(tmp_path, "ref_adopt")
    assert len(adopts) == 1 and adopts[0]["rearmed"] is False
    # the re-armed recheck fires ~1.5s after adoption; drift vs the ADOPTED ref is 0
    clock.advance(_rearmed_due())
    pipe.decide_once()
    rechecks = _elog_rows(tmp_path, "takeout_recheck")
    assert len(rechecks) == 2, "re-arm must produce exactly one more recheck"
    assert rechecks[-1]["drift"] == 0, "second look diffs against the adopted reference"
    assert len(_elog_rows(tmp_path, "ref_adopt")) == 1   # drift 0 -> nothing to adopt
    clock.advance(_rearmed_due())
    pipe.decide_once()
    assert len(_elog_rows(tmp_path, "takeout_recheck")) == 2, "no third look"


def test_recheck_never_adopts_a_dart_sized_change(tmp_path, monkeypatch):
    ref = _board()
    darted = _patched(ref, 400)                      # a dart-sized change
    d = board_change(darted, ref)
    assert d >= params._REF_ADOPT_MAX, "fixture must exceed the adopt band (got %d)" % d

    mon = _Mon(darted)
    cl, pipe = _app(tmp_path, mon)
    clock = FakeClock(monkeypatch)
    pipe.do_takeout(ref, "test_pull", {"empty_change": 0})
    clock.advance(_recheck_due())
    pipe.decide_once()
    assert len(_elog_rows(tmp_path, "takeout_recheck")) == 1, "the recheck must have run"
    assert _elog_rows(tmp_path, "ref_adopt") == []


def test_recheck_never_adopts_with_a_dart_down(tmp_path, monkeypatch):
    ref = _board()
    drifted = _patched(ref, 40)
    mon = _Mon(drifted)
    cl, pipe = _app(tmp_path, mon)
    clock = FakeClock(monkeypatch)
    pipe.do_takeout(ref, "test_pull", {"empty_change": 0})
    # a dart is on the board (held): adoption would absorb it into the reference
    st = pipe.st if hasattr(pipe, "st") else None
    hooks = cl.app.state.test_hooks
    state = hooks.get("st") or hooks.get("state") or st
    assert state is not None, "test hooks must expose session state"
    state.held.append({"frames": drifted, "proposed": {"x": 0, "y": 0},
                       "confirmed": None, "source": "model", "confidence": 0.9,
                       "flight": None, "capture_source": "live"})
    clock.advance(_recheck_due())
    pipe.decide_once()
    assert len(_elog_rows(tmp_path, "takeout_recheck")) == 1, "the recheck must have run"
    assert _elog_rows(tmp_path, "ref_adopt") == []


# --- pull-time turn delivery through the decide loop -------------------------------------------


def test_decide_delivers_a_due_stash_on_the_bus(tmp_path):
    mon = _Mon(_board())
    cl, pipe = _app(tmp_path, mon)
    hooks = cl.app.state.test_hooks
    state = hooks.get("st") or hooks.get("state")
    assert state is not None
    state.turn_pub_due = (time.time() - 0.01, "Bob", state.run_id)
    pipe.decide_once()
    evs = cl.get("/events/recent").json()["events"]
    turns = [e for e in evs if e["type"] == "turn"]
    assert turns and turns[-1]["data"]["player"] == "Bob"
    assert getattr(state, "turn_pub_due", None) is None


def test_decide_drops_a_stale_stash(tmp_path):
    mon = _Mon(_board())
    cl, pipe = _app(tmp_path, mon)
    hooks = cl.app.state.test_hooks
    state = hooks.get("st") or hooks.get("state")
    state.turn_pub_due = (time.time() - 30.0, "Ghost", "run-DEAD")  # outlived its game
    pipe.decide_once()
    evs = cl.get("/events/recent").json()["events"]
    assert not [e for e in evs if e["type"] == "turn"
                and e["data"].get("player") == "Ghost"]
    assert getattr(state, "turn_pub_due", None) is None
