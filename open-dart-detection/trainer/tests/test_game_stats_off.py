"""Game-start policy for Stats opt-out and per-player X01 starts."""

import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.tests.test_server_boards import _Sub, _frames


def _client(tmp_path):
    app = create_app(
        str(tmp_path),
        capture_fn=_frames,
        ts_fn=lambda: "1",
        submitter=_Sub(),
        telemetry_start=False,
    )
    return TestClient(app), app


def _new_x01(client, config):
    return client.post(
        "/game/new",
        json={"mode": "x01", "player": "Ann", "config": config},
    )


def test_x01_accepts_per_player_start_list(tmp_path):
    client, app = _client(tmp_path)
    response = _new_x01(
        client,
        {"players": ["Ann", "Bob"], "start": [501, 301]},
    )
    assert response.status_code == 200
    assert [game.start for game in app.state.test_hooks["st"].game.games] == [501, 301]


@pytest.mark.parametrize(
    "start",
    (
        [501],
        [501, 40],
        [501, "301"],
        "501",
    ),
)
def test_x01_rejects_invalid_per_player_start(tmp_path, start):
    client, _ = _client(tmp_path)
    response = _new_x01(
        client,
        {"players": ["Ann", "Bob"], "start": start},
    )
    assert response.status_code == 400


def test_stats_off_defaults_from_each_players_roster_switch(tmp_path):
    client, app = _client(tmp_path)
    assert client.post(
        "/roster/stats",
        json={"player": "Ann", "enabled": False},
    ).status_code == 200

    response = _new_x01(client, {"players": ["Ann", "Bob"], "start": 501})
    assert response.status_code == 200
    assert app.state.test_hooks["st"].config["stats_off"] == [True, False]


def test_stats_off_is_omitted_when_every_player_records_stats(tmp_path):
    client, app = _client(tmp_path)
    response = _new_x01(client, {"players": ["Ann", "Bob"], "start": 501})
    assert response.status_code == 200
    assert "stats_off" not in app.state.test_hooks["st"].config


def test_explicit_stats_off_overrides_roster_defaults(tmp_path):
    client, app = _client(tmp_path)
    assert client.post(
        "/roster/stats",
        json={"player": "Ann", "enabled": False},
    ).status_code == 200

    response = _new_x01(
        client,
        {
            "players": ["Ann", "Bob"],
            "start": 501,
            "stats_off": [False, True],
        },
    )
    assert response.status_code == 200
    assert app.state.test_hooks["st"].config["stats_off"] == [False, True]


@pytest.mark.parametrize(
    "stats_off",
    (
        [True],
        [True, 0],
        True,
    ),
)
def test_stats_off_requires_one_bool_per_player(tmp_path, stats_off):
    client, _ = _client(tmp_path)
    response = _new_x01(
        client,
        {
            "players": ["Ann", "Bob"],
            "start": 501,
            "stats_off": stats_off,
        },
    )
    assert response.status_code == 400


def test_ranked_match_refuses_a_stats_opt_out(tmp_path):
    client, _ = _client(tmp_path)
    from trainer.tests.test_identity_endpoints import tapped
    for player in ("Alice", "Bobby"):
        assert tapped(client, client.post(
            "/identity/new",
            json={"player": player},
        )).status_code == 200
    assert client.post(
        "/roster/stats",
        json={"player": "Alice", "enabled": False},
    ).status_code == 200

    response = client.post(
        "/game/new",
        json={
            "mode": "match501",
            "player": "Alice",
            "config": {
                "players": ["Alice", "Bobby"],
                "legs": 2,
                "ranked": True,
            },
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Ranked matches require Stats ON for both players"
