"""Gotcha — count up to exact finish; matching an opponent's score resets them to 0."""
from trainer.games.base import Throw
from trainer.games.gotcha import Gotcha
from trainer.games.registry import make_game, modes


def S(n): return Throw("S%d" % n, n, "single")
def D(n): return Throw("D%d" % n, n, "double")
def T(n): return Throw("T%d" % n, n, "triple")
MISS = Throw("MISS", 0, "miss")


def g(players=None, target=301, **kw):
    return make_game("gotcha", {"players": players or ["Ann", "Bob"],
                                "target": target, **kw})


def test_registered():
    assert "gotcha" in modes()
    assert Gotcha.name == "gotcha"


def test_player_bounds():
    assert len(g(["A", "B", "C", "D"]).players) == 4
    try:
        Gotcha.init({"players": ["A"], "target": 301})
        assert False, "expected ValueError for 1 player"
    except ValueError as e:
        assert "2" in str(e)
    try:
        Gotcha.init({"players": ["A", "B", "C", "D", "E"], "target": 301})
        assert False, "expected ValueError for 5 players"
    except ValueError as e:
        assert "4" in str(e)


def test_count_up_adds_points():
    game = g(target=301)
    game.apply_throw(T(20))
    assert game.scores[0] == 60
    assert game.scores[1] == 0


def test_gotcha_resets_opponent_on_exact_match():
    game = g(target=301)
    game.scores = [40, 0]
    game.apply_throw(S(20))          # Ann → 60
    game.apply_throw(MISS)
    game.apply_throw(MISS)
    assert game.cur == 1
    game.new_visit()                 # clear display hold
    game.apply_throw(T(20))          # Bob → 60 → Gotcha! Ann to 0
    assert game.scores[1] == 60
    assert game.scores[0] == 0


def test_exact_finish_wins():
    game = g(target=40)
    evs = game.apply_throw(D(20))    # Ann → 40 exact
    assert game.is_over
    assert game._winner == 0
    assert game.state()["winner"] == "Ann"
    assert any(e.type == "game_over" and e.payload.get("won") for e in evs)


def test_overshoot_busts_visit():
    game = g(target=40)
    game.scores = [30, 0]
    game.visit_start = [30, 0]
    game.apply_throw(S(20))          # 50 > 40 → bust visit back to 30
    assert game.scores[0] == 30
    assert game._visit_busted is True


def test_matching_zero_does_not_gotcha():
    """Landing on 0 (everyone starts there) is not a Gotcha."""
    game = g(target=301)
    game.apply_throw(MISS)
    assert game.scores == [0, 0]


def test_scoreboard_and_state():
    game = g(target=501)
    sb = game.scoreboard()
    assert "value" in sb and "label" in sb
    st = game.state()
    assert st["game"] == "gotcha"
    assert st["target"] == 501
    assert st["multiplayer"] is True
    assert len(st["per_player"]) == 2
def test_turn_rotates_on_third_dart_display_holds():
    game = g()
    game.apply_throw(S(1))
    game.apply_throw(S(1))
    game.apply_throw(S(1))
    assert game.cur == 1             # rotated on 3rd dart
    assert game.display_current == 0  # held until pull
    game.new_visit()
    assert game.display_current == 1
