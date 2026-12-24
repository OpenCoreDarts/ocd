"""Replace board key: one 1703 per live consent pass, then a 1716, then the new key.

``1716.created_at`` is ``max(now, newest 1701/1706 of the old key)``.
A kind-1703 does not move that floor. The bind job is queued first and carries
the 1716 only; the kind-27235 proof is signed when the job is sent.
"""
from __future__ import annotations

import hashlib
import json
import os
import tarfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from trainer import backup, board_residents, guest_pass as gp, identity, ocd_verify, pass_end, rig_key
from trainer.ocd_verify import RulesError
from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.tests.test_guest_endpoints import _frames, _parent
from trainer.tests.test_household import _key, _open_household
from trainer.tests.test_identity_endpoints import _CentralStub

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"


@pytest.fixture
def board(tmp_path):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=_CentralStub(),
                     telemetry_start=False, rig_id=RIG)
    return TestClient(app), tmp_path


def _ctx(c):
    return c.app.state.ctx


def _signed(parent, ch, *, consent, name, permanent=False):
    now = int(time.time())
    exp = None if permanent else now + 3 * 3600
    content = ("ocd-consent:v1:" + ch["rig_pk"]) if consent else ""
    evt = {"kind": gp.KIND_PASS, "created_at": now - 5, "content": content,
           "tags": gp.build_tags(ch["grant_id"], ch["guest_pk"], ch["rig_id"], exp, name, ch["nonce"])}
    return identity.sign_event(parent, evt)


def _guest(c, *, consent, name, seed):
    o = c.post("/guest/open").json()
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    parent = _parent(seed)
    evt = _signed(parent, ch, consent=consent, name=name)
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": evt}).status_code == 200
    r = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                        "display_name": name})
    assert r.status_code == 200, r.text
    return evt


def _home(c):
    o, ch = _open_household(c)
    parent = _key("bea")
    evt = _signed(parent, ch, consent=True, name="Bea", permanent=True)
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": evt}).status_code == 200
    approver = c.get("/guest/pending").json()["residents"][0]["npub"]
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                                  "approver": approver})
    assert r.status_code == 200, r.text
    return evt


def _ledger(ctx, kind):
    rows = ctx.stats._db.execute(
        "SELECT event_json FROM signed_events WHERE kind=? ORDER BY created_at, event_id",
        (kind,),
    ).fetchall()
    return [json.loads(r[0]) for r in rows]


def _jobs(ctx):
    box = pass_end.outbox_of(ctx)
    out = []
    for path in box.pending():
        job = box.load(path)
        job["_file"] = path.name
        out.append(job)
    return out


def _passes(ctx):
    found = list(ctx.guests.stored_events())
    root = Path(ctx.out_dir) / "residents"
    if root.is_dir():
        for path in root.glob("*.json"):
            rec = json.loads(path.read_text(encoding="utf-8"))
            evt = rec.get("event")
            if isinstance(evt, dict):
                found.append(evt)
            for item in rec.get("earlier") or []:
                if isinstance(item, dict):
                    found.append(item)
    return found


def _pubkey(path):
    return identity.from_nsec(Path(path).read_text(encoding="utf-8")).pubkey_xonly.hex()


def _mode(path) -> int:
    return os.stat(path).st_mode & 0o777


def test_ensure_remints_a_pass_that_names_another_key(board):
    c, out = board
    npub = c.post("/identity/new", json={"player": "Ada"}).json()["npub"]
    assert c.post("/guest/open").status_code == 200
    path = out / "residents" / board_residents.resident_name(npub)
    first = json.loads(path.read_text(encoding="utf-8"))["event"]
    old_pk = first["content"].rsplit(":", 1)[1]
    os.replace(out / ".rig-key", out / ".rig-key-held")
    new = rig_key.load_or_create(str(out))
    assert new is not None and new.pubkey != old_pk
    assert board_residents.ensure(str(out), RIG, time.time(), name_of=lambda _n, _s: "Ada") == [npub]
    rec = json.loads(path.read_text(encoding="utf-8"))
    assert rec["event"]["content"] == "ocd-consent:v1:" + new.pubkey
    assert rec["earlier"][0]["id"] == first["id"]
    assert rec["earlier"][0]["content"].endswith(old_pk)
    assert _ledger(_ctx(c), 1703) == []


