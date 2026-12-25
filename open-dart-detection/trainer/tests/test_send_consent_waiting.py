"""A no reaches everything that waits: a report with the name in it, a signed result that waits by
itself, and a match without Player IDs."""
from __future__ import annotations

import dataclasses
import json
import time

import pytest

from trainer import identity, rig_key, send_consent, sign_run
from trainer.tests import test_send_consent
from trainer.tests.test_pass_ends import _guest
from trainer.tests.test_send_consent import Board
from trainer.tests.test_send_consent_after_the_game import _key, _listed, _no_then_a_newer_pass, _team_game
from trainer.tests.test_send_consent_queue import _yes
from trainer.tests.test_send_consent_teams import LINE_UP

clock = test_send_consent.clock

pytestmark = [pytest.mark.asks_players,
              pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")]


@pytest.fixture
def board(tmp_path):
    rig_key.load_or_create(str(tmp_path))
    return Board(tmp_path)


# --- a report ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("gone", [False, True])
def test_a_report_written_before_a_no_stays_without_the_name_after_a_yes(board, gone):
    _yes(board, "Annika")
    npub = board.npub("Annika")
    board.post("/feedback", text="scored wrong", player="Annika",
               client={"players": ["Annika"], "npub": npub})
    board.says("Annika", False)
    if gone:
        board.post("/roster/remove", player="Annika")
        board.add("Annika")
    board.says("Annika", True)
    board.settle()
    (report,) = board.sent("post_feedback")
    assert report["text"] == "scored wrong"
    text = json.dumps(report).lower()
    assert "annika" not in text and npub not in text


# --- a signed result -------------------------------------------------------------------------------------

@pytest.mark.parametrize("forget", [False, True])
def test_a_player_who_left_can_stop_a_result_that_waits_by_itself(board, forget):
    _team_game(board)
    waiting = {board.sub.outbox.load(p)["kind"] for p in board.sub.outbox.pending()}
    assert "run_result" in waiting and not waiting & {"throw", "highscore"}
    key = _key(board, "Annika")
    if forget:
        board.post("/identity/forget", player="Annika")
    board.post("/roster/remove", player="Annika")
    assert _listed(board)[1] == ["Annika"]
    if forget:
        status = board.http.get("/identity/status", params={"player": "Annika"}).json()
        assert status["still_sends"] is True
    board.says("Annika", False)
    assert _listed(board)[1] == []
    board.central.caps = {"rig_key", "delegation"}
    board.settle()
    assert board.sent("post_result") == []
    assert key not in json.dumps(board.central.posts, default=str)


def test_nobody_is_offered_a_stop_while_they_are_on_the_list(board):
    _team_game(board)
    assert _listed(board)[1] == []
    assert {n.lower() for n in LINE_UP} <= _listed(board)[0]
    sign_run.wait()


def test_a_waiting_result_says_which_player_id_each_name_is(board):
    """Without it, a player here would be offered a stop for somebody elsewhere who has their name."""
    _team_game(board)
    assert dict(board.sub.waiting_names()) == {n: board.npub(n) for n in LINE_UP}


def test_a_player_of_another_board_is_not_offered_a_stop_here(board):
    _yes(board, "Annika")
    board.sub.outbox.enqueue("elo", {"winner": "Annika", "winner_npub": board.npub("Annika"),
                                     "loser": "Zoe", "loser_npub": "npub1elsewhere", "run_id": "r-1"},
                             asked=board.sub.asked_for())
    assert _listed(board)[1] == []


@pytest.mark.parametrize("fields", [{}, {"winner_npub": "", "loser_npub": ""}])
def test_a_waiting_match_without_player_ids_can_be_stopped(board, fields):
    _yes(board, "Annika")
    board.sub.outbox.enqueue("elo", {"winner": "Annika", "loser": "Zoe", "run_id": "r-1", **fields},
                             asked=board.sub.asked_for())
    board.post("/roster/remove", player="Annika")
    assert _listed(board)[1] == ["Annika"]
    board.says("Annika", False)
    assert _listed(board)[1] == []
    board.settle()
    assert board.sent("post_elo") == []


def test_a_side_named_in_an_older_result_counts_a_no_during_the_game(board):
    """An older version signed the sides of a team game by name only."""
    _team_game(board)
    (gid,) = {board.sub.outbox.load(p)["payload"]["gid"] for p in board.sub.outbox.pending()
              if board.sub.outbox.load(p)["kind"] == "run_result"}
    older = {"content": json.dumps({"gid": gid, "pl": [], "mp": {"teams": [["Annika"], ["Bob"]]}})}
    job = {"kind": "run_result", "asked": board.sub.asked_for()}
    assert board.sub._names_refused(older, job) is False
    board.says("Annika", False)
    board.says("Annika", True)
    assert board.sub._names_refused(older, job) is True


# --- a phone pass ----------------------------------------------------------------------------------------

def test_a_pass_taken_after_the_game_began_does_not_cover_it(board):
    """The phone's clock is behind: the pass says it is older than the game."""
    began = time.time() - 50
    _guest(board.http, name="Cat", seed="cat", consent=True, now=int(began) - 50)
    npub = board.npub("Cat")
    board.says("Cat", True)
    assert send_consent.said_no(board.ctx, npub, began) is True


def test_a_pass_that_was_set_aside_takes_no_no_back(board):
    _no_then_a_newer_pass(board)
    npub = board.npub("Cat")
    assert send_consent.said_no(board.ctx, npub) is False
    kept = board.ctx.guests._guests
    kept.update({k: dataclasses.replace(g, aside="other_board") for k, g in kept.items()})
    assert send_consent.said_no(board.ctx, npub) is True
