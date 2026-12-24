"""An admin may reset another admin's PIN, the owner's included, and the decision log names both."""
import json
import os

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.tests.test_admin_routes import _approve
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames
from trainer.tests.stored_pin import holds_pin

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

A = "/api/admin/v1"
PIN, PIN2 = "2580", "13579"


def _events(c):
    path = c.app.state.ctx.elog_path
    if not os.path.exists(path):
        return []
    return [json.loads(line) for line in open(path) if line.strip()]


def test_resetting_the_owners_pin_is_logged_with_who_reset_whom(tmp_path):
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                              submitter=_ClaimSub(), telemetry_start=False, rig_id="seat-n1"))
    _approve(c, c.post("/identity/new", json={"player": "tester"}))
    _approve(c, c.post("/identity/new", json={"player": "tester2"}))
    owner = _npub_of(tmp_path, "tester")
    second = _npub_of(tmp_path, "tester2")
    assert c.post(A + "/pin", json={"npub": owner, "pin": PIN}).status_code == 200
    tok = c.post(A + "/unlock", json={"npub": owner, "pin": PIN}).json()["token"]
    h = {"X-OCD-Admin": tok}
    assert c.post(A + "/admins/add", json={"npub": second}, headers=h).status_code == 200
    assert c.post(A + "/pin", json={"npub": second, "pin": PIN2}, headers=h).status_code == 200
    tok2 = c.post(A + "/unlock", json={"npub": second, "pin": PIN2}).json()["token"]
    r = c.post(A + "/pin/reset", json={"npub": owner, "pin": "4711"}, headers={"X-OCD-Admin": tok2})
    assert r.status_code == 200, r.text
    assert c.post(A + "/unlock", json={"npub": owner, "pin": "4711"}).status_code == 200
    rows = [e for e in _events(c) if e.get("type") == "admin_pin_reset"]
    assert rows, _events(c)
    last = rows[-1]
    assert last.get("admin") == "tester"
    assert last.get("by") == "tester2"
    blob = json.dumps(last)
    assert not holds_pin(blob, "4711", PIN, PIN2)


def test_security_md_says_an_admin_can_reset_the_owners_pin():
    from pathlib import Path

    from trainer.tests._paths import exported_or_private

    here = Path(__file__).resolve()
    # The published tree keeps this file at the repository root.
    doc = exported_or_private(here.parents[2] / "SECURITY.md", here.parents[3] / "SECURITY.md")
    text = doc.read_text()
    assert "reset" in text.lower()
    assert "owner" in text.lower()
    assert "trust" in text.lower()
