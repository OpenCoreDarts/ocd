"""The pure classification gate.

The fixture rows encode the cascade with inputs RECOMPUTED against a true empty
anchor (the poisoned ref-relative numbers in the events log are what the bug produced,
not valid gate inputs)."""
from typing import Any

from trainer.gate import (THROW, TAKEOUT, IGNORE, DISPUTED, DEFER,
                          aggregate, classify)

# thresholds mirror the server constants (_EMPTY_THRESH=30, _THROW_THRESH=35 — server.py:43-46);
# passed explicitly because the gate is pure
ET, TT, RATIO = 30, 35, 0.7


def _c(**kw):
    """classify() with the session defaults; every test overrides only what it means."""
    args: dict[str, Any] = dict(inc=0, empty_change=10 ** 9, content_before=0, content_after=0,
                fps={0: 30.0, 1: 30.0, 2: 30.0}, throw_in_visit=0, visit_full=False,
                floor=None, empty_thresh=ET, throw_thresh=TT, pull_ratio=RATIO)
    # NOTE: cam keys are INTs — live fps()/board_change_per_cam key by camera index; string keys
    # in tests would hide a fps.get(cam) miss (missing fps => cam stays eligible)
    args.update(kw)
    return classify(**args)


# --- the acceptance fixtures -------------------------------------------------------------

def test_fixture_ghost_takeout_with_darts_standing():
    """empty_change=14 ghost: vs the TRUE anchor a 2-dart board reads ~5000, not 14 — the
    motion blip that fired it has inc≈0 -> ignore (old failure: takeout)."""
    assert _c(inc=0, empty_change=5078, content_before=5078, content_after=5078,
              throw_in_visit=1) == IGNORE


def test_fixture_visit_full_big_motion_no_content_toward_anchor_is_disputed():
    """18276->7731 recurrence recomputed: 3 darts standing, big motion, content NOT moving
    toward empty by ratio -> disputed (prompt), never throw, never takeout (old: dart eaten)."""
    v = _c(inc=7440, empty_change=7600, content_before=7600, content_after=6900,
           throw_in_visit=2, visit_full=True)
    assert v == DISPUTED


def test_fixture_true_pull_by_ratio_is_takeout():
    """Content toward empty by ratio IS a pull -> takeout (this is the system working)."""
    assert _c(inc=7440, empty_change=7600, content_before=7600, content_after=1500,
              throw_in_visit=2, visit_full=True) == TAKEOUT


def test_fixture_real_full_pull_is_takeout_never_throw():
    """inc=9023 real pull vs clean anchor: board returns to empty -> takeout (old: phantom
    throw at conf 0.09)."""
    assert _c(inc=9023, empty_change=12, content_before=2539, content_after=12,
              throw_in_visit=1) == TAKEOUT


def test_fixture_all_cams_below_floor_defers():
    assert _c(inc=9023, empty_change=12, content_before=2539, content_after=12,
              throw_in_visit=1, floor=15.0,
              fps={0: 9.4, 1: 9.4, 2: 6.7}) == DEFER


def test_residual_occlusion_pull_still_fires_takeout():
    """Residual stage-1 (spec 'Residual risk'): an occlusion that genuinely drops content vs a
    TRUE anchor by ratio still classifies takeout (tonight's 2539->1430 would: 0.56 < 0.7).
    This is intentional and documented — recovery is resume-visit, not prevention."""
    assert _c(inc=615, empty_change=1430, content_before=2539, content_after=1430,
              throw_in_visit=1) == TAKEOUT


# --- evaluation order (total) ------------------------------------------------------

def test_order_defer_beats_everything():
    assert _c(empty_change=0, throw_in_visit=1, floor=15.0,
              fps={0: 1.0, 1: 1.0, 2: 1.0}) == DEFER


