"""The Around the World highlight must hold on the number a visit is on until the darts are PULLED.

`idx` (and so `current_target`) advances on the 3rd dart, which is right for scoring and game-over —
but the board highlight jumping to the next number while the darts are still in the board is
confusing, and in a 2-player game it shows the WRONG number to the next player until they pull.
after three throws the highlight jumped to the next number while the
opponent still had to throw the current one, and snapped back only on the pull. So the DISPLAY reads `display_target`,
which moves only on new_visit().
"""
from trainer.games.around_the_clock import AroundTheWorld
from trainer.games.base import Throw
from trainer.games.multiplayer import MultiPlayer


def _miss():
    return Throw(score="MISS", sector=5, ring="miss", x=0.0, y=0.0)


def test_scoreboard_is_a_number():
    """v15: the box is the point total, no 'pt' / 'Rd' / 'points · at'."""
    g = AroundTheWorld(bull_finish=True)
    sb = g.scoreboard()
    assert sb["value"] == 0
    g.apply_throw(Throw(score="S1", sector=1, ring="single", x=0.0, y=80.0))
    sb = g.scoreboard()
    assert sb["value"] == 1
    assert "pt" not in str(sb["value"])
    assert "points" not in (sb.get("label") or "")
    assert "number" not in (sb.get("label") or "")


def test_solo_highlight_holds_until_the_pull():
    g = AroundTheWorld(bull_finish=True)
    assert g.display_target == 1 and g.current_target == 1
    for _ in range(3):
        g.apply_throw(_miss())
    # 3rd dart advanced the internal target to 2 — but the highlight must still read 1
    assert g.current_target == 2
    assert g.display_target == 1, "highlight jumped to the next number before the darts were pulled"
    g.new_visit()                                    # the pull
    assert g.display_target == 2, "highlight did not advance on the pull"


def test_two_player_highlight_shows_the_right_number_to_the_next_thrower():
    m = MultiPlayer.init_from("around_the_world", ["sam", "alex"], {})
    assert m.display_target == 1                      # both start on 1
    for _ in range(3):                                # sam throws his three at 1
        m.apply_throw(_miss())
    # sam's sub-game advanced to 2, but he hasn't pulled — the board must still say 1,
    # because alex is up next and alex is also on 1
    assert m.display_target == 1, "showed the thrower's NEXT number instead of the number in play"
    m.new_visit()                                     # sam pulls -> alex's turn
    assert m.display_target == 1, "alex is on 1, but the highlight moved off it"


# --- the same hold-until-pull, across every round-based game -------------------------------------
from trainer.games.shanghai import Shanghai
from trainer.games.bermuda import Bermuda
from trainer.games.bobs_27 import Bobs27
from trainer.games.jdc import JDC


def _holds_until_pull(g):
    t0 = g.current_target
    assert g.display_target == t0
    for _ in range(3):
        g.apply_throw(_miss())
    assert g.current_target != t0, "sanity: three darts should have advanced the internal target"
    assert g.display_target == t0, "highlight jumped to the next target before the pull"
    g.new_visit()
    assert g.display_target == g.current_target, "highlight did not advance on the pull"


def test_shanghai_highlight_holds_until_the_pull():
    _holds_until_pull(Shanghai())


def test_bermuda_highlight_holds_until_the_pull():
    _holds_until_pull(Bermuda())


def test_bobs27_highlight_holds_until_the_pull():
    _holds_until_pull(Bobs27())


def test_jdc_shanghai_phase_holds_until_the_pull():
    _holds_until_pull(JDC())                          # jdc opens in a 3-dart shanghai phase


def test_jdc_doubles_phase_advances_live():
    """The doubles phase throws ONE dart per double, so the highlight MUST follow the target every
    dart — holding it would freeze on the first double."""
    g = JDC()
    g.phase_idx = 1                                  # the doubles phase (darts_per_target == 1)
    g.target_idx = 0
    g._visit_target = "stale-held-value"
    assert g.display_target == g.current_target      # live, ignores the held value


def test_the_highlight_clears_when_the_game_ends():
    """current_target goes None at game over; display_target must too, or the board keeps the last
    number lit behind the recap. (Regression: the first cut of this fix returned the stale target.)"""
    for g in (AroundTheWorld(), Shanghai(), Bermuda(), JDC()):
        while not g.is_over:
            for _ in range(3):
                if g.is_over:
                    break
                g.apply_throw(_miss())
            if not g.is_over:
                g.new_visit()
        assert g.current_target is None, "sanity: %s should be over" % type(g).__name__
        assert g.display_target is None, "%s kept a stale highlight after game over" % type(g).__name__
