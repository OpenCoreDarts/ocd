"""A present admins.json whose cleaner would drop a row is damage: the board stays protected."""
import json

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.admins import Admins, make_verifier
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

PIN = "2580"
NPUB = "npub1aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


def _verifier():
    return make_verifier(PIN, 1)


def _write(out, body):
    (out / "admins.json").write_text(json.dumps(body))


def test_a_broken_npub_with_a_valid_pin_is_damage(tmp_path):
    _write(tmp_path, {"v": 1, "owner": None, "admins": [{"npub": "broken", "pin": _verifier()}]})
    store = Admins(str(tmp_path))
    assert store.damaged() is True
    assert store.protected() is True


def test_a_non_object_admin_row_is_damage(tmp_path):
    _write(tmp_path, {"v": 1, "owner": None, "admins": ["garbage"]})
    store = Admins(str(tmp_path))
    assert store.damaged() is True
    assert store.protected() is True


def test_a_malformed_owner_is_damage(tmp_path):
    _write(tmp_path, {"v": 1, "owner": {"npub": "broken"}, "admins": []})
    store = Admins(str(tmp_path))
    assert store.damaged() is True
    assert store.protected() is True


def test_a_clean_file_and_a_missing_file_keep_todays_answers(tmp_path):
    missing = Admins(str(tmp_path))
    assert missing.exists() is False
    assert missing.damaged() is False
    assert missing.protected() is False
    _write(tmp_path, {"v": 1, "owner": None, "admins": [
        {"npub": NPUB, "name": "ann", "since": 1, "by": None, "pin": _verifier()}]})
    clean = Admins(str(tmp_path))
    assert clean.damaged() is False
    assert clean.protected() is True


def _app(out):
    return create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                      telemetry_start=False, rig_id="seat-n1")


@pytest.mark.parametrize("body", [
    {"v": 1, "owner": None, "admins": [{"npub": "broken", "pin": None}]},
    {"v": 1, "owner": None, "admins": ["garbage"]},
])
def test_get_backup_refuses_a_dropped_admin_row(tmp_path, body):
    body = dict(body)
    if body["admins"] and isinstance(body["admins"][0], dict):
        body["admins"][0]["pin"] = _verifier()
    c = TestClient(_app(tmp_path))
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    _npub_of(tmp_path, "tester")
    _write(tmp_path, body)
    r = c.get("/backup")
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "admin_store_damaged"