def test_order_cleared_needs_darts_down():
    # can't take out an empty visit (0.3.8 guard carried over)
    assert _c(empty_change=0, throw_in_visit=0) == IGNORE
    assert _c(empty_change=0, throw_in_visit=1) == TAKEOUT


def test_order_throw_requires_content_not_toward_anchor():
    # a throw RAISES content; toward-anchor movement routes to the pull path instead
    assert _c(inc=717, empty_change=2500, content_before=0, content_after=2500,
              throw_in_visit=0) == THROW


def test_order_ignore_when_nothing_meaningful():
    assert _c(inc=10, empty_change=2500, content_before=2500, content_after=2500,
              throw_in_visit=1) == IGNORE


def test_none_inputs_defer():
    # aggregate() returned None (all cams disqualified for that input) -> defer, never guess
    assert _c(inc=None, empty_change=0, throw_in_visit=1) == DEFER


# --- aggregate() ----------------------------------------------------------------------------

def test_aggregate_drops_low_fps_cams():
    per_cam = {0: 100, 1: 4000, 2: 50}
    fps = {0: 30.0, 1: 9.0, 2: 30.0}
    assert aggregate(per_cam, fps, floor=15.0, agg="max") == 100
    assert aggregate(per_cam, fps, floor=15.0, agg="sum") == 150
    assert aggregate(per_cam, fps, floor=None, agg="max") == 4000     # floor disabled: all vote


def test_aggregate_all_disqualified_returns_none():
    assert aggregate({0: 5}, {0: 3.0}, floor=15.0, agg="max") is None


def test_aggregate_missing_fps_means_eligible():
    # a cam with no fps reading must not be silently dropped
    assert aggregate({0: 7}, {}, floor=15.0, agg="max") == 7


# --- purity -----------------------------------------------------------------------

def test_gate_is_pure():
    import trainer.gate as g
    src = open(g.__file__).read()
    assert "trainer.server" not in src and "trainer.monitor" not in src


# --- the walk-up after dart 3 ----------------------------
# 13 of 13 prompts in one session: ~2 s after dart 3, ONE camera (cam0) saw a small
# change (inc 69-85, the other two exactly 0) while content stayed (-2..-6 %); a real pull
# (inc 400-2400, content -> 0) followed 2-10 s later every time. Asking "pulled your darts?"
# there is noise — the player is walking up. A dispute needs something that really moved.
WALK = dict(dispute_min_inc=120, dispute_min_content_frac=0.10)


def test_walking_up_after_dart_three_asks_nothing():
    for inc, cb, ca in ((73, 3119, 3041), (69, 3420, 3348), (85, 2706, 2626), (80, 2292, 2165)):
        assert _c(inc=inc, empty_change=1400, content_before=cb, content_after=ca,
                  throw_in_visit=3, visit_full=True, **WALK) == IGNORE, (inc, cb, ca)


def test_a_real_partial_pull_is_still_disputed():
    """Some content left, but not down to the 0.7 pull ratio (rule 3 would call that a
    takeout) — neither a takeout nor a walk-up: ask."""
    assert _c(inc=600, empty_change=1900, content_before=3000, content_after=2250,
              throw_in_visit=3, visit_full=True, **WALK) == DISPUTED


def test_big_motion_with_content_almost_unchanged_is_still_disputed():
    """The recurrence (inc 7440, content -9 %) must keep asking: the floor is on BOTH."""
    assert _c(inc=7440, empty_change=7600, content_before=7600, content_after=6900,
              throw_in_visit=2, visit_full=True, **WALK) == DISPUTED


def test_small_motion_that_moved_content_is_still_disputed():
    assert _c(inc=90, empty_change=1500, content_before=3000, content_after=2600,
              throw_in_visit=3, visit_full=True, **WALK) == DISPUTED


def test_without_the_floors_the_gate_is_unchanged():
    assert _c(inc=73, empty_change=1400, content_before=3119, content_after=3041,
              throw_in_visit=3, visit_full=True) == DISPUTED
