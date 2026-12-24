"""The pull hands back the cooldown its own settle started (DT_PULL_RELEASES_COOLDOWN, default on).

The pull's settle is an FSM emit: it
starts the 1.0 s throw cooldown, and nothing handed it back ("post-pull safety is suppress(), not the
throw window"). With the 0.6 s stopgap suppress on a board, the cooldown was
the binding edge: no dart 1 started before about +0.9 s after the takeout, in both stopgap sessions
(earliest dart-1 motion +0.88 / +0.93 s). The post-pull window should mean what
it says, a fast first dart is realistic.

What stays: the suppress window (0.6 / 1.0 / 1.8 s) still blinds the FSM; nothing seen under it is
remembered. What the cooldown covered from the suppress end to the old edge (the pull verdict's own
light, the deferred turn flip) is covered by the release-light size guard for that window
(via=pull_release): a change under the rig's light floor there is light, not a dart.
"""
from __future__ import annotations

import time

import cv2
import pytest

from trainer import params
from trainer.motion_fsm import FsmConfig, FsmState, tick
from trainer.tests.test_pull_judge_empty import A, D, _quiet_ready, _Rig, _scene
from trainer.tests.test_release_cooldown import _mon

DT = 0.05


# ---- the FSM half: what the release does to the first-dart edge ---------------------------------


def run_pull(truth, *, suppress_s, release, t_end=4.0, cfg=None):
    """The pull's hand moves 0.50-1.00 and settles: emit at 1.25. The decide worker executes the
    takeout 0.05 s later: suppress (and, with `release`, the cooldown rewind). Times are seconds;
    returns the motion_start times after the pull and the emits."""
    cfg = cfg or FsmConfig(cooldown_rearm=False)
    state = FsmState()
    starts, out = [], []
    took = None
    applied = False
    k = 0
    while True:
        t = round(k * DT, 6)
        if t > t_end + 1e-9:
            break
        v = 1500 if 0.50 <= t < 1.00 else int(truth(t, took) if took is not None else 0)
        pub = {c: (v, t, k + 1) for c in (0, 1, 2)}
        state, actions = tick(pub, state, t, cfg, post_land_ok=True)
        for a in actions:
            if a["type"] == "emit":
                out.append(t)
                if took is None:
                    took = t + 0.05
            if a["type"] == "motion_start" and took is not None:
                starts.append(round(t - took, 3))
        if took is not None and not applied:
            # the worker acts between this tick and the next (`took`)
            applied = True
            state.suppress_until = took + suppress_s
            if release:
                state.last_trigger = took - cfg.cooldown_s
        k += 1
    return starts, out


def dart_at(start, dur=0.10, peak=400):
    return lambda t, took: peak if took + start <= t < took + start + dur else 0


def test_a_dart_1_at_0_65_s_after_the_pull_now_triggers():
    truth = dart_at(0.65)
    before, _ = run_pull(truth, suppress_s=0.6, release=False)
    assert before == [], "today the pull's own cooldown blocks it until about +0.9 s"
    after, _ = run_pull(truth, suppress_s=0.6, release=True)
    assert len(after) == 1 and 0.6 < after[0] <= 0.7


def test_the_pull_tail_inside_the_suppress_never_starts_an_episode():
    tail = lambda t, took: 900 if took <= t < took + 0.55 else 0   # noqa: E731
    starts, emits = run_pull(tail, suppress_s=0.6, release=True)
    assert starts == [] and len(emits) == 1


@pytest.mark.parametrize("suppress_s", [1.0, 1.8])
def test_the_default_and_dirty_windows_are_unchanged(suppress_s):
    """Suppress at or past the old edge: the release moves nothing (clean 1.0, dirty 1.8)."""
    for start in (0.4, 0.95, 1.05, 1.5, 1.85, 2.0):
        truth = dart_at(start)
        assert (run_pull(truth, suppress_s=suppress_s, release=True)
                == run_pull(truth, suppress_s=suppress_s, release=False)), start


# ---- the monitor half -----------------------------------------------------------------------------


def test_release_pull_cooldown_rewinds_the_pulls_own_emit_and_returns_the_old_edge():
    m = _mon()
    now = time.time()
    m._last_emit_landed_at = 9.0
    m._fsm_state.last_trigger = now - 0.1
    edge = m.release_pull_cooldown(9.0)
    assert edge == pytest.approx(now - 0.1 + m.cooldown_s)
    assert time.time() + 0.001 - m._fsm_state.last_trigger > m.cooldown_s


def test_release_pull_cooldown_refuses_another_emit_or_an_expired_cooldown():
    m = _mon()
    now = time.time()
    m._last_emit_landed_at = 9.0
    m._fsm_state.last_trigger = now
    assert m.release_pull_cooldown(8.0) is None, "a newer emit (a dart) keeps its cooldown"
    assert m._fsm_state.last_trigger == now
    assert m.release_pull_cooldown(None) is None
    m._fsm_state.last_trigger = now - 5.0
    assert m.release_pull_cooldown(9.0) is None, "nothing left to hand back"


