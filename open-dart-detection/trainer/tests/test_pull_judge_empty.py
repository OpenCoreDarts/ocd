"""A pull the board judge reads empty does not wait out the confirm ceiling, and a dart thrown into
a confirm wait does not cancel the pull.

Two pulls ran to the confirm ceiling unconfirmed (`confirm_ms` 3750 / 3724) on a whole-image
residual of 238 / 208 against the threshold of 30, while the board judge, in shadow, read the
playing area empty (`bj_empty_change` 0). Pull verdict to visit took 5.3 s. The same shape
showed on later pulls whose residual was still above the threshold while the judge read empty.

The next player's first dart then landed inside that wait. The settle superseded the pull
(`takeout_confirm_superseded`) and was judged against the old, full card: disputed, and the two
darts after it too. Nothing of that visit was recorded.
"""
from __future__ import annotations

import time

import cv2
import numpy as np
import pytest

from trainer import params
from trainer.monitor_port import MonitorBase

H = np.array([[0.5, 0.0, -320.0], [0.0, 0.5, -180.0], [0.0, 0.0, 1.0]])   # 175 mm disc = 350 px at the centre

A = (600, 300, 680, 420)        # darts, inside the playing area
B = (700, 300, 740, 420)
C = (500, 400, 540, 520)
D = (760, 420, 800, 540)        # the next player's first dart
EDGE = (0, 0, 60, 60)           # a change outside the playing area: the whole-image residual


def _geom():
    return {0: H, 1: H, 2: H}, None, 0.0


def _scene(*darts, edge=False, cams=(0, 1, 2)):
    f = {c: np.full((720, 1280, 3), 200, np.uint8) for c in (0, 1, 2)}
    for c in cams:
        for x0, y0, x1, y1 in darts:
            cv2.rectangle(f[c], (x0, y0), (x1, y1), (20, 20, 20), -1)
    if edge:
        for c in f:
            cv2.rectangle(f[c], EDGE[:2], EDGE[2:], (250, 250, 250), -1)
    return f


class _Mon(MonitorBase):
    motion = 0
    last_peak = 0

    def __init__(self):
        self.bundle = None
        self.suppressed = []

    def arm(self, frames, landed_at, peak=600):
        self.bundle = {"frames": frames, "flight": None, "peak": peak, "landed_at": landed_at}

    def poll_event_bundle(self):
        b, self.bundle = self.bundle, None
        return b

    def poll_event(self):
        b = self.poll_event_bundle()
        return b["frames"] if b else None

    def release_cooldown(self, emit_ref, *, keep_s=None):
        return True

    def pop_near_misses(self):
        return []

    def pop_flight(self):
        return None

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}

    def suppress(self, seconds):
        self.suppressed.append(seconds)

    def snapshot(self):
        return _scene()

    def signals(self, emitted):
        return {}

    def states(self):
        return []

    def reset_states(self):
        pass

    def reset_peak(self):
        pass


class _Src:
    source = "model"

    def propose(self, frames, prev=None):
        from trainer.throw_source import Proposal
        return Proposal(contact_mm={"x": 0.0, "y": 130.0}, source="model")

    def geometry_for_shadow(self):
        return _geom()


