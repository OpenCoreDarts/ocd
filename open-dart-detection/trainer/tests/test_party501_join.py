"""Party 501: somebody new comes into the running game."""
from __future__ import annotations

import copy

import pytest

from trainer.game_resume import replay_game
from trainer.games.base import Throw
from trainer.tests.test_party501_sit_out import (  # noqa: F401 — `board` is a fixture
    D20,
    MISS,
    NOTHING,
    _again,
    _frames,
    _g,
    _out,
    _visit,
    board,
)

T20 = Throw("T20", 20, "triple")
AT = {"T20": {"x": 0.0, "y": 103.0}, "D20": {"x": 0.0, "y": 166.0}}


def test_the_new_player_throws_last_on_the_highest_score_still_there():
    g = _g()
    _visit(g, T20, T20, T20)
    _visit(g, T20)
    _visit(g, T20, T20)                                  # 321, 441, 381
    assert g.state()["join_on"] == 441
    assert g.join("dan").start == 441
    order = []
    for _ in range(4):
        order.append(g.current_player)
        _visit(g)
    assert order == ["ann", "bob", "cat", "dan"] and g.current_player == "ann"
    assert g.state()["per_player"][3]["score"] == 441


def test_missed_rounds_count_like_skipped_turns():
    g = _g(("ann", "bob"))
    for _ in range(4):
        _visit(g)
    g.join("dan")
    assert g._visits == [2, 2, 2] and g.state()["counted"] == [6, 6, 6]
    _visit(g)                                            # ann, round 3
    g.join("eve")                                        # while bob is up: this round is still theirs
    assert g._visits == [3, 2, 2, 2]
    g.games[2].score = g.games[2].visit_start = 40
    _visit(g)
    _visit(g, D20)
    assert g.standings()[0] == {**g.standings()[0], "player": "dan", "metric": 7.0}      # 2 turns and a dart


def test_who_sits_out_does_not_set_the_score():
    g = _g()
    _visit(g, T20, T20, T20)
    _visit(g, T20, T20)
    _out(g, "cat")                                       # still on 501
    assert g.join("dan").start == 381


def test_the_visit_on_the_board_does_not_count_until_it_is_thrown():
    g = _g(("ann", "bob"), start=301)
    _visit(g, T20)
    _visit(g, T20, T20)
    g.apply_throw(T20)                                   # ann is in the middle of hers: 241 until it ends
    assert g.join("dan").start == 241
    assert g.skip_log[-1]["after"] == 3                  # logged as made before ann's visit


def test_nobody_joins_once_somebody_has_finished():
    g = _g(("ann", "bob", "cat"), places=True, catch_up=False)
    g.games[0].score = g.games[0].visit_start = 40
    _visit(g, D20)
    assert not g.is_over and "join_on" not in g.state()
    with pytest.raises(ValueError, match="finished already"):
        g.join("dan")


def test_a_player_who_has_to_double_in_is_joined_by_one_who_has_to():
    """Their score is a closed 501. With everybody in, nobody has to open a score that was opened."""
    g = _g(("ann", "bob"), double_in=True)
    _visit(g, D20)
    assert g.join("dan") == ("dan", 501, True, True)
    _visit(g, D20, T20)
    _visit(g, D20)
    assert g.join("eve") == ("eve", 461, True, False)


def test_one_players_own_double_in_is_not_the_new_players():
    """Ann chose 501 with double in for herself and has not opened it. Nobody else plays that way."""
    own = {"start": [501, 301, 301], "double_in": [True, False, False]}
    g = _g(**own)
    _visit(g, T20)
    assert g.state()["join_on"] == 501
    assert g.join("dan") == ("dan", 501, True, False)
    assert _g(**own).join("dan", double_in=True) == ("dan", 501, True, True)          # their own rule


def test_one_open_score_is_enough_to_join_without_a_double():
    """Ann waits for her double on 501; Bob is on 501 too, and his score is open."""
    assert _g(double_in=[True, False, False]).join("dan", double_in=True) == ("dan", 501, True, False)


def test_the_new_player_has_the_games_rule_or_their_own():
    assert _g(double_out=False).join("dan").double_out is False
    assert _g(double_out=False).join("dan", True).double_out is True
    assert _g(double_out=[False, True, False]).join("dan").double_out is True


