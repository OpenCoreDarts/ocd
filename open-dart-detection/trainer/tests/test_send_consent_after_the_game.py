"""Answers given after a game: its signed result follows them, a player who left can still say no, and
the newest answer counts, whether it was given on the board or with a phone pass."""
from __future__ import annotations

import json
import random
import time

import pytest

from trainer import identity, rig_key, send_consent, sign_run
from trainer.roster import last_no
from trainer.tests import test_send_consent
from trainer.tests.test_pass_ends import _guest, _home
from trainer.tests.test_send_consent import Board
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


def _visit(board: Board, *darts: str) -> None:
    board.throw(*darts)
    board.pull()


def _key(board: Board, name: str) -> str:
    ident = identity.load(board.out, name)
    assert ident is not None
    return ident.pubkey_xonly.hex()


def _names(board: Board, key: str) -> list[str]:
    return [kind for kind, body in board.central.posts if key in json.dumps(body, default=str)]


# --- a signed result --------------------------------------------------------------------------------

def _team_game(board: Board) -> None:
    _yes(board, *LINE_UP)
    board.central.caps = {"rig_key"}                    # the result waits: the server takes none yet
    _start(board)
    _finish_301(board)
    sign_run.wait()
    board.sub.flush()
    board.central.posts.clear()


def test_a_waiting_result_does_not_go_after_a_no_and_a_yes(board):
    _team_game(board)
    key = _key(board, "Annika")
    board.says("Annika", False)
    board.says("Annika", True)
    board.central.caps = {"rig_key", "delegation"}
    board.settle()
    assert board.sent("post_result") == []
    assert key not in json.dumps(board.sent("submit_throw") + board.sent("post_highscore"), default=str)


def test_a_waiting_result_goes_when_nobody_said_no(board):
    _team_game(board)
    board.says("Annika", True)                          # the same yes once more changes nothing
    board.central.caps = {"rig_key", "delegation"}
    board.settle()
    (sent,) = board.sent("post_result")
    assert _key(board, "Annika") in json.dumps(sent)


def test_the_opponents_score_goes_without_the_result_after_a_no_and_a_yes(board):
    _yes(board, "Annika", "Bob")
    board.game("Bob", "Annika")
    board.leg_301(["T20", "T20", "T20"])
    while not board.ctx.st.game.is_over:
        board.throw("S1")
    board.pull()
    sign_run.wait()
    key = _key(board, "Annika")
    board.says("Annika", False)
    board.says("Annika", True)
    board.settle()
    rows = [r for r in board.sent("post_highscore") if r["player"].lower() == "bob"]
    assert rows and not any("result_event" in r for r in rows)
    assert "post_highscore" not in _names(board, key)


# --- the board and the phone ------------------------------------------------------------------------

def _no_then_a_newer_pass(board: Board) -> dict:
    _guest(board.http, name="Cat", seed="cat", consent=True, now=int(time.time()) - 60)
    board.says("Cat", False)
    board.post("/roster/remove", player="Cat")
    grant, _, _ = _guest(board.http, name="Cat", seed="cat", consent=True, now=int(time.time()) + 20)
    assert send_consent.state(board.ctx, "Cat") == "yes"
    return grant


@pytest.mark.parametrize("ended", [False, True])
def test_a_newer_yes_from_the_phone_sends_the_next_game(board, ended):
    grant = _no_then_a_newer_pass(board)
    board.game("Cat")
    _visit(board, "T20", "T20", "T20")
    if ended:
        board.post("/game/abandon")
        board.ctx.guests.end(grant["grant_id"], time.time())
    board.settle()
    assert [t["score"] for t in _darts(board)] == ["T20"] * 3


def test_a_newer_no_on_the_board_still_wins_over_the_phone(board):
    _no_then_a_newer_pass(board)
    board.game("Cat")
    _visit(board, "T20", "T20", "T20")
    board.says("Cat", False)
    board.settle()
    assert _darts(board) == []


