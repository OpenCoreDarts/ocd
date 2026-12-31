"""Party 501 with each player's own rules: starting score, double in, double out.

A player's result counts where the same rules count in a normal 501, so nothing of one player's
rules may reach another player's score, leaderboard or average."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from trainer.game_resume import replay_game
from trainer.boards import X01_STARTS
from trainer.games.base import Throw
from trainer.games.multiplayer import MultiPlayer
from trainer.games.party501 import STARTS
from trainer.games.registry import make_game
from trainer.pipeline.score import record_highscore

FOUR = ["ann", "bob", "cat", "dan"]
OWN = {"start": [501, 301, 301, 501], "double_out": [True, True, False, False],
       "double_in": [False, True, False, True]}

T20, D20, S20, S1, MISS = (Throw("T20", 20, "triple"), Throw("D20", 20, "double"), Throw("S20", 20, "single"),
                           Throw("S1", 1, "single"), Throw("MISS", None, "miss"))


def _party(players=FOUR, **cfg) -> Any:
    return make_game("party501", {"players": list(players), **cfg})


def _visit(g, *darts):
    for d in darts:
        g.apply_throw(d)
    g.new_visit()


# ── the rules ────────────────────────────────────────────────────────────────────────────────
def test_without_any_choice_everyone_plays_501_double_out():
    g = _party()
    assert [(s.start, s.double_out, s.double_in) for s in g.games] == [(501, True, False)] * 4


def test_every_player_plays_their_own_start_double_in_and_double_out():
    g = _party(**OWN)
    assert [s.start for s in g.games] == [501, 301, 301, 501]
    assert [s.double_out for s in g.games] == [True, True, False, False]
    assert [s.double_in for s in g.games] == [False, True, False, True]
    _visit(g, T20, T20, T20)                    # ann: straight in
    _visit(g, S20, D20, S20)                    # bob: the double opens, then scoring counts
    _visit(g, T20, T20, T20)                    # cat: 301 straight in
    _visit(g, T20, T20, T20)                    # dan: no double yet, nothing counts
    assert [s.score for s in g.games] == [321, 241, 121, 501]
    seats = g.state()["per_player"]
    assert [p["needs_double_in"] for p in seats] == [False, False, False, True]


def test_one_choice_for_everybody_needs_no_list():
    g = _party(start=301, double_out=False, double_in=True)
    assert [(s.start, s.double_out, s.double_in) for s in g.games] == [(301, False, True)] * 4


def test_the_starting_scores_are_those_of_a_normal_501():
    assert STARTS == X01_STARTS
    g = _party(start=[170, 301, 501, 701])
    assert [s.start for s in g.games] == [170, 301, 501, 701]


@pytest.mark.parametrize("start", [170, 701])
def test_the_board_starts_a_party_from_every_starting_score(mk_client, start):
    import numpy as np
    cl = mk_client(lambda: {i: np.zeros((720, 1280, 3), np.uint8) for i in range(3)})
    r = cl.post("/game/new", json={"mode": "party501", "config": {"players": ["ann", "bob"], "start": start}})
    assert r.status_code == 200, r.text
    assert [p["score"] for p in r.json()["state"]["per_player"]] == [start, start]


def test_a_straight_out_player_wins_on_a_single():
    g = _party(["ann", "bob"], start=301, double_out=[True, False])
    _visit(g, MISS, MISS, MISS)
    _visit(g, T20, T20, T20)
    _visit(g, MISS, MISS, MISS)
    for d in (T20, T20, S1):                    # 121 left: 60, 60, 1
        g.apply_throw(d)
    assert g.is_over and g.state()["winner"] == "bob"


@pytest.mark.parametrize("bad", [
    {"start": 401}, {"start": [501, 301]}, {"start": [501, 301, 301, "501"]}, {"start": True},
    {"double_out": [True, False]}, {"double_out": "yes"}, {"double_in": [True, False, True]},
    {"double_in": [1, 0, 0, 0]},
])
def test_a_rule_the_game_cannot_play_is_refused(bad):
    with pytest.raises(ValueError):
        _party(**bad)


def test_a_restart_brings_every_players_rules_back():
    cfg = {"players": FOUR, **OWN}
    rows = [{"round_idx": 1, "score": "T20", "sector": 20, "ring": "triple"}] * 3
    rows += [{"round_idx": 2, "score": "S20", "sector": 20, "ring": "single"},
             {"round_idx": 2, "score": "D20", "sector": 20, "ring": "double"}]
    g = replay_game("party501", cfg, rows)
    assert [s.score for s in g.games] == [321, 261, 301, 501]
    assert g.games[3].double_in and not g.games[3].opened


# ── where the scores go ──────────────────────────────────────────────────────────────────────
def _finish(g, config):
    """What a finished game posts to the leaderboards: the rows, by board."""
    posted: list[dict] = []
    st = SimpleNamespace(game=g, run_id="r-party", player=g.players[0], config=config)
    stats = SimpleNamespace(finish_game=lambda **_k: None, throws=lambda _r: [], throws_for_runs=lambda _r: [])
    record_highscore(SimpleNamespace(st=st, ctx=SimpleNamespace(
        rig_id="board-a", identity=None, post_board=lambda row, **_k: posted.append(row),
        stats_safe=lambda fn: fn(), stats=stats, submitter=None,
        player_is_guest=lambda n: False, elog=lambda *a, **k: None)))
    return posted


def _won_by(seat, **rules):
    """A two-player party that `seat` wins in nine darts or fewer; the other never scores."""
    cfg = {"players": ["ann", "bob"], **rules}
    g: Any = make_game("party501", cfg)
    start = g.games[seat].start
    way = ({301: [[D20, T20, T20], [T20, T20, S1], []], 501: [[D20, T20, T20], [T20, T20, T20], []]}[start]
           if g.games[seat].double_in else
           {301: [[T20, T20, T20], []], 501: [[T20, T20, T20], [T20, T20, T20], []]}[start])
    left = start - sum({"T20": 60, "D20": 40, "S1": 1}[d.score] for v in way for d in v)
    out = {121: [T20, Throw("T7", 7, "triple"), D20],
           141: [T20, Throw("T19", 19, "triple"), Throw("D12", 12, "double")],
           20: [Throw("D10", 10, "double")],
           161: [T20, Throw("T17", 17, "triple"), Throw("BULL", None, "bull")]}[left]
    way[-1] = out
    for darts in way:
        for i in (0, 1):
            for d in (darts if i == seat else [MISS] * 3):
                if not g.is_over:
                    g.apply_throw(d)
            if not g.is_over:
                g.new_visit()
    assert g.is_over and g.state()["winner"] == ["ann", "bob"][seat], (left, g.state())
    return _finish(g, cfg)


def test_501_double_out_counts_on_the_regular_501_leaderboard():
    rows = _won_by(0)
    assert [(r["game_mode"], r["player"], r["metric"]) for r in rows] == [
        ("x01", "ann", 9.0), ("x01_finish", "ann", 141.0)]


@pytest.mark.parametrize("rules,boards", [
    ({"start": [501, 301]}, ["x01_301", "x01_finish"]),
    ({"start": [501, 301], "double_out": [True, False]}, ["x01_301_so"]),
    ({"start": [501, 301], "double_in": [False, True]}, ["x01_301_di"]),
    ({"double_in": [False, True]}, ["x01_di"]),
    ({"double_in": [True, False]}, ["x01", "x01_finish"]),
])
def test_the_winners_own_rules_pick_the_leaderboard(rules, boards):
    rows = _won_by(1, **rules)
    assert [r["game_mode"] for r in rows] == boards and {r["player"] for r in rows} == {"bob"}


def test_the_row_carries_the_winners_own_rules_not_a_list():
    row = _won_by(1, start=[501, 301], double_out=[True, False], double_in=[True, False])[0]
    cfg = row["game_config"]
    assert (cfg["start"], cfg["double_out"], cfg["double_in"]) == (301, False, False)
    assert cfg["players"] == ["ann", "bob"]


def test_a_row_of_a_game_with_skipped_turns_says_so():
    """Without it the visits of a player look as if some had gone missing."""
    g: Any = make_game("party501", {"players": ["ann", "bob"], "start": 301, "double_out": False})
    g.skip_turn()
    _visit(g, T20, T20, T20)
    _visit(g, MISS, MISS, MISS)
    for d in (T20, T20, S1):
        g.apply_throw(d)
    cfg = {"players": ["ann", "bob"], "start": 301, "double_out": False}
    assert _finish(g, cfg)[0]["game_config"]["skips"] == [{"after": 0, "from": 0, "to": 1}]
    assert "skips" not in cfg and "skips" not in _won_by(0)[0]["game_config"]


def test_a_handicap_501_posts_the_winners_own_rules_too():
    cfg = {"players": ["ann", "bob"], "start": [501, 301], "double_out": [True, False], "catch_up": False}
    g = MultiPlayer("x01", ["ann", "bob"], cfg)
    _visit(g, MISS, MISS, MISS)
    _visit(g, T20, T20, T20)
    _visit(g, MISS, MISS, MISS)
    for d in (T20, T20, S1):
        g.apply_throw(d)
    row = _finish(g, cfg)[0]
    assert row["game_mode"] == "x01_301_so"
    assert (row["game_config"]["start"], row["game_config"]["double_out"]) == (301, False)


def test_a_player_with_stats_off_posts_nothing():
    assert _won_by(0, stats_off=[True, False]) == []


# ── the board's own start ────────────────────────────────────────────────────────────────────
def _frames():
    import numpy as np
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f.copy(), 1: f.copy(), 2: f.copy()}


def test_the_board_starts_it_with_each_players_rules_and_refuses_others(mk_client):
    cl = mk_client(_frames)
    r = cl.post("/game/new", json={"mode": "party501", "player": "ann", "config": {"players": FOUR, **OWN}})
    assert r.status_code == 200, r.text
    seats = r.json()["state"]["per_player"]
    assert [(p["start"], p["out"], p["double_in"]) for p in seats] == [
        (501, "double", False), (301, "double", True), (301, "straight", False), (501, "straight", True)]
    r = cl.post("/game/new", json={"mode": "party501", "player": "ann",
                                   "config": {"players": FOUR, "start": [501, 301]}})
    assert r.status_code == 400, r.text


def test_double_in_per_player_is_party_501s_only(mk_client):
    """The normal 501 has one Double-In for everybody; a list would silently switch it on for all."""
    cl = mk_client(_frames)
    r = cl.post("/game/new", json={"mode": "x01", "player": "ann",
                                   "config": {"players": ["ann", "bob"], "start": 501, "double_in": [True, False]}})
    assert r.status_code == 400, r.text


def test_the_signed_result_names_each_players_rules():
    from trainer.result_event import _rules_and_mp
    mode, _rules, mp = _rules_and_mp(_party(**OWN))
    assert mode == "party501"
    assert (mp["start"], mp["double_out"], mp["double_in"]) == (OWN["start"], OWN["double_out"], OWN["double_in"])
