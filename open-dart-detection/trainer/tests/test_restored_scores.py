"""The high scores of games that come back with a player's archive.

A restored game goes onto the list the live game would have gone to, or onto none: the lists are
compared by one number each, so a 301 among the 501 scores would lead them for good."""
from __future__ import annotations

import random
from types import SimpleNamespace
from typing import Any

import pytest

from trainer.games.base import Throw
from trainer.games.multiplayer import MultiPlayer
from trainer.games.registry import NO_BOARD_MODES, make_game, modes
from trainer.pipeline.score import record_highscore
from trainer.restored_scores import board_rows, leg_rows
from trainer.tests.test_server_boards import _app, _mm


def _dart(token: str) -> Throw:
    if token == "MISS":
        return Throw("MISS", 5, "miss")
    if token == "BULL":
        return Throw("BULL", 5, "bull")
    if token == "25":
        return Throw("25", 5, "25")
    if token[0] == "S":
        return Throw(token, int(token[1:]), "single", x=10.0, y=120.0)
    return Throw(token, int(token[1:]), "double" if token[0] == "D" else "triple", x=10.0, y=100.0)


ALL = ["%s%d" % (r, n) for r in "SDT" for n in range(1, 21)] + ["BULL", "25", "MISS"]


def _build(mode: str, config: dict[str, Any]) -> Any:
    """The game as the board builds it: the drills and x01 of several players side by side."""
    players = config["players"]
    if mode in ("cricket", "party501", "match501") or len(players) == 1:
        return make_game(mode, config)
    return MultiPlayer.init_from(mode, players, config)


def _play(g: Any, seed: int) -> None:
    """Darts at random until the game is over."""
    rng = random.Random(seed)
    thrown = 0
    while not g.is_over:
        g.apply_throw(_dart(rng.choice(ALL)))
        thrown += 1
        assert thrown < 60000, "the game never ends"
        if thrown % 3 == 0 and not g.is_over:
            g.new_visit()


def _live(mode: str, config: dict[str, Any], g: Any) -> tuple[list[tuple[Any, ...]], list[dict[str, Any]]]:
    """(what the live game put on the lists, its rows in the board's storage)."""
    posted: list[tuple[Any, ...]] = []
    stored: list[dict[str, Any]] = []

    def post(row: dict[str, Any], extra_tags: "list[str] | None" = None) -> None:
        posted.append(_key(row, extra_tags or []))

    def finish(run_id: str, ended_ts: float, metric: float, metric_kind: str, summary: dict[str, Any]) -> None:
        seat = int(run_id.rsplit("-p", 1)[1]) if "-p" in run_id else 0
        stored.append({"run_id": run_id, "mode": mode, "config": config, "status": "finished",
                       "player": config["players"][seat], "ended_ts": ended_ts, "metric": metric,
                       "metric_kind": metric_kind, "summary": summary, "source_event_id": "e" * 64})

    st = SimpleNamespace(game=g, run_id="r-1", player=config["players"][0], config=config)
    record_highscore(SimpleNamespace(st=st, ctx=SimpleNamespace(
        rig_id="board-a", identity=None, post_board=post, stats_safe=lambda fn: fn(),
        stats=SimpleNamespace(finish_game=finish, throws=lambda _r: []), submitter=None,
        elog=lambda *a, **k: None)))
    if mode == "cricket":                    # stored as one row; the rows per seat have no game to finish
        stored = [r for r in stored if r["run_id"] == "r-1"]
    return posted, stored


def _key(row: dict[str, Any], tags: list[str]) -> tuple[Any, ...]:
    return (row["game_mode"], row["player"], row["run_id"], float(row["metric"]), row["metric_kind"], tuple(tags))