def test_after_suppress_the_release_does_not_rearm_on_the_pulling_hand():
    m = _mon()
    now = time.time()
    m._last_emit_landed_at = 9.0
    m._fsm_state = FsmState(phase="idle", last_trigger=now, a_run=1500,
                            blocked_at=now, blocked_peak=1500, blocked_npeak=37.5)
    m._motion_latch[0] = 1500
    m.suppress(0.6)
    assert m.release_pull_cooldown(9.0) is not None
    fs = m._fsm_state
    assert fs.phase == "idle" and fs.blocked_at == 0.0 and fs.blocked_peak == 0


# ---- the pipeline half: which pull hands back which emit ---------------------------------------


class _Spy:
    def __init__(self, rig, edge_in=0.3):
        self.calls, self.order, self.edge_in = [], [], edge_in
        mon = rig.mon
        sup = mon.suppress

        def suppress(s):
            self.order.append("suppress")
            sup(s)

        def release_pull_cooldown(ref):
            self.order.append("release")
            self.calls.append(ref)
            return time.time() + self.edge_in if ref is not None else None
        mon.suppress = suppress
        mon.release_pull_cooldown = release_pull_cooldown


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return _Rig(tmp_path, monkeypatch)


def test_a_settled_pull_hands_back_its_own_emit_after_the_suppress(rig):
    spy = _Spy(rig)
    rig.three_darts()
    out = rig.settle(_scene())
    assert out.get("takeout") is True
    assert spy.calls == [rig.key], "the pull's own settle (landed_at) is named"
    assert spy.order[-2:] == ["suppress", "release"]
    row = rig.rows("pull_cooldown_released")
    assert len(row) == 1 and row[0]["landed_at"] == rig.key
    assert row[0]["suppress_s"] == params._POST_PULL_SUPPRESS_S


def test_the_release_is_a_per_rig_switch(rig, monkeypatch):
    monkeypatch.setattr(params, "PULL_RELEASES_COOLDOWN", False)
    spy = _Spy(rig)
    rig.three_darts()
    assert rig.settle(_scene()).get("takeout") is True
    assert spy.calls == [] and not rig.rows("pull_cooldown_released")


def test_a_confirmed_pull_hands_back_the_verdicts_emit(tmp_path, monkeypatch):
    rig = _Rig(tmp_path, monkeypatch, level=0)
    spy = _Spy(rig)
    rig.three_darts()
    assert rig.settle(_scene(A)).get("confirming") is True
    verdict_key = rig.key
    rig.board["now"] = _scene()
    _quiet_ready(rig.st)
    assert rig.tick().get("takeout") is True
    assert spy.calls == [verdict_key]


def test_a_dart_into_the_confirm_wait_keeps_its_own_cooldown(tmp_path, monkeypatch):
    """The pull there is completed by dart 1's emit: that cooldown covers dart 1's wobble and
    flash (PULL_DART_IN_WAIT), so nothing is handed back."""
    rig = _Rig(tmp_path, monkeypatch, level=0)
    spy = _Spy(rig)
    rig.three_darts()
    assert rig.settle(_scene(A)).get("confirming") is True
    rig.board["now"] = _scene(A)
    _quiet_ready(rig.st)
    assert rig.tick().get("confirming") is True
    out = rig.settle(_scene(A, D))
    assert out.get("takeout") is True and rig.rows("takeout")[-1]["executed_by"] == "dart_landed"
    assert spy.calls == []


def test_a_manual_pull_hands_nothing_back(rig):
    spy = _Spy(rig)
    rig.three_darts()
    r = rig.cl.post("/visit/new")
    assert r.status_code == 200
    assert spy.calls == []


def _small_light(frames, size=30):
    out = {c: f.copy() for c, f in frames.items()}
    cv2.rectangle(out[0], (900, 500), (900 + size, 500 + size), (255, 255, 255), -1)
    return out


def _pulled(rig, edge_in=0.3):
    _Spy(rig, edge_in=edge_in)
    rig.three_darts()
    assert rig.settle(_scene()).get("takeout") is True
    assert len(rig.st.held) == 0


def test_light_in_the_newly_opened_window_is_not_a_dart(rig):
    """The pull verdict's light or the turn flip, moving after the 0.6 s suppress and before the old
    edge: under the light floor it is light, as the old cooldown kept it out."""
    _pulled(rig)
    rig.key += 1.0
    rig.mon.arm(_small_light(_scene()), rig.key, 70)
    rig.mon.bundle["motion_at"] = time.time() - 0.05
    rig.tick()
    assert len(rig.st.held) == 0
    row = rig.rows("release_light_change")
    assert len(row) == 1 and row[0]["via"] == "pull_release"


def test_a_real_dart_1_in_the_newly_opened_window_scores(rig):
    _pulled(rig)
    rig.key += 1.0
    rig.mon.arm(_scene(D), rig.key, 400)
    rig.mon.bundle["motion_at"] = time.time() - 0.05
    out = rig.tick()
    assert out.get("event") is True and len(rig.st.held) == 1
    assert not rig.rows("release_light_change")


def test_after_the_old_edge_a_small_change_is_judged_as_before(rig):
    _pulled(rig, edge_in=-0.2)
    rig.key += 1.0
    rig.mon.arm(_small_light(_scene()), rig.key, 70)
    rig.mon.bundle["motion_at"] = time.time() - 0.05
    rig.tick()
    assert not rig.rows("release_light_change")