@pytest.mark.parametrize("ended", [False, True])
def test_a_no_right_after_a_pass_counts_when_the_phones_clock_is_ahead(board, ended):
    grant, _, _ = _guest(board.http, name="Cat", seed="cat", consent=True, now=int(time.time()) + 60)
    npub = board.npub("Cat")
    if ended:
        board.ctx.guests.end(grant["grant_id"], time.time())
    board.says("Cat", False)
    assert send_consent.said_no(board.ctx, "Cat") is True
    assert send_consent.said_no(board.ctx, npub) is True


@pytest.mark.parametrize("ahead", [-60, 120])
@pytest.mark.parametrize("no_first", [False, True])
def test_a_yes_on_the_board_after_a_yes_by_phone_is_the_same_yes(board, ahead, no_first):
    """The game was covered by the pass all along, so its result still goes. A no in between counts."""
    _guest(board.http, name="Cat", seed="cat", consent=True, now=int(time.time()) + ahead)
    npub, started = board.npub("Cat"), time.time()
    if no_first:
        board.says("Cat", False)
    board.says("Cat", True)
    assert send_consent.said_no(board.ctx, npub, started) is no_first
    assert send_consent.said_no(board.ctx, npub) is False


@pytest.mark.parametrize("back", [False, True])
@pytest.mark.parametrize("how", ["guest", "made here"])
def test_a_no_stays_known_after_a_yes_and_remove(board, how, back):
    """Remove forgets the yes. The no, given after a game, still keeps that game's result here."""
    if how == "guest":
        _guest(board.http, name="Cat", seed="cat", consent=True)
    else:
        _yes(board, "Cat")
    npub, started = board.npub("Cat"), time.time()
    board.says("Cat", False)
    board.says("Cat", True)
    board.post("/roster/remove", player="Cat")
    if back:
        if how == "guest":
            _guest(board.http, name="Cat", seed="cat", consent=True)
        board.says("Cat", True)
    assert send_consent.said_no(board.ctx, npub, started) is True
    assert send_consent.said_no(board.ctx, npub, time.time() + 1) is False, "the next game is covered"
    assert "cat" not in _listed(board)[0] or back


def test_a_player_who_comes_back_after_remove_is_asked_again(board):
    _yes(board, "Bob")
    board.says("Bob", False)
    board.says("Bob", True)
    npub = board.npub("Bob")
    assert send_consent.refused_key(board.ctx, npub) is False
    board.post("/roster/remove", player="Bob")
    board.add("Bob")
    assert send_consent.answer(board.ctx, "Bob") is None and send_consent.needs_answer(board.ctx, "Bob")
    assert send_consent.refused_key(board.ctx, npub) is True, "until they answer, like anybody never asked"


def test_a_no_under_one_name_is_known_after_a_yes_under_another(board):
    roster, npub = board.ctx.roster, "npub1cat"
    for name, ok, ts in (("Cat", False, 100.0), ("Catrin", True, 200.0)):
        assert roster.set_sharing(name, ok, npub=npub, wording=send_consent.WORDING, ts=ts,
                                  to=send_consent.host(board.ctx))
    assert last_no(roster.sharing_of(npub)) == 100.0
    assert send_consent.said_no(board.ctx, npub, 50.0) is True
    assert send_consent.said_no(board.ctx, npub, 250.0) is False


def test_a_no_is_not_handed_to_the_next_player_with_that_name(board):
    roster = board.ctx.roster
    for npub, ok, ts in (("npub1cat", False, 100.0), ("npub1other", True, 200.0)):
        assert roster.set_sharing("Cat", ok, npub=npub, wording=send_consent.WORDING, ts=ts,
                                  to=send_consent.host(board.ctx))
    assert last_no(roster.sharing_of("npub1other")) is None


def test_an_answer_stored_by_an_older_version_covers_no_game_before_it(board):
    """It does not say whether a no came first."""
    _guest(board.http, name="Cat", seed="cat", consent=True)
    npub, started = board.npub("Cat"), time.time()
    board.says("Cat", True)
    row = next(r for r in board.ctx.roster.every_row() if r["name"] == "cat")
    row["sharing"].pop("no", None)
    assert send_consent.said_no(board.ctx, npub, started) is True


