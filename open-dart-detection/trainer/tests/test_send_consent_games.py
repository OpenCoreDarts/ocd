"""What a player answered is fixed when a game starts, for every kind of game: a yes counts from the
next game on, and a no holds to the end of the running one, whatever is answered after it."""
from __future__ import annotations

import time

import pytest

from trainer import identity, rig_key, send_consent, sign_run
from trainer.games.registry import make_game
from trainer.tests import test_send_consent
from trainer.tests.test_global_consent import _show
from trainer.tests.test_send_consent import Board, _mm
from trainer.tests.test_send_consent_queue import _yes
from trainer.tests.test_send_consent_teams import LINE_UP, _finish_301, _start

clock = test_send_consent.clock

pytestmark = [pytest.mark.asks_players,
              pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")]


@pytest.fixture
def board(tmp_path):
    rig_key.load_or_create(str(tmp_path))
    return Board(tmp_path)


def _darts(board: Board) -> list[dict]:
    return [t for t in board.sent("submit_throw") if "score" in t]


def _scores(board: Board) -> list[dict]:
    return [row for row in board.sent("post_highscore") if row["game_mode"] == "x01_301"]


def _marks(board: Board) -> list[object]:
    return [t["context"].get("noglobal") for t in _darts(board)]


# --- the visit that is still open -------------------------------------------------------------------

def test_a_no_and_a_yes_before_the_pull_send_nothing_of_this_game(board):
    _yes(board, "Annika")
    board.game("Annika")
    board.throw("T20")
    board.says("Annika", False)
    board.says("Annika", True)
    board.throw("T20", "T20")
    board.pull()
    board.settle()
    assert board.sent("submit_throw") == []


def test_a_no_to_global_marks_the_darts_of_the_open_visit_too(board):
    _yes(board, "Annika")
    board.game("Annika")
    board.throw("T20")
    _show(board, "Annika", False)
    board.throw("T20", "T20")
    board.pull()
    board.settle()
    assert _marks(board) == [True, True, True]


@pytest.mark.parametrize("sent_between", [False, True])
def test_a_no_and_a_yes_to_global_keep_this_game_off_it(board, sent_between):
    _yes(board, "Annika")
    board.game("Annika")
    board.throw("T20")
    _show(board, "Annika", False)
    if sent_between:
        board.settle()
    _show(board, "Annika", True)
    board.throw("T20", "T20")
    board.pull()
    board.throw("T20", "T7", "D20")
    board.settle()
    board.post("/correct", contact_mm=_mm("D16"))          # sent already: the change is sent again
    board.settle()
    assert len(_marks(board)) == 7 and set(_marks(board)) == {True}
    (row,) = _scores(board)
    assert "noglobal" in row["tags"] and send_consent.GLOBAL_KEY not in row["game_config"]


def test_a_yes_to_global_counts_from_the_next_game(board):
    _yes(board, "Annika")
    _show(board, "Annika", False)
    board.game("Annika")
    _show(board, "Annika", True)
    board.leg_301()
    board.game("Annika")
    board.leg_301()
    board.settle()
    marked = ["noglobal" in row["tags"] for row in _scores(board)]
    assert marked == [True, False] and _marks(board) == [True] * 6 + [None] * 6


# --- a match that is put on the board, not started there --------------------------------------------

def _online(board: Board, *players: str, run_id: str = "online-m1", fresh: bool = True) -> None:
    pipe = board.http.app.state.test_hooks["pipe"]
    cfg = {"players": list(players), "legs": 1, "legs_to_win": 1, "start": 301, "double_out": True}
    pipe.resume_board(make_game("match501", cfg), run_id, player=players[0], config=cfg, fresh=fresh)
    pipe.open_external_run(run_id, "match501", cfg, players[0])


def _visit(board: Board) -> None:
    board.throw("T20", "T20", "T20")
    board.pull()


def test_a_yes_during_an_online_match_counts_from_the_next_one(board):
    board.add("Annika")
    _online(board, "Annika")
    board.says("Annika", True)
    _visit(board)
    board.settle()
    assert board.sent("submit_throw") == []
    board.post("/game/abandon")
    _online(board, "Annika", run_id="online-m2")
    _visit(board)
    board.settle()
    assert len(_darts(board)) == 3


@pytest.mark.parametrize("said", ["yes", "no, yes"])
def test_an_online_match_joined_again_after_a_restart_keeps_what_was_answered(board, tmp_path, said):
    if said == "no, yes":
        _yes(board, "Annika")
    else:
        board.add("Annika")
    _online(board, "Annika")
    if said == "no, yes":
        board.says("Annika", False)
    again = Board(tmp_path)
    again.says("Annika", True)
    _online(again, "Annika", fresh=False)
    _visit(again)
    again.settle()
    assert again.sent("submit_throw") == []


def test_a_yes_before_an_online_match_sends_it_after_a_restart_too(board, tmp_path):
    _yes(board, "Annika")
    _online(board, "Annika")
    again = Board(tmp_path)
    _online(again, "Annika", fresh=False)
    _visit(again)
    again.settle()
    assert len(_darts(again)) == 3


@pytest.mark.parametrize("answers", ["after the start", "off and on"])
def test_a_tournament_match_resumed_after_a_restart_keeps_what_was_answered(board, tmp_path, answers):
    tid = board.post("/tournament/new", name="Cup", format="single_elim", legs_to_win=1)["tournament_id"]
    for name in ("Annika", "Bob"):
        board.post("/tournament/%s/entrant" % tid, name=name)
    if answers == "off and on":
        _yes(board, "Annika", "Bob")
    board.post("/tournament/%s/draw" % tid)
    board.post("/tournament/%s/match/start" % tid)
    again = Board(tmp_path)
    for name in ("Annika", "Bob"):
        if answers == "off and on":
            again.says(name, False)
        again.says(name, True)
    again.post("/tournament/%s/match/resume" % tid)
    _visit(again)
    _visit(again)
    again.settle()
    assert again.sent("submit_throw") == []


# --- what an older version left in the queue ---------------------------------------------------------

def _unmarked(board: Board) -> None:
    for path in board.sub.outbox.pending():
        board.sub.outbox.change(path, lambda job: {k: v for k, v in job.items() if k != "asked"})


def test_a_yes_does_not_send_what_was_queued_before_it(board):
    board.add("Annika")
    npub = board.npub("Annika")
    board.sub.outbox.enqueue("highscore", {"player": "Annika", "player_npub": npub, "metric": 1.0, "tags": [],
                                           "run_id": "r-1", "game_mode": "x01_301", "game_config": {}})
    time.sleep(0.01)
    board.says("Annika", True)
    board.settle()
    assert board.sent("post_highscore") == []


def test_what_was_queued_after_a_yes_still_goes(board):
    _yes(board, "Annika")
    time.sleep(0.01)
    board.game("Annika")
    board.leg_301()
    sign_run.wait()
    _unmarked(board)
    board.settle()
    assert len(_darts(board)) == 6 and len(_scores(board)) == 1


def test_a_second_yes_changes_nothing(board):
    _yes(board, "Annika")
    first = board.ctx.roster.sharing("Annika")["ts"]
    time.sleep(0.01)
    board.game("Annika")
    board.says("Annika", True)
    assert board.ctx.roster.sharing("Annika")["ts"] == first
    board.leg_301()
    board.settle()
    assert len(_darts(board)) == 6


# --- a name taken off the list after a yes ------------------------------------------------------------

def test_the_signed_result_still_goes_when_a_player_is_taken_off_the_list(board):
    _yes(board, *LINE_UP)
    _start(board)
    _finish_301(board)
    sign_run.wait()
    board.post("/roster/remove", player="Annika")
    board.settle()
    assert len(board.sent("post_result")) == 1


def test_the_signed_result_stays_after_a_no(board):
    _yes(board, *LINE_UP)
    _start(board)
    _finish_301(board)
    sign_run.wait()
    board.says("Annika", False)
    board.settle()
    assert board.sent("post_result") == []


# --- a name of this board in the server's lists ------------------------------------------------------

@pytest.mark.parametrize("name", ["Annika", "Al"])
def test_the_photo_list_of_everyone_is_not_asked_about_a_player_taken_off_the_list(board, name):
    asked: list[dict] = []
    board.central.get_big_visits = lambda **k: asked.append(k) or []
    if name == "Annika":
        board.add(name)
    board.game(name)
    _visit(board)
    board.post("/game/abandon")
    if name == "Annika":
        board.post("/roster/remove", player=name)
    board.http.get("/leaderboard/180s/visits", params={"scope": "global", "player": name})
    assert asked == []
