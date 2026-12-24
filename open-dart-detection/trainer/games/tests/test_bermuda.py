"""Bermuda Triangle / Halve-It — classic 13-round sequence.

The halving rule is the game, and it is the easy thing to get subtly wrong: it fires only when ALL
THREE darts miss the round's target, it rounds DOWN, and a big score is a liability until the next
round is banked. Everything here pins one rule from the classic Halve-It.
"""

from trainer.games.base import Throw
from trainer.games.bermuda import DEFAULT_ROUNDS
from trainer.games.registry import make_game


def S(n):  return Throw("S%d" % n, n, "single")
def D(n):  return Throw("D%d" % n, n, "double")
def T(n):  return Throw("T%d" % n, n, "triple")
BULL  = Throw("BULL", 25, "bull")       # inner, usually 50 — except Bull25 round (=25)
OUTER = Throw("25", 25, "25")           # outer, 25
MISS  = Throw("MISS", 0, "miss")


def g(**cfg):
    return make_game("bermuda", cfg)


def visit(game, *darts):
    for d in darts:
        game.apply_throw(d)


def test_the_round_sequence_is_the_classic_thirteen():
    assert DEFAULT_ROUNDS == [12, 13, 14, "D", 15, 16, 17, "T", 18, 19, 20, "Bull25", "IB"]
    game = g()
    assert game.state()["rounds"] == 13
    assert game.current_target == 12


def test_number_round_scores_single_double_triple_of_that_number():
    game = g()
    visit(game, S(12), D(12), T(12))          # 12 + 24 + 36
    assert game.score == 72
    assert game.current_target == 13          # ...and it moved on


def test_a_dart_on_any_other_number_scores_nothing():
    game = g()
    visit(game, T(13), S(5), D(12))           # only the D12 is on target
    assert game.score == 24                   # 24, not 24+39+5


def test_halving_fires_only_when_all_three_darts_miss():
    game = g()
    visit(game, T(12), T(12), T(12))          # 108
    assert game.score == 108

    visit(game, S(5), S(5), S(5))             # round 2 (13): all three miss -> HALVED
    assert game.score == 54
    assert game.state()["halved"] == 1


def test_one_dart_on_target_is_enough_to_be_safe():
    game = g()
    visit(game, T(12), T(12), T(12))          # 108
    visit(game, MISS, MISS, S(13))            # round 2: ONE hit -> safe, and it adds
    assert game.score == 121                  # 108 + 13, no halving
    assert game.state()["halved"] == 0


def test_halving_rounds_down():
    """137 -> 68, per the rules. An ODD total is the case that catches a naive round()."""
    game = g(round_sequence=[12, 13])
    game.score = 137                          # an odd total going into a missed round
    visit(game, MISS, MISS, MISS)             # round 2 (13): all three miss
    assert game.score == 68                   # floor(137/2) — NOT 69, and not 68.5


def test_zero_stays_zero_when_halved():
    game = g()
    visit(game, MISS, MISS, MISS)             # nothing to halve
    assert game.score == 0
    assert game.state()["halved"] == 1


def test_any_double_round_takes_doubles_only():
    game = g(round_sequence=["D"])
    visit(game, T(20), S(20), D(16))          # only the double counts
    assert game.score == 32                   # 2 x 16


def test_any_double_round_rejects_triples():
    game = g(round_sequence=["D"])
    visit(game, T(20), T(19), T(18))          # trebles do NOT count on a double round
    assert game.score == 0                    # ...and that is a halving (of zero)
    assert game.state()["halved"] == 1


def test_any_triple_round_takes_triples_only():
    game = g(round_sequence=["T"])
    visit(game, D(20), S(20), T(17))
    assert game.score == 51                   # 3 x 17; the double scored nothing


def test_bull25_round_both_rings_score_twenty_five():
    """Round 12: outer OR inner bull — both worth 25 (not the usual 50 for the red centre)."""
    game = g(round_sequence=["Bull25"])
    visit(game, BULL, OUTER, S(20))
    assert game.score == 50                   # 25 + 25; S20 is off target


def test_inner_bull_round_is_fifty_only():
    """Round 13: inner bullseye only, full 50. Outer bull does not count."""
    game = g(round_sequence=["IB"])
    visit(game, BULL, OUTER, OUTER)
    assert game.score == 50                   # only the red centre


def test_inner_bull_miss_halves():
    game = g(round_sequence=["IB"])
    game.score = 100
    visit(game, OUTER, OUTER, MISS)           # outer is NOT enough on IB
    assert game.score == 50
    assert game.state()["halved"] == 1


def test_round_up_variant():
    game = g(round_sequence=[12, 13], round_up=True)
    game.score = 137
    visit(game, MISS, MISS, MISS)
    assert game.score == 69                   # rounds UP instead of down


def test_a_bounce_out_or_miss_still_burns_a_dart():
    """A dart that never lands is still a thrown dart worth 0 — that's what puts you at risk."""
    game = g()
    visit(game, MISS, MISS)                   # two gone
    assert game.state()["dart_in_round"] == 2 and game.score == 0
    game.apply_throw(S(12))                   # the last one saves the round
    assert game.score == 12 and game.state()["halved"] == 0


