"""POST /backup/nudge stays open and must not return the backup folder or the archive list."""
import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

A = "/api/admin/v1"
PIN = "2580"


def test_nudge_on_a_pin_board_without_admin_carries_no_folder_or_archives(tmp_path):
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                              submitter=_ClaimSub(), telemetry_start=False, rig_id="seat-n1"))
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = _npub_of(tmp_path, "tester")
    bdir = tmp_path / "bk"
    bdir.mkdir()
    assert c.post("/backup", json={"dir": str(bdir), "daily": False}).status_code == 200
    assert c.post(A + "/pin", json={"npub": owner, "pin": PIN}).status_code == 200
    assert c.get("/backup").status_code == 409
    r = c.post("/backup/nudge", json={"answer": "not_now"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "dir" not in body
    assert "archives" not in body
    assert body.get("ids_nudge") is False
