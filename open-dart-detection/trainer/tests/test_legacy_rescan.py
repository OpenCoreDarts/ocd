"""'s legacy line: a Home pass signed before this key was first shown.

The advertise record is the pubkey and the unix time. A missing record, an unreadable
one, or one that names another key shows nothing — the key file's creation time is
not a fallback. Not now lives on the household record, so a restart and a keys import
of that household keep it.
"""
from __future__ import annotations

import io
import json
import tarfile
import time

import pytest
from fastapi.testclient import TestClient

from trainer import backup, identity, rig_key
from trainer.server import create_app
from trainer.tests.test_guest_endpoints import _frames
from trainer.tests.test_household import _key, _open_household, member_phone
from trainer.tests.test_identity_endpoints import _CentralStub

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"


@pytest.fixture
def board(tmp_path):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=_CentralStub(),
                     telemetry_start=False, rig_id=RIG)
    return TestClient(app), tmp_path


def _restart(out):
    app = create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_CentralStub(),
                     telemetry_start=False, rig_id=RIG)
    return TestClient(app)


def _stamp(out, when: int, pubkey: str | None = None) -> None:
    key = rig_key.load(str(out))
    assert key is not None
    (out / ".rig-key-advertised").write_text(
        "%s\n%d\n" % (pubkey or key.pubkey, when), encoding="utf-8")


def _home(c, *, name="Bea", seed="bea"):
    c.post("/identity/new", json={"player": "Alex"})
    o, ch = _open_household(c)
    evt = member_phone(ch, name, _key(seed))
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": evt}).status_code == 200
    approver = c.get("/guest/pending").json()["residents"][0]["npub"]
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                                 "approver": approver})
    assert r.status_code == 200, r.text
    return evt


def _status(c, player="Bea"):
    return c.get("/identity/status", params={"player": player}).json()


def _asks(status) -> bool:
    return status.get("rescan_app") is True


def test_a_legacy_home_pass_asks_for_one_more_scan(board):
    c, out = board
    assert c.get("/api/control/v1/hello").status_code == 200
    _stamp(out, int(time.time()) + 10_000)
    _home(c)
    status = _status(c)
    assert _asks(status) is True
    assert status["household"] is True and status.get("rescan_key") is not True


def test_a_deliberate_play_only_pass_is_not_shown(board):
    c, out = board
    assert c.get("/api/control/v1/hello").status_code == 200
    _stamp(out, 1)
    _home(c)
    assert _asks(_status(c)) is False
    evt = json.loads(next((out / "household").glob("*.json")).read_text(encoding="utf-8"))["event"]
    _stamp(out, int(evt["created_at"]))
    assert _asks(_status(c)) is False


def test_a_missing_or_other_key_record_shows_nothing(board):
    c, out = board
    assert c.get("/api/control/v1/hello").status_code == 200
    _stamp(out, int(time.time()) + 10_000)
    _home(c)
    assert _asks(_status(c)) is True
    (out / ".rig-key-advertised").unlink()
    # The key file exists from hello, before this pass. A creation-time fallback
    # would still nag. The missing record must not.
    assert (out / ".rig-key").is_file()
    assert _asks(_status(c)) is False
    _stamp(out, int(time.time()) + 10_000, pubkey="ab" * 32)
    assert _asks(_status(c)) is False
    (out / ".rig-key-advertised").write_text("not a record\n", encoding="utf-8")
    assert _asks(_status(c)) is False


def test_dismiss_survives_a_restart(board):
    c, out = board
    assert c.get("/api/control/v1/hello").status_code == 200
    _stamp(out, int(time.time()) + 10_000)
    _home(c)
    status = _status(c)
    assert _asks(status) is True
    grant = status["grant_id"]
    gone = c.post("/guest/rescan-dismiss", json={"grant_id": grant})
    assert gone.status_code == 200, gone.text
    assert _asks(_status(c)) is False
    rec = json.loads(next((out / "household").glob("*.json")).read_text(encoding="utf-8"))
    assert rec["rescan_app_dismissed"] is True
    assert c.post("/guest/rescan-dismiss", json={"grant_id": "nope"}).status_code == 404
    again = _restart(out)
    assert _asks(_status(again)) is False


