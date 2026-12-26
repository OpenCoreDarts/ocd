"""A round's stored reference must read EMPTY (trainer/pipeline/round_ref.py).

12 of 7,790 rounds stored darts in their `-ref`: a pull executed at the confirm
ceiling while darts were still in ("pull (content toward anchor)"), a manual Pull with darts in, darts
standing through a new game. Dart 1 of such a round is trained on its picture minus that reference.
Now: an opener whose frames did not read empty leaves the reference pending; the board reading empty
before dart 1 rewrites it; no empty reading stamps dart 1 `ref_dirty=<opener>`. Never a wait in the
throw path."""
import json
import time

import cv2
import numpy as np
from fastapi.testclient import TestClient

import trainer.params as params
from trainer import frames_io
from trainer.monitor_port import MonitorBase
from trainer.pipeline import round_ref
from trainer.server import create_app
from trainer.tests._clock import FakeClock
from trainer.throw_source import Proposal


def _ref(st):
    """The round's stored-reference record, which on_open must have written."""
    assert st.round_ref is not None
    return st.round_ref


def _board(n):
    f = {c: np.full((720, 1280, 3), 200, np.uint8) for c in (0, 1, 2)}
    for i in range(n):
        for c in (0, 1, 2):
            cv2.rectangle(f[c], (200 + 300 * i, 300), (240 + 300 * i, 420), (20, 20, 20), -1)
    return f


class _Mon(MonitorBase):
    motion = 0
    last_peak = 0

    def __init__(self):
        self.board_now = _board(0)
        self.pending = None
        self.recent_calls = 0

    def recent_board(self):
        self.recent_calls += 1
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
    monkeypatch.setattr(params, "_CLEAN_BOARD_WAIT_S", 0.0, raising=False)
    # /game/new defers an anchor recapture 1.5 s out, and FakeClock ADDS to the real clock: on a
    # loaded runner the real time spent here tipped it inside a test's ticks — a third capture in
    # test_nothing_new_waits_in_the_throw_path (CI, beside two Gradle builds), and
    # _commit_dart1's tick spent on the recapture instead of the dart (a 0.7 s / 2 s sleep after
    # _mk shows both). No test here is about that recapture: keep it out of reach, whatever the load.
    monkeypatch.setattr(params, "_GAME_START_ANCHOR_SETTLE_S", 3600.0)
    mon = _Mon()
    caps = []

    def capture():
        caps.append(1)
        return mon.board_now
    app = create_app(str(tmp_path), capture_fn=capture, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 9}})
    pipe = cl.app.state.test_hooks["pipe"]
    return cl, pipe, mon, FakeClock(monkeypatch), caps


def _log(tmp_path, kind):
    rows = []
    for p in sorted(tmp_path.glob("events-*.jsonl")):
        rows += [json.loads(line) for line in open(p)]
    return [r for r in rows if r["type"] == kind]


def _stored_ref_darts(pipe) -> int:
    """How many test darts the stored reference shows (dark rectangles at the dart slots, cam0)."""
    img, _ = frames_io.read_cam_verified(str(pipe.st.round_dir / "reference"), 0)
    return sum(1 for i in range(3) if img[360, 220 + 300 * i].mean() < 100)


def _ceiling_pull(pipe, mon, left_in=2):
    """The pull executed at the confirm ceiling: darts still in the board when the round opened."""
    mon.board_now = _board(left_in)
    pipe.do_takeout(_board(left_in), "pull (content toward anchor)", {"empty_change": 700})


def _commit_dart1(cl, pipe, mon, clock):
    clock.advance(params._REF_RETAKE_EVERY_S + 0.05)
    mon.land(_board(3))
    pipe.decide_once()
    assert len(pipe.st.held) == 1
    cl.post("/visit/commit")
    return pipe.ctx.stats.throws(pipe.st.run_id)[-1]


