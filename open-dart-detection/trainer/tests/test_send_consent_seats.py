"""A seat without a name ("Player 1") stays on the board: nobody can be asked for it."""
from __future__ import annotations

import pytest

from trainer import identity, rig_key
from trainer.tests import test_send_consent
from trainer.tests.test_send_consent import Board
from trainer.tests.test_send_consent_queue import _yes

clock = test_send_consent.clock

pytestmark = [pytest.mark.asks_players,
              pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")]


@pytest.fixture
def board(tmp_path):
    rig_key.load_or_create(str(tmp_path))
    return Board(tmp_path)


@pytest.mark.parametrize("seat", ["Player 1", "P2", "player", "anon"])
def test_a_seat_without_a_name_stays_on_the_board(board, seat):
    """Nobody can be asked for it, so nobody said yes to its darts and pictures."""
    board.game(seat)
    board.leg_301()
    board.settle()
    assert {"submit_throw", "post_highscore"} & set(board.kinds()) == set()


def test_a_dart_with_no_player_at_all_stays_too(board):
    """It can only be the seat's own."""
    from trainer import send_consent
    board.game("Player 1")
    assert send_consent.stays_here(board.ctx, board.ctx.st, "")
    assert send_consent.stays_here(board.ctx, board.ctx.st, None)


def test_the_log_and_a_report_keep_the_word_player(board):
    from trainer import send_consent
    board.game("player")
    line = {"player": "player", "note": "player 1 pulled", "ev": "visit"}
    assert send_consent.hide_people(board.ctx, [line]) == [line]


def test_a_named_player_who_said_yes_still_goes_beside_a_seat_without_a_name(board):
    _yes(board, "Annika")
    board.game("Annika", "Player 2")
    board.throw("T20", "T20", "T20")
    board.pull()
    board.throw("S1", "S1", "S1")
    board.pull()
    board.settle()
    assert {t["player_id"].lower() for t in board.sent("submit_throw") if "score" in t} == {"annika"}


def test_a_seats_own_label_is_not_replaced_in_someone_elses_row():
    """There is no name in it to hide, and "player" is also a word the row itself uses."""
    from trainer import send_consent
    row = {"game_config": {"players": ["Annika", "player", "Bob"]}}
    assert send_consent.seats_of(row, lambda p: p != "Bob") == {"annika": "Player 1"}


def test_a_waiting_game_of_a_seat_without_a_name_from_an_older_version_stays(board):
    board.sub.outbox.enqueue("highscore", {"player": "Player 1", "game_mode": "x01_301"},
                             asked=board.sub.asked_for())
    board.sub.outbox.enqueue("highscore", {"player": "player", "game_mode": "x01_301"})
    board.settle()
    assert board.sent("post_highscore") == []
