# trainer/games/tests/test_finishing50.py
"""Finishing 50: a checkout ladder.
Check the number in 3 darts -> +10, fail -> -1; stops on a bogey, above 170, below 2, or when
the 25 rounds run out. Score = the number you are carrying (higher better). Own board."""

from trainer.games.base import Throw
from trainer.games.finishing50 import BOGEYS, Finishing50


def _t(score, sector, ring):
    return Throw(score, sector, ring)


MISS = _t("MISS", 0, "miss")


def _miss_visit(g):
    for _ in range(3):
        g.apply_throw(MISS)


def _jump_to(g, n):
    """Put the game at checkout number n, fresh attempt (tests the stops without 12 visits)."""
    g.current = g.remaining = n
    g.dart_in_visit = 0


def test_identity_and_fixed_parameters():
    g = Finishing50.init({"start": 99, "rounds": 3, "step_up": 1})   # config is IGNORED
    assert g.name == "finishing50" and g.metric_kind == "higher_better"
    assert (g.start, g.current, g.rounds) == (50, 50, 25)
    assert g.board_key == "finishing50"                 # never the Checkout 121 board
    assert BOGEYS == frozenset({169, 168, 166, 165, 163, 162, 159})


def test_made_checkout_adds_ten_and_a_miss_takes_one():
    g = Finishing50.init({})
    g.apply_throw(_t("S18", 18, "single"))              # 50 -> 32 left
    evs = g.apply_throw(_t("D16", 16, "double"))        # checked out
    assert g.current == 60 and g.checkouts == 1 and g.live_round == 2
    assert g.round == 1                                  # label holds until the pull
    assert [e.type for e in evs][-1] == "target_change"
    g.new_visit()
    assert g.round == 2
    _miss_visit(g)                                       # 3 darts, nothing -> 59
    assert g.current == 59 and g.remaining == 59 and g.live_round == 3
    assert g.round == 2
    g.new_visit()
    assert g.round == 3
    assert g.metric == 59.0


def test_bust_is_a_miss():
    g = Finishing50.init({})
    g.apply_throw(_t("T20", 20, "triple"))               # 50 -> -10: bust
    assert g.current == 49 and g.round_idx == 1 and g.dart_in_visit == 0


def test_pull_mid_attempt_is_a_miss():
    g = Finishing50.init({})
    g.apply_throw(_t("S1", 1, "single"))
    g.new_visit()                                        # gave up on the attempt
    assert g.current == 49 and g.remaining == 49 and g.round_idx == 1
    g.new_visit()                                        # idempotent: no second penalty
    assert g.current == 49 and g.round_idx == 1


def test_stops_on_a_bogey():
    g = Finishing50.init({})
    _jump_to(g, 149)
    for s in (_t("T20", 20, "triple"), _t("T19", 19, "triple"), _t("D16", 16, "double")):
        evs = g.apply_throw(s)                           # 149 out -> 159 = bogey
    assert g.is_over and g.reason == "bogey" and g.current == 159 and g.metric == 159.0
    go = [e for e in evs if e.type == "game_over"][0]
    assert go.payload["reason"] == "bogey" and go.payload["metric"] == 159.0
    assert g.apply_throw(MISS) == []                     # over means over
    assert g.current_target is None and g.plan(3) == []


def test_stops_above_170():
    g = Finishing50.init({})
    _jump_to(g, 170)
    for s in (_t("T20", 20, "triple"), _t("T20", 20, "triple"), _t("BULL", 25, "bull")):
        g.apply_throw(s)
    assert g.is_over and g.reason == "over_170" and g.metric == 180.0


def test_stops_below_2():
    """Mechanism-only: with 50 / 25 / -1 the floor is 25, so this stop cannot fire in play. It is
    kept because the source game is configurable and the rule is part of its definition."""
    g = Finishing50.init({})
    _jump_to(g, 2)
    _miss_visit(g)                                       # 2 -> 1
    assert g.is_over and g.reason == "under_2" and g.metric == 1.0


def test_stops_when_the_rounds_run_out():
    g = Finishing50.init({})
    for _ in range(25):
        _miss_visit(g)
    assert g.is_over and g.reason == "rounds" and g.current == 25 and g.metric == 25.0
    assert g.round == 25                                 # clamps, never 26


def test_a_finish_on_the_last_round_still_counts():
    g = Finishing50.init({})
    for _ in range(24):
        _miss_visit(g)                                   # 50 -> 26
    g.apply_throw(_t("D13", 13, "double"))               # 26 out on round 25
    assert g.is_over and g.reason == "rounds" and g.current == 36 and g.checkouts == 1


