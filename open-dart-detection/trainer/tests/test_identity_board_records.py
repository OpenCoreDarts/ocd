"""Board identity records stay on the board, a restored backup still recovers names, and
putting a key back drops a queued unprove.

  * A board's own identity records (`player_ids`, `player_npubs` in a games row) never ride back into
    the live config on a resume, so never into an uploaded `game_config` or a page.
  * A backup restored onto a fresh board still gets its name <-> npub recovery: the fresh board
    marked it done on an empty stats.db.
  * Putting the same key back after "Remove my ID" drops the queued "no longer holds that key", so a
    stale unprove cannot land after the board proves the key again.
"""
import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.central_client import Submitter
from trainer.outbox import Outbox
from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.tests.test_guest_roster import _Sub
from trainer.tests.test_identity_endpoints import _frames
from trainer.tests.test_identity_keyed_uploads import _Client

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")
A = "npub1" + "a" * 58


def _board(d, sub=None):
    return TestClient(create_app(str(d), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub or _Sub(),
                                 telemetry_start=False, rig_id="seat-n1"))


def test_shared_config_keeps_the_boards_identity_records_on_the_board():
    from trainer.pipeline.core import shared_config
    cfg = {"start": 501, "player_npubs": {"ann": A}, "player_ids": {"ann": {"npub": A, "grant_id": "g"}}}
    assert shared_config(cfg) == {"start": 501}


def test_home_recent_never_sends_the_identity_records(tmp_path):
    c = _board(tmp_path)
    c.post("/identity/new", json={"player": "Ann"})
    c.post("/game/new", json={"mode": "count_up", "player": "Ann", "config": {}})
    for _ in range(3):
        c.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 100.0}})
    body = c.get("/home/recent", params={"player": "Ann"}).text
    assert "npub1" not in body and "player_ids" not in body


def test_a_pre_release_backup_restored_onto_a_fresh_board_is_recovered(tmp_path):
    from trainer import backup
    old = tmp_path / "old"
    old.mkdir()
    s = StatsStore(str(old))
    s.new_game("r1", "count_up", {}, "alex", "seat-n1", 10.0)
    s.add_throw("r1", 1, 1, 10.0, "S20", 20, "single", 0.0, 100.0, None, "manual", False, False,
                {"thrower_npub": A})
    dest = tmp_path / "bk"
    dest.mkdir()
    res = backup.export_archive(str(old), str(dest))           # no bindings.json: a pre-release board
    new = tmp_path / "new"
    new.mkdir()
    fresh = _board(new)
    assert fresh.app.state.ctx.bindings.done("recovered_v1")    # the fresh board's empty first start
    fresh.post("/backup", json={"dir": str(dest), "daily": False})
    assert fresh.post("/backup/import", json={"name": res["name"]}).status_code == 200
    assert fresh.app.state.ctx.bindings.npub_of("alex") == A
    assert fresh.app.state.ctx.player_state("alex") == "closed"


def test_putting_the_key_back_drops_the_queued_unprove(tmp_path):
    client = _Client()
    sub = Submitter(client, Outbox(str(tmp_path)), auto_flush=False)
    c = _board(tmp_path, sub)
    words, ident = identity.generate()
    assert c.post("/identity/import", json={"player": "Ann", "words": words}).status_code == 200
    c.post("/identity/forget", json={"player": "Ann"})          # offline: the unprove waits in the queue
    kinds = [sub.outbox.load(p)["kind"] for p in sub.outbox.pending()]
    assert "identity_unprove" in kinds
    assert c.post("/identity/import", json={"player": "Ann", "words": words}).status_code == 200
    left = [sub.outbox.load(p) for p in sub.outbox.pending()]
    assert not [j for j in left if j["kind"] == "identity_unprove" and j["payload"]["npub"] == ident.npub]
