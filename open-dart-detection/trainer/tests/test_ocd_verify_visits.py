"""The replay notes every x01 visit: (leg, seat, darts, points), as the game counted it."""
from __future__ import annotations

import random

from trainer.ocd_verify import replay_legs
from trainer.tests._index_games import ELEVEN, NINE, leg, random_leg


def _visits(legs, seats=1, mode="x01", **mp):
    rules = {"start": 501, "double_out": True, **mp}
    if mode == "match501":
        rules["legs_to_win"] = (len(legs) + 1) // 2
    elif mode == "x01" and seats > 1:
        rules["catch_up"] = False
    return replay_legs(mode, rules, seats, legs).visits


def test_a_solo_game():
    assert _visits([leg(NINE)]) == ((0, 0, 3, 180), (0, 0, 3, 180), (0, 0, 3, 141))


def test_a_bust_counts_its_darts_and_no_points():
    # 141 left: 140 leaves 1, which is a bust. The next visit takes the 141 out.
    legs = [{"s": 0, "t": "0:T20,T20,T20|0:T20,T20,T20|0:T20,T20,S20|0:T20,T19,D12"}]
    assert _visits(legs) == ((0, 0, 3, 180), (0, 0, 3, 180), (0, 0, 3, 0), (0, 0, 3, 141))


def test_darts_before_the_opening_double_count_no_points():
    legs = [{"s": 0, "t": "0:S20,T20,T20|0:D20,S1,0|0:T20,T20,D20"}]
    assert _visits(legs, start=201, double_in=True) == ((0, 0, 3, 0), (0, 0, 3, 41), (0, 0, 3, 160))


def test_the_legs_of_a_match_are_numbered_and_keep_the_loser():
    legs = [leg(NINE, ELEVEN), leg(ELEVEN, NINE, starter=1), leg(NINE, ELEVEN)]
    got = _visits(legs, 2, "match501")
    assert [v for v in got if v[0] == 0] == [
        (0, 0, 3, 180), (0, 1, 3, 180), (0, 0, 3, 180), (0, 1, 3, 180), (0, 0, 3, 141)]
    assert [v[:2] for v in got if v[0] == 1][:2] == [(1, 1), (1, 0)]
    assert {v[0] for v in got} == {0, 1, 2}


def test_cricket_has_none():
    throws = "T20,T19,T18|0:T17,T16,T15|0:50,25,0"
    assert replay_legs("cricket", {"variant": "score", "targets_mode": "standard"}, 1,
                       [{"s": 0, "t": "0:" + throws}]).visits is None


def test_the_visits_add_up_to_what_the_game_says():
    rng = random.Random(3)
    for _ in range(40):
        start, seats = rng.choice((101, 301, 501)), rng.choice((1, 2, 3))
        double_in = rng.random() < .3
        one = random_leg(rng, seats, start=start, double_in=double_in)
        mp = {"start": start, "double_out": True, "double_in": double_in}
        if seats > 1:
            mp["catch_up"] = False
        rep = replay_legs("x01", mp, seats, [one])
        assert rep.visits is not None and rep.remaining is not None
        for seat in range(seats):
            mine = [v for v in rep.visits if v[1] == seat]
            assert sum(v[2] for v in mine) == rep.darts[seat]
            assert start - sum(v[3] for v in mine) == rep.remaining[seat]
