"""ocd-dartswitch asks these loopback routes before it powers a PIN-protected board off."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.admins import Admins
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames
from trainer.tests.stored_pin import holds_pin

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

PIN = "2580"
WRONG = "1357"
PATH = "/api/admin/v1/power-check"
PIN_PATH = "/api/admin/v1/power-pin"


def _app(out):
    return create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                      telemetry_start=False, rig_id="board-a")


def _open(tmp_path, client=("127.0.0.1", 50000)):
    return TestClient(_app(tmp_path), client=client)


def test_an_open_board_accepts_the_check_from_loopback_only(tmp_path):
    local = _open(tmp_path)
    r = local.post(PATH, json={})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True and r.json()["protected"] is False
    other = _open(tmp_path, client=("192.168.1.50", 50000))
    refused = other.post(PATH, json={})
    assert refused.status_code == 403


def test_a_pin_board_accepts_only_a_live_admin_token(tmp_path):
    c = _open(tmp_path)
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = _npub_of(tmp_path, "tester")
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": PIN}).status_code == 200
    bare = c.post(PATH, json={})
    assert bare.status_code == 409 and bare.json()["code"] == "admin_pin", bare.text
    tok = c.post("/api/admin/v1/unlock", json={"npub": owner, "pin": PIN}).json()["token"]
    ok = c.post(PATH, json={}, headers={"X-OCD-Admin": tok})
    assert ok.status_code == 200 and ok.json()["ok"] is True and ok.json()["protected"] is True
    assert "token" not in ok.text


def _protected(tmp_path):
    c = _open(tmp_path)
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = _npub_of(tmp_path, "tester")
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": PIN}).status_code == 200
    return c, owner


def _fail_counts(tmp_path):
    """The persisted lockout. Setting a PIN writes an empty counter; a miss writes a count."""
    path = tmp_path / "admins.fails.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text())


def test_an_open_board_accepts_a_power_pin_from_loopback_and_does_not_count_it(tmp_path):
    c = _open(tmp_path)
    r = c.post(PIN_PATH, json={"pin": WRONG})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True and r.json()["protected"] is False
    assert WRONG not in r.text
    assert not (tmp_path / "admins.fails.json").exists()
    other = _open(tmp_path, client=("192.168.1.50", 50000))
    assert other.post(PIN_PATH, json={"pin": WRONG}).status_code == 403


def test_a_wrong_power_pin_counts_toward_the_lockout(tmp_path):
    c, owner = _protected(tmp_path)
    other = _open(tmp_path, client=("192.168.1.50", 50000))
    refused = other.post(PIN_PATH, json={"pin": PIN})
    assert refused.status_code == 403 and refused.json().get("ok") is not True
    assert PIN not in refused.text
    hosted = c.post(PIN_PATH, json={"pin": PIN}, headers={"x-dt-source": "hosted"})
    assert hosted.status_code == 403 and hosted.json()["code"] == "at_board"
    assert _fail_counts(tmp_path) == {}
    missing = c.post(PIN_PATH, json={})
    assert missing.status_code == 403 and missing.json()["code"] == "admin_pin"
    assert _fail_counts(tmp_path) == {}
    for _ in range(4):
        r = c.post(PIN_PATH, json={"pin": WRONG})
        assert r.status_code == 403 and r.json()["code"] == "wrong_pin", r.text
        assert r.json()["seconds"] == 0
        assert WRONG not in r.text
    r = c.post(PIN_PATH, json={"pin": WRONG})
    assert r.status_code == 403 and r.json()["code"] == "wait", r.text
    assert r.json()["seconds"] == 60
    assert r.json()["detail"] == "Wrong PIN. Try again in 1 minute."
    assert WRONG not in r.text
    held = c.post(PIN_PATH, json={"pin": PIN})
    assert held.status_code == 403 and held.json()["code"] == "wait" and held.json()["seconds"] > 0
    assert PIN not in held.text
    again = Admins(str(tmp_path))
    result, wait = again.check_pin(owner, WRONG, device="127.0.0.1")
    assert result == "wait" and wait > 0
    # The lockout is per device: another device's guesses are still checked.
    assert again.check_pin(owner, WRONG, device="192.168.1.50") == ("wrong", 0)
    log_path = Path(c.app.state.ctx.elog_path)
    if log_path.is_file():
        logged = log_path.read_text()
        assert not holds_pin(logged, PIN, WRONG)
