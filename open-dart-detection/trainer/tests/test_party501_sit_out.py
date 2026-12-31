"""Party 501: take a skipped turn back, and leave the turn order for a while."""
from __future__ import annotations

import copy

import pytest

from trainer.game_resume import replay_game
from trainer.games.base import Throw
from trainer.games.registry import make_game


def _g(players=("ann", "bob", "cat"), **cfg):
    return make_game("party501", {"players": list(players), **cfg})


def _visit(g, *darts):
    """One visit and its pull. No darts named: three misses."""
    for dart in darts or [NOTHING] * 3:
        g.apply_throw(dart)
    g.new_visit()


D20 = Throw("D20", 20, "double")
NOTHING = Throw("MISS", None, "miss")


def _seat(g, name):
    return g.players.index(name)


def _out(g, name):
    return g.set_sitting_out(_seat(g, name), True)


def _back(g, name):
    return g.set_sitting_out(_seat(g, name), False)


def _same(a, b):
    assert (a.current_player, a._visits, a.sitting_out, a.skip_log, a.state()) \
        == (b.current_player, b._visits, b.sitting_out, b.skip_log, b.state())


# --- undo skip ---------------------------------------------------------------------------------
def test_a_skipped_turn_can_be_taken_back_until_the_next_dart():
    g = _g()
    assert g.state()["can_undo_skip"] is False
    before = copy.deepcopy(g)
    g.skip_turn()
    assert g.state()["can_undo_skip"] is True
    g.undo_skip()
    _same(g, before)
    g.skip_turn()
    g.apply_throw(NOTHING)
    assert g.state()["can_undo_skip"] is False
    with pytest.raises(ValueError, match="no skipped turn"):
        g.undo_skip()
    g.new_visit()                                   # bob has thrown: the skip is history
    assert g.state()["can_undo_skip"] is False


def test_several_skips_are_taken_back_one_by_one():
    g = _g()
    g.skip_turn()
    g.skip_turn()
    g.undo_skip()
    assert g.current_player == "bob"
    g.undo_skip()
    assert g.current_player == "ann" and g._visits == [0, 0, 0] and g.skip_log == []


def test_a_skip_that_ended_the_game_is_not_offered_back():
    g = _g(("ann", "bob"), catch_up=True)
    g.games[0].score = g.games[1].score = 40
    _visit(g, D20)
    g.skip_turn()
    assert g.is_over and g.state()["can_undo_skip"] is False


# --- sit out -----------------------------------------------------------------------------------
def test_whoever_sits_out_gets_no_turn_until_they_are_back():
    g = _g()
    assert g.state()["sitting_out"] == [] and g.state()["can_sit_out"] == [0, 1, 2]
    _out(g, "bob")
    assert g.state()["sitting_out"] == [1] and g.current_player == "ann"
    _visit(g)
    assert g.current_player == "cat"
    _visit(g)
    assert g.current_player == "ann"
    _back(g, "bob")
    _visit(g)
    assert g.current_player == "bob"


def test_sitting_out_on_your_own_turn_passes_it_on():
    g = _g()
    _out(g, "ann")
    assert g.current_player == "bob"


def test_a_missed_turn_counts_like_a_skipped_one():
    """Nobody gets ahead by leaving turns out."""
    away, skipped = _g(), _g()
    _out(away, "bob")
    for g in (away, skipped):
        for _ in range(2):
            _visit(g)
            if g is skipped:
                g.skip_turn()
            _visit(g)
    _back(away, "bob")
    assert away._visits == skipped._visits == [2, 2, 2]
    assert away.state()["counted"] == skipped.state()["counted"] == [6, 6, 6]


def test_back_at_once_gives_the_turn_back():
    """A slip of the finger must not cost a turn."""
    g = _g()
    before = copy.deepcopy(g)
    _out(g, "ann")
    _back(g, "ann")
    _same(g, before)