def _restored(stored: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return [_key(row, row["tags"]) for game in stored for row in board_rows(game)]


LISTED = [m for m in modes() if m not in NO_BOARD_MODES and m != "match501"]


TABLES = [(m, p) for m in LISTED for p in (["ann"], ["ann", "bob"]) if m != "party501" or len(p) > 1]


@pytest.mark.parametrize("mode,players", TABLES, ids=["%s-%d" % (m, len(p)) for m, p in TABLES])
def test_a_restored_game_goes_where_the_live_one_went(mode, players):
    listed = 0
    for seed in range(4):
        config: dict[str, Any] = {"players": players}
        g = _build(mode, config)
        _play(g, seed)
        posted, stored = _live(mode, config, g)
        assert _restored(stored) == posted
        listed += len(posted)
    assert listed, "no live game reached a list, so this compared nothing"


X01 = [({"start": 301}, "x01_301"), ({"start": 170}, "x01_170"), ({"double_out": False}, "x01_501_so"),
       ({"double_in": True}, "x01_di"), ({"start": 301, "double_in": True}, "x01_301_di"), ({}, "x01")]


@pytest.mark.parametrize("rules,board", X01, ids=[b for _r, b in X01])
def test_an_x01_goes_to_the_list_of_its_own_rules(rules, board):
    config = {"players": ["ann"], **rules}
    g = _build("x01", config)
    _play(g, 1)
    posted, stored = _live("x01", config, g)
    rows = _restored(stored)
    assert rows == posted and rows[0][0] == board
    straight_in_double_out = rules.get("double_out", True) and not rules.get("double_in")
    assert [r[0] for r in rows[1:]] == (["x01_finish"] if straight_in_double_out else [])


@pytest.mark.parametrize("variant", ["score", "noscore", "cutthroat"])
def test_cricket_keeps_its_variant_and_its_rules_about_who_is_listed(variant):
    for seed in range(4):
        config = {"players": ["ann", "bob"], "variant": variant}
        g = _build("cricket", config)
        _play(g, seed)
        posted, stored = _live("cricket", config, g)
        assert _restored(stored) == posted
        assert all(r[5] == ("variant:%s" % variant,) for r in posted)


def _game(mode: str = "x01", **over: Any) -> dict[str, Any]:
    config = {"players": ["ann"], **over.pop("config", {})}
    g = _build(mode, config)
    _play(g, 1)
    _posted, stored = _live(mode, config, g)
    return {**stored[0], **over}


def test_only_a_checkout_is_a_score():
    game = _game()
    assert board_rows(game)
    lost = {**game["summary"], "won": False}
    assert board_rows({**game, "summary": lost}) == []


@pytest.mark.parametrize("change", [
    {"status": "abandoned"}, {"status": "legacy"}, {"metric": None}, {"summary": None}, {"player": ""},
    {"mode": "no_such_game"}, {"config": {"teams": [["ann", "cat"], ["bob", "dan"]]}},
    {"config": {"players": ["ann"], "stats_off": [True]}},
], ids=lambda c: next(iter(c)))
def test_a_game_that_does_not_say_enough_or_never_counted_stays_off(change):
    assert board_rows({**_game(), **change}) == []


@pytest.mark.parametrize("mode", ["checkout", "around_the_clock"])
def test_a_pressure_run_plays_by_other_rules_and_stays_off(mode):
    game = _game(mode)
    assert board_rows(game)
    assert board_rows({**game, "config": {**game["config"], "pressure": True}}) == []


def test_a_match_and_the_party_games_have_no_list_of_their_own():
    game = _game()
    for mode in ["match501", *sorted(NO_BOARD_MODES)]:
        assert board_rows({**game, "mode": mode}) == [], mode


def test_an_unsigned_cricket_brings_back_the_line_of_its_own_player_only():
    """Its other names are names of another board: here they may be somebody else."""
    game = _game("cricket", config={"players": ["ann", "bob"]})
    assert [r["player"] for r in board_rows(game)] == ["ann", "bob"]
    for me in ("ann", "bob"):
        assert [r["player"] for r in board_rows({**game, "source_event_id": None, "player": me})] == [me]


def test_random_cricket_targets_are_another_game():
    game = _game("cricket", config={"players": ["ann", "bob"]})
    assert board_rows(game)
    dealt = {**game["summary"], "targets_mode": "random"}
    assert board_rows({**game, "summary": dealt}) == []


MATCHES: list[tuple[str, dict[str, Any]]] = [
    ("plain", {"start": 60}), ("handicap", {"start": [60, 40]}), ("double-in", {"start": 60, "double_in": True}),
    ("straight-out", {"start": 60, "double_out": False}), ("first-to-1", {"start": 60, "legs": 1}),
    ("three", {"players": ["ann", "bob", "cat"], "start": 60}), ("stats-off", {"start": 60, "stats_off": [False, True]}),
]


def _match(tmp_path: Any, over: dict[str, Any], seed: int = 1) -> tuple[list[dict[str, Any]], dict[str, Any], list[Any]]:
    """(the leg rows a live match put on the lists, its stored game, its stored darts)."""
    client, central = _app(tmp_path)
    config = {"players": ["ann", "bob"], "legs": 2, "starter_mode": "off", **over}
    assert client.post("/game/new", json={"mode": "match501", "player": "ann", "config": config}).status_code == 200
    rng, state = random.Random(seed), client.get("/status").json()["state"]
    wild = [_mm(s) for s in ("D20", "D10", "S20", "S5", "S1", "T20", "D1")] + [{"x": 0, "y": 200}]
    for thrown in range(1, 400):
        left = state["remaining"][state["current"]]
        aimed = _mm("S20" if left > 40 else "D%d" % (left // 2) if left % 2 == 0 else "S1")
        done = client.post("/throw", json={"confirmed_mm": aimed if rng.random() < 0.5 else rng.choice(wild)}).json()
        if done["is_over"]:
            break
        if thrown % 3 == 0:
            assert client.post("/visit/new", json={}).status_code == 200
        state = client.get("/status").json()["state"]
    stats = client.app.state.ctx.stats
    game = next(g for g in stats.games(include_untracked=True) if g["mode"] == "match501")
    assert game["status"] == "finished"
    return [r for r in central.highscores if "-l" in r["run_id"]], game, stats.throws(game["run_id"])


def _leg(row: dict[str, Any]) -> tuple[Any, ...]:
    return (*_key(row, []), {k: row["details"].get(k) for k in ("finish", "out", "avg", "first9", "darts")})


@pytest.mark.parametrize("over", [c for _n, c in MATCHES], ids=[n for n, _c in MATCHES])
def test_the_won_legs_of_a_restored_match_go_where_the_live_ones_went(tmp_path, over):
    live, game, throws = _match(tmp_path, over)
    restored = leg_rows({**game, "source_event_id": "e" * 64}, throws)
    assert live, "no leg reached a list, so this compared nothing"
    assert [_leg(r) for r in restored] == [_leg(r) for r in live]
    assert all(r["tags"] == [] for r in restored)


def test_an_unsigned_match_brings_back_the_legs_of_its_own_player_only(tmp_path):
    """Its other names are names of another board: here they may be somebody else."""
    live, game, throws = _match(tmp_path, {"start": 60, "legs": 3}, seed=4)
    assert {r["player"] for r in live} == {"ann", "bob"}
    for me in ("ann", "bob"):
        rows = leg_rows({**game, "player": me}, throws)
        assert [_leg(r) for r in rows] == [_leg(r) for r in live if r["player"] == me]
    assert leg_rows({**game, "player": "dan"}, throws) == []


def test_a_leg_with_a_dart_missing_stays_off_the_lists(tmp_path):
    """One dart fewer is a better score than the player threw."""
    _live_rows, game, throws = _match(tmp_path, {"start": 60})
    game = {**game, "source_event_id": "e" * 64}
    last = next(t for t in reversed(throws) if t["context"]["leg_won"])
    counted = next(t for t in throws if t["context"]["leg"] == last["context"]["leg"]
                   and t["context"]["thrower"] == last["context"]["thrower"]
                   and t["context"]["remaining_after"] != t["context"]["remaining_before"])
    run = "%s-l%d" % (game["run_id"], last["context"]["leg"])
    assert run in [r["run_id"] for r in leg_rows(game, throws)]
    assert run not in [r["run_id"] for r in leg_rows(game, [t for t in throws if t is not counted])]


def test_a_missing_dart_that_scored_nothing_is_noticed_too():
    def dart(score: str, darts_left: int, **more: Any) -> dict[str, Any]:
        return {"score": score, "round_idx": 1, "context": {"leg": 1, "thrower": "ann", "darts_left": darts_left, **more}}

    game = {"run_id": "r-1", "mode": "match501", "status": "finished", "player": "ann",
            "config": {"players": ["ann", "bob"], "start": 60}}
    leg = [dart("MISS", 3), dart("S20", 2), dart("D20", 1, leg_won=True, visit_start=60)]
    assert [r["metric"] for r in leg_rows(game, leg)] == [3.0, 60.0]
    assert leg_rows(game, leg[1:]) == []


def test_only_a_finished_match_between_single_players_has_legs(tmp_path):
    _live_rows, game, throws = _match(tmp_path, {"start": 60})
    assert leg_rows(game, throws)
    for change in ({"status": "abandoned"}, {"mode": "x01"}, {"config": {**game["config"], "teams": [["ann"], ["bob"]]}}):
        assert leg_rows({**game, **change}, throws) == []
