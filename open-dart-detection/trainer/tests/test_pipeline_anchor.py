"""Lifted anchor / emptiness helpers."""
from types import SimpleNamespace

import pytest

from trainer import params


def test_module_is_importable():
    from trainer.pipeline import anchor as pipeline_anchor  # noqa: F401


def test_flash_lit_is_a_window_around_the_stamp():
    from trainer.pipeline.anchor import flash_lit

    st = SimpleNamespace(verdict_flash_at=1000.0)
    assert flash_lit(st, at=1000.0) is True
    assert flash_lit(st, at=1000.0 + params._ANCHOR_FLASH_GUARD_S - 0.01) is True
    assert flash_lit(st, at=1000.0 + params._ANCHOR_FLASH_GUARD_S + 0.01) is False
    assert flash_lit(st, at=999.0) is False          # before the flash


def test_write_anchor_rejects_an_unknown_who():
    from trainer.pipeline.anchor import write_anchor

    st = SimpleNamespace(empty_anchor=None, dirty_new_streak=1, verdict_flash_at=None)
    with pytest.raises(ValueError, match="unknown"):
        write_anchor(st, {"0": 1}, "not_a_writer", elog=lambda *a, **k: None,
                     reset_wedge=lambda: None)


def test_write_anchor_refuses_a_flash_gated_who():
    from trainer.pipeline.anchor import write_anchor

    st = SimpleNamespace(empty_anchor="old", dirty_new_streak=3,
                         verdict_flash_at=100.0)
    skipped = []
    ok = write_anchor(st, {"0": 2}, "offset_heal", captured_at=100.2,
                      elog=lambda ev, **k: skipped.append(ev),
                      reset_wedge=lambda: (_ for _ in ()).throw(AssertionError()))
    assert ok is False
    assert st.empty_anchor == "old"
    assert skipped == ["anchor_write_skipped"]


def test_write_anchor_assigns_and_resets_the_streak():
    from trainer.pipeline.anchor import write_anchor

    st = SimpleNamespace(empty_anchor=None, dirty_new_streak=4, verdict_flash_at=None,
                         board_judge=None)
    wedges = []
    frames = {"0": 9}
    assert write_anchor(st, frames, "game_new", elog=lambda *a, **k: None,
                        reset_wedge=lambda: wedges.append(1)) is True
    assert st.empty_anchor is frames
    assert st.dirty_new_streak == 0
    assert wedges == [1]


def test_dirty_streak_suspect_needs_a_flat_high_window():
    from trainer.pipeline.anchor import dirty_streak_suspect

    k = int(params._OFFSET_STREAK_K)
    floor = max(params._EMPTY_THRESH * 10, 200)
    # under the LED-sized floor a window is an offset only when it is STEADY (small-offset rule):
    # a wandering one is not
    assert dirty_streak_suspect([floor - 1, floor - 120, floor - 240][:k] if k <= 3 else [floor - 1] * k) is False
    assert dirty_streak_suspect([floor + 50] * (k - 1)) is False
    assert dirty_streak_suspect([900, 910, 905][:k] if k <= 3 else [900] * k) is True
    # climbing
    climb = [300, 500, 900]
    if k > 3:
        climb = [300] * (k - 3) + climb
    # 300 may be below floor
    high_climb = [floor + 10, floor + 80, floor + 200]
    if k > 3:
        high_climb = [floor + 10] * (k - 3) + high_climb
    assert dirty_streak_suspect(high_climb) is True


def test_prev_frames_prefers_the_last_held_then_visit_then_ref():
    from trainer.pipeline.anchor import prev_frames

    ref, v1, h1, h2 = object(), object(), object(), object()
    st = SimpleNamespace(
        held=[{"frames": None}, {"frames": h1}, {"frames": h2}],
        visit_frames=[v1],
        ref_frames=ref,
        pending_out_of_turn=[],
    )
    assert prev_frames(st) is h2
    st.held = [{"frames": None}]
    assert prev_frames(st) is v1
    st.visit_frames = []
    assert prev_frames(st) is ref


# --- seat-anchor policy (online-match lighting flip) -----------------

def _seat_st(empty="prior", **kw):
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