def test_a_skip_from_before_somebody_joined_is_history():
    g = _g()
    g.skip_turn()
    g.join("dan")
    assert g.state()["can_undo_skip"] is False


def test_the_new_player_can_sit_out_and_come_back():
    g = _g()
    g.join("dan")
    g.set_sitting_out(3, True)
    for who in ("ann", "bob", "cat"):
        assert g.current_player == who
        _visit(g)
    assert g.current_player == "ann" and g._visits == [1, 1, 1, 1]
    g.set_sitting_out(3, False)
    assert g.sitting_out == set()


def test_pairs_are_joined_by_nobody():
    g = _g(("ann", "bob", "cat", "dan"), teams=[["ann", "cat"], ["bob", "dan"]])
    assert "join_on" not in g.state() and not hasattr(g, "join")


# --- a dart that is taken back ----------------------------------------------------------------------
def test_taking_a_dart_back_does_not_take_the_player_away():
    g = _g(("ann", "bob"))
    _visit(g, T20, T20, T20)
    before = copy.deepcopy(g)
    g.apply_throw(T20)
    dan = g.join("dan")
    assert before.keep_table(g) is True and before.keep_table(g) is False
    assert before.players == ["ann", "bob", "dan"] and before.joined == [dan]
    assert before._visits == g._visits and before.skip_log == g.skip_log


def test_back_into_the_round_before_they_have_that_turn_too():
    g = _g(("ann", "bob"))
    _visit(g)
    before = copy.deepcopy(g)                            # bob's first turn is to be thrown again
    _visit(g)
    g.join("dan")
    assert g._visits == [1, 1, 1]
    before.keep_table(g)
    assert before._visits == [1, 0, 0]


# --- a restart ----------------------------------------------------------------------------------------
def _rows(*rounds):
    return [{"round_idx": r, "score": "T20", "sector": 20, "ring": "triple"} for r in rounds]


def _cfg(log, **more):
    return {"players": ["ann", "bob", "dan"], "joined": 1, "start": [501, 501, 441],
            "stats_off": [False, False, True], "skips": log, **more}


JOIN = {"after": 3, "action": "join", "seat": 2, "from": 0, "to": 0}


def test_a_restart_seats_them_at_the_same_moment():
    g = _g(("ann", "bob"))
    _visit(g, T20, T20)
    _visit(g, T20)
    assert g.join("dan").start == 441 and g.skip_log == [JOIN]
    _visit(g, T20)
    _visit(g, T20)
    g.apply_throw(T20)
    again = replay_game("party501", _cfg([JOIN]), _rows(1, 1, 2, 3, 4, 5))
    assert (again.players, again._visits, again.joined) == (g.players, g._visits, g.joined)
    assert again.state() == g.state()


@pytest.mark.parametrize("bad", [
    [], [{**JOIN, "seat": 1}], [{**JOIN, "from": 1}], [JOIN, JOIN], [{**JOIN, "after": 90}]])
def test_a_log_that_does_not_fit_the_players_is_refused(bad):
    with pytest.raises(ValueError):
        replay_game("party501", _cfg(bad), _rows(1, 1, 2, 3))


@pytest.mark.parametrize("late", [2, -1, "1", True and 1.0])
def test_a_game_needs_two_players_who_were_there_from_the_start(late):
    with pytest.raises(ValueError):
        _g(("ann", "bob", "dan"), joined=late)


# --- on the board ---------------------------------------------------------------------------------------
def _throw(cl, *what):
    for name in what:
        cl.ok("/throw", confirmed_mm=AT[name] if name in AT else MISS["confirmed_mm"])


def _rows_of(cl):
    return {g["run_id"].rsplit("-p", 1)[1]: g for g in cl.app.state.ctx.stats.active_games()}


def test_the_board_seats_them_and_a_restart_keeps_them(board):  # noqa: F811
    run_id = board.start()["run_id"]
    _throw(board, "T20", "T20", "T20")
    board.ok("/visit/new")
    out = board.ok("/game/join", player="dan")
    assert (out["joined"], out["start"], out["state"]["players"]) == ("dan", 501, ["ann", "bob", "cat", "dan"])
    assert out["state"]["current_player"] == "bob"
    board.ok("/game/skip")
    board.ok("/game/skip")
    _throw(board, "T20")
    rows = _rows_of(board)
    assert sorted(rows) == ["0", "1", "2", "3"] and rows["3"]["player"] == "dan"
    assert all(r["config"]["players"] == ["ann", "bob", "cat", "dan"] and r["config"]["joined"] == 1
               and [e.get("action") for e in r["config"]["skips"]] == ["join", None, None] for r in rows.values())
    _new, again = _again(board, run_id)
    assert (again["players"], again["current_player"]) == (["ann", "bob", "cat", "dan"], "dan")
    assert [p["score"] for p in again["per_player"]] == [321, 501, 501, 441]


