"""A player's opt-out of local Stats recording."""

from fastapi.testclient import TestClient

from trainer.roster import Roster
from trainer.server import create_app
from trainer.tests.test_server_boards import _Sub, _frames


def _app(tmp_path):
    return TestClient(
        create_app(
            str(tmp_path),
            capture_fn=_frames,
            ts_fn=lambda: "1",
            submitter=_Sub(),
            telemetry_start=False,
        )
    )


def test_roster_records_stats_by_default_and_persists_an_opt_out(tmp_path):
    roster = Roster(str(tmp_path))
    roster.remember("Ann", ts=1.0)
    assert roster.records_stats("ann") is True
    assert roster.records_stats("never seen") is True
    assert roster.records_stats(None) is True

    assert roster.set_stats(" ANN ", False) is True
    assert roster.records_stats("Ann") is False
    assert Roster(str(tmp_path)).records_stats("ann") is False
    assert roster.recent()[0]["no_stats"] is True

    assert roster.set_stats("ann", True) is True
    assert roster.records_stats("ann") is True
    assert "no_stats" not in roster.recent()[0]


def test_roster_set_stats_refuses_a_non_name(tmp_path):
    roster = Roster(str(tmp_path))
    assert roster.set_stats("player", False) is False
    assert roster.set_stats("ab", False) is False


def test_route_sets_and_clears_the_switch(tmp_path):
    client = _app(tmp_path)
    response = client.post("/roster/stats", json={"player": "Ann", "enabled": False})
    assert response.status_code == 200
    player = next(p for p in response.json()["players"] if p["name"] == "Ann")
    assert player["no_stats"] is True

    response = client.get("/roster")
    player = next(p for p in response.json()["players"] if p["name"] == "Ann")
    assert player["no_stats"] is True

    response = client.post("/roster/stats", json={"player": "ann", "enabled": True})
    assert response.status_code == 200
    player = next(p for p in response.json()["players"] if p["name"] == "Ann")
    assert "no_stats" not in player


def test_route_refuses_reserved_and_short_names(tmp_path):
    client = _app(tmp_path)
    assert client.post(
        "/roster/stats", json={"player": "player", "enabled": False}
    ).status_code == 422
    assert client.post(
        "/roster/stats", json={"player": "ab", "enabled": False}
    ).status_code == 422
