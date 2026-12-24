"""POST /roster/correction — a player's own correction style: tap or crosshair, and how a crosshair edit is confirmed. Open like every /roster route; the
tablet's own value stays the fallback for a player who set none."""
import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app


def _cl(tmp_path):
    f = np.zeros((720, 1280, 3), np.uint8)
    return TestClient(create_app(str(tmp_path), capture_fn=lambda: {0: f, 1: f.copy(), 2: f.copy()},
                                 ts_fn=lambda: "1"))


def _row(players, name):
    return next(p for p in players if p["name"].lower() == name.lower())


def test_set_correction_and_roster_returns_it(tmp_path):
    cl = _cl(tmp_path)
    r = cl.post("/roster/correction", json={"player": "Ann", "style": "crosshair", "confirm": "button"})
    assert r.status_code == 200
    assert _row(r.json()["players"], "ann")["correction"] == {"style": "crosshair", "confirm": "button"}
    assert _row(cl.get("/roster").json()["players"], "ann")["correction"] == {
        "style": "crosshair", "confirm": "button"}


def test_clear_correction_falls_back_to_the_tablet(tmp_path):
    cl = _cl(tmp_path)
    cl.post("/roster/correction", json={"player": "Ann", "style": "tap", "confirm": "timeout"})
    r = cl.post("/roster/correction", json={"player": "Ann", "style": None, "confirm": None})
    assert r.status_code == 200
    assert "correction" not in _row(r.json()["players"], "ann")


def test_bad_values_422(tmp_path):
    cl = _cl(tmp_path)
    assert cl.post("/roster/correction", json={"player": "Ann", "style": "glide", "confirm": "timeout"}
                   ).status_code == 422
    assert cl.post("/roster/correction", json={"player": "Ann", "style": "tap", "confirm": "later"}
                   ).status_code == 422
    assert cl.post("/roster/correction", json={"player": "player", "style": "tap", "confirm": "timeout"}
                   ).status_code == 422


def test_the_route_is_open_on_a_pin_protected_board(tmp_path):
    """Personal settings stay open: an admin's PIN protects board settings, not a player's own."""
    import pytest

    from trainer import identity
    if not identity.AVAILABLE:
        pytest.skip("crypto libraries not installed")
    from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
    f = np.zeros((720, 1280, 3), np.uint8)
    cl = TestClient(create_app(str(tmp_path), capture_fn=lambda: {0: f, 1: f.copy(), 2: f.copy()},
                               ts_fn=lambda: "1", submitter=_ClaimSub(), telemetry_start=False, rig_id="seat-n1"))
    assert cl.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = _npub_of(tmp_path, "tester")
    assert cl.post("/api/admin/v1/pin", json={"npub": owner, "pin": "2580"}).status_code == 200
    assert cl.app.state.ctx.admins.protected()
    r = cl.post("/roster/correction", json={"player": "Ann", "style": "crosshair", "confirm": "timeout"})
    assert r.status_code == 200


def test_the_player_id_screen_gets_the_players_own_settings(tmp_path):
    """/identity/status carries the row's settings for "My settings": only what is set."""
    from trainer import identity
    if not identity.AVAILABLE:
        import pytest
        pytest.skip("crypto libraries not installed")
    cl = _cl(tmp_path)
    cl.post("/roster/correction", json={"player": "Ann", "style": "crosshair", "confirm": "button"})
    cl.post("/roster/checkout", json={"player": "Ann", "checkout": "d16"})
    s = cl.get("/identity/status", params={"player": "Ann"}).json()["settings"]
    assert s == {"checkout": "d16", "correction": {"style": "crosshair", "confirm": "button"}}
    assert "_name" not in cl.get("/identity/status", params={"player": "Ann"}).json()
