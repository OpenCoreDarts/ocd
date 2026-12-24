from trainer.games.base import Throw
from trainer.games.multiplayer import MultiPlayer


def _t(score, sector, ring):
    return Throw(score, sector, ring, 0.0, 0.0)


def _finish_leg(mp, start):
    """Drive the ACTIVE player to checkout from <start> using D-finishable throws."""
    # start must be even and <= 40 for this helper: one dart D(start/2)
    return mp.apply_throw(_t("D%d" % (start // 2), start // 2, "double"))


def test_per_player_double_out_list():
    mp = MultiPlayer.init_from("x01", ["pro", "ama"], {"start": 501,
                                                       "double_out": [True, False]})
    assert mp.games[0].double_out is True and mp.games[0].out == "double"
    assert mp.games[1].double_out is False and mp.games[1].out == "straight"


def test_per_player_start_list():
    mp = MultiPlayer.init_from("x01", ["pro", "ama"], {"start": [501, 301]})
    assert mp.games[0].start == 501
    assert mp.games[1].start == 301


def test_missing_per_player_start_defaults_to_501():
    mp = MultiPlayer.init_from("x01", ["a", "b"], {"start": [301]})
    assert mp.games[0].start == 301
    assert mp.games[1].start == 501


def test_double_out_scalar_still_uniform():
    mp = MultiPlayer.init_from("x01", ["a", "b"], {"start": 301, "double_out": False})
    assert all(g.out == "straight" for g in mp.games)


def test_leg_complete_carries_finish_before_reset():
    mp = MultiPlayer.init_from("x01", ["a", "b"], {"start": 40}, legs_to_win=2, elo=True)
    evs = _finish_leg(mp, 40)                       # player a checks out leg 1 (D20, finish=40)
    leg = next(e for e in evs if e.type == "leg_complete")
    assert leg.payload["winner"] == "a"
    assert leg.payload["darts"] == 1
    assert leg.payload["finish"] == 40
    assert leg.payload["out"] == "double"
    assert leg.payload["leg"] == 1
    # sub-games were reset for leg 2
    assert all(g.score == 40 and g.darts == 0 for g in mp.games)


def test_match_game_over_carries_final_leg_fields():
    mp = MultiPlayer.init_from("x01", ["a", "b"], {"start": 40}, legs_to_win=1, elo=True)
    evs = _finish_leg(mp, 40)                       # single leg wins the match
    over = next(e for e in evs if e.type == "game_over")
    assert over.payload["winner"] == "a" and over.payload["loser"] == "b"
    assert over.payload["leg"] == 1
    assert over.payload["leg_darts"] == 1
    assert over.payload["finish"] == 40
    assert over.payload["out"] == "double"


import pytest
from trainer.games.registry import make_game


def test_ranked_flag_and_state():
    mp = MultiPlayer.init_from("x01", ["a", "b"], {"start": 501},
                               legs_to_win=2, elo=True, ranked=True)
    assert mp.ranked is True
    assert mp.state()["ranked"] is True


def test_friendly_has_result_but_not_ranked():
    mp = MultiPlayer.init_from("x01", ["a", "b"], {"start": 40}, legs_to_win=1, elo=True)
    mp.apply_throw(_t("D20", 20, "double"))
    assert mp.result == ("a", "b")          # UI still gets the winner
    assert mp.ranked is False               # but the server must not post Elo


def test_ranked_construction_validation():
    with pytest.raises(ValueError):         # legs < 2
        MultiPlayer.init_from("x01", ["a", "b"], {}, legs_to_win=1, elo=True, ranked=True)
    with pytest.raises(ValueError):         # != 2 players
        MultiPlayer.init_from("x01", ["a", "b", "c"], {}, legs_to_win=2, elo=True, ranked=True)
    with pytest.raises(ValueError):         # non-uniform double-out
        MultiPlayer.init_from("x01", ["a", "b"], {"double_out": [True, False]},
                              legs_to_win=2, elo=True, ranked=True)


def test_registry_match501_reads_legs_and_ranked():
    g = make_game("match501", {"players": ["a", "b"], "legs": 5, "ranked": True})
    f = make_game("match501", {"players": ["a", "b"], "legs": 2})
    assert isinstance(g, MultiPlayer) and isinstance(f, MultiPlayer)
    assert g.legs_to_win == 5 and g.ranked is True
    assert f.legs_to_win == 2 and f.ranked is False



# --- the equalizing visit ends once nobody left can tie ---------------------------
from trainer.games.base import Throw as _T


def _race(start, a_score, b_score, **cfg):
    mp = MultiPlayer.init_from("x01", ["a", "b"], {"start": start, **cfg})
    mp.games[0].score = mp.games[0].visit_start = a_score
    mp.games[1].score = mp.games[1].visit_start = b_score
    return mp


def test_race_ends_when_the_chaser_cannot_finish():
    mp = _race(501, 40, 200)
    mp.apply_throw(_T("D20", 20, "double"))            # a checks out
    assert not mp.is_over                              # darts still in the board, b still due
    mp.new_visit()                                     # pull -> b's equalizing visit
    assert mp.is_over                                  # 200 in 3 darts is impossible
    assert mp.state()["winner"] == "a"


def test_race_plays_on_while_the_chaser_can_still_tie():
    mp = _race(501, 40, 100)
    mp.apply_throw(_T("D20", 20, "double"))
    mp.new_visit()
    assert not mp.is_over                              # 100 is a 2-dart finish: throw it
    mp.apply_throw(_T("T20", 20, "triple"))            # 40 left, two darts: still on
    assert not mp.is_over
    mp.apply_throw(_T("S5", 5, "single"))              # 35 with one dart: no double finishes it
    assert mp.is_over


def test_bogey_number_ends_it():
    mp = _race(501, 40, 169)                           # 169: no 3-dart double-out exists
    mp.apply_throw(_T("D20", 20, "double"))
    mp.new_visit()
    assert mp.is_over


def test_straight_out_asks_which_totals_three_darts_can_make():
    mp = _race(501, 40, 177, double_out=False)         # T20 T20 T19: reachable, play it
    mp.apply_throw(_T("D20", 20, "double"))
    mp.new_visit()
    assert not mp.is_over
    mp = _race(501, 40, 179, double_out=False)         # 179: no three darts make it
    mp.apply_throw(_T("D20", 20, "double"))
    mp.new_visit()
    assert mp.is_over


def test_a_completed_equalizing_visit_still_ends_on_the_pull():
    """After the chaser's 3rd dart the sub-game has already reset to a fresh visit — asking it
    "can you still finish?" then answers for a visit that never comes. The pull ends it."""
    mp = _race(501, 40, 177, double_out=False)
    mp.apply_throw(_T("D20", 20, "double"))
    mp.new_visit()
    for _ in range(3):
        mp.apply_throw(_T("S1", 1, "single"))          # 174 left: unreachable in 3 — irrelevant now
    assert not mp.is_over
    mp.new_visit()
    assert mp.is_over


def test_a_bust_in_the_equalizing_visit_ends_it():
    mp = _race(501, 40, 100)
    mp.apply_throw(_T("D20", 20, "double"))
    mp.new_visit()
    mp.apply_throw(_T("T20", 20, "triple"))            # 40 left
    mp.apply_throw(_T("T20", 20, "triple"))            # bust: the visit is dead
    assert mp.is_over
