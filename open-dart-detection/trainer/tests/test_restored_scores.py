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
from trainer.restored_scores import board_rows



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
                       "metric_kind": metric_kind, "summary": summary})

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


def test_random_cricket_targets_are_another_game():
    game = _game("cricket", config={"players": ["ann", "bob"]})
    assert board_rows(game)
    dealt = {**game["summary"], "targets_mode": "random"}
    assert board_rows({**game, "summary": dealt}) == []