def test_the_last_one_in_play_cannot_leave():
    g = _g(("ann", "bob"))
    _out(g, "bob")
    assert g.state()["can_sit_out"] == [1], "bob can come back, ann has to stay"
    with pytest.raises(ValueError, match="cannot"):
        _out(g, "ann")
    _visit(g)
    assert g.current_player == "ann" and g._visits == [1, 1]


def test_who_waits_can_leave_while_somebody_throws():
    """People go for a drink during the others' visits, not in the seconds between two."""
    g = _g()
    g.apply_throw(NOTHING)
    assert g.state()["can_sit_out"] == [1, 2], "ann is throwing"
    with pytest.raises(ValueError, match="cannot"):
        _out(g, "ann")
    _out(g, "bob")
    assert g.current_player == "ann"
    g.new_visit()
    assert g.current_player == "cat" and g._visits == [1, 1, 0]


def test_coming_back_during_the_next_visit_does_not_take_the_turn_from_who_throws():
    g = _g()
    _out(g, "ann")
    g.apply_throw(NOTHING)      # bob
    _back(g, "ann")
    assert g.current_player == "bob" and g._visits == [1, 0, 0]


def test_darts_still_on_the_card_are_a_visit_too():
    """The board shows the darts of a visit before it books them."""
    g = _g()
    _out(g, "ann")
    assert g.can_sit_out(darts_down=True) == [0, 2]
    g.set_sitting_out(0, False, darts_down=True)
    assert g.current_player == "bob" and g._visits == [1, 0, 0]
    with pytest.raises(ValueError, match="cannot"):
        g.set_sitting_out(1, True, darts_down=True)


def test_a_change_that_would_end_the_game_waits_for_the_pull():
    g = _g(catch_up=True)
    g.games[0].score = g.games[2].score = 40
    _visit(g, D20)
    g.apply_throw(NOTHING)      # bob cannot win any more, cat can
    assert g.state()["can_sit_out"] == []
    g.new_visit()
    assert g.current_player == "cat" and not g.is_over


def test_nobody_leaves_after_the_end():
    g = _g(("ann", "bob"), catch_up=False)
    g.games[0].score = 40
    g.apply_throw(D20)
    assert g.is_over and g.state()["can_sit_out"] == []


@pytest.mark.parametrize("seat", [-1, 3, True, "1", None])
def test_only_a_seat_of_this_game_can_sit_out(seat):
    with pytest.raises(ValueError, match="cannot"):
        _g().set_sitting_out(seat, True)


def test_asking_for_what_already_is_changes_nothing():
    g = _g()
    _out(g, "bob")
    once = copy.deepcopy(g)
    _out(g, "bob")
    _back(g, "cat")
    _same(g, once)


# --- the end of the game -----------------------------------------------------------------------
def test_the_catch_up_round_does_not_wait_for_who_sits_out():
    g = _g(catch_up=True)
    g.games[0].score = g.games[1].score = 40       # cat cannot finish from 501
    _out(g, "bob")
    g.apply_throw(D20)
    assert g.is_over and g.state()["winner"] == "ann"


def test_leaving_can_end_the_game():
    g = _g(catch_up=True)
    g.games[0].score = g.games[1].score = 40
    _visit(g, D20)
    assert not g.is_over and g.current_player == "bob"
    _out(g, "bob")
    assert g.is_over and g.state()["winner"] == "ann"


def _ranks(g):
    return [(r["player"], r["rank"]) for r in g.standings()]


def test_the_places_are_played_out_without_who_sits_out():
    g = _g(("ann", "bob", "cat", "dan"), places=True)
    g.games[0].score = 40
    _out(g, "cat")
    _visit(g, D20)
    for _ in range(3):
        for name in ("bob", "dan"):
            assert not g.is_over and g.current_player == name
            _visit(g)
    assert g.is_over
    assert _ranks(g) == [("ann", 1), ("bob", 2), ("dan", 2), ("cat", 4)]


