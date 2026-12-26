"""State watcher — table tests.

The watcher decides WHEN to look and whether a still board is worth the gate; `gate.classify` still
decides WHAT it was. So the scenario tests compose the two on scalar inputs, the way the decide loop
will, instead of re-implementing gate rules here. Fake clock at the FSM's 20 Hz.
"""
from __future__ import annotations
from typing import Any

from trainer import gate
from trainer.gate import IGNORE, TAKEOUT, THROW
from trainer.state_watch import (ADOPT, LOOK, NO_SHAPE, NONE, WatchConfig, WatchState, assess,
                                 throw_allowed, tick)

CFG = WatchConfig()
DT = 0.05
GATE = dict(empty_thresh=30, throw_thresh=35, pull_ratio=0.7)


def pub(now, *vals):
    """Every camera published `vals[c]` just now (fresh)."""
    return {c: (v, now, 1) for c, v in enumerate(vals)}


def run(until, *, start=0.0, motion=lambda t: (0, 0, 0), quiet=lambda t: True, state=None):
    """Tick from start to until; return (state, [times of 'still' emits])."""
    s, emits, t = state or WatchState(), [], start
    while t <= until + 1e-9:
        s, acts = tick(pub(t, *motion(t)), s, t, CFG, lights_quiet=quiet(t))
        emits += [t for a in acts if a["type"] == "still"]
        t = round(t + DT, 6)
    return s, emits


def classify(**kw):
    base: dict[str, Any] = dict(fps={}, throw_in_visit=0, visit_full=False)
    base.update(kw)
    return gate.classify(**base, **GATE)


# --- WHEN: the still episode -------------------------------------------------------------------

def test_first_look_after_still_s_then_every_recheck_s():
    _, emits = run(3.0)
    assert emits[0] == CFG.still_s                     # 0.25 s of stillness, then the first look
    gaps = {round(b - a, 3) for a, b in zip(emits, emits[1:])}
    assert gaps == {CFG.recheck_s}


def test_movement_ends_the_episode_and_restarts_the_wait():
    # a hand in front of the board from 1.0 to 1.6 s (a throw, a pull — anything moving)
    _, emits = run(3.0, motion=lambda t: (80, 5, 0) if 1.0 <= t < 1.6 else (0, 0, 0))
    assert not [t for t in emits if 1.0 <= t < 1.6]
    assert min(t for t in emits if t >= 1.6) == round(1.6 + CFG.still_s, 6)


def test_an_led_flash_produces_no_look_and_the_quiet_wait_restarts_after_it():
    _, emits = run(3.0, quiet=lambda t: not (1.0 <= t < 1.5))
    assert not [t for t in emits if 1.0 <= t < 1.5 + CFG.still_s]
    assert min(t for t in emits if t >= 1.5) == round(1.5 + CFG.still_s, 6)


def test_a_frozen_feed_is_never_called_still():
    s, acts = WatchState(), []
    for i in range(40):
        t = i * DT
        s, a = tick({0: (0, 0.0, 1), 1: (0, 0.0, 1)}, s, t + 5.0, CFG)   # every slot 5 s stale
        acts += a
    assert acts == []


# --- WHAT: a dart, drift, one look per state, a takeout -----------------------------------------

def test_a_dart_with_no_preceding_burst_is_accepted():
    """Dart 3 changed the picture by +12 motion and never fired the motion FSM; the
    review had to press "detect now". The watcher never needs a burst: the board is still, the
    next recheck sees new content, the gate calls it a throw."""
    landed = 2.0
    _, emits = run(4.0, motion=lambda t: (12 if abs(t - landed) < 0.06 else 0, 0, 0))
    first_after = min(t for t in emits if t >= landed)
    assert first_after - landed <= CFG.still_s + CFG.recheck_s
    assert assess(diff_vs_state=480, diff_vs_looked=None, shape_cams=3, config=CFG) == LOOK
    verdict = classify(inc=480, empty_change=520, content_before=900, content_after=1380,
                       throw_in_visit=1)
    assert verdict == THROW
    assert throw_allowed(verdict, 3, CFG) == (THROW, None)


def test_a_diffuse_brightness_ramp_is_adopted_and_never_judged():
    """Auto-exposure / LED drift: the settled picture creeps away from the state with no dart shape.
    The host adopts each time (the state moves to the drifted picture), so it never reaches the gate."""
    drift_since_state, looks, adopts = 0, 0, 0
    for _ in range(120):                      # two minutes of rechecks, +8 px per recheck
        drift_since_state += 8
        a = assess(drift_since_state, None, shape_cams=0, config=CFG)
        looks += a == LOOK
        if a == ADOPT:
            adopts += 1
            drift_since_state = 0             # host: last_accepted_state := this picture
    assert looks == 0 and adopts > 0


