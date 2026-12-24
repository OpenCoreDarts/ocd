"""A player's answer also counts for what is already waiting to be sent, for a restored backup, and
for the lines of the log."""
from __future__ import annotations

import json
import time

import pytest

from trainer import identity, rig_key, send_consent, sign_run
from trainer.outbox import Outbox
from trainer.roster import Roster, keep_newer_answers
from trainer.tests import test_send_consent
from trainer.tests.test_global_consent import _bob_wins, _ranked, _show
from trainer.tests.test_pass_ends import _guest
from trainer.tests.test_send_consent import RIG, Board, assert_nothing_of

clock = test_send_consent.clock

pytestmark = [pytest.mark.asks_players,
              pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")]


@pytest.fixture
def board(tmp_path):
    rig_key.load_or_create(str(tmp_path))
    return Board(tmp_path)


def _yes(board: Board, *names: str) -> None:
    board.add(*names)
    for name in names:
        board.says(name, True)
        _show(board, name, True)


# --- a no to Global ---------------------------------------------------------------------------------

def test_a_no_to_global_marks_the_scores_that_are_still_waiting(board):
    _yes(board, "Bob")
    board.game("Bob")
    board.leg_301()
    sign_run.wait()
    _show(board, "Bob", False)
    board.settle()
    rows = board.sent("post_highscore")
    darts = [t for t in board.sent("submit_throw") if "score" in t]
    assert rows and all("noglobal" in r["tags"] for r in rows)
    assert darts and all(t["context"].get("noglobal") is True for t in darts)


def test_a_no_to_global_leaves_the_other_players_waiting_scores_alone(board):
    _yes(board, "Annika", "Bob")
    board.game("Bob", "Annika")
    board.leg_301(["T20", "T20", "T20"])
    sign_run.wait()
    _show(board, "Annika", False)
    board.settle()
    marked = {t["player_id"].lower(): "noglobal" in t["context"]
              for t in board.sent("submit_throw") if "score" in t}
    assert marked == {"bob": False, "annika": True}


@pytest.mark.parametrize("who", ["Annika", "Bob"])
def test_a_no_to_global_takes_a_waiting_match_off_the_ranking(board, who):
    _yes(board, "Annika", "Bob")
    run = _ranked(board, "Bob", "Annika")["run_id"]
    _bob_wins(board)
    sign_run.wait()
    assert "elo" in board.kinds()
    _show(board, who, False)
    board.settle()
    assert board.sent("post_elo") == [] and "elo" not in board.kinds()
    games = [g for g in board.ctx.stats.games() if g["run_id"].startswith(run)]
    assert "local" in {(g.get("summary") or {}).get("elo_status") for g in games}


# --- a queue from before the question ---------------------------------------------------------------

def _old_queue(out, name: str = "Annika", **meta) -> None:
    """What a version without the questions left behind: jobs that do not say anyone was asked."""
    folder = out / "s" / "round-0001" / "throw-01"
    folder.mkdir(parents=True)
    (folder / "label.json").write_text("{}")
    box = Outbox(str(out))
    box.enqueue("throw", {"throw_dir": str(folder), "meta": {
        "capture_id": "x-r0001-t01", "player_id": name, "rig_id": RIG, "dart_index": 1, "score": "T20",
        "context": {}, **meta}})
    box.enqueue("highscore", {"player": name, "rig_id": RIG, "run_id": "r-1", "game_mode": "x01_301",
                              "metric": 6.0, "game_config": {"players": [name, "Cat"]}, "tags": []})
    box.enqueue("elo", {"winner": name, "loser": "Bob", "rig_id": RIG, "run_id": "r-2"})
    box.enqueue("identity_claim", {"player": name})


@pytest.mark.parametrize("said", [None, False])
def test_an_old_queue_is_not_sent_without_a_yes(tmp_path, said):
    rig_key.load_or_create(str(tmp_path))
    board = Board(tmp_path)
    board.add("Annika")
    if said is not None:
        board.says("Annika", said)
    _old_queue(tmp_path)
    board.settle()
    assert_nothing_of(board, "Annika")
    kept = [json.loads(p.read_text()) for p in (tmp_path / "outbox" / "orphaned").glob("*.json")]
    assert {j["kind"] for j in kept} == {"throw", "highscore", "elo", "identity_claim"}


def test_an_old_queue_goes_after_a_yes_without_the_others_and_off_global(tmp_path):
    rig_key.load_or_create(str(tmp_path))
    board = Board(tmp_path)
    board.add("Annika", "Cat")
    board.says("Annika", True)
    _old_queue(tmp_path)
    board.settle()
    (row,) = board.sent("post_highscore")
    assert row["game_config"]["players"] == ["Annika", "Player 2"] and "noglobal" in row["tags"]
    (dart,) = [t for t in board.sent("submit_throw") if "score" in t]
    assert dart["context"]["noglobal"] is True
    assert board.sent("post_elo") == []
    assert_nothing_of(board, "Cat")


def test_a_guests_waiting_games_go_after_the_phone_pass_has_ended(board):
    grant, _, _ = _guest(board.http, name="Cat", seed="cat", consent=True)
    board.game("Cat")
    board.leg_301()
    sign_run.wait()
    waiting = len(board.sub.outbox.pending())
    board.ctx.guests.end(grant["grant_id"], time.time())
    assert send_consent.may_send(board.ctx, "Cat") is False
    board.settle()
    assert waiting and board.sent("post_highscore") and board.sent("submit_throw")


def test_a_deferred_removed_dart_still_says_its_player_was_asked(board, tmp_path):
    """A server without the route for them gets such a dart later, from a new job."""
    _yes(board, "Bob")
    board.settle()
    board.sub._central_takes_removed = lambda reason: False
    folder = tmp_path / "removed-1"
    folder.mkdir()
    (folder / "label.json").write_text("{}")
    board.sub.submit_throw({"record": "removed_dart", "player_id": "Bob", "capture_id": "x-r0001-rm1",
                            "reason": "remove"}, str(folder))
    board.sub.flush()
    (job,) = [board.sub.outbox.load(p) for p in board.sub.outbox.pending()]
    assert job["payload"]["defer_until"] and job["asked"] == "central.example"


def _as_an_older_version_left_it(board: Board, *names: str) -> None:
    """The queue and the players list as they were before anyone was asked."""
    for path in board.sub.outbox.pending():
        board.sub.outbox.change(path, lambda job: {k: v for k, v in job.items() if k != "asked"})
    for row in board.ctx.roster.every_row():
        if row["name"] in {n.lower() for n in names}:
            row.pop("sharing", None)
            row.pop("global", None)
    board.ctx.roster._save()


def test_an_old_signed_result_does_not_name_a_player_nobody_asked(board, tmp_path):
    _yes(board, "Annika", "Bob")
    run = board.game("Bob", "Annika")
    board.leg_301(["T20", "T20", "T20"])
    while not board.ctx.st.game.is_over:           # the player who threw second has one more turn
        board.throw("S1")
    board.pull()
    sign_run.wait()
    (signed,) = board.ctx.stats.signed_events_for_gid(run)
    assert "Annika" in signed["content"]
    _as_an_older_version_left_it(board, "Annika")
    again = Board(tmp_path)
    again.settle()
    assert again.sent("submit_throw") and again.sent("post_highscore")
    assert_nothing_of(again, "Annika")


def test_an_old_signed_team_result_that_lists_a_player_who_said_no_stays(board, monkeypatch):
    from trainer import result_event
    from trainer.tests.test_send_consent_teams import LINE_UP, _finish_301, _start
    monkeypatch.setattr(result_event, "_teams_by_seat", lambda teams, pl: teams)
    _yes(board, *LINE_UP)
    board.says("Annika", False)
    _start(board)
    _finish_301(board)
    board.settle()
    assert board.sent("post_result") == []
    assert_nothing_of(board, "Annika")


# --- the board's no and a phone whose clock is ahead ------------------------------------------------

def test_a_no_counts_against_a_pass_from_a_phone_whose_clock_is_ahead(board):
    _guest(board.http, name="Cat", seed="cat", consent=True, now=int(time.time()) + 200)
    assert send_consent.may_send(board.ctx, "Cat") is True
    board.says("Cat", False)
    assert send_consent.may_send(board.ctx, "Cat") is False
    board.game("Cat")
    board.leg_301()
    board.settle()
    assert "submit_throw" not in board.kinds() and "post_highscore" not in board.kinds()


# --- the 180s photo list ----------------------------------------------------------------------------

def test_the_photo_list_asks_nothing_about_a_player_of_this_board_who_did_not_say_yes(board):
    asked: list[dict] = []
    board.central.get_big_visits = lambda **k: asked.append(k) or []
    board.add("Annika")
    for _ in range(2):
        got = board.http.get("/leaderboard/180s/visits", params={"scope": "board", "player": "Annika"})
        assert got.json() == {"visits": []} and asked == []
        board.says("Annika", False)
    board.http.get("/leaderboard/180s/visits", params={"scope": "global", "player": "Roberta"})
    assert [k["player"] for k in asked] == ["Roberta"]


# --- the log ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ['Ann "The Ace"', "O'Neil", "Ann\\B", "Straße", "İpek", "Zoë", "A.B+C", "ΑΣ1"])
def test_no_spelling_of_a_name_stays_in_the_log(board, name):
    from trainer.identity import normalize_player
    spellings = {name, name.lower(), name.upper(), normalize_player(name)}
    lines = [{"type": "game", "players": [name, "Bob"], "note": "%s threw" % s, "err": json.dumps({"who": s}),
              s: 1} for s in spellings]
    got = json.dumps(send_consent.hide_people(board.ctx, lines), ensure_ascii=False)
    for s in spellings:
        assert s not in got and json.dumps(s, ensure_ascii=False)[1:-1] not in got
        assert json.dumps(json.dumps(s)[1:-1])[1:-1] not in got


def test_a_file_path_in_the_log_does_not_name_a_player(board):
    board.add("Annika")
    got = send_consent.hide_people(board.ctx, [
        {"type": "error", "where": "/clips/players/annika.wav"}, {"type": "error", "where": "annika"}])
    assert got == [{"type": "error", "where": "/clips/players/a player.wav"}, {"type": "error", "where": "annika"}]


# --- a restored backup ------------------------------------------------------------------------------

def _roster(folder, ok: bool, ts: float) -> str:
    folder.mkdir()
    r = Roster(str(folder))
    r.remember("Bob")
    r.set_sharing("Bob", ok, npub="npub1x", wording=1, ts=ts)
    r.set_global("Bob", ok, npub="npub1x", wording=1, ts=ts)
    return str(folder / "players.json")


@pytest.mark.parametrize("here,there,want", [(20.0, 10.0, False), (10.0, 20.0, True)])
def test_the_newer_answer_survives_a_restore(tmp_path, here, there, want):
    current = _roster(tmp_path / "now", False, here)
    restored = _roster(tmp_path / "old", True, there)
    keep_newer_answers(restored, current)
    r = Roster(str(tmp_path / "old"))
    assert [(a or {}).get("ok") for a in (r.sharing("Bob"), r.global_answer("Bob"))] == [want, want]


def test_a_no_after_the_backup_counts_after_the_restore(board, tmp_path):
    _yes(board, "Bob")
    dest = tmp_path / "backups"
    dest.mkdir()
    board.post("/backup", dir=str(dest), daily=False)
    name = board.post("/backup/export")["name"]
    board.says("Bob", False)
    _show(board, "Bob", False)
    board.post("/backup/import", name=name)
    assert send_consent.state(board.ctx, "Bob") == "no"
    assert send_consent.global_answer(board.ctx, "Bob") is False


# --- the server a yes was given for -----------------------------------------------------------------

def _at(out, host: str) -> Board:
    """The board on this data folder, set up with another server."""
    from trainer.central_client import Submitter
    central = test_send_consent.Central()
    central.base = "https://%s/dataset" % host
    board = Board(out, sub=Submitter(central, Outbox(str(out)), auto_flush=False, rig_id=RIG))
    board.central = central
    return board


def test_a_yes_is_for_the_server_the_question_named(board, tmp_path):
    _yes(board, "Annika")
    board.game("Annika")
    board.leg_301()
    sign_run.wait()
    other = _at(tmp_path, "other.example")
    assert other.row("Annika")["sharing"] == "ask"
    other.settle()
    assert_nothing_of(other, "Annika")
    other.says("Annika", True)
    assert other.row("Annika")["global"] == "ask"


def test_a_no_stays_a_no_on_another_server(board, tmp_path):
    board.add("Annika")
    board.says("Annika", False)
    _show(board, "Annika", False)
    other = _at(tmp_path, "other.example")
    assert other.row("Annika")["sharing"] == "no"
    assert send_consent.global_answer(other.ctx, "Annika") is False


def test_a_yes_from_before_it_named_its_server_counts_for_the_one_set_now(board, tmp_path):
    _yes(board, "Annika")
    for row in board.ctx.roster.every_row():
        for question in ("sharing", "global"):
            row[question].pop("to", None)
    board.ctx.roster._save()
    same = Board(tmp_path)
    assert same.row("Annika")["sharing"] == "yes" and same.row("Annika")["global"] == "yes"
    assert _at(tmp_path, "other.example").row("Annika")["sharing"] == "ask"


# --- one Player ID, one answer ----------------------------------------------------------------------

def test_the_newest_answer_of_a_player_id_counts_under_all_its_names(tmp_path):
    r = Roster(str(tmp_path))
    for name, ok, ts in (("Ann", True, 10.0), ("Annika", False, 20.0)):
        r.remember(name)
        r.set_sharing(name, ok, npub="npub1x", wording=1, ts=ts)
        r.set_global(name, ok, npub="npub1x", wording=1, ts=ts)
    for name in ("Ann", "Annika"):
        assert [(a or {}).get("ok") for a in (r.sharing(name), r.global_answer(name))] == [False, False]


# --- a player taken off the list --------------------------------------------------------------------

def test_games_played_after_a_yes_still_go_when_the_player_is_taken_off_the_list(board):
    """Taking a name off the list is not a no. The next game under that name asks again."""
    _yes(board, "Bob")
    board.game("Bob")
    board.leg_301()
    sign_run.wait()
    before = len(board.sub.outbox.pending())
    board.post("/roster/remove", player="Bob")
    board.settle()
    assert before and board.sent("submit_throw") and board.sent("post_highscore")
    board.add("Bob")
    assert board.row("Bob")["sharing"] == "ask"


# --- the picture of the empty board -----------------------------------------------------------------

def test_the_empty_boards_picture_belongs_to_the_player_who_throws(board):
    _yes(board, "Annika", "Bob")
    board.game("Bob", "Annika")
    for _ in range(2):
        board.throw("T20", "T20", "S1")
        board.pull()
    board.settle()
    refs = [t for t in board.sent("submit_throw") if t.get("ring") == "reference"]
    assert {(t["player_id"].lower(), t["player_npub"]) for t in refs} == {
        ("bob", board.npub("Bob")), ("annika", board.npub("Annika"))}
