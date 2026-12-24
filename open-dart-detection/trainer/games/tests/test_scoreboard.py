"""Every game must keep a score on screen — and it must be the RIGHT one for that game.

Bob's 27 lost its score entirely (reported from the board: "the score field should start with 27 and
add or subtract according to rules"). The cause was architectural, not a typo: the UI decided the
display rule for all 14 modes, so a target game with a score showed only the target and the score
fell off the screen. The rule now lives in each game — and this test is the guardrail that a NEW game
can't be added without one.
"""
import pytest

from trainer.games.base import Throw
from trainer.games.bobs_27 import Bobs27
from trainer.games.registry import make_game, modes

ALL = sorted(modes())


@pytest.mark.parametrize("mode", ALL)
def test_every_game_defines_its_own_scoreboard(mode):
    g = make_game(mode, {})
    assert hasattr(g, "scoreboard"), (
        "%s has no scoreboard() — the UI cannot guess what its score means, and the game would "
        "ship with a blank or wrong score field" % mode)
    sb = g.scoreboard()
    assert {"value", "label"} <= set(sb)
    assert sb["value"] is not None                       # something is always on screen


@pytest.mark.parametrize("mode", ALL)
def test_the_scoreboard_survives_a_played_game(mode):
    """It is rendered every poll — it must not blow up mid-game, whatever lands."""
    g = make_game(mode, {})
    for t in (Throw("D1", 1, "double"), Throw("T20", 20, "triple"), Throw("BULL", 20, "bull"),
              Throw("MISS", 20, "miss"), Throw("S5", 5, "single")):
        if g.is_over:
            break
        g.apply_throw(t)
        sb = g.scoreboard()
        assert isinstance(sb["label"], str)


def test_bobs_27_starts_at_27_and_tracks_the_rules():
    """The reported bug, pinned: start at 27, +2N for a hit, -2N when all three darts miss."""
    g = make_game("bobs_27", {})
    assert isinstance(g, Bobs27)
    assert g.scoreboard()["value"] == 27                 # <- it was showing the target, not this

    g.apply_throw(Throw("D1", 1, "double"))              # hit D1
    for _ in range(2):
        g.apply_throw(Throw("S5", 5, "single"))
    assert g.scoreboard()["value"] == 29                 # +2
    assert "at D1" in g.scoreboard()["label"]            # target HOLDS through the visit...
    g.new_visit()                                        # ...and moves on the PULL (3153c14)

    for _ in range(3):                                   # miss all three at D2
        g.apply_throw(Throw("S5", 5, "single"))
    assert g.scoreboard()["value"] == 25                 # -4
    g.new_visit()                                        # the pull
    assert "at D3" in g.scoreboard()["label"]            # ...and it names the next target


def test_around_the_clock_scores_on_darts_thrown():
    """No points exist in ATC — you race the board in as FEW darts as possible, so the dart count is
    the score (metric_kind = lower_better). Showing "next target" here left it with no score at all."""
    g = make_game("around_the_clock", {})
    assert g.metric_kind == "lower_better"
    assert g.scoreboard()["value"] == 0
    for _ in range(5):
        g.apply_throw(Throw("S1", 1, "single"))
    assert g.scoreboard()["value"] == 5                  # darts thrown
    assert "cleared" in g.scoreboard()["label"]


def test_x01_shows_what_is_left_not_what_was_scored():
    g = make_game("x01", {})
    assert g.scoreboard()["value"] == 501
    g.apply_throw(Throw("T20", 20, "triple"))
    assert g.scoreboard()["value"] == 441                # counting DOWN
    assert "remain" not in (g.scoreboard().get("label") or "").lower()


def test_every_registered_mode_is_a_game():
    """make_game is annotated -> Game; the bull-off (a starter phase) used to lack metric and
    scoreboard, so callers guarded the 'required' scoreboard with hasattr."""
    from trainer.games.base import Game, GameMode
    from trainer.games.registry import GAMES
    # Party modes pad defaults when players are missing; killer needs 3 when named.
    _players = {"killer": ["A", "B", "C"]}
    for mode, entry in GAMES.items():
        assert isinstance(entry, GameMode), mode
        cfg = {"players": _players[mode]} if mode in _players else {}
        assert isinstance(make_game(mode, cfg), Game), mode


def test_bulloff_score_field_reads_bull():
    g = make_game("bulloff", {"players": ["A", "B"]})
    assert g.scoreboard()["value"] == "BULL"        # the UI's numericScore paints it as 50
