"""HTTP validation for config.teams."""
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.tests.test_server_boards import _Sub, _frames


TEAMS = [["Ann", "Cat"], ["Bob", "Dan"]]
PLAYERS = ["Ann", "Bob", "Cat", "Dan"]


def _client(tmp_path):
    app = create_app(
        str(tmp_path),
        capture_fn=_frames,
        ts_fn=lambda: "1",
        submitter=_Sub(),
        telemetry_start=False,
    )
    return TestClient(app), app


def test_x01_teams_starts_and_exposes_state(tmp_path):
    client, app = _client(tmp_path)
    r = client.post("/game/new", json={
        "mode": "x01", "player": "Ann",
        "config": {"players": PLAYERS, "teams": TEAMS, "start": 501},
    })
    assert r.status_code == 200, r.text
    g = app.state.test_hooks["st"].game
    st = g.state()
    assert st["teams"] == TEAMS
    assert st["current_player"] == "Ann"
    assert st["current_team"] == 0


def test_cricket_teams_starts(tmp_path):
    client, app = _client(tmp_path)
    r = client.post("/game/new", json={
        "mode": "cricket", "player": "Ann",
        "config": {"players": PLAYERS, "teams": TEAMS, "variant": "score"},
    })
    assert r.status_code == 200, r.text
    st = app.state.test_hooks["st"].game.state()
    assert st["teams"] == TEAMS
    assert len(st["per_team"]) == 2


def test_ranked_plus_teams_refused(tmp_path):
    client, _ = _client(tmp_path)
    from trainer.tests.test_identity_endpoints import tapped
    for p in ("Alice", "Bobby", "Carla", "Derek"):
        assert tapped(client, client.post("/identity/new", json={"player": p})).status_code == 200
    r = client.post("/game/new", json={
        "mode": "match501", "player": "Alice",
        "config": {
            "players": ["Alice", "Bobby", "Carla", "Derek"],
            "teams": [["Alice", "Carla"], ["Bobby", "Derek"]],
            "legs": 2, "ranked": True, "starter_mode": "off", "leg_starter": 0,
        },
    })
    assert r.status_code == 400
    assert "team" in r.json()["detail"].lower() or "ranked" in r.json()["detail"].lower()


def test_invalid_teams_shape_refused(tmp_path):
    client, _ = _client(tmp_path)
    r = client.post("/game/new", json={
        "mode": "x01", "player": "Ann",
        "config": {"players": PLAYERS, "teams": [["Ann", "Cat"]], "start": 501},
    })
    assert r.status_code == 400


def test_teams_name_not_in_players_refused(tmp_path):
    client, _ = _client(tmp_path)
    r = client.post("/game/new", json={
        "mode": "x01", "player": "Ann",
        "config": {
            "players": PLAYERS,
            "teams": [["Ann", "Cat"], ["Bob", "Eve"]],
            "start": 501,
        },
    })
    assert r.status_code == 400


def test_route_canonicalizes_team_grouped_players_and_stats_off(tmp_path):
    """Wire order TeamA+TeamB must become A1→B1→A2→B2 with stats_off remapped by name."""
    client, app = _client(tmp_path)
    r = client.post("/game/new", json={
        "mode": "x01", "player": "Ann",
        "config": {
            "players": ["Ann", "Cat", "Bob", "Dan"],
            "teams": TEAMS,
            "start": 501,
            "stats_off": [False, True, False, False],   # Cat OFF
        },
    })
    assert r.status_code == 200, r.text
    cfg = app.state.test_hooks["st"].config
    assert cfg["players"] == ["Ann", "Bob", "Cat", "Dan"]
    assert cfg["stats_off"] == [False, False, True, False]
    g = app.state.test_hooks["st"].game
    assert g.players == ["Ann", "Bob", "Cat", "Dan"]
    assert g.current_player == "Ann"


def test_service_resume_mid_visit_cat_does_not_index_error(tmp_path):
    """Critical: resume_from_stats must not do games[cur] when cur is Cat/Dan."""
    import time
    from trainer.stats.store import StatsStore

    # match501 + teams → single run_id (not -pN family); legged rotation on 3rd dart.
    client, app = _client(tmp_path)
    r = client.post("/game/new", json={
        "mode": "match501", "player": "Ann",
        "config": {
            "players": PLAYERS, "teams": TEAMS, "legs": 2, "ranked": False,
            "starter_mode": "off", "leg_starter": 0, "start": 501,
        },
    })
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    store = StatsStore(str(tmp_path))
    # Ann visit 1 (3 darts → Bob), Bob visit 2 (3 → Cat), Cat dart 1 mid-visit.
    n = 0
    for rnd, count in ((1, 3), (2, 3), (3, 1)):
        for i in range(count):
            n += 1
            store.add_throw(
                run_id=run_id, round_idx=rnd, dart_in_visit=i + 1,
                captured_ts=time.time() + n, score="S20", sector=20, ring="single",
                x_mm=0.0, y_mm=0.0, proposed_mm=None, source="model",
                corrected=False, late_add=False,
                context={"thrower": ["Ann", "Bob", "Cat"][rnd - 1]},
            )
    store.close()

    app2_client, app2 = _client(tmp_path)
    assert app2.state.test_hooks["st"].game is None
    res = app2_client.get("/game/resumable").json()
    assert res.get("resumable"), res
    r2 = app2_client.post("/game/resume", json={"run_id": run_id})
    assert r2.status_code == 200, r2.text
    g = app2.state.test_hooks["st"].game
    assert g.current_player == "Cat"
    assert app2.state.test_hooks["st"].throw_in_visit == 1