def test_a_keys_import_keeps_the_record_and_a_dismissal(board, tmp_path):
    c, out = board
    assert c.get("/api/control/v1/hello").status_code == 200
    _stamp(out, int(time.time()) + 10_000)
    _home(c)
    record = (out / ".rig-key-advertised").read_bytes()
    status = _status(c)
    assert _asks(status) is True
    grant = status["grant_id"]
    assert c.post("/guest/rescan-dismiss", json={"grant_id": grant}).status_code == 200
    dest = tmp_path / "backups"
    dest.mkdir()
    exported = backup.export_archive(str(out), str(dest), keys_rig_id=RIG)
    with tarfile.open(dest / exported["name"]) as tar:
        names = tar.getnames()
        assert "keys/rig.nsec" in names
        member = tar.extractfile("keys/rig-advertised")
        assert member is not None and member.read() == record
    other = tmp_path / "other"
    fresh = TestClient(create_app(str(other), capture_fn=_frames, ts_fn=lambda: "1",
                                  submitter=_CentralStub(), telemetry_start=False, rig_id=RIG))
    assert fresh.get("/api/control/v1/hello").status_code == 200
    previous = (other / ".rig-key-advertised").read_bytes()
    assert previous != record
    got = backup.import_archive(str(other), str(dest), exported["name"], fresh.app.state.ctx.stats,
                                rig_id=RIG, rig_id_auto=False, guests=fresh.app.state.ctx.guests)
    assert got["keys"]["rig_key"] == "installed"
    assert (other / ".rig-key-advertised").read_bytes() == record
    stashed = list(other.glob("replaced-*"))
    assert len(stashed) == 1 and (stashed[0] / ".rig-key-advertised").read_bytes() == previous
    restored = _restart(other)
    assert _asks(_status(restored)) is False
    kept = json.loads(next((other / "household").glob("*.json")).read_text(encoding="utf-8"))
    assert kept["rescan_app_dismissed"] is True


def test_an_archive_without_the_record_leaves_no_prompt(board, tmp_path):
    c, out = board
    assert c.get("/api/control/v1/hello").status_code == 200
    _stamp(out, int(time.time()) + 10_000)
    _home(c)
    assert _asks(_status(c)) is True
    record = (out / ".rig-key-advertised").read_bytes()
    dest = tmp_path / "backups"
    dest.mkdir()
    exported = backup.export_archive(str(out), str(dest), keys_rig_id=RIG)
    stripped = dest / "trainer-backup-20261214-000002-keys.tar"
    with tarfile.open(dest / exported["name"]) as src, tarfile.open(stripped, "w:") as dst:
        for member in src.getmembers():
            if member.name == "keys/rig-advertised":
                continue
            if member.isdir():
                info = tarfile.TarInfo(member.name)
                info.type = tarfile.DIRTYPE
                info.mode = member.mode
                dst.addfile(info)
                continue
            fh = src.extractfile(member)
            data = b"" if fh is None else fh.read()
            info = tarfile.TarInfo(member.name)
            info.size = len(data)
            dst.addfile(info, io.BytesIO(data))
    got = backup.import_archive(str(out), str(dest), stripped.name, c.app.state.ctx.stats,
                                rig_id=RIG, rig_id_auto=False, guests=c.app.state.ctx.guests)
    assert got["keys"]["rig_key"] == "installed"
    assert not (out / ".rig-key-advertised").exists()
    stashed = list(out.glob("replaced-*"))
    assert len(stashed) == 1 and (stashed[0] / ".rig-key-advertised").read_bytes() == record
    assert _asks(_status(_restart(out))) is False


def test_the_backup_note_is_only_when_the_board_holds_a_consent_pass(board):
    c, _out = board
    plain = c.get("/backup")
    assert plain.status_code == 200
    assert plain.json()["consent_passes"] is False
    o = c.post("/guest/open").json()
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    from trainer.tests.test_guest_endpoints import _parent
    from trainer import guest_pass as gp
    parent = _parent("ada")
    now = int(time.time())
    evt = {"kind": gp.KIND_PASS, "created_at": now - 5, "content": "",
           "tags": gp.build_tags(ch["grant_id"], ch["guest_pk"], ch["rig_id"], now + 3600,
                                 "Ada", ch["nonce"])}
    signed = identity.sign_event(parent, evt)
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": signed}).status_code == 200
    added = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                           "display_name": "Ada"})
    assert added.status_code == 200, added.text
    assert c.get("/backup").json()["consent_passes"] is False
    o2 = c.post("/guest/open").json()
    ch2 = c.get("/api/guest/v1/challenge/%s" % o2["nonce"]).json()
    consent = "ocd-consent:v1:" + ch2["rig_pk"]
    evt2 = {"kind": gp.KIND_PASS, "created_at": now - 5, "content": consent,
            "tags": gp.build_tags(ch2["grant_id"], ch2["guest_pk"], ch2["rig_id"], now + 3600,
                                  "Cam", ch2["nonce"])}
    signed2 = identity.sign_event(_parent("cam"), evt2)
    assert c.post("/api/guest/v1/accept", json={"nonce": o2["nonce"], "event": signed2}).status_code == 200
    added2 = c.post("/guest/confirm", json={"nonce": o2["nonce"], "host_key": o2["host_key"],
                                            "display_name": "Cam"})
    assert added2.status_code == 200, added2.text
    assert c.get("/backup").json()["consent_passes"] is True
