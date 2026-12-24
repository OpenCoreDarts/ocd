"""Killer — claim a double, become Killer, knock out lives; last standing wins."""
from trainer.games.base import Throw
from trainer.games.killer import Killer
from trainer.games.registry import make_game, modes


def S(n): return Throw("S%d" % n, n, "single")
def D(n): return Throw("D%d" % n, n, "double")
MISS = Throw("MISS", 0, "miss")


def g(players=None, numbers=None, lives=3, **kw):
    pl = players or ["Ann", "Bob", "Cat"]
    nums = numbers or [20, 19, 18][: len(pl)]
    return make_game("killer", {"players": pl, "numbers": nums, "lives": lives, **kw})


def test_registered():
    assert "killer" in modes()
    assert Killer.name == "killer"


def test_player_bounds():
    assert len(g(["A", "B", "C", "D"], [1, 2, 3, 4]).players) == 4
    try:
        Killer.init({"players": ["A", "B"], "numbers": [1, 2]})
        assert False, "expected ValueError for 2 players"
    except ValueError as e:
        assert "3" in str(e)
    try:
        Killer.init({"players": ["A", "B", "C", "D", "E"], "numbers": [1, 2, 3, 4, 5]})
        assert False, "expected ValueError for 5"
    except ValueError as e:
        assert "4" in str(e)


def test_hit_own_double_becomes_killer():
    game = g()
    assert game.is_killer == [False, False, False]
    game.apply_throw(D(20))          # Ann's number
    assert game.is_killer[0] is True
    assert game.lives[0] == 3


def test_non_killer_cannot_remove_lives():
    game = g()
    game.apply_throw(D(19))          # Ann hits Bob's double but is not Killer
    assert game.lives == [3, 3, 3]
    assert game.is_killer == [False, False, False]


def test_killer_removes_opponent_life():
    game = g()
    game.is_killer[0] = True
    game.apply_throw(D(19))          # Bob's number
    assert game.lives[1] == 2
    assert game.lives[0] == 3


def test_killer_own_double_costs_life():
    game = g()
    game.is_killer[0] = True
    game.apply_throw(D(20))
    assert game.lives[0] == 2


def test_lives_to_zero_eliminates():
    game = g(lives=1)
    game.is_killer[0] = True
    game.apply_throw(D(19))          # Bob out
    assert game.lives[1] == 0
    assert game.alive[1] is False


def test_last_standing_wins():
    game = g(lives=1)
    game.is_killer[0] = True
    game.apply_throw(D(19))
    game.apply_throw(D(18))
    assert game.is_over
    assert game._winner == 0
    assert game.state()["winner"] == "Ann"


def test_random_assign_unique_numbers():
    game = Killer.init({"players": ["A", "B", "C"], "assign": "random", "seed": 7})
    assert len(set(game.numbers)) == 3
    assert all(1 <= n <= 20 for n in game.numbers)


def test_assign_claim_without_numbers_still_randomizes():
    """UI no longer offers Claim; engine still ignores assign and keeps numbers support."""
    a = Killer.init({"players": ["A", "B", "C"], "assign": "claim", "seed": 11})
    b = Killer.init({"players": ["A", "B", "C"], "seed": 11})
    assert a.numbers == b.numbers
    explicit = Killer.init({"players": ["A", "B", "C"], "numbers": [7, 14, 3]})
    assert explicit.numbers == [7, 14, 3]


def test_scoreboard_state_per_player_stats():
    game = g()
    sb = game.scoreboard()
    assert "value" in sb
    st = game.state()
    assert st["game"] == "killer"
    assert st["multiplayer"] is True
    assert st["numbers"] == [20, 19, 18]
def test_skip_eliminated_on_rotation():
    game = g(lives=1)
    game.is_killer[0] = True
    game.apply_throw(D(19))          # Bob out (lives 0)
    # finish Ann's visit
    game.apply_throw(MISS)
    game.apply_throw(MISS)
    # cur should skip Bob → Cat
    assert game.alive[1] is False
    assert game.cur == 2
