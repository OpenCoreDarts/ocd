"""A player's name and scores are on the Global board, and on the ranking, only after that player
said yes to it. Saying yes to sending the games is not enough."""
from __future__ import annotations

import json
import time

import pytest

from trainer import identity, rig_key, send_consent
from trainer.central_client import NullCentral
from trainer.roster import Roster
from trainer.tests import test_send_consent
from trainer.tests.test_pass_ends import _guest
from trainer.tests.test_send_consent import Board

clock = test_send_consent.clock

pytestmark = [pytest.mark.asks_players,
              pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")]


@pytest.fixture
def board(tmp_path):
    rig_key.load_or_create(str(tmp_path))
    return Board(tmp_path)


def _show(board: Board, name: str, on: bool) -> dict:
    return board.post("/roster/global", player=name, show=on)


def _cat(board: Board, consent: bool = True) -> None:
    """Cat plays on a phone pass; with `consent` it lets this board record and send Cat's games."""
    _guest(board.http, name="Cat", seed="cat", consent=consent)


def _ranked(board: Board, *players: str, want: int = 200) -> dict:
    return board.post("/game/new", want=want, mode="match501", player=players[0],
                      config={"players": list(players), "legs": 2, "ranked": True})


def _bob_wins(board: Board) -> None:
    """First to two legs: Bob takes nine darts for each, whoever throws first."""
    for _ in range(2):
        for visit in (("T20", "T20", "T20"), ("T20", "T20", "T20"), ("T20", "T19", "D12")):
            while board.ctx.st.game.current_player.lower() != "bob":
                board.throw("S1", "S1", "S1")
                board.pull()
            board.throw(*visit)
            board.pull()
    assert board.ctx.st.game.is_over


# --- the lists everyone sees ----------------------------------------------------------------------

@pytest.mark.parametrize("said", [None, False])
def test_a_player_who_did_not_say_yes_to_global_is_sent_but_marked(board, said):
    board.add("Annika")
    board.says("Annika", True)
    if said is not None:
        _show(board, "Annika", said)
    board.game("Annika")
    board.leg_301()
    board.settle()
    rows = board.sent("post_highscore")
    assert rows and all("noglobal" in r["tags"] for r in rows)
    darts = [t for t in board.sent("submit_throw") if "score" in t]
    assert darts and all(t["context"]["noglobal"] is True for t in darts)


def test_after_a_yes_the_next_game_carries_no_mark(board):
    board.add("Annika")
    board.says("Annika", True)
    _show(board, "Annika", True)
    board.game("Annika")
    board.leg_301()
    board.settle()
    rows = board.sent("post_highscore")
    assert rows and not any("noglobal" in r["tags"] for r in rows)
    assert not any("noglobal" in t["context"] for t in board.sent("submit_throw") if "score" in t)


def test_one_players_yes_is_not_the_others(board):
    board.add("Annika", "Bob")
    for name in ("Annika", "Bob"):
        board.says(name, True)
    _show(board, "Bob", True)
    board.game("Bob", "Annika")
    board.leg_301(["T20", "T20", "T20"])
    board.settle()
    marked = {t["player_id"].lower(): "noglobal" in t["context"]
              for t in board.sent("submit_throw") if "score" in t}
    assert marked == {"bob": False, "annika": True}


def test_a_no_counts_at_once(board):
    board.add("Annika")
    board.says("Annika", True)
    _show(board, "Annika", True)
    board.game("Annika")
    _show(board, "Annika", False)
    board.leg_301()
    board.settle()
    rows = board.sent("post_highscore")
    assert rows and all("noglobal" in r["tags"] for r in rows)


# --- whose answer it is ---------------------------------------------------------------------------

def test_the_answer_is_kept_with_its_time_the_id_and_the_question(board):
    board.add("Annika")
    before = time.time()
    _show(board, "Annika", True)
    rec = Roster(board.out).global_answer("annika")
    assert rec is not None
    assert rec["ok"] is True and rec["npub"] == board.npub("Annika")
    assert rec["v"] == send_consent.GLOBAL_WORDING and before <= rec["ts"] <= time.time()


def test_someone_else_under_the_same_name_is_asked_again(board):
    board.add("Annika")
    board.says("Annika", True)
    _show(board, "Annika", True)
    board.ctx.roster.set_global("Annika", True, npub="npub1someoneelse", wording=1, ts=1.0)
    assert board.row("Annika")["global"] == "ask"
    assert send_consent.on_global(board.ctx, "Annika") is False


def test_a_switch_turned_off_before_the_question_existed_is_a_no(tmp_path):
    (tmp_path / "players.json").write_text(json.dumps(
        [{"name": "annika", "npub": None, "last_seen": 1.0, "no_global": True}]))
    board = Board(tmp_path)
    board.add("Annika")
    board.says("Annika", True)
    assert board.row("Annika")["global"] == "no"
    board.post("/game/new", mode="x01", player="Annika", can_ask=True, config={"start": 301})


def test_a_switch_that_was_never_touched_is_not_a_yes(tmp_path):
    (tmp_path / "players.json").write_text(json.dumps([{"name": "annika", "npub": None, "last_seen": 1.0}]))
    board = Board(tmp_path)
    board.add("Annika")
    board.says("Annika", True)
    assert board.row("Annika")["global"] == "ask"
    assert send_consent.on_global(board.ctx, "Annika") is False


def test_the_result_names_who_never_answered_about_global(board):
    """An online match starts without the question, so its result carries it."""
    board.add("Annika", "Bob")
    board.says("Annika", True)
    board.says("Bob", True)
    _show(board, "Bob", False)
    run = board.game("Annika", "Bob")
    board.leg_301(["T20"])
    got = board.http.get("/stats/run/%s" % run).json()
    assert got["unanswered_global"] == ["Annika"] and "unanswered" not in got
    assert got["sending"] == send_consent.terms(board.ctx)["sending"]
    _show(board, "Annika", True)
    assert "unanswered_global" not in board.http.get("/stats/run/%s" % run).json()


def test_a_name_that_needs_its_player_id_gets_no_yes(board):
    _cat(board)
    npub = board.npub("Cat")
    board.post("/guest/end", grant_id=board.ctx.roster.guest_row("Cat")["grant_id"])
    assert board.ctx.player_state("Cat") == "closed"
    got = board.post("/roster/global", want=409, player="Cat", show=True)
    assert got["code"] == "name_bound"
    assert npub not in json.dumps(got)


# --- what the screens are told --------------------------------------------------------------------

def test_the_lists_say_who_is_on_global(board):
    board.add("Annika", "Bob", "Cat")
    for name in ("Annika", "Bob", "Cat"):
        board.says(name, True)
    _show(board, "Bob", True)
    _show(board, "Cat", False)
    assert [board.row(n)["global"] for n in ("Annika", "Bob", "Cat")] == ["ask", "yes", "no"]
    # a page from before the question reads this flag: it shows Global off for all but a yes
    assert [board.row(n).get("no_global", False) for n in ("Annika", "Bob", "Cat")] == [True, False, True]
    status = board.http.get("/identity/status", params={"player": "Annika"}).json()
    assert status["global"] == "ask" and status["settings"]["no_global"] is True


def test_the_stored_answer_is_not_on_the_players_list(board):
    board.add("Annika")
    board.says("Annika", True)
    _show(board, "Annika", True)
    text = json.dumps(board.http.get("/roster").json())
    assert '"global": "yes"' in text and '"ts"' not in text


def test_a_board_without_a_server_has_no_global_question(tmp_path):
    board = Board(tmp_path, sub=NullCentral())
    board.add("Annika")
    assert "global" not in board.row("Annika")
    board.post("/game/new", mode="x01", player="Annika", can_ask=True, config={"start": 301})


# --- the board asks -------------------------------------------------------------------------------

def _ask(board: Board, *players: str) -> dict:
    return board.post("/game/new", want=409, mode="x01", player=players[0], can_ask=True,
                      config={"players": list(players), "start": 301})


def test_a_start_asks_about_global_once_after_the_yes_to_sending(board):
    board.add("Annika")
    got = _ask(board, "Annika")
    assert (got["players"], got["global"]) == (["Annika"], [])
    board.says("Annika", True)
    got = _ask(board, "Annika")
    assert got["code"] == "needs_answer" and (got["players"], got["global"]) == ([], ["Annika"])
    assert "Global" in got["detail"]
    assert board.ctx.st.game is None
    _show(board, "Annika", False)
    board.post("/game/new", mode="x01", player="Annika", can_ask=True, config={"start": 301})


def test_a_player_whose_games_stay_here_is_not_asked_about_global(board):
    board.add("Annika")
    board.says("Annika", False)
    board.post("/game/new", mode="x01", player="Annika", can_ask=True, config={"start": 301})


def test_a_caller_that_cannot_ask_starts_and_the_game_stays_off_global(board):
    board.add("Annika")
    board.says("Annika", True)
    board.game("Annika")
    board.leg_301()
    board.settle()
    assert all("noglobal" in r["tags"] for r in board.sent("post_highscore"))


# --- ranked: the ranking is a list everyone sees --------------------------------------------------

def test_a_ranked_match_needs_both_players_on_global(board):
    board.add("Annika", "Bob")
    for name in ("Annika", "Bob"):
        board.says(name, True)
    _show(board, "Bob", True)
    _show(board, "Annika", False)
    got = _ranked(board, "Bob", "Annika", want=400)
    assert "Annika" in got["detail"] and "Global" in got["detail"] and "Bob" not in got["detail"]
    _show(board, "Annika", True)
    _ranked(board, "Bob", "Annika")
    assert board.ctx.st.config["ranked"] is True


def test_a_ranked_match_is_sent_after_two_yeses(board):
    board.add("Annika", "Bob")
    for name in ("Annika", "Bob"):
        board.says(name, True)
        _show(board, name, True)
    _ranked(board, "Bob", "Annika")
    _bob_wins(board)
    board.settle()
    (elo,) = board.sent("post_elo")
    assert (elo["winner"], elo["loser"]) == ("Bob", "Annika")


def test_a_no_during_a_ranked_match_keeps_it_off_the_ranking(board):
    board.add("Annika", "Bob")
    for name in ("Annika", "Bob"):
        board.says(name, True)
        _show(board, name, True)
    _ranked(board, "Bob", "Annika")
    _show(board, "Annika", False)
    _bob_wins(board)
    board.settle()
    assert board.sent("post_elo") == []


def test_a_tournament_plays_on_without_the_ranking(board):
    tid = board.post("/tournament/new", name="Cup", format="single_elim", legs_to_win=2,
                     ranked=True)["tournament_id"]
    for name in ("Annika", "Bob"):
        board.post("/tournament/%s/entrant" % tid, name=name)
        board.says(name, True)
    _show(board, "Bob", True)
    board.post("/tournament/%s/draw" % tid)
    board.post("/tournament/%s/match/start" % tid)
    assert board.ctx.st.config["ranked"] is False
    assert board.ctx.st.game.ranked is False


# --- a player with a phone pass -------------------------------------------------------------------

def test_a_phone_pass_that_lets_the_board_send_does_not_answer_for_global(board):
    _cat(board)
    assert board.row("Cat")["sharing"] == "yes" and board.row("Cat")["global"] == "ask"
    got = _ask(board, "Cat")
    assert (got["players"], got["global"]) == ([], ["Cat"])
    board.game("Cat")
    board.leg_301()
    board.settle()
    rows = board.sent("post_highscore")
    assert rows and all("noglobal" in r["tags"] for r in rows)


def test_after_a_yes_a_phone_pass_player_is_on_global(board):
    _cat(board)
    _show(board, "Cat", True)
    board.game("Cat")
    board.leg_301()
    board.settle()
    rows = board.sent("post_highscore")
    assert rows and not any("noglobal" in r["tags"] for r in rows)


def test_a_pass_that_can_not_reach_global_is_not_asked(board):
    _cat(board, consent=False)
    board.says("Cat", True)
    assert board.row("Cat")["global"] == "pass"
    board.post("/game/new", mode="x01", player="Cat", can_ask=True, config={"start": 301})
