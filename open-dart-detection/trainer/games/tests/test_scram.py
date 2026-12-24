"""Scram: one hit closes for the Blocker, the Scorer scores only on open targets, the last close
swaps the halves mid-visit, the half-2 walk-off, a draw, early pulls, 2v2 Teams, both target sets,
and a resume that replays the same game."""
import pytest

from trainer.game_resume import replay_game
from trainer.games.base import Throw
from trainer.games.registry import NO_BOARD_MODES, SHARED_STATE_PARTY_MODES, make_game
from trainer.games.scram import Scram

MISS = Throw("MISS", 0, "miss")
BULL = Throw("BULL", 0, "bull")
OUTER = Throw("25", 0, "25")


def s(n):
    return Throw("S%d" % n, n, "single")


def d(n):
    return Throw("D%d" % n, n, "double")


def t(n):
    return Throw("T%d" % n, n, "triple")


def visit(g, *darts):
    evs = []
    for x in darts:
        evs += g.apply_throw(x)
    return evs


def test_registry_and_bounds():
    assert "scram" in SHARED_STATE_PARTY_MODES and "scram" in NO_BOARD_MODES
    assert isinstance(make_game("scram", {"players": ["a", "b"]}), Scram)
    for bad in (["solo"], ["a", "b", "c"], ["a", "b", "c", "d"]):
        with pytest.raises(ValueError):
            Scram(bad)
    with pytest.raises(ValueError):
        Scram(["a", "b"], targets="bobs")
    assert Scram.init({}).players == ["Player 1", "Player 2"]
    assert Scram.init({"players": ["a", "b"], "targets": "all20"}).targets == list(range(20, 0, -1))


def test_one_blocker_hit_closes_and_the_scorer_scores_only_open_targets():
    g = Scram(["a", "b"])
    assert (g.blocker_side, g.scorer_side, g.half) == (0, 1, 1)
    visit(g, s(20), MISS, s(3))                   # 3 is not a Scram target
    assert g.closed == [20] and g.cur == 1
    visit(g, t(20), t(19), OUTER)                 # 20 is closed: nothing; T19 = 57; bull 25
    assert g.scores == [0, 82] and g.cur == 0
    visit(g, d(19), MISS, MISS)
    visit(g, BULL, MISS, MISS)                    # the Scorer's bull'seye on an open bull: 50
    assert g.scores == [0, 132] and g.closed == [20, 19]
    assert g.state()["closed"] == [20, 19] and g.state()["blocker_side"] == 0


def test_the_last_close_ends_half_1_and_the_rest_of_that_visit_counts_nothing():
    g = Scram(["a", "b"])
    visit(g, s(20), s(19), s(18))
    visit(g, s(17), MISS, MISS)                   # b scores 17
    visit(g, s(17), s(16), s(15))
    visit(g, MISS, MISS, MISS)
    evs = visit(g, BULL)                          # dart 1 closes the last target
    assert [e.type for e in evs][-1] == "half_complete"
    assert (g.half, g.blocker_side, g.scorer_side) == (2, 1, 0)
    assert g.closed == [] and g.cur == 0 and g.dart_in_visit == 1     # a's visit, until the pull
    evs = visit(g, t(20))                         # a's dart 2: half-2 Scorer's role, but void
    assert g.scores == [0, 17] and evs[0].payload["void"] and not evs[0].payload["hit"]
    g.new_visit()                                 # the pull passes the turn to b, the new Blocker
    assert g.cur == 1 and g.dart_in_visit == 0
    visit(g, s(20))
    assert g.closed == [20]                       # a real dart again
    assert g.state()["last_result"] == "half 1 over: 17 to beat"


def test_a_last_close_on_dart_3_passes_the_turn_at_once():
    g = Scram(["a", "b"])
    visit(g, s(20), s(19), s(18))
    visit(g, MISS, MISS, MISS)
    visit(g, s(17), s(16), s(15))
    visit(g, MISS, MISS, MISS)
    evs = visit(g, MISS, MISS, BULL)
    assert [e.type for e in evs][-2:] == ["half_complete", "round_complete"]
    assert g.half == 2 and g.cur == 1 and g.dart_in_visit == 0
    assert g.display_current == 0                 # the thrower stays on screen until the pull
    g.new_visit()
    assert g.cur == 1                             # that pull is a no-op


def test_half_2_walk_off_ends_the_game_the_moment_the_scorer_passes():
    g = Scram(["a", "b"])
    visit(g, s(20), s(19), s(18))      # b 17
    visit(g, s(17), MISS, MISS)
    visit(g, s(17), s(16), s(15))
    visit(g, MISS, MISS, MISS)
    visit(g, BULL)                                # half 2: b blocks, a scores
    g.new_visit()
    visit(g, s(20), MISS, MISS)                   # b closes 20
    evs = visit(g, s(17))                         # a: 17 = 17, not past it
    assert not g.is_over
    evs = visit(g, s(1), s(16))                   # 1 is no target; 16 passes 17
    assert g.is_over and g.state()["winner"] == "a" and g.scores == [33, 17]
    over = [e for e in evs if e.type == "game_over"]
    assert over and over[0].payload["won"] and g.apply_throw(s(20)) == []
    assert [r["player"] for r in g.standings()] == ["a", "b"]


