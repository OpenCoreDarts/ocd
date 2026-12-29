"""Board settings on a PIN-protected board: the model channel, Groups,
the backup folder, a key backup and a restore ask for an admin's PIN; the hosted page is told to
change them at the board. A plain backup export stays open. (An open board: test_admin_open_board.)"""
import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

A = "/api/admin/v1"
PIN = "2580"
HOSTED = {"x-dt-source": "hosted"}


@pytest.fixture
def board(tmp_path):
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                              telemetry_start=False, rig_id="seat-n1"))
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = _npub_of(tmp_path, "tester")
    bdir = tmp_path / "bk"
    bdir.mkdir()
    assert c.post("/backup", json={"dir": str(bdir), "daily": False}).status_code == 200   # while open
    assert c.post(A + "/pin", json={"npub": owner, "pin": PIN}).status_code == 200
    h = {"X-OCD-Admin": c.post(A + "/unlock", json={"npub": owner, "pin": PIN}).json()["token"]}
    return c, h, tmp_path


def _gated(c, h, method, path, body):
    r = getattr(c, method)(path, json=body)
    assert r.status_code == 409 and r.json()["code"] == "admin_pin", (path, r.text)
    r2 = getattr(c, method)(path, json=body, headers=HOSTED)
    assert r2.status_code == 403 and r2.json() == {"code": "at_board", "detail": "Change this at the board."}
    return getattr(c, method)(path, json=body, headers=h)


def test_the_model_channel_asks_for_a_pin(board):
    c, h, _out = board
    assert _gated(c, h, "post", "/models/select", {"mode": "stable"}).status_code == 200


def test_groups_ask_for_a_pin(board):
    c, h, _out = board
    r = _gated(c, h, "post", "/settings/groups", {"passphrase": "club night", "name": "Club"})
    assert r.status_code == 200
    gh = r.json()["hash"]
    assert _gated(c, h, "post", "/settings/groups/remove", {"hash": gh}).status_code == 200
    assert c.get("/settings/groups").status_code == 200                  # reading stays open


def test_the_backup_folder_a_key_backup_and_a_restore_ask_for_a_pin(board):
    c, h, out = board
    assert _gated(c, h, "post", "/backup", {"dir": str(out / "bk"), "daily": True}).status_code == 200
    owner = c.get(A + "/state").json()["owner"]["npub"]                      # the players' keys ask every time
    fresh = {"X-OCD-Admin": c.post(A + "/unlock", json={"npub": owner, "pin": PIN}).json()["token"]}
    assert _gated(c, fresh, "post", "/backup/export", {"keys": True}).status_code == 200
    r = c.post("/backup/import", json={"name": "trainer-backup-20000101-000000.tar"})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"


def test_a_plain_backup_export_stays_open(board, monkeypatch):
    from trainer import backup
    monkeypatch.setattr(backup, "MANUAL_GAP_S", 0)
    c, _h, _out = board
    assert c.post("/backup/export", json={"keys": False}).status_code == 200
    assert c.post("/backup/export", json={}).status_code == 200


def test_plugins_are_offered_the_gate(board):
    c, h, _out = board
    from starlette.requests import Request
    ctx = c.app.state.ctx

    def req(headers):
        return Request({"type": "http", "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]})
    refused = ctx.admin_gate(req({}), "online_pair")
    assert refused is not None and refused.status_code == 409
    assert ctx.admin_gate(req(h), "online_pair") is None
