"""Two against two: a dart, a score and a signed result carry the whole line-up, so a player who did
not say yes has to be a seat without a name in the messages of the other three."""
from __future__ import annotations

import json
import random

import pytest

from trainer import identity, rig_key
from trainer.tests import test_send_consent
from trainer.tests.test_send_consent import Board, _mm, assert_nothing_of

clock = test_send_consent.clock

pytestmark = [pytest.mark.asks_players,
              pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")]

LINE_UP = ["Bob", "Annika", "Max", "Sam"]          # as they throw: Bob and Max against Annika and Sam
TEAMS = [["Bob", "Max"], ["Annika", "Sam"]]
BEDS = ["T20", "T19", "T18", "T17", "T16", "T15", "S20", "S5", "D20", "D16", "S1", "S12", "25"]


@pytest.fixture
def board(tmp_path):
    rig_key.load_or_create(str(tmp_path))
    b = Board(tmp_path)
    b.add(*LINE_UP)
    for name in LINE_UP:
        b.says(name, name != "Annika")
    return b


def _start(board: Board, mode: str = "x01", **cfg) -> str:
    return board.game(*LINE_UP, mode=mode, teams=TEAMS, **cfg)


def _finish_301(board: Board, pull: bool = True) -> None:
    """Bob and Max take 301 out together; the other two throw single ones."""
    for visit in (["T20"] * 3, ["S1"] * 3):
        board.throw(*visit)
        board.pull()
    board.throw("T20", "T7", "D20")
    assert board.ctx.st.game.is_over
    if pull:
        board.pull()


def _darts(board: Board) -> list[dict]:
    return [t for t in board.sent("submit_throw") if (t.get("context") or {}).get("teams")]


@pytest.mark.parametrize("mode", ["x01", "cricket", "scram", "tictactoe"])
def test_the_line_up_of_a_dart_does_not_name_a_player_who_said_no(board, mode):
    _start(board, mode)
    rng = random.Random(3)
    for _ in range(14):
        if board.ctx.st.game is None or board.ctx.st.game.is_over:
            break
        board.throw(*[rng.choice(BEDS) for _ in range(3)])
        board.pull()
    board.settle()
    assert {t["player_id"].lower() for t in _darts(board)} == {"bob", "max", "sam"}
    assert_nothing_of(board, "Annika")


def test_a_finished_team_game_names_the_player_nowhere(board):
    _start(board)
    _finish_301(board)
    board.settle()
    assert {"submit_throw", "post_result"} <= set(board.kinds())
    assert_nothing_of(board, "Annika")


def test_the_others_keep_their_names_and_the_player_is_a_seat(board):
    _start(board)
    board.throw("T20", "T20", "T20")
    board.pull()
    board.settle()
    assert {json.dumps(t["context"]["teams"]) for t in _darts(board)} == {
        json.dumps([["Bob", "Max"], ["Player 2", "Sam"]])}


def test_the_boards_own_record_keeps_the_whole_line_up(board):
    _start(board)
    board.throw("T20", "T20", "T20")
    board.pull()
    board.settle()
    kept = [m["context"]["teams"] for m in board.ctx.st.last_flushed.values()]
    assert kept and all(teams == TEAMS for teams in kept)


def test_a_correction_after_the_visit_does_not_name_the_player(board):
    """The dart that ends the game is flushed with it, so correcting it sends it again."""
    _start(board)
    _finish_301(board, pull=False)
    board.settle()
    before = len(board.sent("submit_throw"))
    got = board.http.post("/correct", json={"contact_mm": _mm("D16")})
    assert got.status_code == 200, got.text
    board.settle()
    again = board.sent("submit_throw")[before:]
    assert any(t.get("update") for t in again)
    assert_nothing_of(board, "Annika")


def test_a_no_takes_the_name_out_of_the_partners_waiting_messages(board):
    board.says("Annika", True)
    _start(board)
    _finish_301(board)
    test_send_consent.sign_run.wait()
    assert "annika" in board.outside()
    board.says("Annika", False)
    board.settle()
    assert {t["player_id"].lower() for t in _darts(board)} == {"bob", "max"}
    assert_nothing_of(board, "Annika")