def test_replace_board_key_ends_each_live_consent_pass(board):
    c, out = board
    alex = c.post("/identity/new", json={"player": "Alex"}).json()["npub"]
    home = _home(c)
    play = _guest(c, consent=False, name="Cam", seed="cam")
    consent = _guest(c, consent=True, name="Dee", seed="dee")
    ctx = _ctx(c)
    old = rig_key.load(str(out))
    assert old is not None
    naming = [e for e in _passes(ctx) if e.get("content") == "ocd-consent:v1:" + old.pubkey]
    assert {e["id"] for e in naming} >= {home["id"], consent["id"]}
    assert play["id"] not in {e["id"] for e in naming}
    earlier = pass_end.outbox_of(ctx).enqueue("highscore", {"player": "Dee"}).name
    r = c.post("/settings/replace-key")
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True and r.json()["ends"] == len(naming)
    ends = _ledger(ctx, 1703)
    assert len(ends) == len(naming)
    ended = set()
    for ev in ends:
        passed = next(e for e in naming if e["id"] == ev["tags"][0][1])
        assert ocd_verify.check_pass_end(ev, passed).by == "board"
        assert ev["pubkey"] == old.pubkey and ev["content"] == ""
        ended.add(passed["id"])
    assert ended == {e["id"] for e in naming}
    assert play["id"] not in ended
    assert ctx.player_signed_in("Cam")
    assert not ctx.player_signed_in("Dee")
    jobs = _jobs(ctx)
    bind = [j for j in jobs if j["kind"] == pass_end.JOB_BIND]
    assert len(bind) == 1 and bind[0] is jobs[0]
    assert bind[0]["_file"].startswith("0000000000000-")
    assert set(bind[0]["payload"]) == {"retirement"}
    retirement = bind[0]["payload"]["retirement"]
    assert retirement["kind"] == 1716
    new = rig_key.load(str(out))
    assert new is not None and new.pubkey != old.pubkey
    view = ocd_verify.check_retirement(retirement, old_k=old.pubkey, rig_id=RIG)
    assert view.new_k == new.pubkey and view.venue == RIG
    assert retirement["tags"] == [["p", new.pubkey], ["venue", RIG]]
    queued_ends = [j for j in jobs if j["kind"] == pass_end.JOB_END]
    assert len(queued_ends) == len(naming)
    assert all(earlier < j["_file"] for j in queued_ends)
    assert all(j["_file"] > bind[0]["_file"] for j in queued_ends)
    aside = out / "rig-keys-aside" / (old.pubkey + ".nsec")
    assert aside.is_file() and _mode(aside) == 0o600 and _pubkey(aside) == old.pubkey
    assert _mode(out / ".rig-key") == 0o600
    assert not (out / ".rig-key-next").exists()
    rec = json.loads((out / "residents" / board_residents.resident_name(alex)).read_text())
    assert rec["event"]["content"] == "ocd-consent:v1:" + new.pubkey
    assert rec["earlier"][0]["content"].endswith(old.pubkey)
    logs = "".join(p.read_text(encoding="utf-8") for p in out.rglob("*.jsonl"))
    assert "nsec1" not in logs


def test_a_home_pass_is_marked_for_one_more_scan(board):
    c, out = board
    c.post("/identity/new", json={"player": "Alex"})
    _home(c)
    assert c.post("/settings/replace-key").status_code == 200
    status = c.get("/identity/status", params={"player": "Bea"}).json()
    assert status["rescan_key"] is True and status["closed"] is True
    marked = list((out / "household").glob("*.json"))
    assert len(marked) == 1
    assert json.loads(marked[0].read_text(encoding="utf-8"))["rescan_key"] is True
    copy = (Path(__file__).resolve().parents[1] / "ui" / "src" / "lib" / "rescan_key.ts").read_text()
    assert "scan once more so your games count for you." in copy
    row = (Path(__file__).resolve().parents[1] / "ui" / "src" / "lib" / "roster_ui.ts").read_text()
    assert "rescanKeyLine(p.name)" in row
    alex = c.get("/identity/status", params={"player": "Alex"}).json()
    assert alex.get("rescan_key") is not True


def test_the_retirement_floor_is_the_newest_result(board):
    c, out = board
    assert c.get("/api/control/v1/hello").status_code == 200
    ctx = _ctx(c)
    key = rig_key.load(str(out))
    assert key is not None
    now = int(time.time())
    floor = now + 5000
    result = key.sign(1701, [], "", floor)
    decoy = key.sign(1703, [["e", "ab" * 32], ["venue", RIG]], "", floor + 100)
    assert ctx.stats.add_signed_event(result, received_ts=float(now))
    assert ctx.stats.add_signed_event(decoy, received_ts=float(now))
    done = pass_end.replace_board_key(ctx, float(now))
    assert done["resumed"] is False
    (retirement,) = _ledger(ctx, 1716)
    assert retirement["created_at"] == floor
    assert ocd_verify.check_retirement(
        retirement, old_k=key.pubkey, rig_id=RIG, max_result_ts=floor).created_at == floor
    with pytest.raises(RulesError):
        ocd_verify.check_retirement(
            retirement, old_k=key.pubkey, rig_id=RIG, max_result_ts=floor + 1)