def test_seat_policy_defaults_to_defer_quiet(monkeypatch):
    from trainer.pipeline.anchor import seat_anchor_policy

    monkeypatch.delenv("DT_ANCHOR_SEAT_POLICY", raising=False)
    assert seat_anchor_policy() == "defer_quiet"
    monkeypatch.setenv("DT_ANCHOR_SEAT_POLICY", "immediate")
    assert seat_anchor_policy() == "immediate"
    monkeypatch.setenv("DT_ANCHOR_SEAT_POLICY", "revalidate")
    assert seat_anchor_policy() == "revalidate"
    monkeypatch.setenv("DT_ANCHOR_SEAT_POLICY", "nope")
    assert seat_anchor_policy() == "defer_quiet"


def test_defer_quiet_at_seat_keeps_prior_and_elogs_deferred():
    """Default ship arm: do not replace empty_anchor at seat. Mark pending."""
    from trainer.pipeline.anchor import request_seat_anchor, reset_wedge_state

    prior, seat = {"0": "prior"}, {"0": "seat"}
    st = _seat_st(prior)
    log = []
    ok = request_seat_anchor(
        st, seat, "tournament_resume",
        elog=_elog_of(log), reset_wedge=lambda: reset_wedge_state(st),
        policy="defer_quiet", now=1000.0)
    assert ok is False
    assert st.empty_anchor is prior
    assert st.seat_anchor_pending is not None
    assert st.seat_anchor_pending["who"] == "tournament_resume"
    assert st.seat_anchor_pending["requested_at"] == 1000.0
    assert any(ev == "anchor_write_deferred"
               and k.get("reason") == "await_quiet_lighting"
               and k.get("who") == "tournament_resume"
               for ev, k in log)
    assert not any(ev == "anchor_write" for ev, k in log)


def test_defer_quiet_preserves_who_for_service_resume():
    from trainer.pipeline.anchor import request_seat_anchor, reset_wedge_state

    st = _seat_st()
    request_seat_anchor(
        st, {"0": 1}, "service_resume",
        elog=lambda *a, **k: None, reset_wedge=lambda: reset_wedge_state(st),
        policy="defer_quiet", now=1.0)
    assert st.seat_anchor_pending["who"] == "service_resume"
    assert st.empty_anchor == "prior"


def test_immediate_still_writes_now():
    from trainer.pipeline.anchor import request_seat_anchor, reset_wedge_state

    prior, seat = {"0": "prior"}, {"0": "seat"}
    st = _seat_st(prior)
    log = []
    ok = request_seat_anchor(
        st, seat, "tournament_resume",
        elog=_elog_of(log), reset_wedge=lambda: reset_wedge_state(st),
        policy="immediate", now=1000.0)
    assert ok is True
    assert st.empty_anchor is seat
    assert st.seat_anchor_pending is None
    assert any(ev == "anchor_write" and k.get("who") == "tournament_resume"
               for ev, k in log)
    assert not any(ev == "anchor_write_deferred" for ev, k in log)


def test_revalidate_rolls_back_when_residual_vs_prior_is_huge():
    from trainer.pipeline.anchor import request_seat_anchor, reset_wedge_state

    prior, seat = {"0": "prior"}, {"0": "seat"}
    st = _seat_st(prior)
    log = []
    ok = request_seat_anchor(
        st, seat, "tournament_resume",
        elog=_elog_of(log), reset_wedge=lambda: reset_wedge_state(st),
        policy="revalidate", residual_fn=lambda _n, _p: 5000, now=1000.0)
    assert ok is False
    assert st.empty_anchor is prior
    assert st.seat_anchor_pending is not None
    assert st.seat_anchor_pending["reason"] == "revalidate_reject"
    assert any(ev == "anchor_write_deferred"
               and k.get("reason") == "revalidate_reject"
               for ev, k in log)
    assert not any(ev == "anchor_write" for ev, k in log)


def test_revalidate_accepts_when_residual_is_small():
    from trainer.pipeline.anchor import request_seat_anchor, reset_wedge_state

    prior, seat = {"0": "prior"}, {"0": "seat"}
    st = _seat_st(prior)
    log = []
    ok = request_seat_anchor(
        st, seat, "service_resume",
        elog=_elog_of(log), reset_wedge=lambda: reset_wedge_state(st),
        policy="revalidate", residual_fn=lambda _n, _p: 5, now=1000.0)
    assert ok is True
    assert st.empty_anchor is seat
    assert st.seat_anchor_pending is None
    assert any(ev == "anchor_write" and k.get("who") == "service_resume"
               for ev, k in log)
    assert not any(ev == "anchor_write_deferred" for ev, k in log)


