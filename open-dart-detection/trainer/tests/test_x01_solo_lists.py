"""POST /game/new x01 with ONE player and per-player lists (Play's solo Handicap used to send
`start: [n]`). The route accepts a list as long as the players; a solo game is a plain X01, so a
one-player list is that player's scalar. It used to crash X01.init (`int([301])`), and a solo
`double_out: [False]` played double-out (`bool([False])` is True)."""
from fastapi.testclient import TestClient

from trainer.central_client import NullCentral
from trainer.server import create_app
from trainer.tests.test_server_boards import _frames


def _client(tmp_path):
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                 submitter=NullCentral(), telemetry_start=False))


def _new(c, cfg):
    return c.post("/game/new", json={"mode": "x01", "player": "ann", "config": {"players": ["ann"], **cfg}})


def test_a_one_player_list_of_starts_is_that_players_start(tmp_path):
    c = _client(tmp_path)
    r = _new(c, {"start": [301]})
    assert r.status_code == 200, r.text
    assert r.json()["state"]["score"] == 301


def test_a_one_player_list_of_outs_is_that_players_out(tmp_path):
    c = _client(tmp_path)
    r = _new(c, {"start": [170], "double_out": [False]})
    assert r.status_code == 200, r.text
    st = c.get("/status").json()["state"]
    assert st["score"] == 170 and st["out"] == "straight"


def test_a_one_player_list_that_is_not_one_valid_answer_is_refused(tmp_path):
    c = _client(tmp_path)
    assert _new(c, {"start": [301, 501]}).status_code == 400        # two starts for one player
    assert _new(c, {"start": [302]}).status_code == 400             # not a start the board offers
    assert _new(c, {"double_out": ["no"]}).status_code == 400       # an out is true or false
    assert _new(c, {"double_out": [True, False]}).status_code == 400


def test_scalars_and_multi_player_lists_are_unchanged(tmp_path):
    c = _client(tmp_path)
    assert _new(c, {"start": 501, "double_out": False}).json()["state"]["score"] == 501
    r = c.post("/game/new", json={"mode": "x01", "player": "ann", "config": {
        "players": ["ann", "bob"], "start": [301, 501], "double_out": [True, False]}})
    assert r.status_code == 200, r.text
    per = r.json()["state"]["per_player"]
    assert [p["score"] for p in per] == [301, 501]