def test_a_restart_between_the_ends_and_the_retirement_does_not_leave_two_live_keys(
        board, monkeypatch):
    c, out = board
    _guest(c, consent=True, name="Dee", seed="dee")
    ctx = _ctx(c)
    old = rig_key.load(str(out))
    assert old is not None
    real = rig_key.RigKey.sign

    def stop_retirement(self, kind, tags, content, created_at):
        if kind == 1716:
            raise ValueError("stopped")
        return real(self, kind, tags, content, created_at)

    monkeypatch.setattr(rig_key.RigKey, "sign", stop_retirement)
    with pytest.raises(pass_end.PassEndError):
        pass_end.replace_board_key(ctx, time.time())
    monkeypatch.undo()
    still = rig_key.load(str(out))
    assert still is not None and still.pubkey == old.pubkey
    assert _ledger(ctx, 1716) == []
    assert len(_ledger(ctx, 1703)) == 1
    nxt = out / ".rig-key-next"
    assert nxt.is_file() and _mode(nxt) == 0o600
    nxt_pk = _pubkey(nxt)
    assert nxt_pk != old.pubkey
    assert list(out.glob(".rig-key")) == [out / ".rig-key"]
    pass_end.replace_board_key(ctx, time.time())
    adopted = rig_key.load(str(out))
    assert adopted is not None and adopted.pubkey == nxt_pk
    assert len(_ledger(ctx, 1716)) == 1
    aside = out / "rig-keys-aside" / (old.pubkey + ".nsec")
    assert _pubkey(aside) == old.pubkey and _mode(aside) == 0o600
    assert not nxt.exists()
    assert len(list((out / "rig-keys-aside").glob("*.nsec"))) == 1


def test_a_keys_backup_round_trip_keeps_the_old_key_aside(board, tmp_path):
    c, out = board
    _guest(c, consent=True, name="Dee", seed="dee")
    assert c.post("/settings/replace-key").status_code == 200
    adopted = rig_key.load(str(out))
    assert adopted is not None
    new_pk = adopted.pubkey
    aside = next((out / "rig-keys-aside").glob("*.nsec"))
    aside_bytes = aside.read_bytes()
    dest = tmp_path / "backups"
    dest.mkdir()
    daily = backup.export_archive(str(out), str(dest))
    keys = backup.export_archive(
        str(out), str(dest), keys_rig_id=RIG,
        now=datetime.now(timezone.utc) + timedelta(seconds=61))
    leaked = b"nsec1" in (dest / daily["name"]).read_bytes()
    assert leaked is False
    member_name = "keys/rig-aside/" + aside.name
    with tarfile.open(dest / keys["name"]) as tar:
        packed = tar.extractfile(member_name)
        assert packed is not None
        packed_bytes = packed.read()
        live = tar.extractfile("keys/rig.nsec")
        assert live is not None
        live_bytes = live.read()
    assert hashlib.sha256(packed_bytes).digest() == hashlib.sha256(aside_bytes).digest()
    assert _pubkey_text(live_bytes) == new_pk
    fresh = tmp_path / "restored"
    fresh.mkdir()
    store = StatsStore(str(fresh))
    try:
        backup.import_archive(str(fresh), str(dest), keys["name"], store,
                               rig_id=RIG, rig_id_auto=False)
    finally:
        store.close()
    assert _pubkey(fresh / ".rig-key") == new_pk
    restored = fresh / "rig-keys-aside" / aside.name
    assert restored.is_file() and _mode(restored) == 0o600
    assert hashlib.sha256(restored.read_bytes()).digest() == hashlib.sha256(aside_bytes).digest()
    assert _pubkey(fresh / ".rig-key") != _pubkey(restored)


OTHER = "ab" * 32


def _files(out):
    return sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())


def _guest_path(out, event_id):
    for path in (out / "guests").glob("*.json"):
        rec = json.loads(path.read_text(encoding="utf-8"))
        evt = rec.get("event")
        if isinstance(evt, dict) and evt.get("id") == event_id:
            return path, rec
    raise AssertionError("guest file")


def _arm(monkeypatch, kind):
    real = rig_key.RigKey.sign
    seen = []

    def wrap(self, signed_kind, tags, content, created_at):
        if signed_kind == kind:
            seen.append(created_at)
        return real(self, signed_kind, tags, content, created_at)

    monkeypatch.setattr(rig_key.RigKey, "sign", wrap)
    return seen


def _hello(c):
    assert c.get("/api/control/v1/hello").status_code == 200
    return _ctx(c)


