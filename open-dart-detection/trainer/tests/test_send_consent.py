"""A player's games leave the board only after that player said yes.

The main check plays whole games on a real app with the real sender and looks for the player in
everything that was queued or posted, whatever the kind of message.
"""
from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from trainer import board_residents, identity, rig_key, send_consent, sign_run
from trainer.central_client import NullCentral, Submitter
from trainer.outbox import Outbox
from trainer.roster import Roster
from trainer.server import create_app
from trainer.tests.test_server_boards import _frames

pytestmark = [pytest.mark.asks_players,
              pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")]

RIG = "board-a"


def _mm(score):
    from trainer.tests.test_server_boards import _mm as find
    return find(score)


class Central:
    """A stats server that takes everything and keeps what it was sent."""

    base = "https://central.example"
    token = "t"

    def __init__(self) -> None:
        self.caps = {"rig_key", "delegation"}
        self.posts: list[tuple[str, dict]] = []

    def has_capability(self, name: str) -> bool:
        return name in self.caps

    known_capability = has_capability

    def takes_removed(self) -> bool:
        return True

    def takes_removed_reason(self, _reason) -> bool:
        return True

    def __getattr__(self, name: str):
        if not name.startswith(("post_", "submit_")):
            raise AttributeError(name)

        def send(*args):
            self.posts.append((name, args[0] if args else {}))
            return {"ok": True}
        return send

    def get_identity_challenge(self):
        return "c" * 32

    def get_profile(self, player, *a, **k):
        self.posts.append(("get_profile", {"player": player, **k}))
        return {"xp": 1}

    def get_leaderboard(self, *a, **k):
        return []


class Board:
    """The real app on one data folder. A second one on the same folder is that board restarted."""

    def __init__(self, out, sub=None) -> None:
        self.out = str(out)
        self.central = Central()
        self.sub = sub or Submitter(self.central, Outbox(self.out), auto_flush=False, rig_id=RIG)
        self.http = TestClient(
            create_app(self.out, submitter=self.sub, capture_fn=_frames, ts_fn=lambda: "1",
                       telemetry_start=False, rig_id=RIG),
            headers={"Content-Type": "application/json"})
        self.ctx = self.http.app.state.ctx

    def post(self, path: str, want: int = 200, **body) -> dict:
        got = self.http.post(path, json=body)
        assert got.status_code == want, got.text
        return got.json()

    def add(self, *names: str) -> None:
        for n in names:
            self.post("/roster", player=n)

    def says(self, name: str, yes: bool) -> dict:
        return self.post("/roster/sharing", player=name, yes=yes)

    def row(self, name: str) -> dict:
        rows = self.http.get("/roster").json()["players"]
        return next(r for r in rows if r["name"].lower() == name.lower())

    def throw(self, *darts: str) -> None:
        for d in darts:
            mm = _mm(d)
            self.post("/throw", confirmed_mm=mm, proposed_mm=mm, source="model")

    def pull(self) -> None:
        self.post("/visit/new")

    def game(self, *players: str, mode: str = "x01", **cfg) -> str:
        cfg = {"players": list(players), "start": 301, **cfg}
        return self.post("/game/new", mode=mode, player=players[0], config=cfg)["run_id"]

    def leg_301(self, *others: list[str]) -> None:
        """The first seat checks 301 out in two visits; every other seat throws one visit."""
        self.throw("T20", "T20", "T20")
        self.pull()
        for darts in others:
            self.throw(*darts)
            self.pull()
        self.throw("T20", "T7", "D20")
        self.pull()

    def settle(self) -> None:
        sign_run.wait()
        self.ctx.telemetry.ship_events()
        self.sub.flush()
        self.sub.flush(time.time() + 700)

    def npub(self, name: str) -> str:
        got = self.ctx.player_npub(name)
        assert got
        return got

    def outside(self) -> str:
        """Everything that left the board or waits to."""
        queued = [self.sub.outbox.load(p) for p in self.sub.outbox.pending()]
        return json.dumps([self.central.posts, queued], default=str).lower()

    def kinds(self) -> list[str]:
        queued = [self.sub.outbox.load(p)["kind"] for p in self.sub.outbox.pending()]
        return [name for name, _ in self.central.posts] + queued

    def sent(self, kind: str) -> list[dict]:
        return [body for name, body in self.central.posts if name == kind]


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    import trainer.clock
    import trainer.pipeline.core as core
    for module in (trainer.clock, sign_run, core):
        monkeypatch.setattr(module, "clock_synced", lambda *a, **k: True, raising=False)


@pytest.fixture
def board(tmp_path):
    rig_key.load_or_create(str(tmp_path))
    return Board(tmp_path)


def assert_nothing_of(board: Board, name: str) -> None:
    text = board.outside()
    assert name.lower() not in text
    assert board.npub(name) not in text
    ident = identity.load(board.out, name)
    assert ident is not None
    assert ident.pubkey_xonly.hex() not in text


# --- nothing leaves without a yes ----------------------------------------------------------------

@pytest.mark.parametrize("said", [None, False])
def test_nothing_about_a_player_who_did_not_say_yes_leaves_the_board(board, said):
    board.add("Annika")
    if said is not None:
        board.says("Annika", said)
    board.game("Annika")
    board.leg_301()
    board.settle()
    assert_nothing_of(board, "Annika")
    assert not {"submit_throw", "post_highscore", "post_elo", "post_result", "post_identity_claim",
                "post_identity_prove"} & set(board.kinds())


def test_the_same_game_is_sent_after_a_yes(board):
    board.add("Annika")
    board.says("Annika", True)
    board.game("Annika")
    board.leg_301()
    board.settle()
    assert {"submit_throw", "post_highscore", "post_identity_claim", "post_identity_prove"} <= set(board.kinds())
    row = next(p for p in board.sent("post_highscore") if p["game_mode"] == "x01_301")
    assert row["player"] == "Annika" and row["player_npub"] == board.npub("Annika")


def test_the_game_still_counts_on_the_board(board):
    board.add("Annika")
    board.says("Annika", False)
    run = board.game("Annika")
    board.leg_301()
    local = board.http.get("/leaderboard", params={"mode": "x01_301", "scope": "board"}).json()
    assert "annika" in json.dumps(local).lower()
    assert board.http.get("/stats/run/" + run).status_code == 200


@pytest.mark.parametrize("mode,extra", [("x01", {}), ("cricket", {"variant": "score"})])
def test_the_opponent_is_sent_and_the_player_who_said_no_is_a_seat_without_a_name(board, mode, extra):
    board.add("Annika", "Bob")
    board.says("Annika", False)
    board.says("Bob", True)
    board.game("Bob", "Annika", mode=mode, **extra)
    if mode == "x01":
        board.leg_301(["T20", "T20", "T20"])
    else:
        for seat in range(2):
            for dart in ("T20", "T19", "T18"):
                board.throw(dart)
            board.pull()
        board.throw("T17", "T16", "T15"), board.pull()
        board.throw("S1", "S1", "S1"), board.pull()
        board.throw("25", "25", "25"), board.pull()
    board.settle()
    assert_nothing_of(board, "Annika")
    assert {t["player_id"].lower() for t in board.sent("submit_throw")} == {"bob"}


def test_a_match_with_a_player_who_said_no_is_not_ranked_and_not_sent_as_one(board):
    board.add("Annika", "Bob")
    board.says("Annika", False)
    board.says("Bob", True)
    got = board.post("/game/new", want=400, mode="match501", player="Bob",
                     config={"players": ["Bob", "Annika"], "legs": 1, "ranked": True})
    assert "Annika" in got["detail"] and "stay on this board" in got["detail"]
    board.game("Bob", "Annika", mode="match501", start=501, legs=1)
    board.throw("T20", "T20", "T20"), board.pull()
    board.throw("T20", "T20", "T20"), board.pull()
    board.throw("T20", "T20", "T20"), board.pull()
    board.throw("S1", "S1", "S1"), board.pull()
    board.throw("T20", "T19", "D12"), board.pull()
    board.settle()
    assert_nothing_of(board, "Annika")
    assert "post_elo" not in board.kinds()
    assert "post_highscore" in board.kinds()


def test_a_removed_dart_and_a_late_correction_stay_too(board):
    board.add("Annika")
    board.game("Annika")
    board.throw("T20", "T20", "T20")
    mm = _mm("T19")
    assert board.http.post("/correct", json={"contact_mm": mm}).status_code == 200
    board.pull()
    board.settle()
    assert_nothing_of(board, "Annika")
    assert "submit_throw" not in board.kinds() and "submit_removed" not in board.kinds()


def test_a_name_too_short_for_the_players_list_stays_on_the_board(board):
    board.game("Al", "Player 2")
    board.leg_301(["S1", "S1", "S1"])
    board.settle()
    assert "submit_throw" not in board.kinds()


# --- the log, a report, and questions to the server -----------------------------------------------

def test_the_log_goes_without_the_names_of_players_who_did_not_say_yes(board):
    board.add("Annika", "Bob")
    board.says("Bob", True)
    board.game("Annika", "Bob")
    board.throw("T20")
    board.settle()
    lines = [e for b in board.sent("post_events") for e in b["events"]]
    assert lines
    text = json.dumps(lines).lower()
    assert "annika" not in text and board.npub("Annika") not in text
    assert "bob" in text
    assert "annika" in open(board.ctx.elog_path).read().lower()     # the board's own log keeps it


def test_a_player_called_like_a_bed_does_not_change_the_log(board):
    board.add("Miss")
    got = send_consent.hide_people(board.ctx, [{"player": "Miss", "ring": "miss", "note": "Miss threw"}])
    assert got == [{"player": "a player", "ring": "miss", "note": "a player threw"}]


def test_a_report_goes_without_the_name(board):
    board.add("Annika")
    board.game("Annika")
    board.post("/feedback", text="the score is wrong", player="Annika",
               client={"mode": "x01", "players": ["Annika"], "last": "Annika 60"})
    assert "feedback" in board.kinds()
    assert_nothing_of(board, "Annika")


def test_the_server_is_not_asked_about_a_player_whose_games_stay_here(board):
    board.add("Annika", "Bob")
    board.says("Bob", True)
    assert board.http.get("/profile", params={"player": "Annika"}).json() == {"offline": True}
    assert not board.central.posts
    assert board.http.get("/profile", params={"player": "Bob"}).json()["xp"] == 1


# --- Player IDs and passes ------------------------------------------------------------------------

def test_the_board_signs_no_pass_for_a_player_before_a_yes(board):
    board.add("Annika")
    assert board_residents.ensure_for(board.ctx, time.time()) == []
    board.says("Annika", True)
    assert board_residents.ensure_for(board.ctx, time.time()) == [board.npub("Annika")]


def test_a_restart_proves_only_the_ids_of_players_who_said_yes(board, tmp_path):
    board.add("Annika", "Bob")
    board.says("Bob", True)
    again = Board(tmp_path)
    for p in again.sub.outbox.pending():
        again.sub.outbox.remove(p)
    again.sub.prove_identities()
    files = [again.sub.outbox.load(p)["payload"]["file"] for p in again.sub.outbox.pending()]
    assert len(files) == 1 and "bob" in files[0].lower()


# --- changing the answer --------------------------------------------------------------------------

def test_a_no_stops_what_is_waiting_and_what_comes_next(board):
    board.add("Annika")
    board.says("Annika", True)
    board.game("Annika")
    board.throw("T20", "T20", "T20")
    board.pull()
    assert "throw" in board.kinds()
    board.says("Annika", False)
    board.throw("T20", "T7", "D20")
    board.pull()
    board.settle()
    assert "submit_throw" not in board.kinds() and "post_highscore" not in board.kinds()
    kept = list((board.sub.outbox.dir / "orphaned").glob("*.json"))
    assert any(json.loads(p.read_text())["kind"] == "throw" for p in kept)     # kept, never deleted


def test_a_no_leaves_other_players_jobs_waiting(board):
    board.add("Annika", "Bob")
    board.says("Annika", True)
    board.says("Bob", True)
    board.game("Bob")
    board.throw("T20", "T20", "T20")
    board.pull()
    board.says("Annika", False)
    board.settle()
    assert "submit_throw" in board.kinds()


def test_a_yes_during_a_game_counts_from_the_next_one(board):
    board.add("Annika")
    board.game("Annika")
    board.throw("T20", "T20", "T20")
    board.pull()
    board.says("Annika", True)
    board.throw("T20", "T7", "D20")
    board.pull()
    board.settle()
    assert "submit_throw" not in board.kinds() and "post_highscore" not in board.kinds()
    board.game("Annika")
    board.throw("T20", "T20", "T20")
    board.pull()
    board.settle()
    assert "submit_throw" in board.kinds()


def test_a_restart_in_the_middle_keeps_the_game_on_the_board(board, tmp_path):
    board.add("Annika")
    board.game("Annika")
    board.throw("T20", "T20", "T20")
    board.pull()
    board.says("Annika", True)
    again = Board(tmp_path)
    again.post("/game/resume")
    again.throw("T20", "T7", "D20")
    again.pull()
    again.settle()
    assert "submit_throw" not in again.kinds() and "post_highscore" not in again.kinds()


def test_yes_after_a_no_gets_a_new_pass(board):
    from trainer import pass_end
    board.add("Annika")

    def current():
        pass_end.renew_residents(board.ctx, time.time())
        return sign_run._resident_event(board.ctx, board.npub("Annika"))
    assert current() is None
    board.says("Annika", True)
    first = current()
    assert first is not None
    board.says("Annika", False)
    assert board.ctx.stats.pass_has_end(first["id"])
    board.says("Annika", True)
    second = current()
    assert second is not None and second["id"] != first["id"]


# --- who has to be asked --------------------------------------------------------------------------

def test_the_board_asks_before_the_first_game_and_only_then(board):
    board.add("Annika", "Bob")
    board.says("Bob", True)
    board.post("/roster/global", player="Bob", show=False)
    got = board.post("/game/new", want=409, mode="x01", player="Annika", can_ask=True,
                     config={"players": ["Annika", "Bob"], "start": 301})
    assert got["code"] == "needs_answer" and got["players"] == ["Annika"]
    assert got["sending"] == {"host": "central.example", "photos": True}
    assert board.ctx.st.game is None
    board.says("Annika", False)
    board.post("/game/new", mode="x01", player="Annika", can_ask=True,
               config={"players": ["Annika", "Bob"], "start": 301})


def test_a_new_name_typed_into_a_game_is_asked_about_too(board):
    got = board.post("/game/new", want=409, mode="x01", player="Cat", can_ask=True,
                     config={"start": 301})
    assert got["players"] == ["Cat"]
    board.says("Cat", False)
    board.post("/game/new", mode="x01", player="Cat", can_ask=True, config={"start": 301})


def test_a_caller_that_cannot_ask_starts_and_the_game_stays_here(board):
    board.add("Annika")
    board.game("Annika")
    assert board.ctx.st.config[send_consent.SEATS_KEY] == [True]


def test_the_sender_refuses_a_player_who_did_not_say_yes_whoever_calls_it(board):
    """The last check: a caller that forgot to ask queues nothing, and the decision log says so."""
    board.add("Annika", "Bob")
    board.says("Bob", True)
    board.settle()
    before = len(board.sub.outbox.pending())
    board.sub.post_highscore({"player": "Annika", "game_mode": "x01_301", "metric": 6})
    board.sub.post_elo({"winner": "Bob", "loser": "Annika", "match_id": "m-1"})
    board.sub.submit_throw({"player_id": "Annika", "score": "T20"}, board.out)
    assert len(board.sub.outbox.pending()) == before
    log = [json.loads(line) for line in open(board.ctx.elog_path)]
    assert [e["kind"] for e in log if e["type"] == "upload_kept_here"] == ["highscore", "elo", "throw"]


def test_a_client_cannot_say_yes_through_the_games_settings(board):
    board.add("Annika")
    board.game("Annika", local_only=[False])
    assert board.ctx.st.config[send_consent.SEATS_KEY] == [True]


def test_a_board_without_a_server_asks_nobody(tmp_path):
    board = Board(tmp_path, sub=NullCentral())
    board.add("Annika")
    assert "sharing" not in board.row("Annika")
    board.post("/game/new", mode="x01", player="Annika", can_ask=True, config={"start": 301})
    assert send_consent.SEATS_KEY not in board.ctx.st.config


def test_the_lists_say_who_has_to_be_asked(board):
    board.add("Annika", "Bob", "Cat")
    board.says("Bob", True)
    board.says("Cat", False)
    assert [board.row(n)["sharing"] for n in ("Annika", "Bob", "Cat")] == ["ask", "yes", "no"]
    status = board.http.get("/identity/status", params={"player": "Annika"}).json()
    assert status["sharing"] == "ask"
    assert status["sending"] == {"host": "central.example", "photos": True}


def test_the_question_says_where_the_games_go_and_that_photos_go_with_them(board):
    want = {"host": "central.example", "photos": True}
    assert board.http.get("/roster").json()["sending"] == want
    assert board.post("/roster", player="Annika")["sending"] == want


def test_the_question_knows_that_dart_photos_are_switched_off(board):
    board.post("/settings/photos", send_dart_photos=False)
    assert board.http.get("/roster").json()["sending"] == {"host": "central.example", "photos": False}
    board.post("/settings/photos", send_dart_photos=True)
    assert board.http.get("/roster").json()["sending"] == {"host": "central.example", "photos": True}


def test_a_board_without_a_server_has_nothing_to_say_about_sending(tmp_path):
    board = Board(tmp_path, sub=NullCentral())
    assert "sending" not in board.http.get("/roster").json()
    assert "sending" not in board.post("/roster", player="Annika")


def test_the_answer_needs_a_name_the_board_can_keep(board):
    board.post("/roster/sharing", want=422, player="player", yes=True)
    board.post("/roster/sharing", want=422, player="Al", yes=True)


def test_a_tournament_match_asks_its_two_players_first(board):
    tid = board.post("/tournament/new", name="Cup", format="single_elim", legs_to_win=1)["tournament_id"]
    for name in ("Annika", "Bob"):
        board.post("/tournament/%s/entrant" % tid, name=name)
    board.post("/tournament/%s/draw" % tid)
    got = board.post("/tournament/%s/match/start" % tid, want=409, can_ask=True)
    assert got["code"] == "needs_answer" and sorted(got["players"]) == ["Annika", "Bob"]
    board.says("Annika", False)
    board.says("Bob", True)
    board.post("/roster/global", player="Bob", show=True)
    board.post("/tournament/%s/match/start" % tid, can_ask=True)
    assert board.ctx.st.config["ranked"] is False          # a ranked match needs both games sent


# --- the answer on the players list ---------------------------------------------------------------

def test_the_answer_is_kept_with_its_time_and_the_question(tmp_path):
    r = Roster(str(tmp_path))
    assert r.set_sharing("Annika", False, npub="npub1x", wording=1, ts=12.0)
    assert Roster(str(tmp_path)).sharing("annika") == {"ok": False, "npub": "npub1x", "ts": 12.0, "v": 1}
    assert Roster(str(tmp_path)).sharing("Bob") is None


def test_removing_a_player_keeps_a_no(tmp_path):
    r = Roster(str(tmp_path))
    r.set_sharing("Annika", False, npub=None, wording=1, ts=1.0)
    r.remove("Annika")
    assert not r.recent()
    r.remember("Annika")
    kept = r.sharing("Annika")
    assert kept is not None and kept["ok"] is False


def test_a_new_name_keeps_the_answer(tmp_path):
    r = Roster(str(tmp_path))
    r.set_sharing("Annika", True, npub="npub1x", wording=1, ts=1.0)
    r.rename("Annika", "Anni")
    kept = r.sharing("Anni")
    assert kept is not None and kept["ok"] is True


def test_someone_else_under_the_same_name_is_asked_again(board):
    board.add("Annika")
    board.says("Annika", True)
    board.post("/identity/forget", player="Annika")
    board.post("/identity/free", player="Annika")
    assert send_consent.state(board.ctx, "Annika") == "ask"


def test_the_answer_itself_is_not_on_the_players_list(board):
    board.add("Annika")
    board.says("Annika", True)
    assert board.row("Annika")["sharing"] == "yes"


# --- the result names this board's players who were never asked ------------------------------------

def test_the_result_names_its_players_who_never_answered(tmp_path):
    b = Board(tmp_path)
    b.add("Ann", "Bob", "Cat")
    b.says("Bob", False)
    b.says("Cat", True)
    run = b.game("Ann", "Bob", "Cat")
    b.leg_301(["T20"], ["T20"])
    got = b.http.get("/stats/run/%s" % run).json()
    assert got["unanswered"] == ["Ann"]
    assert got["sending"] == send_consent.terms(b.ctx)["sending"]
    # the hosted page's smaller answer carries it too
    assert b.http.get("/stats/run/%s?part=stats" % run).json()["unanswered"] == ["Ann"]
    b.says("Ann", True)
    assert "unanswered" not in b.http.get("/stats/run/%s" % run).json()


def test_an_online_opponent_is_never_named_as_unanswered(tmp_path):
    """The opponent's darts never met this board; a player of the same name on its list is someone
    else."""
    b = Board(tmp_path)
    b.add("Ann", "Bob")
    run = b.game("Ann")
    b.leg_301()
    ann = b.ctx.stats.throws(run)
    bob = [{**t, "context": {**(t.get("context") or {}), "thrower": "Bob"}} for t in ann[:3]]
    b.ctx.stats.finish_game(run, time.time(), 60.0, "x", {"players": ["Ann", "Bob"],
                                                          "journal_streams": {"Ann": ann, "Bob": bob}})
    got = b.http.get("/stats/run/%s" % run).json()
    assert {p["name"] for p in got["players"]} == {"ann", "bob"}
    assert got["unanswered"] == ["Ann"]


def test_a_board_without_a_server_names_nobody_on_the_result(tmp_path):
    b = Board(tmp_path, sub=NullCentral())
    b.add("Ann")
    run = b.game("Ann")
    b.leg_301()
    assert "unanswered" not in b.http.get("/stats/run/%s" % run).json()