def test_ceiling_pull_then_an_empty_board_rewrites_the_stored_reference(tmp_path, monkeypatch):
    cl, pipe, mon, clock, _ = _mk(tmp_path, monkeypatch)
    _ceiling_pull(pipe, mon)
    assert _ref(pipe.st)["state"] == "pending"
    assert _stored_ref_darts(pipe) == 2
    mon.board_now = _board(0)                     # the player pulls the rest
    clock.advance(params._REF_RETAKE_AFTER_S + 0.05)
    pipe.decide_once()
    assert _ref(pipe.st)["state"] == "retaken"
    assert _stored_ref_darts(pipe) == 0
    assert (pipe.st.round_dir / "reference.first").is_dir(), "the first reference is kept, never deleted"
    assert pipe.st.ref_frames is mon.board_now, "live: the visit reference is the empty board too"
    (ev,) = _log(tmp_path, "round_ref_retaken")
    assert ev["opener"] == "ceiling_pull"
    t = _commit_dart1(cl, pipe, mon, clock)
    assert "ref_dirty" not in t["context"] and t["context"]["ref_checked"] == "retaken"


def test_no_empty_reading_before_dart_1_stamps_ref_dirty(tmp_path, monkeypatch):
    cl, pipe, mon, clock, _ = _mk(tmp_path, monkeypatch)
    _ceiling_pull(pipe, mon)
    t = _commit_dart1(cl, pipe, mon, clock)       # the darts stayed in; dart 1 lands
    assert t["context"]["ref_dirty"] == "ceiling_pull"
    assert t["context"]["ref_dirty_why"] == "dart_before_empty"
    (ev,) = [e for e in _log(tmp_path, "round_ref_dirty") if e["opener"] == "ceiling_pull"]
    assert ev["why"] == "dart_before_empty"
    assert _stored_ref_darts(pipe) == 2, "nothing guessed: the reference stays as it was"


def test_no_empty_reading_within_the_bound_is_dirty(tmp_path, monkeypatch):
    cl, pipe, mon, clock, _ = _mk(tmp_path, monkeypatch)
    _ceiling_pull(pipe, mon)
    clock.advance(params._REF_RETAKE_MAX_S + 0.1)
    pipe.decide_once()
    assert _ref(pipe.st)["state"] == "dirty" and _ref(pipe.st)["why"] == "timeout"
    mon.board_now = _board(0)                     # too late: never retaken afterwards
    clock.advance(1.0)
    pipe.decide_once()
    assert _ref(pipe.st)["state"] == "dirty"


def test_a_clean_takeout_is_untouched(tmp_path, monkeypatch):
    cl, pipe, mon, clock, _ = _mk(tmp_path, monkeypatch)
    mon.board_now = _board(0)
    pipe.do_takeout(_board(0), "takeout", {"empty_change": 0})
    assert _ref(pipe.st)["state"] == "clean"
    clock.advance(params._REF_RETAKE_AFTER_S + 0.05)
    pipe.decide_once()
    assert not (pipe.st.round_dir / "reference.first").exists()
    assert _log(tmp_path, "round_ref_unverified") == [] or all(
        e["opener"] != "ceiling_pull" for e in _log(tmp_path, "round_ref_unverified"))
    t = _commit_dart1(cl, pipe, mon, clock)
    assert "ref_dirty" not in t["context"] and t["context"]["ref_checked"] == "clean"


def test_manual_pull_with_darts_in_is_judged_against_the_anchor_before_it(tmp_path, monkeypatch):
    """The manual Pull writes its own frames as the anchor: judged against that one, a board with
    darts would read empty. The judge is the anchor from before the pull."""
    cl, pipe, mon, clock, _ = _mk(tmp_path, monkeypatch)
    pipe.do_takeout(_board(0), "takeout", {"empty_change": 0})    # a real empty anchor exists
    mon.board_now = _board(2)
    assert cl.post("/visit/new").status_code == 200
    assert _ref(pipe.st)["opener"] == "manual_pull" and _ref(pipe.st)["state"] == "pending"
    clock.advance(params._REF_RETAKE_AFTER_S + 0.05)
    pipe.decide_once()                            # darts still in: not empty against the old anchor
    assert _ref(pipe.st)["state"] == "pending"
    t = _commit_dart1(cl, pipe, mon, clock)
    assert t["context"]["ref_dirty"] == "manual_pull"


