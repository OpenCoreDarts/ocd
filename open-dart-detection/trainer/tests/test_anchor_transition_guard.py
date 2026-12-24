"""Anchor write-site audit: confirmed_refresh and
game_new through the celebration guard.

A leg-ending takeout's confirmed-empty anchor refresh fired DURING the
celebration rainbow (leg_complete/game_over → whole-strip rainbow) — the
leg-start hypothesis from a multi-leg session. Same exposure for a rematch's game_new tapped while
the previous game's rainbow still burns. Both now reuse the seat defer_quiet
machinery: keep the prior anchor, elog anchor_write_deferred (who + reason so
field logs distinguish arms), and land the write from decide_once after quiet.
Outside a transition window behavior is unchanged."""
import time
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer import params
from trainer.server import create_app


def _st(empty="prior", **kw):
    base = dict(
        empty_anchor=empty,
        dirty_new_streak=2,
        verdict_flash_at=None,
        celebrate_until=0.0,
        seat_anchor_pending=None,
        disputed=True,
        dispute_reads=3,
        anchor_suspect=True,
        dirty_takeout_residuals=[9],
        offset_heal_pending=True,
        throw_in_visit=0,
        held=[],
        visit_buf=[],
        board_judge=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _elog_of(log):
    def _elog(ev, **k):
        log.append((ev, k))
    return _elog


def test_transition_anchor_rejects_a_non_guarded_who():
    from trainer.pipeline.anchor import request_transition_anchor

    with pytest.raises(ValueError, match="transition-guarded"):
        request_transition_anchor(
            _st(), {"0": 1}, "manual_pull",
            elog=lambda *a, **k: None, reset_wedge=lambda: None)


def test_confirmed_refresh_inside_celebration_defers_then_lands_after_quiet():
    """(1) A confirmed_refresh inside the celebration window is deferred and
    lands after quiet — via the SAME pending machinery as the seat policy."""
    from trainer.pipeline.anchor import (
        maybe_commit_seat_anchor, request_transition_anchor, reset_wedge_state)

    prior, lit, fresh = {"0": "prior"}, {"0": "lit"}, {"0": "fresh"}
    st = _st(prior, celebrate_until=1004.0)
    log = []
    ok = request_transition_anchor(
        st, lit, "confirmed_refresh",
        elog=_elog_of(log), reset_wedge=lambda: reset_wedge_state(st),
        captured_at=1000.0, now=1000.0)
    assert ok is False
    assert st.empty_anchor is prior                  # poisoned frames never land
    assert st.seat_anchor_pending is not None
    assert st.seat_anchor_pending["who"] == "confirmed_refresh"
    assert st.seat_anchor_pending["reason"] == "celebration_guard"
    assert any(ev == "anchor_write_deferred"
               and k.get("who") == "confirmed_refresh"
               and k.get("reason") == "celebration_guard"
               for ev, k in log)
    assert not any(ev == "anchor_write" for ev, k in log)

    # ...and the pending write lands only after settle + rainbow out + quiet.
    mon = SimpleNamespace(motion=0)
    kw = dict(capture_fn=lambda: fresh, monitor=mon, elog=_elog_of(log),
              reset_wedge=lambda: reset_wedge_state(st))
    assert maybe_commit_seat_anchor(st, now=1003.0, **kw) is False   # rainbow lit
    assert st.empty_anchor is prior
    assert maybe_commit_seat_anchor(st, now=1007.0, **kw) is True    # quiet
    assert st.empty_anchor is fresh
    assert st.seat_anchor_pending is None
    assert any(ev == "anchor_write" and k.get("who") == "confirmed_refresh"
               for ev, k in log)


def test_confirmed_refresh_outside_the_window_writes_now():
    """(2) Outside the window nothing changed: immediate write, no deferral."""
    from trainer.pipeline.anchor import request_transition_anchor, reset_wedge_state

    frames = {"0": "empty"}
    st = _st({"0": "prior"}, celebrate_until=0.0)
    log = []
    ok = request_transition_anchor(
        st, frames, "confirmed_refresh",
        elog=_elog_of(log), reset_wedge=lambda: reset_wedge_state(st),
        captured_at=1000.0, now=1000.0)
    assert ok is True
    assert st.empty_anchor is frames
    assert st.seat_anchor_pending is None
    assert any(ev == "anchor_write" and k.get("who") == "confirmed_refresh"
               for ev, k in log)
    assert not any(ev == "anchor_write_deferred" for ev, k in log)


def test_confirmed_refresh_keeps_its_verdict_flash_gate():
    """The flash gate is untouched: outside the celebration window
    a lit-frame confirmed_refresh is still SKIPPED by write_anchor, not written."""
    from trainer.pipeline.anchor import request_transition_anchor

    st = _st({"0": "prior"}, celebrate_until=0.0, verdict_flash_at=1000.0)
    log = []
    ok = request_transition_anchor(
        st, {"0": "flash-lit"}, "confirmed_refresh",
        elog=_elog_of(log), reset_wedge=lambda: None,
        captured_at=1000.2, now=1000.2)
    assert ok is False
    assert st.empty_anchor == {"0": "prior"}
    assert [ev for ev, k in log] == ["anchor_write_skipped"]


def test_game_new_inside_celebration_defers_and_outside_writes():
    from trainer.pipeline.anchor import request_transition_anchor, reset_wedge_state

    frames = {"0": "rematch"}
    st = _st({"0": "prior"}, celebrate_until=1004.0)
    log = []
    ok = request_transition_anchor(
        st, frames, "game_new",
        elog=_elog_of(log), reset_wedge=lambda: reset_wedge_state(st),
        now=1000.0)
    assert ok is False
    assert st.empty_anchor == {"0": "prior"}
    assert st.seat_anchor_pending["who"] == "game_new"
    assert st.seat_anchor_pending["reason"] == "celebration_guard"
    assert st.dirty_new_streak == 0                  # defer resets the streak like a write

    st2 = _st({"0": "prior"}, celebrate_until=0.0)
    assert request_transition_anchor(
        st2, frames, "game_new",
        elog=lambda *a, **k: None,
        reset_wedge=lambda: reset_wedge_state(st2), now=1000.0) is True
    assert st2.empty_anchor is frames
    # written NOW, and a fresh re-capture is scheduled for after the lights settle (below)
    assert st2.seat_anchor_pending["reason"] == "game_start_lighting"


# --- game_start lighting: the anchor is re-captured once the LEDs have settled -------------
#
# game_new wrote its anchor at
# 16:11:29.208 and the trainer's own game_start LED state reached the strip at .213 — the anchor
# showed the board under the idle colour, the game ran under green/player colour, and every empty
# recheck read 650–880 px for four minutes until offset_heal. Two darts never triggered motion.
# The trainer cannot know when its LED consumer has repainted, so: write now (there must be an
# anchor the moment the game starts), then re-capture fresh frames from decide_once after a
# short settle, lighting + motion quiet, no darts down — the same seat machinery, shorter clock.

def test_game_new_outside_celebration_writes_now_and_schedules_a_relit_recapture():
    from trainer.pipeline.anchor import request_transition_anchor, reset_wedge_state

    frames = {"0": "idle-lit"}
    st = _st({"0": "prior"}, celebrate_until=0.0)
    log = []
    ok = request_transition_anchor(
        st, frames, "game_new",
        elog=_elog_of(log), reset_wedge=lambda: reset_wedge_state(st), now=1000.0)
    assert ok is True
    assert st.empty_anchor is frames                       # provisional anchor exists at once
    assert st.seat_anchor_pending == {
        "who": "game_new", "requested_at": 1000.0,
        "reason": "game_start_lighting", "policy": "recapture_quiet",
        "provisional": frames}
    assert ("anchor_write", {"who": "game_new"}) in log
    assert ("anchor_recapture_scheduled",
            {"who": "game_new", "reason": "game_start_lighting", "policy": "recapture_quiet"}) in log


def test_relit_recapture_uses_its_own_short_settle_not_the_rainbow_guard(monkeypatch):
    from trainer.pipeline.anchor import seat_anchor_ready
    monkeypatch.setattr(params, "_GAME_START_ANCHOR_SETTLE_S", 1.5, raising=False)
    monkeypatch.setattr(params, "_CELEBRATE_GUARD_S", 3.5, raising=False)
    st = _st({"0": "idle-lit"}, seat_anchor_pending={
        "who": "game_new", "requested_at": 1000.0,
        "reason": "game_start_lighting", "policy": "recapture_quiet"})
    assert seat_anchor_ready(st, now=1001.0) is False      # lights may still be changing
    assert seat_anchor_ready(st, now=1002.0) is True       # 1.5 s < 2.0 s < the 3.5 s rainbow guard
    st.held = ["a dart"]
    assert seat_anchor_ready(st, now=1002.0) is False      # never anchor on a dart


def test_relit_recapture_lands_fresh_frames_from_decide_once(tmp_path):
    cl, pipe, st = _mk(tmp_path)
    provisional = st.empty_anchor
    assert provisional is not None
    assert st.seat_anchor_pending["reason"] == "game_start_lighting"
    pipe.decide_once()                                       # too early: settle not elapsed
    assert st.empty_anchor is provisional
    st.seat_anchor_pending["requested_at"] = time.time() - 2.0
    pipe.decide_once()
    assert st.seat_anchor_pending is None
    assert st.empty_anchor is not provisional                # fresh frames under game lighting


def test_relit_recapture_also_becomes_the_visit_reference(tmp_path):
    """The recapture rewrote the empty anchor under game lighting but left the visit
    reference on the pre-start frames. The first dart was then measured against a board 1091 px 'fuller' than the
    anchor — content 1091 -> 1056, delta -35 — and auto-recorded as a bounce-out. Before the first dart they are the
    same boundary: both must move."""
    cl, pipe, st = _mk(tmp_path)
    st.seat_anchor_pending["requested_at"] = time.time() - 2.0
    pipe.decide_once()
    assert st.seat_anchor_pending is None
    assert st.ref_frames is st.empty_anchor


def test_takeout_refresh_does_not_schedule_a_recapture(tmp_path):
    cl, pipe, st = _mk(tmp_path)
    st.seat_anchor_pending = None
    st.celebrate_until = 0.0
    pipe.do_takeout(_board(), "takeout", {"empty_change": 0})
    assert st.seat_anchor_pending is None                    # confirmed_refresh is unchanged


# --- pipeline wiring: the leg-ending takeout path ---------------------------------

def _board():
    return {c: np.zeros((720, 1280, 3), np.uint8) for c in (0, 1, 2)}


def _mk(tmp_path):
    from trainer.tests.conftest import StubMonitor
    app = create_app(str(tmp_path), capture_fn=_board, ts_fn=lambda: "1",
                     monitor=StubMonitor(), batch_review=True)
    cl = TestClient(app)
    assert cl.post("/game/new",
                   json={"mode": "count_up", "config": {"rounds": 3}}).status_code == 200
    return cl, app.state.test_hooks["pipe"], app.state.ctx.st


def test_takeout_during_rainbow_defers_refresh_then_decide_once_lands_it(tmp_path):
    """The field shape: leg-ending takeout fires while celebrate_until is
    stamped — the refresh defers; decide_once commits it after quiet."""
    cl, pipe, st = _mk(tmp_path)
    prior = st.empty_anchor
    assert prior is not None
    st.celebrate_until = time.time() + float(
        getattr(params, "_CELEBRATE_GUARD_S", 6.0))
    pipe.do_takeout(_board(), "takeout", {"empty_change": 0})
    assert st.empty_anchor is prior
    assert st.seat_anchor_pending is not None
    assert st.seat_anchor_pending["who"] == "confirmed_refresh"
    assert st.seat_anchor_pending["reason"] == "celebration_guard"

    # rainbow over + settle elapsed -> the /poll tick lands the write
    st.celebrate_until = 0.0
    st.verdict_flash_at = 0.0
    st.seat_anchor_pending["requested_at"] = time.time() - 7.0
    pipe.decide_once()
    assert st.seat_anchor_pending is None
    assert st.empty_anchor is not prior


def test_takeout_outside_rainbow_refreshes_immediately(tmp_path):
    cl, pipe, st = _mk(tmp_path)
    prior = st.empty_anchor
    st.celebrate_until = 0.0
    ev = _board()
    pipe.do_takeout(ev, "takeout", {"empty_change": 0})
    assert st.empty_anchor is ev                     # same-object write as before
    assert st.empty_anchor is not prior
    assert st.seat_anchor_pending is None


def test_relit_recapture_is_dropped_when_another_writer_replaced_the_anchor():
    """CI 0.9.109 (pipeline 2939353913): on a slow runner the 1.5 s elapsed inside the
    offset-heal tests, the recapture landed on an anchor that was no longer the provisional
    one, and its wedge reset wiped the dirty streak the heal was about to act on. A recapture
    belongs to the anchor it was scheduled for: once anything else wrote the anchor (offset_heal,
    confirmed_refresh, a seat write), it is superseded and must be dropped, not applied."""
    from trainer.pipeline.anchor import request_transition_anchor, maybe_commit_seat_anchor
    provisional = {"0": "idle-lit"}
    st = _st(None, celebrate_until=0.0, verdict_flash_at=0.0)
    log = []
    assert request_transition_anchor(st, provisional, "game_new", elog=_elog_of(log),
                                     reset_wedge=lambda: None, now=1000.0) is True
    other = {"0": "written-by-offset-heal"}
    st.empty_anchor = other                                  # someone else wrote meanwhile
    st.anchor_suspect, st.offset_heal_pending = True, True   # ...and a streak is live
    st.seat_anchor_pending["requested_at"] = 990.0
    landed = maybe_commit_seat_anchor(st, capture_fn=lambda: {"0": "fresh"}, monitor=None,
                                      elog=_elog_of(log), reset_wedge=lambda: None, now=1000.0)
    assert landed is False
    assert st.empty_anchor is other                          # untouched
    assert st.seat_anchor_pending is None                    # dropped, not retried
    assert (st.anchor_suspect, st.offset_heal_pending) == (True, True)
    assert ("anchor_recapture_dropped", {"who": "game_new", "reason": "superseded"}) in log


def test_relit_recapture_does_not_reset_wedge_state():
    """The recapture re-photographs the SAME boundary; it is not a new one. The wedge/streak
    reset belongs to the game_new write that already happened."""
    from trainer.pipeline.anchor import request_transition_anchor, maybe_commit_seat_anchor
    provisional = {"0": "idle-lit"}
    st = _st(None, celebrate_until=0.0, verdict_flash_at=0.0)
    resets = []
    assert request_transition_anchor(st, provisional, "game_new", elog=lambda *a, **k: None,
                                     reset_wedge=lambda: resets.append(1), now=1000.0) is True
    assert resets == [1]
    st.seat_anchor_pending["requested_at"] = 990.0
    fresh = {"0": "game-lit"}
    assert maybe_commit_seat_anchor(st, capture_fn=lambda: fresh, monitor=None,
                                    elog=lambda *a, **k: None,
                                    reset_wedge=lambda: resets.append(2), now=1000.0) is True
    assert st.empty_anchor is fresh and st.seat_anchor_pending is None
    assert resets == [1]                                     # no second reset

