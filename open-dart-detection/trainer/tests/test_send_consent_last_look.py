"""A no holds up to the moment something is sent: for a player with another name now, for one who can
not play here any more, for a report, for a key that was removed, and while an upload is running."""
from __future__ import annotations

import inspect
import json
import re
import time

import pytest

from trainer import central_client, identity, rig_key, send_consent, sign_run
from trainer.central_client import Submitter
from trainer.roster import Roster, keep_newer_answers
from trainer.tests import test_send_consent
from trainer.tests.test_global_consent import _bob_wins, _ranked, _show
from trainer.tests.test_pass_ends import _guest
from trainer.tests.test_send_consent import RIG, Board, assert_nothing_of
from trainer.tests.test_send_consent_queue import _at, _yes

clock = test_send_consent.clock

pytestmark = [pytest.mark.asks_players,
              pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")]

LINE_UP = ["Bob", "Annika", "Max", "Sam"]
TEAMS = [["Bob", "Max"], ["Annika", "Sam"]]


@pytest.fixture
def board(tmp_path):
    rig_key.load_or_create(str(tmp_path))
    return Board(tmp_path)


def _left(board: Board, word: str) -> list[str]:
    """The kinds of messages that left the board with this word in them."""
    return [kind for kind, body in board.central.posts if word.lower() in json.dumps(body, default=str).lower()]


def _darts(board: Board) -> list[dict]:
    return [t for t in board.sent("submit_throw") if "score" in t]


def _visit(board: Board, *darts: str) -> None:
    board.throw(*darts)
    board.pull()


# --- a player who can not play here any more --------------------------------------------------------

def test_a_player_whose_id_was_removed_can_still_say_no(board):
    _yes(board, "Annika")
    board.game("Annika")
    _visit(board, "T20", "T20", "T20")
    board.post("/game/abandon")
    board.post("/identity/forget", player="Annika")
    board.says("Annika", False)
    board.settle()
    assert _darts(board) == []
    assert board.post("/roster/sharing", want=409, player="Annika", yes=True)["code"] == "name_bound"


def test_a_guest_whose_pass_ended_can_still_say_no(board, clock):
    _guest(board.http, name="Cat", seed="cat", consent=True)
    board.game("Cat")
    _visit(board, "T20", "T20", "T20")
    board.post("/game/abandon")
    board.post("/roster/remove", player="Cat")
    board.says("Cat", False)
    board.settle()
    assert _darts(board) == []


@pytest.mark.parametrize("how", ["removed", "guest"])
def test_the_player_id_screen_says_what_still_waits_until_the_no(board, how):
    if how == "guest":
        grant, _, _ = _guest(board.http, name="Annika", seed="cat", consent=True)
        board.ctx.guests.end(grant["grant_id"], time.time())
    else:
        _yes(board, "Annika")
        board.post("/identity/forget", player="Annika")
    seen = board.http.get("/identity/status", params={"player": "Annika"}).json()
    assert seen["still_sends"] is True and seen["sending"]["host"] == "central.example"
    board.says("Annika", False)
    assert "still_sends" not in board.http.get("/identity/status", params={"player": "Annika"}).json()


def test_the_player_id_screen_has_nothing_to_stop_for_a_player_who_never_said_yes(board):
    board.add("Annika")
    board.post("/identity/forget", player="Annika")
    assert "still_sends" not in board.http.get("/identity/status", params={"player": "Annika"}).json()


# --- the 180s photo list ----------------------------------------------------------------------------

@pytest.mark.parametrize("who", ["off the list", "short", "freed"])
def test_the_photo_list_of_this_board_asks_only_about_players_who_said_yes(board, who):
    asked: list[dict] = []
    board.central.get_big_visits = lambda **k: asked.append(k) or []
    name = "Al" if who == "short" else "Annika"
    if who != "short":
        board.add(name)
    if who == "freed":
        board.says(name, False)
    board.game(name)
    _visit(board, "T20", "T20", "T20")
    board.post("/game/abandon")
    if who == "off the list":
        board.post("/roster/remove", player=name)
    if who == "freed":
        board.post("/identity/forget", player=name)
        board.post("/identity/free", player=name)
    listed = board.http.get("/leaderboard", params={"mode": "x01_180", "scope": "board"}).json()
    (row,) = listed["entries"]
    key = listed["keys"].get(row["player"], "")
    got = board.http.get("/leaderboard/180s/visits",
                         params={"scope": "board", "player": row["player"], "player_key": key})
    assert got.json() == {"visits": []} and asked == []


def test_an_old_name_is_a_player_of_this_board(board):
    asked: list[dict] = []
    board.central.get_big_visits = lambda **k: asked.append(k) or []
    board.add("Annika")
    board.post("/identity/rename", player="Annika", new_name="Roberta")
    board.http.get("/leaderboard/180s/visits", params={"scope": "global", "player": "Annika"})
    assert asked == []


# --- a new name, then a no --------------------------------------------------------------------------

def test_a_no_under_a_new_name_takes_the_old_one_out_of_the_opponents_scores(board):
    _yes(board, "Annika", "Bob")
    board.game("Bob", "Annika")
    board.leg_301(["T20", "T20", "T20"])
    while not board.ctx.st.game.is_over:
        board.throw("S1")
    board.pull()
    sign_run.wait()
    board.post("/identity/rename", player="Annika", new_name="Roberta")
    board.says("Roberta", False)
    board.settle()
    assert board.sent("post_highscore") and _left(board, "annika") == [] and _left(board, "roberta") == []


def test_a_no_under_a_new_name_takes_the_old_one_out_of_the_partners_darts(board):
    _yes(board, *LINE_UP)
    board.game(*LINE_UP, teams=TEAMS)
    for darts in (["T20"] * 3, ["T20"] * 3, ["S1"] * 3):
        _visit(board, *darts)
    board.post("/game/abandon")
    sign_run.wait()
    board.post("/identity/rename", player="Annika", new_name="Roberta")
    board.says("Roberta", False)
    board.settle()
    assert {t["player_id"].lower() for t in _darts(board)} == {"bob", "max"} and _left(board, "annika") == []


def test_a_no_under_a_new_name_takes_the_old_one_out_of_a_waiting_match(board):
    _yes(board, "Bob", "Annika")
    _ranked(board, "Bob", "Annika")
    _bob_wins(board)
    board.pull()
    board.post("/identity/rename", player="Annika", new_name="Roberta")
    board.says("Roberta", False)
    board.settle()
    assert board.sent("post_elo") == [] and _left(board, "annika") == [] and _left(board, "roberta") == []


# --- a report ---------------------------------------------------------------------------------------

def _report(board: Board, name: str) -> dict:
    return board.post("/feedback", text="scored wrong", player=name, client={"players": [name]})


def test_a_waiting_report_goes_without_a_player_who_said_no_since(board):
    _yes(board, "Annika")
    board.game("Annika")
    board.throw("T20")
    _report(board, "Annika")
    npub = board.npub("Annika")
    board.says("Annika", False)
    board.settle()
    (sent,) = board.sent("post_feedback")
    assert sent["text"] == "scored wrong" and _left(board, "annika") == [] and npub not in json.dumps(sent)


def test_a_report_from_an_older_version_goes_without_a_player_nobody_asked(board):
    board.add("Annika")
    npub = board.npub("Annika")
    board.sub.outbox.enqueue("feedback", {"rig_id": RIG, "player": "Annika", "text": "x", "ref": "", "context": {
        "recent_events": [{"type": "game_new", "player": "Annika", "npub": npub}]}})
    board.settle()
    assert len(board.sent("post_feedback")) == 1 and _left(board, "annika") == [] and _left(board, npub) == []


def test_a_report_is_for_the_server_that_was_set_when_it_was_written(board, tmp_path):
    _yes(board, "Annika")
    ref = _report(board, "Annika")["ref"]
    other = _at(tmp_path, "other.example")
    other.settle()
    assert other.sent("post_feedback") == []
    (entry,) = [e for e in other.http.get("/feedback/recent").json()["reports"] if e["ref"] == ref]
    assert entry["status"] == "refused"


# --- a key that was removed -------------------------------------------------------------------------

def test_the_removed_key_is_not_told_after_a_no(board):
    board.add("Annika")
    board.says("Annika", True)
    npub = board.npub("Annika")
    board.post("/identity/forget", player="Annika")
    board.says("Annika", False)
    board.settle()
    assert "post_identity_unprove" not in board.kinds() and _left(board, npub) == []


def test_the_removed_key_and_the_ended_pass_are_not_told_to_another_server(board, tmp_path):
    board.add("Annika", "Bob")
    board.says("Annika", True)
    board.says("Bob", True)
    npub = board.npub("Annika")
    board.post("/identity/forget", player="Annika")
    board.says("Bob", False)
    waiting = {board.sub.outbox.load(p)["kind"] for p in board.sub.outbox.pending()}
    assert {"identity_unprove", "delegation_end"} <= waiting
    other = _at(tmp_path, "other.example")
    other.settle()
    assert _left(other, npub) == [] and other.sent("post_delegation_end") == []


# --- a restored backup ------------------------------------------------------------------------------

def test_a_no_under_a_new_name_survives_a_restore(board, tmp_path):
    _yes(board, "Annika")
    npub = board.npub("Annika")
    folder = tmp_path / "backups"
    folder.mkdir()
    board.post("/backup", dir=str(folder), daily=False)
    name = board.post("/backup/export")["name"]
    board.post("/identity/rename", player="Annika", new_name="Roberta")
    board.says("Roberta", False)
    board.post("/backup/import", name=name)
    assert not send_consent.shares_key(board.ctx, npub)
    assert "yes" not in {send_consent.state(board.ctx, n) for n in ("Annika", "Roberta")}


def test_an_answer_is_matched_by_the_player_id_too(tmp_path):
    def answers(folder, name, ok, ts):
        folder.mkdir()
        r = Roster(str(folder))
        r.set_sharing(name, ok, npub="npub1x", wording=1, ts=ts)
        r.set_global(name, ok, npub="npub1x", wording=1, ts=ts)
        return str(folder / "players.json")
    restored = answers(tmp_path / "old", "Annika", True, 10.0)
    keep_newer_answers(restored, answers(tmp_path / "now", "Roberta", False, 20.0))
    r = Roster(str(tmp_path / "old"))
    assert [(a or {}).get("ok") for a in (r.sharing("Annika"), r.global_answer("Annika"))] == [False, False]


# --- the log ----------------------------------------------------------------------------------------

def test_a_freed_name_is_not_in_the_log(board):
    board.add("Annika", "Bob")
    board.says("Annika", False)
    board.post("/identity/rename", player="Annika", new_name="Roberta")
    board.settle()
    board.post("/identity/forget", player="Roberta")
    board.post("/identity/free", player="Roberta", approver="Bob")
    board.settle()
    assert _left(board, "annika") == [] and _left(board, "roberta") == []


@pytest.mark.parametrize("field", ["admin", "approver", "old_names", "player"])
def test_a_name_that_is_on_no_list_is_not_in_the_log(board, field):
    value = ["Annika"] if field == "old_names" else "Annika"
    got = json.dumps(send_consent.hide_people(board.ctx, [{"type": "x", field: value}]))
    assert "Annika" not in got


def test_an_old_name_inside_a_sentence_is_not_in_the_log(board):
    board.add("Annika")
    board.post("/identity/rename", player="Annika", new_name="Roberta")
    got = send_consent.hide_people(board.ctx, [{"type": "error", "err": "no clip for annika"}])
    assert got == [{"type": "error", "err": "no clip for a player"}]


def test_the_short_key_of_a_player_id_is_in_the_log_only_after_a_yes(board):
    board.add("Annika", "Bob")
    board.says("Bob", True)
    keys = {n: identity.central_key(board.npub(n)) for n in ("Annika", "Bob")}
    got = json.dumps(send_consent.hide_people(board.ctx, [{"type": "x", "old": keys["Annika"], "new": keys["Bob"]}]))
    assert keys["Annika"] not in got and keys["Bob"] in got


def test_a_refused_reply_code_is_logged_without_what_it_says(board):
    from trainer.routes.guest import _safe_head
    head = _safe_head('{"name": "Annika", "npub": "npub1abc", "ts": 1}') or ""
    assert head.startswith('{"name"') and "Annika" not in head and "npub1abc" not in head
    assert _safe_head("twelve words that nobody may read") is None


# --- a no while an upload is running ----------------------------------------------------------------

@pytest.fixture
def ram(monkeypatch):
    """The pictures are on the RAM drive, as on a board, and there is room."""
    monkeypatch.setattr(Submitter, "_on_ramdisk", lambda self, td: td.exists() and "spill" not in str(td))
    monkeypatch.setattr(central_client, "RAMDISK_MIN_FREE", 0.0)


def _fails_once_while(board: Board, monkeypatch, whose: str, happens) -> None:
    """The next upload of this player's dart runs into its timeout, and meanwhile `happens()`."""
    done = []

    def dead(meta, folder):
        if not done and str(meta.get("player_id", "")).lower() == whose and "score" in meta:
            done.append(1)
            happens()
        raise TimeoutError("timed out")
    with monkeypatch.context() as patch:
        patch.setattr(board.central, "submit_throw", dead, raising=False)
        board.sub.flush()
    assert done


def test_a_no_during_a_failing_upload_stays(board, ram, monkeypatch):
    _yes(board, *LINE_UP)
    board.settle()
    board.game(*LINE_UP, teams=TEAMS)
    _visit(board, "T20", "T20", "T20")
    _visit(board, "S1", "S1", "S1")
    board.central.posts.clear()
    _fails_once_while(board, monkeypatch, "bob", lambda: board.says("Annika", False))
    board.settle()
    assert {t["player_id"].lower() for t in _darts(board)} == {"bob"} and _left(board, "annika") == []


def test_a_no_to_global_during_a_failing_upload_stays(board, ram, monkeypatch):
    _yes(board, "Bob")
    board.settle()
    board.game("Bob")
    _visit(board, "T20", "T20", "T20")
    _fails_once_while(board, monkeypatch, "bob", lambda: _show(board, "Bob", False))
    board.settle()
    assert _darts(board) and all(t["context"].get("noglobal") is True for t in _darts(board))


def test_a_removed_dart_does_not_come_back_after_a_no(board, tmp_path):
    _yes(board, "Bob")
    board.settle()
    said = []

    def takes(_reason=None):
        if not said:
            said.append(1)
            board.says("Bob", False)
        return False
    board.sub._central_takes_removed = takes
    folder = tmp_path / "removed-1"
    folder.mkdir()
    (folder / "label.json").write_text("{}")
    board.sub.submit_throw({"record": "removed_dart", "player_id": "Bob", "capture_id": "x-r0001-rm1",
                            "reason": "remove"}, str(folder))
    board.sub.flush()
    del board.sub._central_takes_removed
    board.sub.flush(time.time() + 4000)
    assert said and board.sent("submit_removed") == []


def test_a_job_that_was_taken_away_is_not_written_again(board):
    board.sub._queue("highscore", {"player": "Bob"})
    (path,) = board.sub.outbox.pending()
    board.sub.outbox.set_aside(path, "the player said no to sending")
    assert board.sub.outbox.change(path, lambda job: {**job, "more": 1}) is None
    assert board.sub.outbox.pending() == []


def test_the_last_look_stops_a_job_that_slipped_through(board):
    """Whatever put it there: a no is asked for once more right before a job goes."""
    board.add("Annika", "Bob")
    board.says("Bob", True)
    board.says("Annika", False)
    asked = board.sub.asked_for()
    box = board.sub.outbox
    box.enqueue("highscore", {"player": "Annika", "rig_id": RIG, "run_id": "r-1", "metric": 1.0, "tags": [],
                              "game_mode": "x01_301", "game_config": {}}, asked=asked)
    box.enqueue("highscore", {"player": "Bob", "rig_id": RIG, "run_id": "r-2", "metric": 1.0, "tags": [],
                              "game_mode": "x01_301", "game_config": {"players": ["Bob", "Annika"]}}, asked=asked)
    box.enqueue("identity_claim", {"player": "Annika"}, asked=asked)
    box.enqueue("elo", {"winner": "Bob", "loser": "Annika", "rig_id": RIG, "run_id": "r-3"}, asked=asked)
    board.settle()
    (row,) = board.sent("post_highscore")
    assert row["game_config"]["players"] == ["Bob", "Player 2"]
    assert_nothing_of(board, "Annika")


def test_the_last_look_marks_what_slipped_through_after_a_no_to_global(board):
    """The same look for the Global board: a score and a dart go with the mark, a ranked match stays."""
    board.add("Annika", "Bob")
    for name in ("Annika", "Bob"):
        board.says(name, True)
    _show(board, "Bob", True)
    _show(board, "Annika", False)
    asked = board.sub.asked_for()
    box = board.sub.outbox
    for name in ("Annika", "Bob"):
        box.enqueue("highscore", {"player": name, "rig_id": RIG, "run_id": "r-" + name, "metric": 1.0,
                                  "tags": [], "game_mode": "x01_301", "game_config": {}}, asked=asked)
    box.enqueue("elo", {"winner": "Bob", "loser": "Annika", "rig_id": RIG, "run_id": "r-3"}, asked=asked)
    board.settle()
    assert {row["player"]: "noglobal" in row["tags"] for row in board.sent("post_highscore")} == {
        "Annika": True, "Bob": False}
    assert "post_elo" not in board.kinds()


# --- no, then yes, in one game ----------------------------------------------------------------------

def test_a_yes_after_a_no_counts_from_the_next_game(board):
    _yes(board, "Annika")
    first = board.game("Annika")
    _visit(board, "T20", "T20", "T20")
    board.says("Annika", False)
    _visit(board, "S1", "S1", "S1")
    board.says("Annika", True)
    _visit(board, "S2", "S2", "S2")
    kept = next(g for g in board.ctx.stats.games() if g["run_id"].startswith(first))
    assert kept["config"][send_consent.SEATS_KEY] == [True]
    board.settle()
    assert _darts(board) == []
    board.game("Annika")
    _visit(board, "S3", "S3", "S3")
    board.settle()
    assert {t["score"] for t in _darts(board)} == {"S3"}


# How a no reaches each kind of job. A new kind belongs in one of these before it is sent.
ASKED_BY_PLAYER = set(central_client._WHOSE) | {"identity_prove", "elo_status"}     # _last_look, by name and ID
ASKED_INSIDE = {"run_result": "its signed seats are read when it goes", "delegation_end": "it is the no itself",
                "feedback": "cleaned of names when it goes", "feedback_note": "the sender's own words"}
OF_THE_BOARD = {"calibration", "rig_key_bind"}


def test_every_kind_of_job_is_checked_before_it_goes():
    flush = inspect.getsource(Submitter.flush)
    kinds = set(re.findall(r'job\["kind"\] == "(\w+)"', flush))
    for several in re.findall(r'job\["kind"\] in \(([^)]*)\)', flush):
        kinds |= set(re.findall(r'"(\w+)"', several))
    assert kinds == ASKED_BY_PLAYER | set(ASKED_INSIDE) | OF_THE_BOARD