def test_replace_signs_nothing_for_play_only_or_another_key(board, monkeypatch):
    c, out = board
    play = _guest(c, consent=False, name="Cam", seed="cam")
    other = _guest(c, consent=True, name="Dee", seed="dee")
    path, rec = _guest_path(out, other["id"])
    rec["event"]["content"] = "ocd-consent:v1:" + OTHER
    path.write_text(json.dumps(rec), encoding="utf-8")
    seen = _arm(monkeypatch, 1703)
    r = c.post("/settings/replace-key")
    assert r.status_code == 200, r.text
    assert r.json()["ends"] == 0
    ctx = _ctx(c)
    ended = [ev["tags"][0][1] for ev in _ledger(ctx, 1703)]
    assert play["id"] not in ended and other["id"] not in ended
    assert seen == []
    assert len(_ledger(ctx, 1716)) == 1


def test_replace_without_a_key_changes_nothing(board):
    c, out = board
    ctx = _hello(c)
    os.replace(out / ".rig-key", out / ".rig-key-held")
    before = _files(out)
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end.replace_board_key(ctx, time.time())
    assert caught.value.code == "no_key"
    assert _files(out) == before
    assert not (out / ".rig-key-next").exists()
    assert _ledger(ctx, 1716) == []


def test_replace_without_a_stats_store_changes_nothing(board):
    c, out = board
    ctx = _hello(c)
    old = rig_key.load(str(out))
    assert old is not None
    ctx.stats = None
    before = _files(out)
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end.replace_board_key(ctx, time.time())
    assert caught.value.code == "no_key"
    assert _files(out) == before
    still = rig_key.load(str(out))
    assert still is not None and still.pubkey == old.pubkey
    assert not (out / ".rig-key-next").exists()


def test_replace_does_not_adopt_a_retirement_that_names_no_key(board, monkeypatch):
    c, out = board
    ctx = _hello(c)
    key = rig_key.load(str(out))
    assert key is not None
    now = int(time.time())
    bad = key.sign(1716, [["p", "ab"], ["venue", RIG]], "", now)
    assert ctx.stats.add_signed_event(bad, received_ts=float(now))
    called = []

    def stop(root, new_pk):
        called.append(new_pk)

    monkeypatch.setattr(rig_key, "adopt_next", stop)
    before = _files(out)
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end.replace_board_key(ctx, float(now))
    assert caught.value.code == "no_key"
    assert called == []
    assert _files(out) == before
    still = rig_key.load(str(out))
    assert still is not None and still.pubkey == key.pubkey


def test_replace_without_a_rig_id_does_not_stage_a_key(board):
    c, out = board
    ctx = _hello(c)
    old = rig_key.load(str(out))
    assert old is not None
    ctx.rig_id = ""
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end.replace_board_key(ctx, time.time())
    assert caught.value.code == "no_key"
    assert not (out / ".rig-key-next").exists()
    still = rig_key.load(str(out))
    assert still is not None and still.pubkey == old.pubkey
    assert _ledger(ctx, 1716) == []


def test_replace_refuses_a_new_key_equal_to_the_old(board, monkeypatch):
    c, out = board
    ctx = _hello(c)
    live = out / ".rig-key"
    nxt = out / ".rig-key-next"
    nxt.write_bytes(live.read_bytes())
    os.chmod(nxt, 0o600)
    seen = _arm(monkeypatch, 1716)
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end.replace_board_key(ctx, time.time())
    assert caught.value.code == "no_key"
    assert seen == []
    assert _ledger(ctx, 1716) == []
    still = rig_key.load(str(out))
    assert still is not None and _pubkey(live) == still.pubkey


def test_sign_retirement_without_stats_is_refused(board):
    c, out = board
    ctx = _hello(c)
    key = rig_key.load(str(out))
    assert key is not None
    ctx.stats = None
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end._sign_retirement(ctx, key, time.time())
    assert caught.value.code == "no_key"
    still = rig_key.load(str(out))
    assert still is not None and still.pubkey == key.pubkey


def test_a_negative_retirement_time_is_not_signed(board, monkeypatch):
    c, out = board
    ctx = _hello(c)
    old = rig_key.load(str(out))
    assert old is not None
    seen = _arm(monkeypatch, 1716)
    with pytest.raises(pass_end.PassEndError) as caught:
        pass_end.replace_board_key(ctx, -1.0)
    assert caught.value.code == "no_key"
    assert seen == []
    assert _ledger(ctx, 1716) == []
    still = rig_key.load(str(out))
    assert still is not None and still.pubkey == old.pubkey


def _pubkey_text(raw: bytes) -> str:
    return identity.from_nsec(raw.decode("utf-8")).pubkey_xonly.hex()