def test_a_yes_on_the_board_does_not_reach_back_to_a_pass_that_is_over(board):
    grant, _, _ = _guest(board.http, name="Cat", seed="cat", consent=True)
    board.ctx.guests.end(grant["grant_id"], time.time())
    _guest(board.http, name="Cat", seed="cat", consent=False)
    started = time.time()
    board.sub.outbox.enqueue("highscore", {"player": "Cat", "game_mode": "x01_301"})   # from before the question
    board.says("Cat", True)
    board.settle()
    assert board.sent("post_highscore") == []
    assert send_consent.said_no(board.ctx, board.npub("Cat"), started) is True


def test_a_new_pass_right_after_a_no_counts_when_the_phones_clock_is_ahead(board):
    _guest(board.http, name="Cat", seed="cat", consent=True, now=int(time.time()) + 120)
    board.says("Cat", False)
    board.post("/roster/remove", player="Cat")
    _guest(board.http, name="Cat", seed="cat", consent=True, now=int(time.time()) + 121)
    board.game("Cat")
    _visit(board, "T20", "T20", "T20")
    board.settle()
    assert [t["score"] for t in _darts(board)] == ["T20"] * 3


# --- a player who was taken off the board --------------------------------------------------------------

def _left_the_board(board: Board, how: str) -> str:
    """This player played with a yes, then Remove took them off the list. Returns their name now."""
    name = "Cat"
    if how == "guest":
        _guest(board.http, name="Cat", seed="cat", consent=True)
    elif how == "household":
        _home(board.http, name="Cat", seed="cat", consent=True)
    else:
        _yes(board, "Cat")
    board.game("Cat")
    _visit(board, "T20", "T20", "T20")
    board.post("/game/abandon")
    if how == "renamed":
        name = "Catrin"
        board.post("/identity/rename", player="Cat", new_name=name)
    if how in ("own ID", "renamed"):
        board.post("/identity/forget", player=name)
    board.post("/roster/remove", player=name)
    return name


def _listed(board: Board) -> tuple[set[str], list[str]]:
    body = board.http.get("/roster").json()
    return {p["name"].lower() for p in body["players"]}, body.get("still_sends", [])


@pytest.mark.parametrize("how", ["guest", "own ID", "made here", "household", "renamed"])
def test_the_players_list_offers_the_no_for_a_player_who_left(board, how):
    name = _left_the_board(board, how)
    names, still = _listed(board)
    assert name.lower() not in names
    assert [n.lower() for n in still] == [name.lower()]
    board.says(still[0], False)
    names, still = _listed(board)
    assert name.lower() not in names and still == [], "the no does not put the player back on the list"
    board.settle()
    assert _darts(board) == []


@pytest.mark.parametrize("how", ["guest", "own ID", "made here", "household", "renamed"])
def test_a_no_after_the_last_game_went_does_not_put_the_player_back(board, how):
    name = _left_the_board(board, how)
    (shown,) = _listed(board)[1]
    board.settle()
    board.says(shown, False)
    assert name.lower() not in _listed(board)[0]


def test_the_name_on_the_card_is_the_one_the_player_typed(board):
    _left_the_board(board, "own ID")
    assert _listed(board)[1] == ["Cat"]
    assert board.http.get("/identity/status", params={"player": "Cat"}).json()["still_sends"] is True


def test_the_players_list_offers_nothing_once_everything_went(board):
    _left_the_board(board, "own ID")
    board.settle()
    assert len(_darts(board)) == 3
    assert _listed(board)[1] == []