def test_manual_pull_then_empty_board_retakes(tmp_path, monkeypatch):
    cl, pipe, mon, clock, _ = _mk(tmp_path, monkeypatch)
    pipe.do_takeout(_board(0), "takeout", {"empty_change": 0})
    mon.board_now = _board(1)
    cl.post("/visit/new")
    mon.board_now = _board(0)
    clock.advance(params._REF_RETAKE_AFTER_S + 0.05)
    pipe.decide_once()
    assert _ref(pipe.st)["state"] == "retaken" and _stored_ref_darts(pipe) == 0


def test_manual_pull_on_an_empty_board_is_clean(tmp_path, monkeypatch):
    cl, pipe, mon, clock, _ = _mk(tmp_path, monkeypatch)
    pipe.do_takeout(_board(0), "takeout", {"empty_change": 0})
    mon.board_now = _board(0)
    cl.post("/visit/new")
    assert _ref(pipe.st)["state"] == "clean"


def test_game_new_with_darts_standing_waits_for_the_empty_board(tmp_path, monkeypatch):
    cl, pipe, mon, clock, _ = _mk(tmp_path, monkeypatch)
    pipe.do_takeout(_board(0), "takeout", {"empty_change": 0})
    mon.board_now = _board(2)                     # darts stayed in through the new game
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 9}})
    rec = pipe.st.round_ref
    assert rec["opener"] == "game_new" and rec["state"] == "pending"
    mon.board_now = _board(0)
    clock.advance(params._REF_RETAKE_AFTER_S + 0.05)
    pipe.decide_once()
    assert _ref(pipe.st)["state"] == "retaken" and _stored_ref_darts(pipe) == 0


def test_game_new_with_darts_standing_and_dart_1_on_top_is_dirty(tmp_path, monkeypatch):
    cl, pipe, mon, clock, _ = _mk(tmp_path, monkeypatch)
    pipe.do_takeout(_board(0), "takeout", {"empty_change": 0})
    mon.board_now = _board(2)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 9}})
    t = _commit_dart1(cl, pipe, mon, clock)
    assert t["context"]["ref_dirty"] == "game_new"


class _St:
    def __init__(self, anchor):
        self.round_dir, self.round_idx, self.empty_anchor = "/r/round-0001", 1, anchor
        self.round_ref, self.board_judge, self.held = None, None, []


def test_resume_with_no_judge_is_dirty_at_once_and_mid_visit_is_not():
    ev = []
    st = _St(None)
    round_ref.on_open(st, _board(2), "resume", verified=False, judge=None,
                      elog=lambda t, **k: ev.append((t, k)))
    assert _ref(st)["state"] == "dirty" and _ref(st)["why"] == "no_judge"
    assert round_ref.commit_stamp(st, lambda *a, **k: None)["ref_dirty"] == "resume"
    st2 = _St(_board(0))
    round_ref.on_open(st2, _board(1), "resume", verified=False, judge=_board(0), elog=lambda *a, **k: None,
                      tiv=1)
    assert _ref(st2)["state"] == "clean", "darts of the visit belong in a mid-visit reference"
    st3 = _St(_board(0))
    round_ref.on_open(st3, _board(0), "resume", verified=False, judge=st3.empty_anchor,
                      elog=lambda *a, **k: None)
    assert _ref(st3)["state"] == "clean"


