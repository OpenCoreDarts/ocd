"""`python3 -m trainer.indexer export`: the signed results a board holds, one per line."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from trainer.indexer import __main__ as tool
from trainer.stats.store import StatsStore
from trainer.tests._index_games import (
    DAY, ELEVEN, FIFTEEN, NINE, T0, correction, end_of, game, key, leg, new_key, pass_for, pub)

ANN = game("board-a", "r1", ["ann"], [leg(NINE)])
BOB = game("board-a", "r2", ["bob"], [leg(ELEVEN)], played=T0 + DAY)
BOTH = game("board-a", "r3", ["ann", "bob"], [leg(NINE, ELEVEN)], mode="match501", played=T0 + 2 * DAY)


@pytest.fixture
def board(tmp_path):
    store = StatsStore(str(tmp_path))
    yield store
    store.close()


def _hold(store: StatsStore, *events: dict, source: str = "local") -> None:
    for evt in events:
        assert store.add_signed_event(evt, received_ts=T0 + 9 * DAY, source=source)


def _export(capsys, folder: Path) -> tuple[list[dict], str]:
    assert tool.main(["export", "--data", str(folder)]) == 0
    said = capsys.readouterr()
    return [json.loads(line) for line in said.out.splitlines()], said.err


def _ids(events: list[dict]) -> set[str]:
    return {evt["id"] for evt in events}


def test_the_results_of_the_board_come_out_as_they_were_signed(board, tmp_path, capsys):
    _hold(board, ANN, BOB)
    events, said = _export(capsys, tmp_path)
    assert sorted(events, key=lambda e: e["id"]) == sorted([ANN, BOB], key=lambda e: e["id"])
    assert "2 results" in said


def test_the_lists_can_be_built_from_the_file(board, tmp_path, capsys):
    _hold(board, ANN, BOB)
    assert tool.main(["export", "--data", str(tmp_path)]) == 0
    (tmp_path / "results.jsonl").write_text(capsys.readouterr().out, encoding="utf-8")
    out = tmp_path / "lists"
    assert tool.main(["build", "--in", str(tmp_path / "results.jsonl"), "--out", str(out), "--show-everyone"]) == 0
    assert json.loads((out / "summary.json").read_text(encoding="utf-8"))["results"]["open"] == 2


def test_a_correction_an_end_and_a_key_change_come_along(board, tmp_path, capsys):
    fixed = correction(ANN, [leg(FIFTEEN)], created=ANN["created_at"] + 60, signer="board-a")
    end = end_of(pass_for("ann", "board-a"), by="ann", created=T0 + 5 * DAY)
    moved = new_key("board-a", "board-a2", created=T0 + 6 * DAY)
    _hold(board, ANN, fixed, end, moved)
    events, _ = _export(capsys, tmp_path)
    assert _ids(events) == _ids([ANN, fixed, end, moved])


def test_an_end_of_a_pass_nobody_here_played_under_stays_on_the_board(board, tmp_path, capsys):
    _hold(board, ANN, end_of(pass_for("cat", "board-a"), by="cat", created=T0 + 5 * DAY))
    events, _ = _export(capsys, tmp_path)
    assert _ids(events) == {ANN["id"]} and pub("cat") not in json.dumps(events)


def test_a_result_that_came_with_somebodys_archive_is_not_this_boards(board, tmp_path, capsys):
    _hold(board, ANN)
    _hold(board, game("board-b", "r9", ["bob"], [leg(NINE)]), source="archive")
    events, _ = _export(capsys, tmp_path)
    assert _ids(events) == {ANN["id"]}


def test_its_own_old_result_counts_also_when_an_archive_brought_it_back(board, tmp_path, capsys):
    """A board that was set up again and keeps its key."""
    _hold(board, ANN)
    _hold(board, BOB, source="archive")
    assert _ids(_export(capsys, tmp_path)[0]) == {ANN["id"], BOB["id"]}


# ── Stats switched off ──────────────────────────────────────────────────────────────────────
def test_a_game_with_stats_off_for_a_named_player_is_left_out_and_counted(board, tmp_path, capsys):
    fixed = correction(BOTH, [leg(NINE, FIFTEEN)], created=BOTH["created_at"] + 60, signer="board-a")
    _hold(board, ANN, BOTH, fixed)
    board.put_result_scope("r3", {"seats": {"0": ["seen"], "1": ["seen", "stats_off"]}})
    events, said = _export(capsys, tmp_path)
    assert _ids(events) == {ANN["id"]}
    assert "1 game left out" in said and "Stats off" in said


def test_off_global_is_no_reason_to_leave_a_game_out(board, tmp_path, capsys):
    _hold(board, ANN)
    board.put_result_scope("r1", {"seats": {"0": ["seen", "noglobal"]}})
    assert _ids(_export(capsys, tmp_path)[0]) == {ANN["id"]}


def test_a_seat_the_result_does_not_name_cannot_hold_it_back(board, tmp_path, capsys):
    evt = game("board-a", "r4", ["ann", None], [leg(NINE, ELEVEN)], mode="match501")
    _hold(board, evt)
    board.put_result_scope("r4", {"seats": {"0": ["seen"], "1": ["seen", "stats_off", "noglobal"]}})
    assert _ids(_export(capsys, tmp_path)[0]) == {evt["id"]}


def test_a_game_from_before_the_answers_were_stored_is_judged_by_its_setup(board, tmp_path, capsys):
    _hold(board, ANN, BOB)
    for run, off in (("r1", [False]), ("r2-l1", [True])):
        board.new_game(run, "x01", {"stats_off": off}, "x", "board-a", T0)
    events, said = _export(capsys, tmp_path)
    assert _ids(events) == {ANN["id"]} and "1 game left out" in said


# ── the board's file ────────────────────────────────────────────────────────────────────────
def test_the_board_keeps_playing_and_its_file_is_only_read(board, tmp_path, capsys, monkeypatch):
    _hold(board, ANN)
    opened = []
    real = sqlite3.connect

    def connect(*args, **kwargs):
        opened.append((args, kwargs))
        return real(*args, **kwargs)
    monkeypatch.setattr(sqlite3, "connect", connect)
    _export(capsys, tmp_path)
    assert len(opened) == 1 and "mode=ro" in opened[0][0][0] and opened[0][1]["uri"] is True


def test_a_folder_without_a_board_is_said_and_nothing_is_made(tmp_path, capsys):
    assert tool.main(["export", "--data", str(tmp_path)]) == 1
    said = capsys.readouterr()
    assert said.out == "" and "stats.db" in said.err and not list(tmp_path.iterdir())


def test_a_file_that_is_no_board_database_is_said_in_one_line(tmp_path, capsys):
    (tmp_path / "stats.db").write_bytes(b"not a database" * 100)
    assert tool.main(["export", "--data", str(tmp_path)]) == 1
    said = capsys.readouterr()
    assert said.out == "" and said.err.count("\n") == 1


def test_a_board_that_has_signed_nothing_says_so(board, tmp_path, capsys):
    events, said = _export(capsys, tmp_path)
    assert events == [] and "0 results" in said


def test_on_a_screen_it_asks_for_a_file(board, tmp_path, capsys, monkeypatch):
    _hold(board, ANN)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True, raising=False)
    assert tool.main(["export", "--data", str(tmp_path)]) == 1
    said = capsys.readouterr()
    assert said.out == "" and "> results.jsonl" in said.err


def test_no_private_key_can_come_out(board, tmp_path, capsys):
    _hold(board, ANN, BOB, BOTH)
    (tmp_path / "identities").mkdir()
    events, said = _export(capsys, tmp_path)
    for label in ("ann", "bob", "board-a"):
        assert key(label)._secret.hex() not in json.dumps(events) + said
