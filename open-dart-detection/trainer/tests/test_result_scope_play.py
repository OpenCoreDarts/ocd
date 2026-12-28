"""What a result may show follows what each dart was allowed when it was thrown.

The switch, the groups and the roster can all change between the last dart and the signature: a
board restarts, a player is renamed, a match is reopened. The stored darts do not change.
"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from trainer import board_residents, identity, rig_key, sign_run
from trainer.central_client import Submitter
from trainer.ocd_verify import base_run
from trainer.outbox import Outbox
from trainer.server import create_app
from trainer.tests.test_send_dart_photos import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "board-a"
T20 = {"x": 0.0, "y": 103.0}
D20 = {"x": 0.0, "y": 166.0}
OUTSIDE = {"x": 0.0, "y": 200.0}


class Central:
    base = "https://central.example"
    token = "t"

    def __init__(self) -> None:
        self.caps = {"rig_key", "delegation", "result_scope"}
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
            return {"ok": True, "scope": "stored"}
        return send

    def scopes(self) -> list[dict]:
        return [body["result_scope"]["seats"] for name, body in self.posts
                if name in ("post_result", "post_highscore", "post_elo") and "result_scope" in body]


class Board:
    """The real app on one data folder. A second one on the same folder is that board restarted."""

    def __init__(self, out) -> None:
        self.central = Central()
        self.sub = Submitter(self.central, Outbox(str(out)), auto_flush=False, rig_id=RIG)
        self.http = TestClient(
            create_app(str(out), submitter=self.sub, capture_fn=_frames, ts_fn=lambda: "1",
                       telemetry_start=False, rig_id=RIG),
            headers={"Content-Type": "application/json"})
        self.ctx = self.http.app.state.ctx

    def post(self, path: str, **body) -> dict:
        answer = self.http.post(path, json=body)
        assert answer.status_code == 200, answer.text
        return answer.json()

    def throw(self, mm: dict) -> None:
        self.post("/throw", confirmed_mm=mm, proposed_mm=mm, source="model")

    def game(self, mode: str = "x01", **config) -> str:
        config = {"players": ["Ann", "Bob"], "start": 501, **config}
        return self.post("/game/new", mode=mode, player=config["players"][0], config=config)["run_id"]

    def visit(self, *darts: dict) -> None:
        for mm in darts:
            self.throw(mm)
        self.post("/visit/new")

    def show(self, name: str, on: bool) -> None:
        self.post("/roster/global", player=name, show=on)

    def leave(self, group: str) -> None:
        self.post("/settings/groups/remove", hash=group)

    def settle(self) -> None:
        sign_run.wait()
        self.sub.flush()
        self.sub.flush(time.time() + 700)

    def scope(self, run: str) -> dict:
        sign_run.wait()
        held = self.ctx.stats.result_scope(base_run(run))
        assert held is not None
        return held["seats"]


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    import trainer.clock
    import trainer.pipeline.core as core
    for module in (trainer.clock, sign_run, core):
        monkeypatch.setattr(module, "clock_synced", lambda *a, **k: True, raising=False)


@pytest.fixture
def board(tmp_path):
    rig_key.load_or_create(str(tmp_path))
    first = Board(tmp_path)
    first.game()
    first.post("/game/abandon")
    board_residents.ensure(str(tmp_path), RIG, time.time(),
                           name_of=board_residents.names_from(first.ctx))
    first.settle()
    first.central.posts.clear()
    return first


def test_a_run_played_with_global_off_stays_off_when_it_is_signed_after_a_restart(board, tmp_path):
    board.show("Ann", False)
    run = board.game()
    board.visit(T20, T20, T20)
    board.visit(T20)
    again = Board(tmp_path)
    again.show("Ann", True)
    again.game(players=["Bob"])
    again.settle()
    assert again.scope(run) == {"0": ["seen", "noglobal"], "1": ["seen"]}
    assert again.central.scopes() == [again.scope(run)]


def test_a_rename_does_not_lose_the_mark(board, tmp_path):
    board.show("Ann", False)
    run = board.game()
    board.visit(T20, T20, T20)
    board.visit(T20)
    again = Board(tmp_path)
    again.post("/identity/rename", player="Ann", new_name="Alex")
    again.game(players=["Bob"])
    assert again.scope(run) == {"0": ["seen", "noglobal"], "1": ["seen"]}


def test_a_group_joined_after_the_game_does_not_get_it(board, tmp_path):
    before = board.post("/settings/groups", passphrase="first long phrase", name="House")["hash"]
    run = board.game()
    board.visit(T20, T20, T20)
    board.visit(T20)
    again = Board(tmp_path)
    again.post("/settings/groups", passphrase="second long phrase", name="Friday")
    again.game(players=["Bob"])
    assert again.scope(run) == {"0": ["seen", "group:" + before], "1": ["seen", "group:" + before]}


def test_a_group_joined_in_the_middle_of_a_game_does_not_get_it(board):
    run = board.game()
    board.visit(T20, T20, T20)
    joined = board.post("/settings/groups", passphrase="first long phrase", name="House")["hash"]
    board.visit(T20)
    board.visit(T20)
    board.post("/game/abandon")
    assert board.scope(run) == {"0": ["seen"], "1": ["seen", "group:" + joined]}


def test_a_group_left_in_the_middle_of_a_game_does_not_get_it(board):
    left = board.post("/settings/groups", passphrase="first long phrase", name="House")["hash"]
    run = board.game()
    board.visit(T20, T20, T20)
    board.visit(T20)
    board.leave(left)
    board.visit(T20)
    board.post("/game/abandon")
    assert board.scope(run) == {"0": ["seen"], "1": ["seen"]}


def test_a_group_left_before_a_reopened_match_goes_on_does_not_keep_it(board):
    left = board.post("/settings/groups", passphrase="first long phrase", name="House")["hash"]
    run = board.game("match501", legs=1, start=40, starter_mode="off", leg_starter=0)
    board.throw(D20)
    board.settle()
    assert board.scope(run)["0"] == ["seen", "group:" + left]
    board.post("/undo")
    board.leave(left)
    board.visit(OUTSIDE, OUTSIDE)
    board.visit(T20)
    board.throw(D20)
    board.settle()
    assert board.scope(run) == {"0": ["seen"], "1": ["seen"]}
    assert board.central.scopes()[-1] == board.scope(run)


def test_a_stored_seat_that_threw_nothing_shows_nothing(board, tmp_path):
    board.post("/settings/groups", passphrase="first long phrase", name="House")
    run = board.game()
    board.visit(T20, T20, T20)
    again = Board(tmp_path)
    again.game(players=["Bob"])
    assert again.scope(run)["1"] == ["seen", "noglobal"]


def test_global_turned_on_before_the_last_dart_does_not_release_the_game(board):
    board.show("Ann", False)
    run = board.game()
    board.visit(T20, T20, T20)
    board.show("Ann", True)
    board.visit(T20)
    board.post("/game/abandon")
    assert board.scope(run) == {"0": ["seen", "noglobal"], "1": ["seen"]}


def test_a_reopened_match_takes_a_switch_turned_off_since(board):
    run = board.game("match501", legs=1, start=40, starter_mode="off", leg_starter=0)
    board.throw(D20)
    board.settle()
    assert board.scope(run) == {"0": ["seen"], "1": ["seen"]}
    board.central.posts.clear()
    board.post("/undo")
    board.show("Bob", False)
    board.visit(OUTSIDE, OUTSIDE)
    board.visit(T20)
    board.throw(D20)
    board.settle()
    assert board.scope(run) == {"0": ["seen"], "1": ["seen", "noglobal"]}
    assert board.central.scopes()[-1] == board.scope(run)


def test_a_switch_turned_off_after_the_game_leaves_it_as_it_was(board):
    run = board.game("match501", legs=1, start=40, starter_mode="off", leg_starter=0)
    board.throw(D20)
    board.settle()
    board.show("Ann", False)
    board.show("Bob", False)
    board.game(players=["Bob"])
    assert board.scope(run) == {"0": ["seen"], "1": ["seen"]}


@pytest.mark.parametrize("mode, before, last", [("match501", [], D20), ("golf", [T20] * 3, T20)])
def test_the_same_darts_again_still_send_the_new_mark(board, mode, before, last):
    extra = {"legs": 1, "start": 40, "starter_mode": "off", "leg_starter": 0} if mode == "match501" \
        else {"holes": 1}
    run = board.game(mode, **extra)
    if before:
        board.visit(*before)
        board.throw(T20)
        board.throw(T20)
    board.throw(last)
    assert board.ctx.st.game.is_over
    board.settle()
    board.central.posts.clear()
    board.post("/undo")
    board.show("Bob", False)
    board.throw(last)
    assert board.ctx.st.game.is_over
    board.settle()
    assert board.scope(run)["1"] == ["seen", "noglobal"]
    assert board.central.scopes()[-1] == board.scope(run)