class _Rig:
    def __init__(self, tmp_path, monkeypatch, level=1):
        from fastapi.testclient import TestClient
        from trainer.server import create_app
        monkeypatch.setattr(params, "BOARD_JUDGE", level, raising=False)
        monkeypatch.setattr(params, "GEOM_SHADOW", 0, raising=False)
        # the pull comes milliseconds after the last hold on the real clock (test_occlusion.py)
        monkeypatch.setattr(params, "_TAKEOUT_MIN_AFTER_HOLD_S", 0.0)
        self.tmp_path = tmp_path
        self.mon = _Mon()
        self.board = {"now": None}
        app = create_app(str(tmp_path),
                         capture_fn=lambda: self.board["now"] if self.board["now"] is not None else _scene(),
                         ts_fn=lambda: "1", throw_source=_Src(), monitor=self.mon, batch_review=True)
        self.cl = TestClient(app)
        self.cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 5}})
        hooks = self.cl.app.state.test_hooks
        self.pipe, self.st = hooks["pipe"], hooks["st"]
        self.key = 10.0

    def settle(self, frames, peak=600):
        self.key += 1.0
        self.mon.arm(frames, self.key, peak)
        return self.pipe.decide_once()

    def tick(self):
        return self.pipe.decide_once()

    def three_darts(self):
        for board in (_scene(A), _scene(A, B), _scene(A, B, C)):
            out = self.settle(board)
            assert out.get("event") is True and not out.get("takeout"), out
        assert len(self.st.held) == 3

    def rows(self, kind):
        import json
        rows = []
        for p in sorted(self.tmp_path.glob("events-*.jsonl")):
            rows += [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
        return [r for r in rows if r["type"] == kind]


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return _Rig(tmp_path, monkeypatch)


def _quiet_ready(st):
    tc = st.takeout_confirm
    assert tc is not None
    now = time.time()
    tc["quiet_since"] = now - 1.0
    tc["last_try"] = now - 1.0


# --- the judge reads the playing area empty: no wait -------------------------------------------------------------


def test_a_pull_the_judge_reads_empty_executes_without_the_confirm_wait(rig):
    rig.three_darts()
    rig.board["now"] = _scene(edge=True)          # what a fresh photograph sees from here on
    out = rig.settle(_scene(edge=True))           # darts out; the surround reads 225 against the anchor
    assert out.get("takeout") is True, out
    assert rig.st.takeout_confirm is None
    assert not rig.rows("takeout_confirm_wait")
    tk = rig.rows("takeout")[-1]
    assert tk["empty_change"] >= params._EMPTY_THRESH, "the whole-image residual stays the pull's number"
    assert tk["bj_empty_change"] == 0 and tk["judge_empty"] is True
    row = rig.rows("takeout_judge_empty")
    assert len(row) == 1 and row[0]["via"] == "verdict"
    # dirty as before: the longer window, the round's reference unverified, no anchor write
    assert rig.mon.suppressed[-1] == params._POST_PULL_SUPPRESS_DIRTY_S
    assert rig.st.round_ref and rig.st.round_ref.get("state") != "clean"


def test_a_pull_with_a_dart_left_in_the_playing_area_still_waits(rig):
    rig.three_darts()
    out = rig.settle(_scene(A, edge=True))        # one dart still in: content toward the anchor, judge not empty
    assert out.get("confirming") is True
    assert rig.st.takeout_confirm is not None
    assert not rig.rows("takeout_judge_empty")


def test_without_a_judge_the_wait_is_as_before(tmp_path, monkeypatch):
    rig = _Rig(tmp_path, monkeypatch, level=0)
    rig.three_darts()
    out = rig.settle(_scene(edge=True))
    assert out.get("confirming") is True
    assert not rig.rows("takeout_judge_empty")


def test_the_fast_pull_is_a_per_rig_switch(rig, monkeypatch):
    monkeypatch.setattr(params, "PULL_JUDGE_EMPTY", False)
    rig.three_darts()
    assert rig.settle(_scene(edge=True)).get("confirming") is True


def test_an_arm_sized_residual_keeps_the_wait(rig, monkeypatch):
    """The 23:41 cascade: residual 710 was the player's arm. Outside the playing area the judge cannot
    see an arm, so a residual over DT_PULL_JUDGE_EMPTY_MAX keeps the confirming look."""
    monkeypatch.setattr(params, "_PULL_JUDGE_EMPTY_MAX", 100)
    rig.three_darts()
    assert rig.settle(_scene(edge=True)).get("confirming") is True


def test_a_quiet_reread_the_judge_reads_empty_ends_the_wait(rig):
    """At the verdict a dart (or the hand) was still in the playing area; the quiet re-read finds it
    empty inside, the offset outside. Before: only level 2 asked the judge here, so it ran to the ceiling."""
    rig.three_darts()
    assert rig.settle(_scene(A, edge=True)).get("confirming") is True
    rig.board["now"] = _scene(edge=True)
    _quiet_ready(rig.st)
    out = rig.tick()
    assert out.get("takeout") is True, out
    tk = rig.rows("takeout")[-1]
    assert tk["confirmed"] is False and tk["judge_empty"] is True
    assert tk["confirm_ms"] < params._TAKEOUT_CONFIRM_MAX_S * 1000.0
    assert rig.rows("takeout_judge_empty")[-1]["via"] == "reread"


# --- a dart thrown into a confirm wait (judge off or not empty: the fallback) -------------------------------------


@pytest.fixture
def waiting(tmp_path, monkeypatch):
    """Three darts, then a pull the judge cannot settle: the board waits, and one quiet re-read
    photographed the board as it stands after the pull (dart A still in)."""
    rig = _Rig(tmp_path, monkeypatch, level=0)
    rig.three_darts()
    assert rig.settle(_scene(A)).get("confirming") is True
    rig.board["now"] = _scene(A)
    _quiet_ready(rig.st)
    assert rig.tick().get("confirming") is True
    assert rig.st.takeout_confirm.get("quiet_frames") is not None
    return rig


def test_a_dart_into_the_wait_completes_the_pull_then_scores_as_dart_1(waiting):
    rig = waiting
    out = rig.settle(_scene(A, D))                # the next player's first dart lands
    assert out.get("takeout") is True, "the pull is executed first"
    assert rig.st.takeout_confirm is None
    assert not rig.rows("takeout_suppressed") and not rig.rows("takeout_confirm_superseded")
    assert np.array_equal(rig.st.ref_frames[0], _scene(A)[0]), "the new visit starts from the board before the dart"
    row = rig.rows("takeout_confirm_dart_landed")
    assert len(row) == 1 and row[0]["inc"] >= params._THROW_THRESH
    assert rig.rows("takeout")[-1]["executed_by"] == "dart_landed"
    assert rig.mon.suppressed[-1] == params._POST_PULL_SUPPRESS_S
    out2 = rig.tick()                             # the carried settle, in the new visit
    assert out2.get("event") is True, out2
    assert len(rig.st.held) == 1, "dart 1 of the next visit"
    assert rig.st.carried_settle is None
    # the pull's after-check then sees dart 1 in the board: not a light change to adopt, not a dart
    # to remember for the next detection (it is already on the card)
    rig.board["now"] = _scene(A, D)
    rig.st.takeout_recheck["t"] -= 5.0
    rig.st.verdict_flash_at = 0.0
    rig.tick()
    assert rig.rows("takeout_recheck"), "the after-check ran"
    assert not rig.rows("ref_adopt") and not rig.rows("recheck_dart")
    assert np.array_equal(rig.st.ref_frames[0], _scene(A)[0])


def test_pulling_the_last_dart_during_the_wait_is_not_a_dart(waiting):
    """A real pull-back (content toward the anchor) keeps today's supersede: the settle is judged
    fresh, and it reads as the takeout."""
    rig = waiting
    out = rig.settle(_scene())
    assert out.get("takeout") is True
    assert not rig.rows("takeout_confirm_dart_landed")
    assert rig.st.held == [] and rig.st.carried_settle is None


def test_a_hand_back_at_the_board_is_not_a_dart(waiting):
    """The player comes back for the dart left in: content goes UP (the hand), far over a dart's size."""
    rig = waiting
    hand = _scene(A)
    for c in hand:
        cv2.rectangle(hand[c], (300, 100), (1000, 700), (60, 60, 60), -1)
    rig.settle(hand)
    assert not rig.rows("takeout_confirm_dart_landed")
    assert rig.st.carried_settle is None


def test_a_one_camera_change_in_the_wait_is_not_a_dart(waiting):
    rig = waiting
    rig.settle(_scene(A) | {0: _scene(A, D)[0]})
    assert not rig.rows("takeout_confirm_dart_landed")


def test_without_a_quiet_reread_the_settle_supersedes_as_before(tmp_path, monkeypatch):
    rig = _Rig(tmp_path, monkeypatch, level=0)
    rig.three_darts()
    assert rig.settle(_scene(A)).get("confirming") is True
    rig.settle(_scene(A, D))
    assert rig.rows("takeout_confirm_superseded")
    assert not rig.rows("takeout_confirm_dart_landed")


def test_the_dart_in_the_wait_is_a_per_rig_switch(waiting, monkeypatch):
    monkeypatch.setattr(params, "PULL_DART_IN_WAIT", False)
    waiting.settle(_scene(A, D))
    assert waiting.rows("takeout_confirm_superseded")
    assert not waiting.rows("takeout_confirm_dart_landed")


def test_a_dart_in_the_board_at_the_ceiling_is_not_taken_into_the_reference(waiting):
    """Residual 177 -> 659 between the verdict and the ceiling; the ceiling's
    capture held a dart thrown meanwhile and made it part of the new visit's empty reference."""
    rig = waiting
    rig.board["now"] = _scene(A, D)
    rig.st.takeout_confirm["t"] -= 60.0
    out = rig.tick()
    assert out.get("takeout") is True
    assert np.array_equal(rig.st.ref_frames[0], _scene(A)[0]), "the last quiet re-read, not the dart"
    assert rig.rows("takeout_confirm_dart_at_ceiling")


def _reread(rig, board):
    """One more quiet re-read inside the wait, photographing `board`."""
    rig.board["now"] = board
    _quiet_ready(rig.st)
    assert rig.tick().get("confirming") is True


def test_a_reread_that_already_holds_the_dart_does_not_replace_the_quiet_picture(waiting):
    """The dart lands, a re-read photographs it before its settle is in: the stored picture of the
    board after the pull must stay the one without it, or the dart becomes reference."""
    rig = waiting
    _reread(rig, _scene(A, D))
    assert np.array_equal(rig.st.takeout_confirm["quiet_frames"][0], _scene(A)[0])
    assert len(rig.rows("takeout_confirm_dart_seen")) == 1
    out = rig.settle(_scene(A, D))
    assert out.get("takeout") is True
    assert np.array_equal(rig.st.ref_frames[0], _scene(A)[0])
    assert rig.tick().get("event") is True and len(rig.st.held) == 1


def test_at_the_ceiling_after_such_a_reread_the_reference_is_the_board_before_the_dart(waiting):
    rig = waiting
    _reread(rig, _scene(A, D))
    rig.st.takeout_confirm["t"] -= 60.0
    assert rig.tick().get("takeout") is True
    assert np.array_equal(rig.st.ref_frames[0], _scene(A)[0])
    assert rig.rows("takeout_confirm_dart_at_ceiling")


def test_a_light_change_in_the_wait_is_not_a_dart(waiting):
    """About 60 px on every camera: over the trigger, under the rig's light floor."""
    rig = waiting
    lit = _scene(A)
    for c in lit:
        cv2.rectangle(lit[c], (900, 100), (932, 132), (255, 255, 255), -1)
    rig.settle(lit)
    assert not rig.rows("takeout_confirm_dart_landed")
    assert rig.rows("takeout_confirm_superseded")


def test_through_poll_the_pull_and_then_dart_1_reach_the_tablet(waiting):
    """The envelope of the pull tick carries `takeout`; the next /poll carries the dart."""
    rig = waiting
    rig.key += 1.0
    rig.mon.arm(_scene(A, D), rig.key)
    r1 = rig.cl.get("/poll").json()
    assert r1.get("takeout") is True, r1
    r2 = rig.cl.get("/poll").json()
    assert r2.get("event") is True and len(rig.st.held) == 1, r2