def test_the_score_they_start_on_is_kept_with_the_game(board):  # noqa: F811
    board.start(start=301)
    for _ in range(3):
        _throw(board, "T20")
        board.ok("/visit/new")
    assert board.ok("/game/join", player="dan")["start"] == 241
    cfg = _rows_of(board)["3"]["config"]
    assert cfg["start"] == [301, 301, 301, 241] and "double_out" not in cfg


def test_the_game_does_not_count_for_their_statistics(board):  # noqa: F811
    board.start(catch_up=False)
    board.ok("/game/join", player="dan")
    stats = board.app.state.ctx.stats
    assert board.app.state.ctx.st.config["stats_off"] == [False, False, False, True]
    for _ in range(3):
        board.ok("/game/skip")
    game = board.app.state.ctx.st.game
    game.games[3].score = game.games[3].visit_start = 40
    posted = []
    sub = board.app.state.ctx.submitter
    if sub is not None:
        sub.submit_highscore = lambda row, *a, **k: posted.append(row)
    _throw(board, "D20")
    assert board.get("/status").json()["state"]["winner"] == "dan"
    mine = [g for g in stats.games() if g["player"] == "dan"]
    assert mine == [] or all(not g.get("tracked", 1) for g in mine)
    assert posted == []


@pytest.mark.parametrize("board", ["review"], indirect=True)
def test_somebody_can_join_with_darts_on_the_card(board):  # noqa: F811
    board.start()
    board.ok("/review/add", contact_mm=AT["T20"])
    out = board.ok("/game/join", player="dan")
    assert len(out["held"]) == 1 and out["preview_state"]["players"][3] == "dan"
    after = board.ok("/visit/new")
    assert after["state"]["current_player"] == "bob"
    assert [p["score"] for p in after["state"]["per_player"]] == [441, 501, 501, 501]


def test_undo_and_a_corrected_dart_keep_them(board):  # noqa: F811
    run_id = board.start()["run_id"]
    _throw(board, "T20")
    board.ok("/game/join", player="dan")
    out = board.ok("/correct", contact_mm=AT["D20"])
    assert out["state"]["players"][3] == "dan" and out["state"]["per_player"][0]["score"] == 461
    assert board.ok("/undo")["state"]["players"][3] == "dan"
    _throw(board, "T20", "T20")
    assert [len(log) for log in board.logs()] == [1, 1, 1, 1]
    _new, again = _again(board, run_id)
    assert again["players"][3] == "dan" and again["per_player"][0]["score"] == 381


def test_taking_a_pull_back_keeps_them(board):  # noqa: F811
    board.start()
    _throw(board, "T20", "T20", "T20")
    board.app.state.test_hooks["pipe"].do_takeout(_frames(), "test_pull", {"empty_change": 0})
    board.ok("/game/join", player="dan")
    out = board.ok("/visit/resume")
    assert out["state"]["players"] == ["ann", "bob", "cat", "dan"] and out["state"]["current_player"] == "ann"
    assert [len(log) for log in board.logs()] == [1, 1, 1, 1]
    assert board.ok("/visit/new")["state"]["current_player"] == "bob"


def test_who_can_not_join(board):  # noqa: F811
    board.ok("/game/join", want=409, player="dan")                   # no game
    board.start()
    assert "already" in board.ok("/game/join", want=409, player=" ANN ")["detail"]
    board.ok("/game/join", want=400, player="  ")
    board.ok("/game/join", want=422)
    board.post("/game/new", json={"mode": "x01", "config": {"players": ["ann", "bob"], "start": 501}})
    assert "nobody can join" in board.ok("/game/join", want=409, player="dan")["detail"]


def test_a_new_game_knows_nobody_who_joined_later(board):  # noqa: F811
    out = board.start(joined=1)
    assert out["state"]["players"] == ["ann", "bob", "cat"]
