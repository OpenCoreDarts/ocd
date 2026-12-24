"""One LAN device cannot crowd out others: the /events cap per address, the identity
park table per device, and the admin gates on passphrase export and GET /backup."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.events import MAX_SUBSCRIBERS_PER_CLIENT
from trainer.identity import from_mnemonic, save
from trainer.server import create_app
from trainer.tests.test_archive_routes import PASSPHRASE, WORDS, _app as _archive_app, _protect
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

A = "/api/admin/v1"
PIN = "2580"
DEV_A = "192.168.0.10"
DEV_B = "192.168.0.11"


def _board(tmp_path, client=("testclient", 50000)):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     telemetry_start=False, rig_id="seat-n1")
    return TestClient(app, client=client)


def test_events_per_client_cap_refuses_the_fourth_from_one_address(mk_app):
    app = mk_app()
    bus = app.state.test_hooks["events"]
    assert all(bus.try_subscribe(DEV_A) for _ in range(MAX_SUBSCRIBERS_PER_CLIENT))
    refused = TestClient(app, client=(DEV_A, 50000)).get("/events")
    assert refused.status_code == 503
    assert bus.try_subscribe(DEV_B) is True
    bus.unsubscribe(DEV_B)


def test_events_loopback_still_gets_in_after_a_lan_address_is_full(mk_app):
    app = mk_app()
    bus = app.state.test_hooks["events"]
    assert all(bus.try_subscribe(DEV_A) for _ in range(MAX_SUBSCRIBERS_PER_CLIENT))
    assert bus.try_subscribe("127.0.0.1") is True
    bus.unsubscribe("127.0.0.1")


def test_passphrase_export_on_an_open_board_with_residents_needs_a_resident_tap(tmp_path):
    client = _archive_app(tmp_path)
    save(str(tmp_path), "ada", from_mnemonic(WORDS))
    refused = client.post(
        "/identity/archive/export", json={"player": "ada", "passphrase": PASSPHRASE})
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "not_a_resident"
    ada = from_mnemonic(WORDS).npub
    assert ada in [row["npub"] for row in refused.json()["residents"]]
    assert PASSPHRASE not in refused.text
    ok = client.post(
        "/identity/archive/export",
        json={"player": "ada", "passphrase": PASSPHRASE, "approver": ada})
    assert ok.status_code == 200, ok.text
    assert ok.headers["content-type"].startswith("application/octet-stream")


def test_passphrase_export_on_a_pin_board_needs_an_admin_token(tmp_path):
    client = _archive_app(tmp_path)
    _protect(client)
    save(str(tmp_path), "ada", from_mnemonic(WORDS))
    refused = client.post(
        "/identity/archive/export", json={"player": "ada", "passphrase": PASSPHRASE})
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "admin_pin"
    owner = refused.json()["admins"][0]["npub"]
    token = client.post(A + "/unlock", json={"npub": owner, "pin": PIN}).json()["token"]
    ok = client.post(
        "/identity/archive/export",
        json={"player": "ada", "passphrase": PASSPHRASE},
        headers={"X-OCD-Admin": token})
    assert ok.status_code == 200, ok.text


def test_get_backup_on_an_open_board_stays_open(tmp_path):
    c = _board(tmp_path)
    r = c.get("/backup")
    assert r.status_code == 200, r.text
    assert "archives" in r.json()


def test_get_backup_on_a_pin_board_needs_an_admin_token(tmp_path):
    c = _board(tmp_path)
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    held = identity.load(str(tmp_path), "tester")
    assert held is not None
    owner = held.npub
    assert c.post(A + "/pin", json={"npub": owner, "pin": PIN}).status_code == 200
    refused = c.get("/backup")
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "admin_pin"
    token = c.post(A + "/unlock", json={"npub": owner, "pin": PIN}).json()["token"]
    ok = c.get("/backup", headers={"X-OCD-Admin": token})
    assert ok.status_code == 200, ok.text
    assert "archives" in ok.json()


def _resident_board(tmp_path):
    c = _board(tmp_path)
    assert c.post("/identity/new", json={"player": "Ann"}).status_code == 200
    return c


def test_park_table_evicts_only_the_same_devices_oldest(tmp_path):
    owner = _resident_board(tmp_path)
    app = owner.app
    a = TestClient(app, client=(DEV_A, 50000))
    b = TestClient(app, client=(DEV_B, 50000))
    first = a.post("/identity/new", json={"player": "Bea"})
    assert first.status_code == 409, first.text
    first_id = first.json()["pending_id"]
    held = b.post("/identity/new", json={"player": "Cat"})
    assert held.status_code == 409, held.text
    held_id = held.json()["pending_id"]
    second = a.post("/identity/new", json={"player": "Dan"})
    assert second.status_code == 409, second.text
    third = a.post("/identity/new", json={"player": "Eve"})
    assert third.status_code == 409, third.text
    alex = owner.get("/identity/status", params={"player": "Ann"}).json()["npub"]
    gone = owner.post("/identity/approve", json={"pending_id": first_id, "approver": alex})
    assert gone.status_code == 404, gone.text
    still = owner.post("/identity/approve", json={"pending_id": held_id, "approver": alex})
    assert still.status_code == 200, still.text


def test_park_table_global_ceiling_refuses_without_evicting_others(tmp_path):
    owner = _resident_board(tmp_path)
    app = owner.app
    parked = []
    for i, host in enumerate(("192.168.0.20", "192.168.0.21", "192.168.0.22", "192.168.0.23")):
        cl = TestClient(app, client=(host, 50000))
        for n in range(2):
            r = cl.post("/identity/new", json={"player": "P%d%d" % (i, n)})
            assert r.status_code == 409, r.text
            parked.append(r.json()["pending_id"])
    extra = TestClient(app, client=("192.168.0.24", 50000))
    full = extra.post("/identity/new", json={"player": "Zed"})
    assert full.status_code == 429, full.text
    assert full.json()["code"] == "park_full"
    alex = owner.get("/identity/status", params={"player": "Ann"}).json()["npub"]
    kept = owner.post("/identity/approve", json={"pending_id": parked[0], "approver": alex})
    assert kept.status_code == 200, kept.text