def test_pulling_early_still_ends_the_round():
    """A takeout after 2 darts ends the round — including the halving if neither dart hit."""
    game = g()
    game.score = 100
    visit(game, MISS, MISS)                   # only two darts, both missed
    game.new_visit()                          # pull
    assert game.score == 50                   # halved
    assert game.current_target == 13          # ...and the round advanced
    game.new_visit()                          # idempotent: a second pull must not halve again
    assert game.score == 50


def test_game_ends_after_the_sequence_and_metric_is_the_total():
    game = g()
    for _ in range(len(DEFAULT_ROUNDS)):
        visit(game, MISS, MISS, MISS)
        if game.is_over:
            break
    assert game.is_over
    assert game.metric == 0.0
    assert game.apply_throw(S(12)) == []      # over means over


def test_a_full_clean_game_scores_and_never_halves():
    game = g()
    plays = {12: T(12), 13: T(13), 14: T(14), 15: T(15), 16: T(16), 17: T(17),
             18: T(18), 19: T(19), 20: T(20),
             "D": D(20), "T": T(20), "Bull25": BULL, "IB": BULL}
    for r in DEFAULT_ROUNDS:
        visit(game, plays[r], MISS, MISS)     # one hit a round: safe every time
    assert game.is_over and game.state()["halved"] == 0
    # T12..T14 + D20 + T15..T17 + T20 + T18..T20 + Bull25(25) + IB(50)
    expected = (36 + 39 + 42) + 40 + (45 + 48 + 51) + 60 + (54 + 57 + 60) + 25 + 50
    assert game.score == expected


def test_scoreboard_shows_the_total_and_the_target():
    game = g()
    sb = game.scoreboard()
    assert sb["value"] == 0 and "at 12" in sb["label"] and "round 1/13" in sb["label"]
    visit(game, T(12), T(12), T(12))
    assert game.scoreboard()["value"] == 108
    # The "at …" text HOLDS through the visit and moves on the PULL — same rule as the board
    # highlight. Advancing it on the 3rd dart showed the next thrower the wrong target while
    # the darts were still in the board. `visit()` here is throws only, so the pull has to
    # be explicit.
    assert "at 12" in game.scoreboard()["label"]
    game.new_visit()                                   # the pull
    assert "at 13" in game.scoreboard()["label"]
    visit(game, MISS, MISS, MISS)
    assert "HALVED" in game.scoreboard()["label"]      # you should not be able to miss this


def test_the_highlighted_RING_holds_with_the_target_until_the_pull():
    """The ring is half the highlight — holding the target but not the ring lights the wrong thing.

    Round 3 is 14 (whole segment), round 4 is "D" (any double). Between the 3rd dart and the pull
    the board must still show the WHOLE 14, not D14. target_ring feeds both the board highlight
    (render.ts highlightTarget) and the LED path, so a live ring under a held target is the same
    class of bug as a wrong thing lit while the darts are still in."""
    game = g(round_sequence=[14, "D"])
    assert (game.display_target, game.target_ring) == (14, "segment")
    visit(game, MISS, MISS, MISS)
    assert (game.display_target, game.target_ring) == (14, "segment"), "ring jumped before the pull"
    game.new_visit()
    assert (game.display_target, game.target_ring) == ("Double", "double")


def test_the_hold_survives_the_two_bull_rounds():
    """Bull25 and IB both RENDER as "Bull", so a hold implemented by comparing rendered strings
    silently lets go exactly here — the one boundary where the two rounds score differently
    (25 for either ring, vs 50 for the centre only)."""
    game = g(round_sequence=["Bull25", "IB"])
    assert "ANY BULL (25)" in game.scoreboard()["label"]
    visit(game, MISS, MISS, MISS)
    assert "ANY BULL (25)" in game.scoreboard()["label"], "hold defeated at the bull boundary"
    game.new_visit()
    assert "BULLSEYE (50)" in game.scoreboard()["label"]


def test_a_held_double_round_still_reads_as_any_double():
    """The held text must go through the same renderer as the live one, or a held "D" round
    degrades from "any DOUBLE" to the raw internal "Double"."""
    game = g(round_sequence=["D", 15])
    assert "any DOUBLE" in game.scoreboard()["label"]
    visit(game, MISS, MISS, MISS)
    assert "any DOUBLE" in game.scoreboard()["label"]
    game.new_visit()
    assert "at 15" in game.scoreboard()["label"]


def test_the_ui_gets_a_ring_to_highlight_for_each_round_type():
    # target_ring is HELD with display_target, so each round is read after its PULL — the moment
    # the highlight is allowed to move. Mid-visit holding has its own test above.
    def pulled_visit():
        visit(game, MISS, MISS, MISS)
        game.new_visit()

    game = g(round_sequence=[12, "D", "T", "Bull25", "IB"])
    assert (game.display_target, game.target_ring) == (12, "segment")
    pulled_visit()
    assert (game.display_target, game.target_ring) == ("Double", "double")
    pulled_visit()
    assert (game.display_target, game.target_ring) == ("Triple", "triple")
    pulled_visit()
    assert (game.display_target, game.target_ring) == ("Bull", "bull")   # either ring, 25
    assert game.plan(3) == ["bull 25", "bull 25", "bull 25"]
    pulled_visit()
    assert (game.display_target, game.target_ring) == ("Bull", "double")  # centre only (UI cue)
    assert game.plan(3) == ["bull 50", "bull 50", "bull 50"]
