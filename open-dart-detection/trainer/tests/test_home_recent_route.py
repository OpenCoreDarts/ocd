"""GET /home/recent — the home screen's recent games from local stats.db (offline)."""
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.stats.store import StatsStore


def _app(tmp_path):
    return TestClient(create_app(
        str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1", telemetry_start=False))


def test_unknown_player_is_an_empty_but_valid_payload(tmp_path):
    r = _app(tmp_path).get("/home/recent?player=nobody")
    assert r.status_code == 200
    assert r.json() == {"player": "nobody", "x01_avg": None, "x01_n": 0, "recent": [], "practice": None}


def test_a_finished_game_is_listed_with_its_result_and_settings(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("r1", "bobs_27", {"players": ["ann"]}, "ann", "rig", 100.0)
    s.finish_game("r1", 400.0, 412.0, "higher_better", {"players": ["ann"]})
    s.close()
    body = _app(tmp_path).get("/home/recent?player=Ann").json()
    assert [e["mode"] for e in body["recent"]] == ["bobs_27"]
    e = body["recent"][0]
    assert e["last"] == {"kind": "value", "value": 412.0}
    assert e["best"] == 412.0 and e["config"]["players"] == ["ann"]


def test_home_recent_drops_a_two_player_game_marked_trainer_and_keeps_a_one_player_one(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("r2", "x01", {"players": ["ann", "bob"], "start": 501, "origin": "trainer"},
               "ann", "rig", 100.0)
    s.finish_game("r2", 200.0, 21.0, "lower_better", {"players": ["ann", "bob"], "winner": "ann"})
    s.new_game("r1", "x01", {"players": ["ann"], "start": 501, "origin": "trainer"},
               "ann", "rig", 300.0)
    s.finish_game("r1", 400.0, 18.0, "lower_better", {"players": ["ann"]})
    s.close()
    body = _app(tmp_path).get("/home/recent?player=ann").json()
    assert [e["config"]["players"] for e in body["recent"]] == [["ann"]]


def test_the_practice_tile_rides_the_same_request(tmp_path):
    """Home stays one request: the tile is in /home/recent's answer."""
    import time
    s = StatsStore(str(tmp_path))
    now = time.time()
    s.new_game("r1", "count_up", {"players": ["ann"]}, "ann", "rig", now - 200)
    s.finish_game("r1", now - 100, 300.0, "higher_better", {})
    s.close()
    p = _app(tmp_path).get("/home/recent?player=ann").json()["practice"]
    assert {w["label"]: w["n"] for w in p["last7"]} == {"Scoring": 1, "Doubles": 0, "Around": 0, "Match": 0}
    assert p["focus"]["line"] == "No doubles drill in the last 7 days."
