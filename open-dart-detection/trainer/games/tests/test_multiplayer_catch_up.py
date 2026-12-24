"""Catch-up is a setting of the x01 race.

Default on — today's game: after the first finish everyone else throws the rest of that round.
Off: the game ends on the first finish, like a leg online."""
from trainer.games.base import Throw
from trainer.games.multiplayer import MultiPlayer
from trainer.games.registry import make_game


def _t(score, sector, ring):
    return Throw(score, sector, ring, 0.0, 0.0)


MISS = _t("MISS", None, "miss")
D20 = _t("D20", 20, "double")


def _visit(mp, darts):
    for d in darts:
        mp.apply_throw(d)
        if mp.is_over:
            return
    mp.new_visit()


def _three(cfg=None):
    return MultiPlayer.init_from("x01", ["a", "b", "c"], {"start": 40, **(cfg or {})})


def test_catch_up_on_is_the_default():
    mp = _three()
    _visit(mp, [D20])                                   # a checks out in round 1
    assert mp.is_over is False                          # b and c still throw round 1
    _visit(mp, [MISS] * 3)
    assert mp.is_over is False
    _visit(mp, [MISS] * 3)
    assert mp.is_over is True


def test_catch_up_off_ends_on_the_first_finish():
    mp = _three({"catch_up": False})
    mp.apply_throw(D20)
    assert mp.is_over is True                           # immediately on the dart, before the pull
    assert mp.standings()[0]["player"] == "a"
    mp.new_visit()
    assert mp.is_over is True
    assert mp.standings()[0]["player"] == "a"


def test_catch_up_state_names_the_finisher():
    """During an active catch-up round, state() exposes who already checked out and in how many
    darts so the UI can explain why play is continuing for the remaining players."""
    mp = _three({"catch_up": True})
    _visit(mp, [MISS, MISS, MISS])                      # a misses (40 left)
    _visit(mp, [MISS, D20])                             # b checks out in 2 darts; c still at 40
    assert mp.is_over is False
    assert mp.current_player == "c"
    assert mp.state()["catch_up_by"] == {"player": "b", "darts": 2}
    _visit(mp, [MISS, MISS, MISS])
    assert mp.is_over is True
    assert "catch_up_by" not in mp.state()


def test_catch_up_off_mid_round():
    mp = _three({"catch_up": False})
    _visit(mp, [MISS] * 3)                              # a misses
    _visit(mp, [D20])                                   # b checks out; c has not thrown this round
    assert mp.is_over is True
    assert mp.standings()[0]["player"] == "b"


def test_catch_up_is_ignored_where_there_is_no_race():
    legged = make_game("match501", {"players": ["a", "b", "c"], "legs": 2, "catch_up": False, "start": 40})
    plain = make_game("match501", {"players": ["a", "b", "c"], "legs": 2, "start": 40})
    for g in (legged, plain):
        g.apply_throw(D20)                              # a wins leg 1 on the dart
    assert legged.state() == plain.state() and legged.is_over is plain.is_over is False
    acc = MultiPlayer.init_from("count_up", ["a", "b"], {"rounds": 1, "catch_up": False})
    ref = MultiPlayer.init_from("count_up", ["a", "b"], {"rounds": 1})
    for g in (acc, ref):
        _visit(g, [D20] * 3)
    assert acc.is_over is ref.is_over is False


def test_a_race_starts_at_leg_starter_and_still_evens_the_visits():
    """Who throws first in one game: seat 1 starts; when he checks out on
    his first visit, seat 0 — who throws after him — still gets her equalizing visit."""
    mp = MultiPlayer.init_from("x01", ["a", "b"], {"start": 40, "catch_up": True}, leg_starter=1)
    assert mp.current_player == "b"
    _visit(mp, [D20])
    assert mp.is_over is False and mp.current_player == "a"
    _visit(mp, [MISS] * 3)
    assert mp.is_over is True and mp.state()["winner"] == "b"


def test_a_race_without_leg_starter_opens_on_seat_zero():
    assert _three().current_player == "a"
    assert MultiPlayer.init_from("x01", ["a", "b", "c"], {"start": 40}, leg_starter=2).current_player == "c"