def test_with_one_player_left_there_is_no_place_to_play_for():
    g = _g(places=True)
    g.games[0].score = 40
    _out(g, "cat")
    g.apply_throw(D20)
    assert g.is_over
    assert _ranks(g) == [("ann", 1), ("bob", 2), ("cat", 3)]


def test_leaving_the_places_to_one_player_ends_the_game():
    g = _g(places=True)
    g.games[0].score = 40
    _visit(g, D20)
    assert not g.is_over and g.current_player == "bob"
    _out(g, "cat")
    assert g.is_over and _ranks(g) == [("ann", 1), ("bob", 2), ("cat", 3)]


def test_whoever_sits_out_ranks_behind_everybody_who_plays_on():
    g = _g(("ann", "bob", "cat", "dan", "eve"))
    g.games[1].score, g.games[2].score, g.games[4].score = 49, 100, 49
    _out(g, "bob")
    _out(g, "eve")
    assert _ranks(g) == [("cat", 1), ("ann", 2), ("dan", 2), ("bob", 4), ("eve", 4)]
    _back(g, "bob")
    assert _ranks(g)[0] == ("bob", 1)


def test_the_same_points_are_no_tie_with_who_sits_out():
    g = _g()
    _out(g, "ann")
    assert _ranks(g) == [("bob", 1), ("cat", 1), ("ann", 3)]


def test_coming_back_never_takes_a_decided_win_away():
    """The round was decided while dan was away, so it is over for dan too."""
    g = _g(("ann", "bob", "cat", "dan"), catch_up=True, places=True)
    g.games[0].score = g.games[3].score = 40
    _out(g, "dan")
    _visit(g, D20)
    _visit(g)                                       # bob and cat cannot finish from 501
    assert g.state()["winner"] == "ann" and g.current_player == "cat"
    _back(g, "dan")
    assert g.state()["winner"] == "ann"
    _visit(g)
    _visit(g, D20)
    assert g.decided_places() == [{"place": 1, "players": ["ann"]}, {"place": 2, "players": ["dan"]}]


# --- a restart ---------------------------------------------------------------------------------
def _replayed(g, throws, **cfg):
    return replay_game("party501", {"players": list(g.players), "skips": copy.deepcopy(g.skip_log), **cfg}, throws)


def _rows(*rounds):
    return [{"round_idx": n, "score": "MISS", "sector": None, "ring": "miss"} for n in rounds for _ in range(3)]


def test_a_restart_brings_back_who_sits_out_and_whose_turn_it_is():
    g = _g(("ann", "bob", "cat", "dan"))
    _out(g, "bob")
    _visit(g)                                       # ann
    g.skip_turn()                                   # cat
    _visit(g)                                       # dan
    _out(g, "ann")                                  # on their own turn: cat is up, past bob
    _back(g, "bob")
    _visit(g)                                       # cat
    _out(g, "cat")
    _same(_replayed(g, _rows(1, 2, 3)), g)


def test_a_restart_before_the_first_dart_brings_it_back_too():
    g = _g()
    _out(g, "ann")
    _out(g, "cat")
    _same(_replayed(g, []), g)


@pytest.mark.parametrize("bad", [{"seat": 9}, {"seat": "1"}, {"sitting": 1}, {"from": 2}, {"to": 0}, {"action": "nap"}])
def test_a_damaged_log_is_refused(bad):
    g = _g()
    _out(g, "ann")
    g.skip_log[0].update(bad)
    with pytest.raises(ValueError):
        _replayed(g, [])


# --- on the board ------------------------------------------------------------------------------
def _frames():
    import numpy as np
    return {i: np.zeros((720, 1280, 3), np.uint8) for i in range(3)}


