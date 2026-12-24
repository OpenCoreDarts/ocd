"""Resume must not leave the board highlighting last visit's number.

after Resume game on an interrupted ATW the dart slots suggested
target 4 while the board still lit 3.

Root cause: `replay_game` calls `new_visit()` when `round_idx` CHANGES — i.e. before the first
throw of each new round — so every visit gets its pull EXCEPT the last one. These games split
the two targets deliberately (the highlight must not jump ahead while the
opponent still owes a throw): `current_target` advances on the 3rd dart, `display_target` moves
only on the pull. With the trailing pull missing, the display stays a number behind.

`plan()` reads current_target and the highlight reads display_target, so the player sees the
slots and the board disagree.
"""
import pytest

from trainer.game_resume import replay_game

# Every mode whose highlight is held until the pull. AroundTheClock is deliberately NOT here:
# it advances mid-visit on a hit and has no display_target.
SPLIT_MODES = ["around_the_world", "shanghai", "bobs_27", "bermuda", "jdc"]


def _throws(n):
    """n darts, 3 per round, all singles — enough to walk the target forward."""
    return [{"score": "S1", "sector": 1, "ring": "single", "x_mm": 0.0, "y_mm": 0.0,
             "round_idx": i // 3 + 1, "voided": 0} for i in range(n)]


@pytest.mark.parametrize("mode", SPLIT_MODES)
def test_completed_visit_leaves_display_in_sync(mode):
    """9 darts = three COMPLETE visits. The next dart is thrown at current_target, so that is
    what the board must highlight."""
    g = replay_game(mode, {}, _throws(9))
    assert g.display_target == g.current_target, (
        mode, "highlight", g.display_target, "but slots suggest", g.current_target)


@pytest.mark.parametrize("mode", SPLIT_MODES)
def test_mid_visit_resume_does_not_advance_the_target(mode):
    """8 darts = mid-visit. The player still owes a dart at this number, so nothing may move —
    this is the case a naive trailing new_visit() would break."""
    g = replay_game(mode, {}, _throws(8))
    before = g.current_target
    assert g.display_target == before
    assert g.current_target == before


# current_target for each mode at each dart count, MEASURED BEFORE the fix. The display sync
# must not move any of these — it only catches the highlight up to where play already is.
PRE_FIX_CURRENT = {
    "around_the_world": {8: 3, 9: 4},
    "shanghai":         {8: 3, 9: 4},
    "bobs_27":          {8: 3, 9: 4},
    "bermuda":          {8: "14", 9: "Double"},
    "jdc":              {8: 12, 9: 13},
}


@pytest.mark.parametrize("mode", SPLIT_MODES)
def test_sync_does_not_cost_the_player_a_number(mode):
    """Safety, pinned against values measured BEFORE the fix.

    Comparing one replay to another replay would be vacuous — both sides move together. These
    are the real pre-fix numbers, so if the sync ever advances play instead of just catching the
    highlight up, this fails.
    """
    for n, expect in PRE_FIX_CURRENT[mode].items():
        g = replay_game(mode, {}, _throws(n))
        assert str(g.current_target) == str(expect), (mode, n, g.current_target, expect)