def test_half_2_all_closed_with_equal_scores_is_a_draw():
    g = Scram(["a", "b"], targets="cricket")
    visit(g, s(20), s(19), s(18))      # b 17
    visit(g, s(17), MISS, MISS)
    visit(g, s(17), s(16), s(15))
    visit(g, MISS, MISS, MISS)
    visit(g, BULL)                                # half 2
    g.new_visit()
    visit(g, s(20), s(19), s(18))      # a 17: equal, no walk-off
    visit(g, s(17), MISS, MISS)
    visit(g, s(17), s(16), s(15))
    visit(g, MISS)
    g.new_visit()                                 # a pulls after one dart
    evs = visit(g, BULL)                          # b closes the last target
    assert g.is_over and g.state()["draw"] and g.state()["winner"] is None
    assert any(e.type == "game_over" and e.payload["draw"] for e in evs)


def test_half_2_all_closed_with_the_half_1_scorer_ahead():
    g = Scram(["a", "b"])
    visit(g, s(20), s(19), s(18))
    visit(g, s(17), MISS, MISS)
    visit(g, s(17), s(16), s(15))
    visit(g, MISS, MISS, MISS)
    visit(g, BULL)
    g.new_visit()
    visit(g, s(20), s(19), s(18))       # a scores nothing
    visit(g, s(1), MISS, MISS)
    visit(g, s(17), s(16), s(15))
    visit(g, MISS, MISS, MISS)
    visit(g, BULL)
    assert g.is_over and g.state()["winner"] == "b"


def test_an_early_pull_passes_the_turn_to_the_other_side():
    g = Scram(["a", "b"])
    visit(g, s(20))
    g.new_visit()
    assert g.cur == 1 and g.dart_in_visit == 0
    visit(g, s(19), s(19))
    g.commit_visit_end()
    assert g.cur == 0 and g.scores == [0, 38]


def test_all20_needs_twenty_closes_and_has_no_bull():
    g = Scram(["a", "b"], targets="all20")
    visit(g, BULL, OUTER, s(1))
    assert g.closed == [1]
    visit(g, BULL, MISS, MISS)
    assert g.scores == [0, 0]                     # no bull in 1–20
    assert g.state()["target_label"] == "1–20" and len(g.state()["targets"]) == 20


def test_two_v_two_teams_alternate_sides_and_share_a_score():
    teams = [["a1", "a2"], ["b1", "b2"]]
    g = Scram.init({"players": ["a1", "a2", "b1", "b2"], "teams": teams})
    assert g.players == ["a1", "b1", "a2", "b2"]
    visit(g, s(20), MISS, MISS)                   # a1 blocks
    visit(g, s(19), MISS, MISS)                   # b1 scores
    visit(g, s(19), MISS, MISS)                   # a2 blocks
    visit(g, s(19), s(18), MISS)                  # b2: 19 closed, 18 = 18
    assert g.scores == [0, 37] and g.cur == 0
    st = g.state()
    assert st["teams"] == teams and st["current_team"] == 0
    assert g.standings()[0]["player"] == "b1 + b2"
    assert g.player_metric(1) == g.player_metric(3) == 37.0
    with pytest.raises(ValueError):
        Scram.init({"players": ["a1", "a2", "b1", "x"], "teams": teams})


def test_two_v_two_half_switch_goes_to_the_other_teams_next_seat():
    teams = [["a1", "a2"], ["b1", "b2"]]
    g = Scram.init({"players": ["a1", "a2", "b1", "b2"], "teams": teams})
    visit(g, s(20), s(19), s(18))      # a1, b1
    visit(g, MISS, MISS, MISS)
    visit(g, s(17), s(16), s(15))      # a2, b2
    visit(g, MISS, MISS, MISS)
    visit(g, BULL)                                # a1 closes the last: half 2
    g.new_visit()
    assert g.half == 2 and g.players[g.cur] == "b1" and g.state()["blocker_side"] == 1


def _rows(visits):
    out = []
    for r, darts in enumerate(visits, 1):
        for x in darts:
            out.append({"round_idx": r, "score": x.score, "sector": x.sector, "ring": x.ring})
    return out


def test_resume_replays_early_pulls_and_the_half_swap():
    visits = [[s(20), s(19)], [s(18), t(17)], [s(18), s(17), s(16)], [s(15), MISS, MISS],
              [s(15), BULL], [s(20)]]                                # the swap, then half 2's first dart
    live = Scram(["a", "b"])
    for i, v in enumerate(visits):
        visit(live, *v)
        if i < len(visits) - 1:
            live.new_visit()
    game = replay_game("scram", {"players": ["a", "b"]}, _rows(visits))
    a, b = live.state(), game.state()
    for k in ("half", "closed", "scores", "current", "blocker_side", "is_over"):
        assert a[k] == b[k], k
    assert b["half"] == 2 and b["scores"] == [0, 18 + 51 + 15]