@pytest.fixture
def board(mk_client, request):
    """A board for a game of three. `start()` starts it, `ok(path, **body)` answers with its view.
    With the parameter "review" the darts of a visit wait on the card until the pull."""
    from trainer.tests.conftest import StubMonitor
    review = {"monitor": StubMonitor(), "batch_review": True}
    cl = mk_client(_frames, **(review if getattr(request, "param", "") == "review" else {}))
    events: list[tuple[str, dict]] = []

    def start(**cfg):
        r = cl.post("/game/new", json={"mode": "party501", "player": "ann",
                                       "config": {"players": ["ann", "bob", "cat"], **cfg}})
        assert r.status_code == 200, r.text
        pipe = cl.app.state.test_hooks["pipe"]
        real = pipe.pub
        pipe.pub = lambda kind, **kw: (events.append((kind, kw)), real(kind, **kw))[1]
        return r.json()

    def post(path, want=200, **body):
        r = cl.post(path, json=body)
        assert r.status_code == want, r.text
        return r.json()

    cl.start, cl.ok, cl.events = start, post, events
    cl.logs = lambda: [(row.get("config") or {}).get("skips") for row in cl.app.state.ctx.stats.active_games()
                       if row.get("mode") == "party501"]
    return cl


MISS = {"confirmed_mm": {"x": 0.0, "y": 190.0}}


def _again(cl, run_id):
    """The board after a restart, with the game resumed."""
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    new = TestClient(create_app(str(cl.app.state.ctx.out_dir), capture_fn=_frames, ts_fn=lambda: "1"))
    r = new.post("/game/resume", json={"run_id": run_id})
    assert r.status_code == 200, r.text
    return new, r.json()["state"]


def test_the_board_takes_a_skip_back_and_remembers_it(board):
    board.start()
    board.ok("/game/skip")
    out = board.ok("/game/skip/undo")
    assert out["restored"] == "ann" and out["state"]["current_player"] == "ann"
    assert out["state"]["can_undo_skip"] is False
    assert board.logs() == [[], [], []]
    board.ok("/game/skip/undo", want=409)


def test_the_board_lets_a_player_sit_out_and_come_back(board):
    run_id = board.start()["run_id"]
    out = board.ok("/game/sit-out", seat=0, sitting=True)
    assert out["state"]["current_player"] == "bob" and out["state"]["sitting_out"] == [0]
    assert all(log and log[0]["action"] == "sit_out" for log in board.logs())
    _new, again = _again(board, run_id)
    assert (again["current_player"], again["sitting_out"]) == ("bob", [0])
    back = board.ok("/game/sit-out", seat=0, sitting=False)
    assert back["state"]["current_player"] == "ann" and back["state"]["sitting_out"] == []


def test_the_turn_is_called_only_when_it_moves(board):
    board.start()
    board.ok("/game/sit-out", seat=1, sitting=True)
    assert [k for k, _ in board.events if k == "turn"] == []
    board.ok("/game/sit-out", seat=0, sitting=True)
    assert [kw["player"] for k, kw in board.events if k == "turn"] == ["cat"]


def test_a_skip_cannot_be_taken_back_while_a_dart_is_in_the_visit(board):
    board.start()
    board.ok("/game/skip")
    board.ok("/throw", **MISS)
    assert "pull or confirm" in board.ok("/game/skip/undo", want=409)["detail"]


@pytest.mark.parametrize("board, path, body", [
    ("booked at once", "/throw", MISS),
    ("review", "/review/add", {"contact_mm": {"x": 0.0, "y": 190.0}})], indirect=["board"])
def test_the_board_lets_who_waits_leave_while_somebody_throws(board, path, body):
    """The same with a dart that is booked and with one still on the card."""
    run_id = board.start()["run_id"]
    board.ok(path, **body)
    seen = board.get("/status").json()
    assert (seen.get("preview_state") or seen["state"])["can_sit_out"] == [1, 2]
    board.ok("/game/sit-out", want=409, seat=0, sitting=True)
    out = board.ok("/game/sit-out", seat=1, sitting=True)
    assert (out.get("preview_state") or out["state"])["sitting_out"] == [1]
    assert out["state"]["current_player"] == "ann"
    if path == "/review/add":
        assert len(out["held"]) == 1, "the dart is still on the card"
    after = board.ok("/visit/new")
    assert after["state"]["current_player"] == "cat"
    _new, again = _again(board, run_id)
    assert (again["current_player"], again["sitting_out"]) == ("cat", [1]), "ann has pulled"