def test_shapeless_change_too_big_to_adopt_reaches_the_gate_but_cannot_become_a_throw():
    a = assess(diff_vs_state=CFG.adopt_max + 50, diff_vs_looked=None, shape_cams=0, config=CFG)
    assert a == LOOK
    verdict = classify(inc=200, empty_change=400, content_before=900, content_after=1100,
                       throw_in_visit=1)
    assert verdict == THROW
    assert throw_allowed(verdict, 0, CFG) == (IGNORE, NO_SHAPE)
    assert throw_allowed(verdict, 1, CFG) == (IGNORE, NO_SHAPE)      # one camera is not enough


def test_one_look_per_state_even_with_noisy_settled_pictures():
    """After a look whose verdict did not advance the state (IGNORE), every recheck sees the same
    board through new noise: big vs the state, tiny vs the look. Exactly one look."""
    looks, last_look = 0, None
    jitter = [0, 7, -5, 12, -9, 3, 18, -14, 6, 0]
    for j in jitter * 3:
        diff_state = 500 + j
        diff_looked = None if last_look is None else abs(j)
        if assess(diff_state, diff_looked, shape_cams=2, config=CFG) == LOOK:
            looks += 1
            last_look = diff_state
    assert looks == 1


def test_a_second_change_after_a_look_is_looked_at_again():
    assert assess(diff_vs_state=900, diff_vs_looked=420, shape_cams=2, config=CFG) == LOOK


def test_nothing_new_is_none():
    assert assess(diff_vs_state=CFG.look_px, diff_vs_looked=None, shape_cams=3, config=CFG) == NONE


def test_a_takeout_is_recognised():
    """A pull is not a new dart but must reach the gate; its absdiff can be dart-shaped (the darts
    that left) or not — either way it is a look and the gate's direction test decides."""
    for shape in (0, 3):
        assert assess(diff_vs_state=2400, diff_vs_looked=None, shape_cams=shape, config=CFG) == LOOK
    verdict = classify(inc=2400, empty_change=12, content_before=3100, content_after=40,
                       throw_in_visit=3, visit_full=True)
    assert verdict == TAKEOUT
    assert throw_allowed(verdict, 0, CFG) == (TAKEOUT, None)


def test_a_partial_pull_below_the_adopt_ceiling_with_a_dart_shape_is_looked_at_not_adopted():
    assert assess(diff_vs_state=120, diff_vs_looked=None, shape_cams=2, config=CFG) == LOOK


# --- purity ------------------------------------------------------------------------------------

def test_state_watch_is_pure():
    import trainer.state_watch as w
    src = open(w.__file__).read()
    for banned in ("trainer.server", "trainer.monitor", "import model", "from model",
                   "import cv2", "import time", "import threading"):
        assert banned not in src, banned


# --- the lights cut (the live verdict flash beat the first look) ----------------

def _acts(until, *, quiet, allow_cut=True, start=0.0):
    s, out, t = WatchState(), [], start
    while t <= until + 1e-9:
        s, acts = tick(pub(t, 0, 0, 0), s, t, CFG, lights_quiet=quiet(t), allow_cut=allow_cut)
        out += [(t, a) for a in acts]
        t = round(t + DT, 6)
    return out


def test_lights_lighting_after_cut_min_s_end_the_episode_with_one_cut_look():
    acts = _acts(3.0, quiet=lambda t: t < 0.15)          # still from 0, flash at 0.15 (< still_s)
    assert [(round(t, 2), a["cut"]) for t, a in acts] == [(0.15, True)]
    assert acts[0][1]["since"] == 0.0 and acts[0][1]["recheck"] is False


def test_lights_lighting_before_cut_min_s_leave_no_look():
    assert _acts(3.0, quiet=lambda t: t < 0.05) == []


def test_no_cut_once_the_state_was_looked_at_or_inside_a_suppress_window():
    acts = _acts(1.6, quiet=lambda t: t < 1.5)           # first look at 0.25, recheck at 1.25
    assert all(not a["cut"] for _, a in acts)
    assert _acts(3.0, quiet=lambda t: t < 0.15, allow_cut=False) == []


def test_rechecks_are_flagged():
    acts = _acts(2.3, quiet=lambda t: True)
    assert [a["recheck"] for _, a in acts] == [False, True, True]


def test_pad_count_counts_missing_darts_unless_the_game_closed_the_visit():
    from trainer.state_watch import pad_count
    assert pad_count(1, 3, False) == 2
    assert pad_count(3, 3, False) == 0
    assert pad_count(4, 3, False) == 0           # never negative
    assert pad_count(1, 3, True) == 0            # bust, checkout, game over: never thrown
    assert pad_count(0, 2, False) == 2           # a 2-dart bull-off round has its own cap