def test_the_players_list_offers_the_no_only_for_a_player_of_this_board_who_left(board):
    _yes(board, "Bob")
    board.game("Bob", "Player 2")
    _visit(board, "T20", "T20", "T20")
    _visit(board, "S1", "S1", "S1")
    assert _listed(board)[1] == [], "Bob is on the list, and a seat is nobody"
    board.sub.outbox.enqueue("highscore", {"player": "Player 7", "game_mode": "x01_301"})
    assert _listed(board)[1] == []
    board.says("Bob", False)
    board.post("/roster/remove", player="Bob")
    board.sub.outbox.enqueue("highscore", {"player": "Bob", "game_mode": "x01_301"})
    assert _listed(board)[1] == [], "Bob said no: nothing of theirs is sent"


def test_an_opponent_with_the_name_of_a_former_guest_is_not_offered(board):
    grant, _, _ = _guest(board.http, name="Cat", seed="cat", consent=True)
    board.ctx.guests.end(grant["grant_id"], time.time())
    board.post("/roster/remove", player="Cat")
    _yes(board, "Bob")
    match = {"winner": "Bob", "loser": "Cat", "winner_npub": board.npub("Bob"), "loser_npub": "npub1someoneelse"}
    board.sub.outbox.enqueue("elo", {**match, "run_id": "r-1"}, asked=board.sub.asked_for())
    assert _listed(board)[1] == []
    board.sub.outbox.enqueue("elo", {**match, "run_id": "r-2", "loser_npub": board.ctx.bound_npub("Cat")},
                             asked=board.sub.asked_for())
    assert _listed(board)[1] == ["Cat"]


@pytest.mark.parametrize("join", [_guest, _home])
def test_a_player_who_comes_back_with_a_new_pass_is_on_the_list_again(board, join):
    grant, _, _ = join(board.http, name="Cat", seed="cat", consent=True)
    board.says("Cat", False)
    board.ctx.guests.end(grant["grant_id"], time.time())
    board.post("/roster/remove", player="Cat")
    assert "cat" not in _listed(board)[0]
    if join is _guest:
        _guest(board.http, name="Cat", seed="cat", consent=True, now=int(time.time()) + 5)
    else:
        from trainer.tests.test_pass_ends import _approve_home
        _approve_home(board.http, name="Cat", seed="cat", consent=True)
    assert "cat" in _listed(board)[0]


# --- the bull-off ------------------------------------------------------------------------------------

@pytest.mark.parametrize("restart", [False, True])
def test_a_no_during_the_bull_off_holds_for_the_match(board, tmp_path, restart):
    _yes(board, "Annika", "Bob")
    board.post("/game/new", mode="match501", player="Bob",
               config={"players": ["Bob", "Annika"], "legs": 3, "start": 501, "starter_mode": "bulloff_nearest"})
    assert board.ctx.st.game.name == "bulloff"
    board.says("Annika", False)
    board.says("Annika", True)
    pick = random.Random(3)
    for _ in range(40):
        if board.ctx.st.game.name != "bulloff":
            break
        _visit(board, pick.choice(["25", "S1", "S20", "T20"]))
    assert board.ctx.st.game.name != "bulloff"
    if restart:
        _visit(board, "S1", "S1", "S1")
        board.settle()
        sent = {t["player_id"].lower() for t in _darts(board)}
        assert "annika" not in sent
        board = Board(tmp_path)
        assert board.http.post("/game/resume", json={}).status_code == 200
    for _ in range(4):
        _visit(board, "S1", "S1", "S1")
    board.settle()
    assert {t["player_id"].lower() for t in _darts(board)} == {"bob"}


# --- a damaged file -----------------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["", "{\"kind\": \"thr", "[]", "null", "{\"kind\": \"throw\"}"])
def test_a_damaged_job_file_does_not_stop_the_others(board, text):
    _yes(board, "Bob")
    bad = board.sub.outbox.dir / "0000000000001-0001.json"
    bad.write_text(text)
    board.game("Bob")
    _visit(board, "T20", "T20", "T20")
    board.settle()
    assert len(_darts(board)) == 3
    assert not bad.exists()
    assert [p.read_text() for p in (board.sub.outbox.dir / "orphaned").glob("*.json")] == [text]