def test_scoreboard_is_remaining_from_the_oche():
    """Mid-attempt the thrower needs what's LEFT, not the round target."""
    g = Finishing50.init({})
    sb = g.scoreboard()
    assert sb["value"] == 50 and sb["info"] == "out 50"       # the score line, in every phase
    assert "0 checkouts" in sb["label"] and "round 1/25" in sb["label"]
    g.apply_throw(_t("S18", 18, "single"))              # 50 -> 32, the D16 setup
    sb = g.scoreboard()
    assert sb["value"] == 32 and sb["info"] == "out 50"
    _jump_to(g, 159)
    g.round_idx = 5
    g.apply_throw(MISS)
    g.apply_throw(MISS)
    g.apply_throw(MISS)   # 159 is only a stop AFTER a ladder step
    assert not g.is_over and g.current == 158


def test_state_has_the_public_fields():
    g = Finishing50.init({})
    st = g.state()
    assert st["game"] == "finishing50" and st["score"] == 50 and st["checkout"] == 50
    assert st["round"] == 1 and st["rounds"] == 25 and st["reason"] is None
    assert st["target"] == 50 and st["is_over"] is False


# --- the attempted number stays on screen until the pull ----------------------
def test_scoreboard_holds_the_attempted_number_until_the_pull():
    g = Finishing50.init({})
    _jump_to(g, 59)
    g.apply_throw(_t("S19", 19, "single"))
    g.apply_throw(_t("S20", 20, "single"))
    g.apply_throw(MISS)                                 # attempt over: the ladder is on 58 now
    assert g.current == 58
    sb = g.scoreboard()
    assert sb["value"] == 20 and sb["info"] == "next 58"   # darts still in the board: what was left
    g.new_visit()                                       # the pull
    sb = g.scoreboard()
    assert sb["value"] == 58 and sb["info"] == "out 58"


def test_made_checkout_holds_too_and_the_next_dart_releases_it():
    g = Finishing50.init({})
    g.apply_throw(_t("D25", 25, "double"))              # 50 out on the bull
    # a finish reads 0, as 501 does (it used to hold the 50)
    assert g.scoreboard()["value"] == 0 and g.scoreboard()["info"] == "next 60"
    g.apply_throw(_t("S20", 20, "single"))              # no pull seen, a dart of the next attempt
    assert g.scoreboard()["value"] == 40               # 60 - 20 left, the hold is gone


# --- a an attempt that can no longer be won says so --------------------------------
def test_no_out_with_one_dart_on_an_odd_number():
    g = Finishing50.init({})
    _jump_to(g, 61)
    g.apply_throw(_t("S7", 7, "single"))
    assert "empty_note" not in g.scoreboard()           # 54 with two darts: still a way out
    g.apply_throw(_t("S11", 11, "single"))              # 43 left, one dart: no double finishes it
    assert g.scoreboard()["empty_note"] == "no out"
    g.apply_throw(MISS)                                 # attempt over -> the note goes with it
    assert "empty_note" not in g.scoreboard()


def test_one_dart_on_a_double_is_still_an_out():
    g = Finishing50.init({})
    _jump_to(g, 52)
    g.apply_throw(_t("S6", 6, "single"))
    g.apply_throw(_t("S6", 6, "single"))                # 40 left: D20
    assert "empty_note" not in g.scoreboard()


# --- a after a missed third dart the big number is what was left -------------------
def test_a_missed_attempt_shows_what_was_left_until_the_pull():
    """The flow: 51 -> S7 44 -> S4 40 -> S20 20 (stays until the pull) -> pull: 50."""
    g = Finishing50.init({})
    _jump_to(g, 51)
    g.apply_throw(_t("S7", 7, "single"))
    assert g.scoreboard()["value"] == 44
    g.apply_throw(_t("S4", 4, "single"))
    assert g.scoreboard()["value"] == 40
    g.apply_throw(_t("S20", 20, "single"))
    sb = g.scoreboard()
    assert sb["value"] == 20 and sb["info"] == "next 50"
    assert sb["tone"] == "danger"                       # visit over, 20 still left
    g.new_visit()
    sb = g.scoreboard()
    assert sb["value"] == 50 and sb["info"] == "out 50"
    assert "tone" not in sb


def test_a_bust_shows_the_live_overshoot_until_the_pull():
    g = Finishing50.init({})
    _jump_to(g, 51)
    g.apply_throw(_t("T20", 20, "triple"))               # 51 - 60: bust
    sb = g.scoreboard()
    assert sb["value"] == -9 and sb["info"] == "next 50"
    assert sb["tone"] == "danger"