def test_the_board_refuses_both_without_a_game_or_in_another_one(mk_client):
    cl = mk_client(_frames)
    asks = [("/game/skip/undo", {}), ("/game/sit-out", {"seat": 1, "sitting": True})]
    assert [cl.post(p, json=b).status_code for p, b in asks] == [409, 409]
    cl.post("/game/new", json={"mode": "x01", "config": {"players": ["ann", "bob"], "start": 501}})
    assert [cl.post(p, json=b).status_code for p, b in asks] == [409, 409]


@pytest.mark.parametrize("body", [{"seat": 7, "sitting": True}, {"seat": 1}, {"seat": "x", "sitting": True}])
def test_the_board_refuses_a_seat_that_is_not_there(board, body):
    board.start()
    assert board.post("/game/sit-out", json=body).status_code in (409, 422)


def test_leaving_as_the_last_one_who_could_catch_up_ends_the_game(board):
    board.start(catch_up=True)
    game = board.app.state.ctx.st.game
    game.games[0].score = game.games[1].score = 40
    board.ok("/throw", confirmed_mm={"x": 0.0, "y": 166.0})         # D20
    assert game.games[0].is_over
    board.ok("/visit/new")
    out = board.ok("/game/sit-out", seat=1, sitting=True)
    assert out["state"]["is_over"] is True and out["state"]["winner"] == "ann"
    assert [k for k, _ in board.events if k == "game_over"] == ["game_over"]
    assert not board.logs(), "the game is closed in the statistics"


# --- a dart that is taken back -----------------------------------------------------------------
@pytest.mark.parametrize("board", ["review"], indirect=True)
@pytest.mark.parametrize("teams", [False, True])
def test_a_reverted_pull_does_not_bring_back_who_sits_out(board, teams):
    names = ["ann", "bob", "cat", "dan", "eve", "fay"]
    board.start(**({"players": names, "teams": [names[:2], names[2:4], names[4:]]} if teams else {}))
    for _ in range(3):
        board.ok("/review/add", contact_mm={"x": 0.0, "y": 135.0})
    board.app.state.test_hooks["pipe"].do_takeout(_frames(), "pull", {"empty_change": 0})
    assert board.ok("/game/sit-out", seat=1, sitting=True)["state"]["sitting_out"] == [1]
    up = board.app.state.ctx.st.game.current_player
    board.ok("/visit/resume")
    game = board.app.state.ctx.st.game
    assert game.state()["sitting_out"] == [1] and game.current_player == "ann"
    assert board.ok("/visit/new")["state"]["sitting_out"] == [1]
    assert board.app.state.ctx.st.game.current_player == up, "bob is passed over"
    assert board.logs()[0] == board.app.state.ctx.st.game.skip_log


@pytest.mark.parametrize("path, body", [("/undo", {}), ("/correct", {"contact_mm": {"x": 0.0, "y": 135.0}})])
def test_a_dart_taken_back_does_not_either(board, path, body):
    run_id = board.start()["run_id"]
    board.ok("/throw", **MISS)
    board.ok("/game/sit-out", seat=1, sitting=True)
    assert board.ok(path, **body)["state"]["sitting_out"] == [1]
    _new, again = _again(board, run_id)
    assert (again["current_player"], again["sitting_out"]) == ("ann", [1])
    assert board.ok("/visit/new")["state"]["current_player"] == "cat"


def test_who_came_back_stays_in_when_a_dart_is_taken_back():
    g = _g()
    _out(g, "bob")
    before = copy.deepcopy(g)
    g.apply_throw(D20)
    g.set_sitting_out(1, False)
    assert before.keep_table(g) is True and before.keep_table(g) is False
    assert before.sitting_out == set() and before.current_player == "ann"
