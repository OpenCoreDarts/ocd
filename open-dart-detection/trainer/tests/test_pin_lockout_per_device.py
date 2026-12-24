"""Wrong PIN tries count per admin and per device, with a ceiling across devices."""
import json

from fastapi.testclient import TestClient

from trainer import identity
from trainer.admins import CEILING_WAIT_S, CEILING_WRONG_MAX, Admins
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

import pytest

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

A = "/api/admin/v1"
PIN = "2580"
WRONG = "1357"
NPUB = "npub1perdevicelockoutxx"
DEV_A = "192.168.1.10"
DEV_B = "192.168.1.11"


def _store(tmp_path, clock=None):
    a = Admins(str(tmp_path), clock=clock or __import__("time").time)
    a.add_admin(NPUB, "ann", None)
    a.set_pin(NPUB, PIN)
    return a


def test_device_a_locked_out_does_not_lock_device_b(tmp_path):
    a = _store(tmp_path)
    for _ in range(4):
        assert a.check_pin(NPUB, WRONG, device=DEV_A)[0] == "wrong"
    assert a.check_pin(NPUB, WRONG, device=DEV_A)[0] == "wait"
    assert a.check_pin(NPUB, WRONG, device=DEV_B)[0] == "wrong"
    assert a.check_pin(NPUB, PIN, device=DEV_B)[0] == "ok"


def test_a_right_pin_clears_only_that_devices_count(tmp_path):
    a = _store(tmp_path)
    for _ in range(4):
        assert a.check_pin(NPUB, WRONG, device=DEV_A)[0] == "wrong"
        assert a.check_pin(NPUB, WRONG, device=DEV_B)[0] == "wrong"
    assert a.check_pin(NPUB, PIN, device=DEV_A)[0] == "ok"
    assert a.check_pin(NPUB, WRONG, device=DEV_A)[0] == "wrong"
    assert a.check_pin(NPUB, WRONG, device=DEV_B)[0] == "wait"


def test_the_ceiling_locks_every_device(tmp_path):
    now = [10_000.0]
    a = _store(tmp_path, clock=lambda: now[0])
    for i in range(CEILING_WRONG_MAX):
        device = "192.168.2.%d" % (i + 1)
        result, _wait = a.check_pin(NPUB, WRONG, device=device)
        assert result in ("wrong", "wait"), (i, result)
    result, wait = a.check_pin(NPUB, WRONG, device="192.168.3.1")
    assert result == "wait" and wait == CEILING_WAIT_S
    result, wait = a.check_pin(NPUB, PIN, device=DEV_B)
    assert result == "wait" and wait > 0


def test_restart_keeps_per_device_counts(tmp_path):
    a = _store(tmp_path)
    for _ in range(4):
        assert a.check_pin(NPUB, WRONG, device=DEV_A)[0] == "wrong"
    again = Admins(str(tmp_path))
    assert again.check_pin(NPUB, WRONG, device=DEV_A)[0] == "wait"
    assert again.check_pin(NPUB, WRONG, device=DEV_B)[0] == "wrong"


def test_an_old_format_fails_file_applies_to_every_device(tmp_path):
    _store(tmp_path)
    (tmp_path / "admins.fails.json").write_text(json.dumps({NPUB: [4, 0]}))
    again = Admins(str(tmp_path))
    assert again.check_pin(NPUB, WRONG, device=DEV_A)[0] == "wait"
    fresh = Admins(str(tmp_path))
    (tmp_path / "admins.fails.json").write_text(json.dumps({NPUB: [4, 0]}))
    fresh = Admins(str(tmp_path))
    assert fresh.check_pin(NPUB, WRONG, device=DEV_B)[0] == "wait"


def test_unlock_uses_the_request_client_as_the_device(tmp_path):
    c0 = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                               submitter=_ClaimSub(), telemetry_start=False, rig_id="seat-n1"),
                    client=(DEV_A, 50000))
    assert c0.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = _npub_of(tmp_path, "tester")
    assert c0.post(A + "/pin", json={"npub": owner, "pin": PIN}).status_code == 200
    for _ in range(4):
        assert c0.post(A + "/unlock", json={"npub": owner, "pin": WRONG}).status_code == 403
    assert c0.post(A + "/unlock", json={"npub": owner, "pin": WRONG}).status_code == 429
    other = TestClient(c0.app, client=(DEV_B, 50000))
    r = other.post(A + "/unlock", json={"npub": owner, "pin": WRONG})
    assert r.status_code == 403 and r.json()["code"] == "wrong_pin"


def test_power_pin_counts_the_original_client_only_from_loopback(tmp_path):
    local = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                  submitter=_ClaimSub(), telemetry_start=False, rig_id="seat-n1"),
                       client=("127.0.0.1", 50000))
    assert local.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = _npub_of(tmp_path, "tester")
    assert local.post(A + "/pin", json={"npub": owner, "pin": PIN}).status_code == 200
    for _ in range(5):
        r = local.post(A + "/power-pin", json={"pin": WRONG, "client": DEV_A})
        assert r.status_code == 403
    held = local.post(A + "/power-pin", json={"pin": PIN, "client": DEV_A})
    assert held.status_code == 403 and held.json()["code"] == "wait"
    other = local.post(A + "/power-pin", json={"pin": WRONG, "client": DEV_B})
    assert other.status_code == 403 and other.json()["code"] == "wrong_pin"
    lan = TestClient(local.app, client=(DEV_A, 50000))
    refused = lan.post(A + "/power-pin", json={"pin": WRONG, "client": DEV_B})
    assert refused.status_code == 403
    store = Admins(str(tmp_path))
    assert store.check_pin(owner, WRONG, device=DEV_B)[0] == "wrong"


def test_copy_lookups_are_per_device_with_a_global_ceiling(tmp_path):
    from trainer.admins import COPY_WRONG_CEILING, COPY_WRONG_MAX, CopyCodes

    now = [100.0]
    codes = CopyCodes(lambda: now[0])
    codes.make()
    for _ in range(COPY_WRONG_MAX):
        assert codes.take("00" * 16, device=DEV_A)[0] == "gone"
    assert codes.take("00" * 16, device=DEV_A)[0] == "slow_down"
    assert codes.take("00" * 16, device=DEV_B)[0] == "gone"
    codes = CopyCodes(lambda: now[0])
    codes.make()
    for i in range(COPY_WRONG_CEILING):
        assert codes.take("11" * 16, device="10.0.0.%d" % (i + 1))[0] == "gone"
    assert codes.take("11" * 16, device="10.0.1.1")[0] == "slow_down"