def test_nothing_new_waits_in_the_throw_path(tmp_path, monkeypatch):
    """A pending reference costs the decide loop no capture and no sleep: the look reads the
    monitor's freshest frames on quiet ticks only, and the hold/commit only reads its state."""
    cl, pipe, mon, clock, caps = _mk(tmp_path, monkeypatch)
    _ceiling_pull(pipe, mon)
    n_caps = len(caps)

    def no_sleep(s):
        raise AssertionError("slept %s s in the decide loop" % s)
    monkeypatch.setattr(time, "sleep", no_sleep)
    clock.advance(params._REF_RETAKE_AFTER_S + 0.05)
    for _ in range(3):
        pipe.decide_once()
        clock.advance(0.1)
    assert len(caps) == n_caps, "the look never captures"
    assert _ref(pipe.st)["state"] == "pending"
    mon.motion = params._THROW_THRESH + 50       # the board moves: no look at all
    before = mon.recent_calls
    clock.advance(1.0)
    round_ref.look(pipe)
    assert mon.recent_calls == before
    mon.motion = 0
    t = _commit_dart1(cl, pipe, mon, clock)
    assert t["context"]["ref_dirty"] == "ceiling_pull"


def test_an_offset_heal_is_the_one_later_anchor_write_that_judges(tmp_path, monkeypatch):
    """The heal re-learns the empty board from a quiet post-pull look: a pending round reads against
    it. Any other later write (a game start's, a seat recapture) is not proof of emptiness."""
    cl, pipe, mon, clock, _ = _mk(tmp_path, monkeypatch)
    _ceiling_pull(pipe, mon, left_in=1)
    healed = _board(1)                       # what the board looks like with the anchor's offset
    pipe.write_anchor(healed, "offset_heal")
    clock.advance(params._REF_RETAKE_AFTER_S + 0.05)
    pipe.decide_once()
    assert _ref(pipe.st)["state"] == "retaken"


def test_a_game_start_recapture_with_darts_standing_ends_dirty(tmp_path, monkeypatch):
    """Darts stayed through a new game and the start anchor was
    re-photographed on the quiet board — with the darts in. That write must not clear the round."""
    cl, pipe, mon, clock, _ = _mk(tmp_path, monkeypatch)
    pipe.do_takeout(_board(0), "takeout", {"empty_change": 0})
    mon.board_now = _board(2)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 9}})
    assert _ref(pipe.st)["state"] == "pending"
    pipe.write_anchor(_board(2), "game_new")     # the recapture: a still board, darts and all
    clock.advance(params._REF_RETAKE_AFTER_S + 0.05)
    pipe.decide_once()
    assert _ref(pipe.st)["state"] == "pending"
    t = _commit_dart1(cl, pipe, mon, clock)
    assert t["context"]["ref_dirty"] == "game_new"


def test_a_reverted_pull_restores_the_rounds_own_reference_state(tmp_path, monkeypatch):
    cl, pipe, mon, clock, _ = _mk(tmp_path, monkeypatch)
    before = pipe.st.round_ref
    _ceiling_pull(pipe, mon)
    assert _ref(pipe.st)["state"] == "pending"
    r = cl.post("/visit/resume")
    assert r.status_code == 200, r.text
    assert pipe.st.round_ref is before, "the restored round keeps ITS state, not the next round's"


def test_frames_that_cannot_be_read_never_raise_and_fail_closed():
    """A stand-in opener (and a camera that dropped out) hands the opener frames that
    are not images: the round still opens, and its reference is dirty, never guessed clean."""
    ev = []
    log = lambda t, **k: ev.append((t, k))      # noqa: E731
    st = _St(_board(0))
    round_ref.on_open(st, {0: "stub", 1: None, 2: [1, 2]}, "resume", verified=False,
                      judge=st.empty_anchor, elog=log)
    assert _ref(st)["state"] == "dirty" and _ref(st)["why"] == "unreadable"
    st2 = _St({0: object()})
    round_ref.on_open(st2, _board(0), "game_new", verified=False, judge=st2.empty_anchor, elog=log)
    assert _ref(st2)["why"] == "unreadable"
    st3 = _St(_board(0))
    round_ref.on_open(st3, {}, "manual_pull", verified=False, judge=st3.empty_anchor, elog=log)
    assert _ref(st3)["state"] == "dirty" and _ref(st3)["why"] == "no_frames"
    assert round_ref.commit_stamp(st3, log)["ref_dirty"] == "manual_pull"
