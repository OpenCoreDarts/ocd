"""Beat the Score: the opening bar, the strict beat, a tie costs a life, elimination, early pulls,
winner and standings, and a resume that replays the same game."""
import pytest

from trainer.game_resume import replay_game
from trainer.games.base import Throw
from trainer.games.beat_score import BeatTheScore
from trainer.games.registry import NO_BOARD_MODES, SHARED_STATE_PARTY_MODES, make_game

MISS = Throw("MISS", 0, "miss")
BOUNCE = Throw("MISS", None, "miss")


def s(n):
    return Throw("S%d" % n, n, "single")


def t(n):
    return Throw("T%d" % n, n, "triple")


def visit(g, *darts):
    evs = []
    for d in darts:
        evs += g.apply_throw(d)
    return evs


def full(g, total):
    """A three-dart visit worth `total` (0..60 as three singles of up to 20)."""
    parts = [min(20, total), min(20, max(0, total - 20)), max(0, total - 40)]
    return visit(g, *[s(p) if p else MISS for p in parts])


def test_registry_and_bounds():
    assert "beat_score" in SHARED_STATE_PARTY_MODES and "beat_score" in NO_BOARD_MODES
    assert isinstance(make_game("beat_score", {"players": ["a", "b"]}), BeatTheScore)
    with pytest.raises(ValueError):
        BeatTheScore(["solo"])
    with pytest.raises(ValueError):
        BeatTheScore(list("abcde"))
    with pytest.raises(ValueError):
        BeatTheScore(["a", "b"], lives=4)
    assert BeatTheScore.init({"players": ["a", "b"], "lives": 5}).lives == [5, 5]
    assert BeatTheScore.init({}).players == ["Player 1", "Player 2"]


def test_the_opening_visit_sets_the_bar_and_cannot_lose_a_life():
    g = BeatTheScore(["a", "b"])
    full(g, 0)                                    # even nothing sets nothing and costs nothing
    assert g.lives == [3, 3] and g.bar == 0 and g.bar_holder is None and g.cur == 1
    full(g, 45)
    assert g.bar == 45 and g.bar_holder == 1 and g.cur == 0 and g.lives == [3, 3]


def test_beating_is_strict_and_a_tie_loses_a_life_and_resets_the_bar():
    g = BeatTheScore(["a", "b"])
    full(g, 45)
    full(g, 46)                                   # beats it
    assert g.bar == 46 and g.bar_holder == 1 and g.lives == [3, 3]
    evs = full(g, 46)                             # equal is not a beat
    assert g.lives == [2, 3] and g.bar == 0 and g.bar_holder is None
    lost = [e for e in evs if e.type == "life_lost"]
    assert lost and lost[0].payload["bar"] == 46 and not lost[0].payload["eliminated"]
    assert g.state()["last_result"] == "lost a life — bar reset"
    full(g, 10)                                   # a fresh bar: b cannot lose here
    assert g.bar == 10 and g.lives == [2, 3]


def test_a_visit_keeps_its_three_darts_after_passing_the_bar():
    g = BeatTheScore(["a", "b"])
    full(g, 20)
    visit(g, t(20))                               # 60 > 20 already
    assert g.cur == 1 and g.dart_in_visit == 1 and g.visit_total == 60
    visit(g, t(20), t(20))
    assert g.bar == 180 and g.bar_holder == 1
    assert g.state()["last_visit_total"] == 180 and g.scoreboard()["value"] == 180


def test_elimination_skips_the_seat_and_the_last_alive_wins():
    g = BeatTheScore(["a", "b", "c"])
    for _ in range(3):                            # c always fails against b's bar of 50
        full(g, 40)                               # a: sets 40 (or beats a 0 bar)
        full(g, 50)                               # b: beats it
        full(g, 50)                               # c: ties → loses a life
    assert g.alive == [True, True, False] and g.out_order == [2]
    assert g.cur == 0                             # c's seat is skipped
    full(g, 10)                                   # a sets the bar
    full(g, 5)                                    # b fails → 2 lives
    assert g.cur == 0 and g.lives == [3, 2, 0]
    full(g, 30)                      # b fails again → 1
    full(g, 20)
    full(g, 30)
    evs = full(g, 20)                             # b's last life
    over = [e for e in evs if e.type == "game_over"]
    assert g.is_over and over and over[0].payload["winner"] == "a"
    assert not [e for e in evs if e.type == "round_complete"]
    assert [r["player"] for r in g.standings()] == ["a", "b", "c"]    # survivor, last out, first out
    assert g.state()["winner"] == "a" and g.state()["current_player"] is None
    assert g.apply_throw(s(20)) == []


def test_an_early_pull_judges_the_visit_on_what_it_scored():
    g = BeatTheScore(["a", "b"])
    full(g, 30)
    visit(g, s(20))                               # one dart, then the pull
    g.new_visit()
    assert g.lives == [3, 2] and g.bar == 0 and g.cur == 0 and g.dart_in_visit == 0
    g.new_visit()                                 # a second pull with nothing thrown: no-op
    assert g.cur == 0 and g.lives == [3, 2]


def test_an_early_pull_can_end_the_game():
    g = BeatTheScore(["a", "b"], lives=3)
    g.lives[1] = 1
    full(g, 30)
    visit(g, BOUNCE, s(5))
    g.commit_visit_end()                          # the deferred visit end (batch review)
    assert g.is_over and g.state()["winner"] == "a" and g.alive == [True, False]
    g.new_visit()                                 # the pull that follows changes nothing
    assert g.is_over and g.cur == 1


def test_four_players_and_state_shape():
    g = BeatTheScore(list("abcd"), lives=5)
    full(g, 20)
    st = g.state()
    for k in ("multiplayer", "players", "current", "current_player", "lives", "max_lives", "alive", "bar",
              "bar_holder", "visit_total", "last_result", "per_player", "standings", "winner", "is_over"):
        assert k in st, k
    assert st["max_lives"] == 5 and st["bar"] == 20 and st["current"] == 1 and st["multiplayer"] is True
    assert st["per_player"][0]["best_visit"] == 20


def _rows(visits):
    out = []
    for r, darts in enumerate(visits, 1):
        for d in darts:
            out.append({"round_idx": r, "score": d.score, "sector": d.sector, "ring": d.ring})
    return out


def test_resume_replays_pulls_and_eliminations():
    visits = [[s(20), s(20), MISS], [s(20), s(20), s(1)], [s(10)],            # a 40, b 41, a pulls at 10
              [s(5), s(5), s(5)], [s(20)], [s(1), s(1), s(1)],
              [s(20), s(20), s(20)], [s(1)]]
    live = BeatTheScore(["a", "b", "c"])
    for i, v in enumerate(visits):
        visit(live, *v)
        if i < len(visits) - 1:                   # the last visit is still at the board on resume
            live.new_visit()
    game = replay_game("beat_score", {"players": ["a", "b", "c"]}, _rows(visits))
    live_state, replay_state = live.state(), game.state()
    for k in ("lives", "alive", "bar", "bar_holder", "current", "visit_total", "winner", "is_over"):
        assert live_state[k] == replay_state[k], k
    assert live_state["lives"] != [3, 3, 3] and live_state["visit_total"] == 1


def test_resume_of_a_finished_game_is_over():
    visits = [[s(20), s(20), s(20)], [s(1)], [s(20), s(20), s(20)], [s(1)], [s(20), s(20), s(20)], [s(1), MISS, MISS]]
    game = replay_game("beat_score", {"players": ["a", "b"]}, _rows(visits))
    assert game.is_over and game.state()["winner"] == "a" and game.lives == [3, 0]