def test_revalidate_writes_when_there_is_no_prior():
    from trainer.pipeline.anchor import request_seat_anchor, reset_wedge_state

    seat = {"0": "seat"}
    st = _seat_st(None)
    ok = request_seat_anchor(
        st, seat, "tournament_resume",
        elog=lambda *a, **k: None, reset_wedge=lambda: reset_wedge_state(st),
        policy="revalidate", residual_fn=lambda _n, _p: 9999, now=1.0)
    assert ok is True
    assert st.empty_anchor is seat
    assert st.seat_anchor_pending is None


def test_maybe_commit_seat_anchor_writes_only_when_settle_quiet_not_lit():
    from trainer.pipeline.anchor import (
        request_seat_anchor, maybe_commit_seat_anchor, reset_wedge_state)

    prior, fresh = {"0": "prior"}, {"0": "fresh"}
    st = _seat_st(prior)
    log = []
    request_seat_anchor(
        st, {"0": "seat"}, "tournament_resume",
        elog=_elog_of(log), reset_wedge=lambda: reset_wedge_state(st),
        policy="defer_quiet", now=1000.0)
    mon = SimpleNamespace(motion=0)
    kw = dict(capture_fn=lambda: fresh, monitor=mon, elog=_elog_of(log),
              reset_wedge=lambda: reset_wedge_state(st))

    assert maybe_commit_seat_anchor(st, now=1001.0, **kw) is False
    assert st.empty_anchor is prior

    st.verdict_flash_at = 1005.0
    assert maybe_commit_seat_anchor(st, now=1006.0, **kw) is False
    assert st.empty_anchor is prior

    st.verdict_flash_at = 0.0
    st.celebrate_until = 1010.0
    assert maybe_commit_seat_anchor(st, now=1006.5, **kw) is False
    assert st.empty_anchor is prior

    st.celebrate_until = 0.0
    mon.motion = params._THROW_THRESH
    assert maybe_commit_seat_anchor(st, now=1007.0, **kw) is False
    assert st.empty_anchor is prior

    mon.motion = 0
    st.throw_in_visit = 1
    assert maybe_commit_seat_anchor(st, now=1007.0, **kw) is False
    st.throw_in_visit = 0
    st.held = [{"frames": 1}]
    assert maybe_commit_seat_anchor(st, now=1007.0, **kw) is False
    st.held = []

    assert maybe_commit_seat_anchor(st, now=1007.0, **kw) is True
    assert st.empty_anchor is fresh
    assert st.seat_anchor_pending is None
    assert any(ev == "anchor_write" and k.get("who") == "tournament_resume"
               for ev, k in log)


def test_request_seat_anchor_reads_env_when_policy_omitted(monkeypatch):
    from trainer.pipeline.anchor import request_seat_anchor, reset_wedge_state

    monkeypatch.delenv("DT_ANCHOR_SEAT_POLICY", raising=False)
    prior, seat = {"0": "prior"}, {"0": "seat"}
    st = _seat_st(prior)
    request_seat_anchor(
        st, seat, "tournament_resume",
        elog=lambda *a, **k: None, reset_wedge=lambda: reset_wedge_state(st),
        now=1.0)
    assert st.empty_anchor is prior
    assert st.seat_anchor_pending is not None


def test_a_small_steady_offset_is_a_streak_too():
    """A dart knocked the NUMBER RING; every later pull read 114, 105, 112, 94 against
    the empty anchor — persistent, but under the 300 floor sized for LED-phase offsets (575-970), so nothing healed and
    every new empty photograph was refused against the stale anchor. A steady window from 2x _EMPTY_THRESH up is an
    anchor offset as well."""
    from trainer.pipeline.anchor import dirty_streak_suspect
    assert dirty_streak_suspect([114, 105, 112]) is True
    assert dirty_streak_suspect([105, 112, 94]) is True
    assert dirty_streak_suspect([40, 45, 42]) is False            # under 2x _EMPTY_THRESH: noise, not an offset
    assert dirty_streak_suspect([100, 600, 110]) is False         # a dart left in once is not steady
    assert dirty_streak_suspect([60, 150, 300]) is False          # wandering, not steady (and not a high climb)
