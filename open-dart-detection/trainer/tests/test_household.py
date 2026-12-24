"""Someone who lives at the board.

A household pass is the guest handshake with length `permanent`: the phone signs, the board checks,
and a RESIDENT approves with a tap at the board — never the phone, never the host's plain Add. A
resident is any permanent ID on the board: a key file or a live household pass. The pass is OCD
only: toward central a member is a local player without an ID.

The phone is played over HTTP (`member_phone`), as a phone on the same Wi-Fi would."""
import base64
import hashlib
import io
import json
import os
import stat
import tarfile
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from fastapi.testclient import TestClient

from trainer import guest_pass as gp
from trainer import identity
from trainer.server import create_app
from trainer.tests.test_guest_endpoints import phone
from trainer.tests.test_guest_roster import _Sub
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"
WORDS = ("abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon "
         "abandon about")                                  # the BIP39 test phrase: a valid checksum


def _key(seed: str):
    return identity.Identity(hashlib.sha256(seed.encode()).digest())


def member_phone(ch: dict, name="Bea", parent=None, now=None, created_delta=-5):
    """The phone's household pass for the board's challenge: no expiry, `length permanent`."""
    parent = parent or _key("member")
    now = int(now if now is not None else time.time())
    evt = {"kind": gp.KIND_PASS, "created_at": now + created_delta, "content": "",
           "tags": gp.build_tags(ch["grant_id"], ch["guest_pk"], ch["rig_id"], None, name, ch["nonce"])}
    return identity.sign_event(parent, evt)


def _npub(out, name):
    ident = identity.load(str(out), name)
    return ident.npub if ident is not None else None


def _app(tmp_path, sub=None):
    return create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub or _Sub(),
                      telemetry_start=False, rig_id=RIG)


@pytest.fixture
def board(tmp_path):
    return TestClient(_app(tmp_path)), tmp_path


def _resident(c, name="Alex"):
    """A key file on the board. The first one goes on directly; later ones need a tap."""
    r = c.post("/identity/new", json={"player": name})
    if r.status_code == 409 and r.json().get("code") == "resident_approval":
        body = r.json()
        r = c.post("/identity/approve", json={"pending_id": body["pending_id"],
                                              "approver": body["residents"][0]["npub"]})
    assert r.status_code == 200, r.text
    return r.json()["npub"]


def _open_household(c):
    r = c.post("/guest/open", json={"household": True})
    assert r.status_code == 200, r.text
    o = r.json()
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    return o, ch


def _member(c, name="Bea", seed="member", approver=None):
    """A household member, approved by `approver` (an npub; default: the first resident)."""
    o, ch = _open_household(c)
    r = c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": member_phone(ch, name, _key(seed))})
    assert r.status_code == 200, r.text
    pend = c.get("/guest/pending").json()
    approver = approver or pend["residents"][0]["npub"]
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                                  "approver": approver})
    assert r.status_code == 200, r.text
    view = r.json()
    view["nonce"] = o["nonce"]
    view["host_key"] = o["host_key"]
    return view, ch


def _end_member(c, member):
    """End a live household pass with the slot key the board that opened it holds."""
    return c.post("/guest/end", json={"grant_id": member["grant_id"], "nonce": member["nonce"],
                                      "host_key": member["host_key"]})


def _ctx(c):
    return c.app.state.ctx


# ── the tap ──────────────────────────────────────────────────────────────────────────────────

def test_a_household_pass_needs_a_residents_tap(board):
    c, out = board
    alex = _resident(c)
    o, ch = _open_household(c)
    assert ch["household"] is True
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": member_phone(ch)}).json() == {"ok": True}
    p = c.get("/guest/pending").json()
    assert p["state"] == "arrived" and p["household"] is True and p["name"] == "Bea"
    assert [r["npub"] for r in p["residents"]] == [alex] and p["residents"][0]["name"] == "alex"
    # the host's plain Add is not a resident's tap
    r = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"]})
    assert r.status_code == 409 and r.json()["code"] == "needs_resident"
    # a tap needs the screen that opened the slot, and a real resident
    assert c.post("/guest/household/approve", json={"nonce": o["nonce"], "approver": alex}).status_code == 403
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                                  "approver": _key("stranger").npub})
    assert r.status_code == 403 and r.json()["code"] == "not_a_resident"
    assert not _ctx(c).player_signed_in("Bea")
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"], "approver": alex})
    assert r.status_code == 200, r.text
    assert r.json()["display"] == "Bea" and r.json()["permanent"] is True
    assert _ctx(c).player_signed_in("Bea") and _ctx(c).player_npub("Bea") == _key("member").npub
    s = c.get("/identity/status", params={"player": "Bea"}).json()
    assert s["household"] is True and s["locked"] is False and s.get("guest") is not True
    path = out / "household" / ("%s.json" % ch["grant_id"])
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    rec = json.loads(path.read_text())
    assert rec["permanent"] is True and rec["approved_by"] == alex and rec["exp"] is None
    assert not (out / "guests" / ("%s.json" % ch["grant_id"])).exists()
    # the decision log says a resident approved, by board name — never the pass or an npub
    logs = "".join(p.read_text() for p in out.rglob("*.jsonl"))
    assert "household_approved" in logs
    for secret in (_key("member").npub, ch["grant_id"], ch["guest_pk"]):
        assert secret not in logs


def test_a_household_pass_on_the_guest_route_is_refused(board):
    c, _ = board
    _resident(c)
    o = c.post("/guest/open").json()                                # an ordinary guest slot
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    assert ch["household"] is False
    r = c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": member_phone(ch)})
    assert r.status_code == 422 and r.json()["code"] == "length_not_offered"
    # ...and a household slot takes no pass that ends
    o, ch = _open_household(c)
    r = c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch)})
    assert r.status_code == 422 and r.json()["code"] == "wrong_length"
    assert c.get("/guest/pending").json()["state"] == "waiting"


def test_no_resident_no_household(board):
    c, _ = board
    from trainer.tests.test_guest_roster import guest
    assert guest(c).status_code == 200                              # a guest is not a resident
    r = c.post("/guest/open", json={"household": True})
    assert r.status_code == 409 and r.json()["code"] == "no_resident"
    assert r.json()["detail"] == ("This board has no Player ID yet — the first one is added from "
                                  "Player ID, not here")
    assert c.post("/guest/open").status_code == 200                  # guests still work


def test_any_resident_can_remove_a_member(board):
    c, out = board
    alex = _resident(c)
    bea, ch = _member(c)
    cid, _ = _member(c, "Cid", seed="cid", approver=_key("member").npub)   # approved by a member
    listed = {g["display"]: g for g in c.get("/guest/list").json()["guests"]}
    assert listed["Bea"]["permanent"] is True and listed["Cid"]["permanent"] is True
    r = _end_member(c, bea)
    assert r.status_code == 200 and r.json()["ended_ts"] is not None
    assert not _ctx(c).player_signed_in("Bea") and _ctx(c).player_signed_in("Cid")
    rec = json.loads((out / "household" / ("%s.json" % ch["grant_id"])).read_text())
    assert rec["guest_sk"] is None and rec["event"]["id"]           # the key goes, the record stays
    assert [r["npub"] for r in _ctx(c).residents()] == [alex, _key("cid").npub]


def test_the_last_original_resident_leaving_leaves_members_able_to_approve(board):
    """Review Focus 1: the last key file goes while members remain — they keep playing and any of
    them can approve the next one. A board never ends up with members and no one to approve."""
    c, _ = board
    alex = _resident(c)
    _member(c)
    assert c.post("/identity/forget", json={"player": "Alex"}).status_code == 200
    assert _ctx(c).player_signed_in("Bea")
    assert [r["npub"] for r in _ctx(c).residents()] == [_key("member").npub]
    o, ch = _open_household(c)
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": member_phone(ch, "Cid", _key("cid"))})
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"], "approver": alex})
    assert r.status_code == 403                                     # Alex no longer lives here
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                                  "approver": _key("member").npub})
    assert r.status_code == 200 and _ctx(c).player_signed_in("Cid")


def test_a_household_member_survives_a_restart(tmp_path):
    c = TestClient(_app(tmp_path))
    _resident(c)
    _member(c)
    c2 = TestClient(_app(tmp_path))
    assert _ctx(c2).player_signed_in("Bea") and _ctx(c2).player_npub("Bea") == _key("member").npub
    assert c2.get("/identity/status", params={"player": "Bea"}).json()["household"] is True
    assert _key("member").npub in [r["npub"] for r in _ctx(c2).residents()]


def _member_bytes(tf, member) -> bytes:
    fh = tf.extractfile(member)
    assert fh is not None, member
    return fh.read()


def test_the_pass_record_is_in_every_backup_and_no_key_ever_is(tmp_path):
    """A member's PASS RECORD — their entry and
    the pass their phone signed — goes into the board's backup, plain and with keys, so a new SD
    card brings them back. What it never holds: the member's own key (it is on their phone, never
    on the board) and the board's per-pass secret (`guest_sk`: made for the handshake, never read
    again after the pass is confirmed, so a restore does not need it)."""
    from trainer import backup
    c = TestClient(_app(tmp_path))
    _resident(c)
    _member(c)
    (gid,) = [n[:-5] for n in os.listdir(tmp_path / "household") if n.endswith(".json")]
    on_board = json.loads((tmp_path / "household" / ("%s.json" % gid)).read_text())
    assert on_board["guest_sk"]                                 # the board keeps it while the pass lives
    assert (tmp_path / "household" / (".slot-" + gid)).is_file()  # the slot host key stays on the board
    names = [n for _p, n in backup._collect_keys(str(tmp_path))]
    assert names and not any("household" in n or "guest" in n for n in names)
    for keys in (None, RIG):
        dest = tmp_path / ("bk-%s" % (keys or "plain"))
        dest.mkdir()
        res = backup.export_archive(str(tmp_path), str(dest), keys_rig_id=keys)
        with tarfile.open(os.path.join(str(dest), res["name"])) as tf:
            assert not any(".slot-" in n for n in tf.getnames())
            assert "household/%s.json" % gid in tf.getnames()
            rec = json.loads(_member_bytes(tf, "household/%s.json" % gid))
            everything = b"".join(_member_bytes(tf, m) for m in tf.getmembers() if m.isfile())
        assert rec["grant_id"] == gid and rec["event"]["sig"] == on_board["event"]["sig"]
        assert rec.get("guest_sk") is None                      # the per-pass secret stays on the board
        assert on_board["guest_sk"].encode() not in everything
        assert _key("member").nsec.encode() not in everything     # the member's key: never anywhere
        assert b"nsec1" not in everything or keys                 # only a keys export holds any key


def test_a_restore_brings_a_member_back_who_can_play_and_be_removed(tmp_path):
    from trainer import backup
    old = tmp_path / "old"
    old.mkdir()
    c = TestClient(_app(old))
    _resident(c)
    _member(c)
    dest = tmp_path / "bk"
    dest.mkdir()
    res = backup.export_archive(str(old), str(dest))
    new = tmp_path / "new"                                    # a new SD card: a fresh board
    new.mkdir()
    fresh = TestClient(_app(new))
    assert fresh.get("/identity/status?player=Bea").json().get("household") is not True
    assert fresh.post("/backup", json={"dir": str(dest), "daily": False}).status_code == 200
    r = fresh.post("/backup/import", json={"name": res["name"]})
    assert r.status_code == 200, r.text
    assert "household" in r.json()["replaced"]
    st = fresh.get("/identity/status?player=Bea").json()
    assert st["household"] is True and st["npub"] == _key("member").npub
    assert _ctx(fresh).player_signed_in("Bea")                # plays as themselves
    (g,) = [g for g in fresh.get("/guest/list").json()["guests"] if g["display"] == "Bea"]
    assert g["permanent"] and not g["locked"]
    assert fresh.post("/guest/end", json={"grant_id": g["grant_id"]}).status_code == 200
    assert fresh.get("/identity/status?player=Bea").json().get("household") is not True
    rec = json.loads((new / "household" / ("%s.json" % g["grant_id"])).read_text())
    assert rec["ended_ts"] is not None                         # removed, the record stays


def _restored_on_a_new_board(tmp_path, rig_id="rig-new"):
    """A board (rig `RIG`) with a resident (Alex) and a member (Bea), backed up plainly and restored
    onto a new SD card that has another rig id (only a keys backup carries the old one).
    Returns (the new board's client, its out dir, Bea's grant id)."""
    from trainer import backup
    old = tmp_path / "old"
    old.mkdir()
    c = TestClient(_app(old))
    _resident(c)
    m, _ = _member(c)
    dest = tmp_path / "bk"
    dest.mkdir()
    res = backup.export_archive(str(old), str(dest))
    new = tmp_path / "new"
    new.mkdir()
    fresh = TestClient(create_app(str(new), capture_fn=_frames, ts_fn=lambda: "1", submitter=_Sub(),
                                  telemetry_start=False, rig_id=rig_id))
    fresh.post("/backup", json={"dir": str(dest), "daily": False})
    r = fresh.post("/backup/import", json={"name": res["name"]})
    assert r.status_code == 200, r.text
    return fresh, new, m["grant_id"]


def test_a_restore_onto_a_board_with_a_new_rig_id_keeps_the_pass_aside_not_a_member(tmp_path):
    """A pass counts only on its venue. The member's phone
    signed it for the OLD board's id; under a new rig id it is kept (never deleted), set aside,
    and the name is a plain local player — its games stay with the name, nothing more."""
    fresh, new, gid = _restored_on_a_new_board(tmp_path)
    assert (new / "household" / ("%s.json" % gid)).exists()          # the record is kept
    st = fresh.get("/identity/status?player=Bea").json()
    assert st.get("household") is not True and st["claimed"] is False
    assert not _ctx(fresh).player_signed_in("Bea") and not _ctx(fresh).player_npub("Bea")
    assert _key("member").npub not in [r["npub"] for r in _ctx(fresh).residents()]
    out = fresh.get("/guest/list").json()
    (g,) = [g for g in out["guests"] if g["display"] == "Bea"]
    assert g["locked"] is True and g["aside"] == "other_board"
    assert out["new_board_id"] == 1                                    # one person to scan once
    roster = {r["name"]: r for r in fresh.get("/roster").json()["players"]}
    assert "Bea" in roster and not roster["Bea"].get("household")
    # and it survives a restart the same way
    again = TestClient(create_app(str(new), capture_fn=_frames, ts_fn=lambda: "1", submitter=_Sub(),
                                  telemetry_start=False, rig_id="rig-new"))
    assert not _ctx(again).player_signed_in("Bea")


def test_a_keys_restore_under_the_old_rig_id_keeps_the_member(tmp_path):
    """The same restore onto a board that runs under the OLD id (a keys backup, after its restart):
    the pass's venue is this board, so the member is back."""
    fresh, _new, _gid = _restored_on_a_new_board(tmp_path, rig_id=RIG)
    assert fresh.get("/identity/status?player=Bea").json()["household"] is True
    assert fresh.get("/guest/list").json()["new_board_id"] == 0


def test_an_archive_from_another_board_adds_no_resident(tmp_path):
    """Any permanent ID approves household passes: an archive from ANOTHER board must not put
    residents on this one without a tap here."""
    fresh, _new, _gid = _restored_on_a_new_board(tmp_path)
    assert _ctx(fresh).residents() == []
    r = fresh.post("/guest/open", json={"household": True})
    assert r.status_code != 200                                        # nobody here to approve
    r = fresh.post("/identity/new", json={"player": "Cara"})            # the first ID goes on directly
    assert r.status_code == 200, r.text
    assert [x["name"] for x in _ctx(fresh).residents()] == ["cara"]


def test_a_member_set_aside_scans_once_and_keeps_the_games(tmp_path):
    """The rescan is the existing "Same person, keep the games" flow: the set-aside npub gets its bound name back before any question is asked; the
    set-aside record does not count as "already lives here"; afterwards nobody needs to scan."""
    fresh, new, old_gid = _restored_on_a_new_board(tmp_path)
    cara = _resident(fresh, "Cara")
    o, ch = _open_household(fresh)
    assert ch["rig_id"] == "rig-new"
    assert fresh.post("/api/guest/v1/accept", json={"nonce": o["nonce"],
                                                    "event": member_phone(ch, "Bea", _key("member"))}).json() == {"ok": True}
    p = fresh.get("/guest/pending").json()
    assert p["collides"] is False and p["local_name"] is False and p["bound"] is True and p["name"] == "Bea"
    r = fresh.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                                      "approver": cara})
    assert r.status_code == 200, r.text
    assert r.json()["display"] == "Bea" and r.json()["grant_id"] != old_gid
    assert _ctx(fresh).player_npub("Bea") == _key("member").npub
    assert fresh.get("/identity/status?player=Bea").json()["household"] is True
    assert fresh.get("/guest/list").json()["new_board_id"] == 0
    rec = json.loads((new / "household" / ("%s.json" % old_gid)).read_text())
    assert rec["ended_ts"] is not None                                 # the old record: kept, ended
    assert fresh.get("/api/guest/v1/pass/%s" % old_gid).json() == {"state": "ended"}


def test_the_phone_hears_ended_for_a_pass_set_aside_and_its_end_clears(tmp_path):
    """Toward the phone a set-aside pass is over: its status reads `ended`, and its own end (signed
    for the old venue) is answered `unknown_pass`, which the app clears. The end is recorded."""
    fresh, new, gid = _restored_on_a_new_board(tmp_path)
    assert fresh.get("/api/guest/v1/pass/%s" % gid).json() == {"state": "ended"}
    # a stranger's signature, or a venue that is neither board's, is still refused
    r = fresh.post("/api/guest/v1/end", json={"event": _end_event(_key("stranger"), gid)})
    assert r.status_code == 403 and r.json()["code"] == "wrong_signer"
    r = fresh.post("/api/guest/v1/end", json={"event": _end_event(_key("member"), gid, venue="rig-x")})
    assert r.json()["code"] == "wrong_venue"
    r = fresh.post("/api/guest/v1/end", json={"event": _end_event(_key("member"), gid)})
    assert r.status_code == 404 and r.json()["code"] == "unknown_pass", r.text
    rec = json.loads((new / "household" / ("%s.json" % gid)).read_text())
    assert rec["ended_ts"] is not None
    assert fresh.get("/guest/list").json()["new_board_id"] == 0
    r = fresh.post("/api/guest/v1/end", json={"event": _end_event(_key("member"), gid, created=time.time() + 1)})
    assert r.status_code == 404 and r.json()["code"] == "unknown_pass"


def test_a_removal_survives_restoring_an_older_backup(tmp_path):
    """A member removed after the backup was written stays removed when that backup is restored:
    the board's own ENDED record wins over the archive's live copy of the same grant."""
    from trainer import backup
    c = TestClient(_app(tmp_path / "b"))
    _resident(c)
    m, _ = _member(c)
    dest = tmp_path / "bk"
    dest.mkdir()
    res = backup.export_archive(str(tmp_path / "b"), str(dest))
    assert _end_member(c, m).status_code == 200
    ended = json.loads((tmp_path / "b" / "household" / ("%s.json" % m["grant_id"])).read_text())["ended_ts"]
    c.post("/backup", json={"dir": str(dest), "daily": False})
    assert c.post("/backup/import", json={"name": res["name"]}).status_code == 200
    assert not _ctx(c).player_signed_in("Bea")
    assert c.get("/identity/status?player=Bea").json().get("household") is not True
    rec = json.loads((tmp_path / "b" / "household" / ("%s.json" % m["grant_id"])).read_text())
    assert rec["ended_ts"] == ended
    assert c.get("/api/guest/v1/pass/%s" % m["grant_id"]).json() == {"state": "ended"}


def test_a_removal_survives_two_restores_in_a_row(tmp_path):
    """Restoring an archive that never had the member must not drop the board's ENDED record: it is
    what keeps a second, older archive from bringing the removed member back."""
    from trainer import backup
    b = tmp_path / "b"
    c = TestClient(_app(b))
    _resident(c)
    _member(c, "Dan", seed="dan")
    dest = tmp_path / "bk"
    dest.mkdir()
    before = backup.export_archive(str(b), str(dest))["name"]          # Dan lives here, Bea not yet
    m, _ = _member(c)
    older = backup.export_archive(
        str(b), str(dest),
        now=datetime.now(timezone.utc) + timedelta(seconds=61))["name"]  # Bea lives here
    assert _end_member(c, m).status_code == 200
    c.post("/backup", json={"dir": str(dest), "daily": False})
    assert c.post("/backup/import", json={"name": before}).status_code == 200
    assert (b / "household" / ("%s.json" % m["grant_id"])).exists()     # the end is carried over
    assert c.post("/backup/import", json={"name": older}).status_code == 200
    assert not _ctx(c).player_signed_in("Bea")
    assert c.get("/api/guest/v1/pass/%s" % m["grant_id"]).json() == {"state": "ended"}


def test_a_set_aside_pass_ended_mid_game_does_not_make_the_name_a_member(tmp_path):
    """The mid-game grace (a pass live when the game STARTED) is for passes that were live: a pass
    set aside was never live here, so ending it during a game revives nothing."""
    fresh, _new, gid = _restored_on_a_new_board(tmp_path)
    started = time.time() - 60
    r = fresh.post("/api/guest/v1/end", json={"event": _end_event(_key("member"), gid)})
    assert r.json()["code"] == "unknown_pass"
    assert not _ctx(fresh).player_is_household("Bea", started_ts=started)
    assert not _ctx(fresh).player_npub("Bea", started_ts=started)


def test_a_resident_removes_a_set_aside_pass_at_the_board(tmp_path):
    """Someone who moved out with a lost phone must not stay counted
    forever. Any resident ends a set-aside pass at the board, through the route the household
    Remove uses, naming themselves as the one who taps: the record stays, flagged
    ended (never deleted); the count drops; the name stays a plain local player with its games."""
    fresh, new, gid = _restored_on_a_new_board(tmp_path)
    _ctx(fresh).post_board({"player": "Bea", "game_mode": "count_up", "metric": 7.0, "rig_id": "rig-new"})
    cara = _resident(fresh, "Cara")
    assert fresh.get("/guest/list").json()["new_board_id"] == 1
    r = fresh.post("/guest/end", json={"grant_id": gid, "approver": cara})
    assert r.status_code == 200, r.text
    assert r.json()["ended_ts"] is not None and r.json()["aside"] == "other_board"
    rec = json.loads((new / "household" / ("%s.json" % gid)).read_text())
    assert rec["ended_ts"] is not None and rec["event"]["id"]          # kept, flagged ended
    out = fresh.get("/guest/list").json()
    assert out["new_board_id"] == 0
    (g,) = [g for g in out["guests"] if g["display"] == "Bea"]
    assert g["ended_ts"] is not None
    st = fresh.get("/identity/status?player=Bea").json()
    assert st.get("household") is not True and st["claimed"] is False
    roster = {x["name"]: x for x in fresh.get("/roster").json()["players"]}
    assert "Bea" in roster and not roster["Bea"].get("household")
    assert [x["player"] for x in _ctx(fresh).local_lb.top("count_up", 10)] == ["Bea"]   # its games stay
    assert fresh.get("/api/guest/v1/pass/%s" % gid).json() == {"state": "ended"}
    # the end survives a restart and restoring the same archive again
    again = TestClient(create_app(str(new), capture_fn=_frames, ts_fn=lambda: "1", submitter=_Sub(),
                                  telemetry_start=False, rig_id="rig-new"))
    assert again.get("/guest/list").json()["new_board_id"] == 0
    name = next(n for n in os.listdir(tmp_path / "bk") if n.endswith(".tar"))
    assert again.post("/backup/import", json={"name": name}).status_code == 200
    assert again.get("/guest/list").json()["new_board_id"] == 0
    assert again.get("/api/guest/v1/pass/%s" % gid).json() == {"state": "ended"}


def test_only_a_resident_removes_a_set_aside_pass(tmp_path):
    """A set-aside pass is ended at the board by someone who lives here: without a resident's tap,
    or with a name that does not live here (the set-aside person themselves included), the board
    refuses and the pass still counts. (LAN trust, like the household tap: npubs are public.)"""
    fresh, _new, gid = _restored_on_a_new_board(tmp_path)
    for body in ({"grant_id": gid}, {"grant_id": gid, "approver": _key("stranger").npub},
                 {"grant_id": gid, "approver": _key("member").npub}):
        r = fresh.post("/guest/end", json=body)
        assert r.status_code == 403 and r.json()["code"] == "not_a_resident", (body, r.text)
    assert fresh.get("/guest/list").json()["new_board_id"] == 1
    (g,) = [g for g in fresh.get("/guest/list").json()["guests"] if g["display"] == "Bea"]
    assert g["ended_ts"] is None


def test_removing_a_set_aside_person_ends_every_pass_of_theirs_from_another_board(tmp_path):
    """The line counts PEOPLE (one per phone key), so one Remove ends every set-aside pass that
    person holds here, or the line would never drop."""
    from trainer import backup
    old = tmp_path / "old"
    old.mkdir()
    c = TestClient(_app(old))
    _resident(c)
    m2, _ = _member(c)
    dest = tmp_path / "bk"
    dest.mkdir()
    res = backup.export_archive(str(old), str(dest))
    new = tmp_path / "new"
    new.mkdir()
    fresh = TestClient(create_app(str(new), capture_fn=_frames, ts_fn=lambda: "1", submitter=_Sub(),
                                  telemetry_start=False, rig_id="rig-new"))
    fresh.post("/backup", json={"dir": str(dest), "daily": False})
    assert fresh.post("/backup/import", json={"name": res["name"]}).status_code == 200
    # a second set-aside record of the same person, as an archive from a second old board leaves it
    import shutil
    src = new / "household" / ("%s.json" % m2["grant_id"])
    rec = json.loads(src.read_text())
    rec["grant_id"] = "ab" * 16
    rec["display"] = "Bea3"
    dup = new / "household" / ("%s.json" % rec["grant_id"])
    shutil.copy(src, dup)
    dup.write_text(json.dumps(rec))
    _ctx(fresh).guests.load_all()
    assert fresh.get("/guest/list").json()["new_board_id"] == 1
    cara = _resident(fresh, "Cara")
    assert fresh.post("/guest/end", json={"grant_id": m2["grant_id"], "approver": cara}).status_code == 200
    assert fresh.get("/guest/list").json()["new_board_id"] == 0


def test_a_keys_restore_waiting_for_its_restart_asks_nobody_to_scan(tmp_path):
    """A keys backup brings the old board id back at the NEXT start. Until then the passes wait (not
    live: the board still runs under its new id), nobody is told to scan, and no slot opens — a pass
    signed now would name the id the board is about to drop."""
    from trainer import backup
    old = tmp_path / "old"
    old.mkdir()
    c = TestClient(_app(old))
    _resident(c)
    _member(c)
    dest = tmp_path / "bk"
    dest.mkdir()
    res = backup.export_archive(str(old), str(dest), keys_rig_id=RIG)
    new = tmp_path / "new"
    new.mkdir()
    fresh = TestClient(create_app(str(new), capture_fn=_frames, ts_fn=lambda: "1", submitter=_Sub(),
                                  telemetry_start=False, rig_id="rig-new"))
    fresh.post("/backup", json={"dir": str(dest), "daily": False})
    r = fresh.post("/backup/import", json={"name": res["name"]})
    assert r.status_code == 200, r.text
    assert r.json()["keys"]["action"] == "restore"
    (g,) = [g for g in fresh.get("/guest/list").json()["guests"] if g["display"] == "Bea"]
    assert g["aside"] == "restart"
    assert fresh.get("/guest/list").json()["new_board_id"] == 0
    for body in ({}, {"household": True}):
        r = fresh.post("/guest/open", json=body)
        assert r.status_code == 409 and r.json()["code"] == "restart_first", r.text
    # after the restart the board runs under the old id: Bea is back
    again = TestClient(create_app(str(new), capture_fn=_frames, ts_fn=lambda: "1", submitter=_Sub(),
                                  telemetry_start=False, rig_id=RIG))
    assert again.get("/identity/status?player=Bea").json()["household"] is True


def test_the_members_own_words_on_the_new_board_clear_the_set_aside_pass(tmp_path):
    """Someone set aside who puts their own 12 words on the board needs no scan any more: their
    set-aside pass ends (the record stays) and the line no longer counts them."""
    from trainer import backup
    words_key = identity.from_mnemonic(WORDS)
    old = tmp_path / "old"
    old.mkdir()
    c = TestClient(_app(old))
    alex = _resident(c)
    o, ch = _open_household(c)
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"],
                                                "event": member_phone(ch, "Bea", words_key)}).json() == {"ok": True}
    assert c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                                     "approver": alex}).status_code == 200
    dest = tmp_path / "bk"
    dest.mkdir()
    res = backup.export_archive(str(old), str(dest))
    new = tmp_path / "new"
    new.mkdir()
    fresh = TestClient(create_app(str(new), capture_fn=_frames, ts_fn=lambda: "1", submitter=_Sub(),
                                  telemetry_start=False, rig_id="rig-new"))
    fresh.post("/backup", json={"dir": str(dest), "daily": False})
    assert fresh.post("/backup/import", json={"name": res["name"]}).status_code == 200
    assert fresh.get("/guest/list").json()["new_board_id"] == 1
    r = fresh.post("/identity/import", json={"player": "Bea", "words": WORDS})   # the first ID: no tap
    assert r.status_code == 200, r.text
    assert fresh.get("/guest/list").json()["new_board_id"] == 0
    (g,) = [g for g in fresh.get("/guest/list").json()["guests"] if g["display"] == "Bea"]
    assert g["ended_ts"] is not None


def test_an_archive_with_a_secret_in_a_pass_record_is_left_out(tmp_path):
    """A secret name or a key-shaped value leaves out that one record and the restore completes.
    guest_sk set, a damaged record, a wrong binding or a bad signature still refuses the whole
    import. consent and rig_pk are not secrets and still restore."""
    from trainer import backup
    src = tmp_path / "src"
    src.mkdir()
    c = TestClient(_app(src))
    _resident(c)
    _member(c)
    dest = tmp_path / "bk"
    dest.mkdir()
    res = backup.export_archive(str(src), str(dest))
    good = os.path.join(str(dest), res["name"])
    (gid,) = [n[:-5] for n in os.listdir(src / "household") if n.endswith(".json")]
    other = _key("intruder").npub
    seq = 50

    def _archive(bad):
        nonlocal seq
        with tarfile.open(good) as tf:
            members = [(m, _member_bytes(tf, m) if m.isfile() else None) for m in tf.getmembers()]
        name = "trainer-backup-20990101-%06d.tar" % seq
        seq += 1
        with tarfile.open(os.path.join(str(dest), name), "w:") as out:
            for m, data in members:
                if m.name == "household/%s.json" % gid and data is not None:
                    rec = json.loads(data)
                    ev = bad.get("event")
                    if isinstance(ev, dict) and ev:
                        bad = {**bad, "event": {**rec["event"], **ev}}
                    rec.update(bad)
                    data = json.dumps(rec).encode()
                    m.size = len(data)
                out.addfile(m, io.BytesIO(data) if data is not None else None)
        board = tmp_path / ("new-%d" % len(os.listdir(dest)))
        fresh = TestClient(_app(board))
        fresh.post("/backup", json={"dir": str(dest), "daily": False})
        return name, board, fresh

    # one secret record is left out; the restore is not refused
    for bad, needle in (
        ({"nsec": "x"}, None),
        ({"board_sk": "x"}, None),
        ({"label": "nsec1" + "q" * 58}, b"nsec1" + b"q" * 58),
        ({"note": "ncryptsec1rest"}, b"ncryptsec1rest"),
    ):
        name, board, fresh = _archive(dict(bad))
        r = fresh.post("/backup/import", json={"name": name})
        assert r.status_code == 200, (bad, r.text)
        assert r.json()["left_out"]["household"] == 1
        assert "household/%s.json" % gid in r.json()["left_out"]["names"]
        assert not (board / "household" / ("%s.json" % gid)).exists()
        if needle is not None:
            assert needle not in b"".join(
                p.read_bytes() for p in board.rglob("*") if p.is_file())
    for bad in ({"guest_sk": "ab" * 32},
                {"grant_id": "0" * 32}, {"permanent": False},
                # membership needs the phone's signature, on import too: a record that names another
                # npub than the one that signed, or whose pass no longer verifies, is refused
                {"parent_npub": other}, {"display": "Bea", "event": {"sig": "00" * 64}}, {"event": {}}):
        name, _board, fresh = _archive(dict(bad))
        r = fresh.post("/backup/import", json={"name": name})
        assert r.status_code == 400 and "unknown backup" not in r.text, (bad, r.text)
    kept = {"consent": {"v": 1}, "rig_pk": "ab" * 32}
    with tarfile.open(good) as tf:
        members = [(m, _member_bytes(tf, m) if m.isfile() else None) for m in tf.getmembers()]
    name = "trainer-backup-20990101-%06d.tar" % seq
    with tarfile.open(os.path.join(str(dest), name), "w:") as out:
        for m, data in members:
            if m.name == "household/%s.json" % gid and data is not None:
                rec = json.loads(data)
                rec.update(kept)
                data = json.dumps(rec).encode()
                m.size = len(data)
            out.addfile(m, io.BytesIO(data) if data is not None else None)
    fresh = TestClient(_app(tmp_path / "kept"))
    fresh.post("/backup", json={"dir": str(dest), "daily": False})
    r = fresh.post("/backup/import", json={"name": name})
    assert r.status_code == 200, r.text
    saved = json.loads((tmp_path / "kept" / "household" / ("%s.json" % gid)).read_text())
    assert saved["consent"] == {"v": 1} and saved["rig_pk"] == "ab" * 32


# ── what the phone may and may not do ───────────────────────────────────────────────────────

def test_the_phone_cannot_name_an_approver(board):
    c, out = board
    alex = _resident(c)
    o, ch = _open_household(c)
    r = c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": member_phone(ch), "approver": alex})
    assert r.status_code == 200
    assert c.get("/guest/pending").json()["state"] == "arrived"
    assert not _ctx(c).player_signed_in("Bea") and c.get("/guest/list").json()["guests"] == []
    r = c.post("/identity/import", json={"player": "Dan", "words": WORDS, "approver": alex})
    assert r.status_code == 409 and r.json()["code"] == "resident_approval"
    assert identity.load(str(out), "Dan") is None


def test_a_household_answer_code_without_expiry_verifies(board):
    """No network: the phone shows pubkey, created_at, name, sig — nothing about length. The board
    knows the challenge was a household one and puts `length permanent` in itself."""
    segno = pytest.importorskip("segno")
    c, _ = board
    _resident(c)
    o, ch = _open_household(c)
    evt = member_phone(ch)
    reply = json.dumps({"pubkey": evt["pubkey"], "created_at": evt["created_at"], "name": "Bea",
                        "sig": evt["sig"]}, separators=(",", ":"))
    buf = io.BytesIO()
    segno.make(reply).save(buf, kind="png", scale=6, border=4)
    r = c.post("/guest/answer-scan", json={"nonce": o["nonce"], "image_b64": base64.b64encode(buf.getvalue()).decode()})
    assert r.status_code == 200, r.text
    p = c.get("/guest/pending").json()
    assert p["state"] == "arrived" and p["household"] is True


# ── key files stay their owners' ────────────────────────────────────────────────────────────

def test_a_member_cannot_remove_the_owners_key_file(board):
    c, out = board
    alex = _resident(c)
    _member(c)
    # the household list is passes only: no key file is in it, so nothing there can end one
    assert [g["npub"] for g in c.get("/guest/list").json()["guests"]] == [_key("member").npub]
    assert c.post("/guest/end", json={"grant_id": ""}).status_code == 404
    # a member's name is not a key holder's: it can not forget, restore or put a key on the board
    for path, body in (("/identity/forget", {"player": "Bea"}), ("/identity/restore", {"player": "Bea"}),
                       ("/identity/new", {"player": "Bea"})):
        r = c.post(path, json=body)
        assert r.status_code == 409 and r.json()["code"] == "household_name", path
    assert _npub(out, "Alex") == alex


def test_after_the_last_permanent_id_the_board_is_new_again(board):
    c, out = board
    _resident(c)
    bea, _ = _member(c)
    _end_member(c, bea)
    c.post("/identity/forget", json={"player": "Alex"})
    assert _ctx(c).residents() == []
    nsec = _key("eve").nsec
    r = c.post("/identity/import", json={"player": "Eve", "words": nsec, "confirm_own_board": True})
    assert r.status_code == 200 and r.json()["npub"] == _key("eve").npub
    assert c.post("/guest/open", json={"household": True}).status_code == 200


def test_a_raw_key_is_refused_while_only_household_members_remain(board):
    c, out = board
    _resident(c)
    _member(c)
    c.post("/identity/forget", json={"player": "Alex"})
    r = c.post("/identity/import", json={"player": "Eve", "words": _key("eve").nsec, "confirm_own_board": True})
    assert r.status_code == 409 and r.json()["code"] == "nsec_refused"
    assert identity.load(str(out), "Eve") is None


# ── the 12 words and a new ID on a board that has people ────────────────────────────────────

def test_words_on_a_board_with_users_need_a_residents_tap(board):
    c, out = board
    alex = _resident(c)
    r = c.post("/identity/import", json={"player": "Dan", "words": WORDS})
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["code"] == "resident_approval" and body["pending_id"] and body["npub"].startswith("npub1")
    assert [x["npub"] for x in body["residents"]] == [alex]
    assert identity.load(str(out), "Dan") is None
    for p in out.rglob("*"):                                        # the words are never written
        if p.is_file():
            assert b"abandon" not in p.read_bytes(), p
    r = c.post("/identity/approve", json={"pending_id": body["pending_id"], "approver": _key("x").npub})
    assert r.status_code == 403
    r = c.post("/identity/approve", json={"pending_id": body["pending_id"], "approver": alex})
    assert r.status_code == 200 and r.json()["npub"] == identity.from_mnemonic(WORDS).npub
    assert _npub(out, "Dan") == identity.from_mnemonic(WORDS).npub
    # one tap per import: the parked words are gone
    assert c.post("/identity/approve", json={"pending_id": body["pending_id"], "approver": alex}).status_code == 404
    # the owner showing their own words again changes nothing and needs no tap
    assert c.post("/identity/import", json={"player": "Dan", "words": WORDS}).status_code == 200


def test_a_scanned_words_code_needs_the_tap_too(board):
    segno = pytest.importorskip("segno")
    c, out = board
    _resident(c)
    buf = io.BytesIO()
    segno.make(WORDS).save(buf, kind="png", scale=6, border=4)
    r = c.post("/identity/scan", json={"player": "Dan", "image_b64": base64.b64encode(buf.getvalue()).decode()})
    assert r.status_code == 409 and r.json()["code"] == "resident_approval"
    assert identity.load(str(out), "Dan") is None


def test_creating_a_new_id_on_a_board_with_residents_needs_the_tap(board):
    c, out = board
    alex = _resident(c)
    r = c.post("/identity/new", json={"player": "Dan"})
    assert r.status_code == 409 and r.json()["code"] == "resident_approval"
    assert "words" not in r.json() and identity.load(str(out), "Dan") is None
    r = c.post("/identity/approve", json={"pending_id": r.json()["pending_id"], "approver": alex})
    assert r.status_code == 200, r.text
    assert len(r.json()["words"].split()) == 12 and _npub(out, "Dan") == r.json()["npub"]


# ── finding the challenge, and ending a pass from the phone ─────────────────────────────────

def test_the_code_fragment_carries_the_challenge(board):
    import cv2
    import numpy as np
    pytest.importorskip("segno")
    c, _ = board
    _resident(c)
    for household in (False, True):
        o = c.post("/guest/open", json={"household": household}).json()
        ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
        url = o["routes"]["code_url"]
        assert url.startswith(o["routes"]["lan_url"] + "#")
        frag = parse_qs(urlsplit(url).fragment)
        assert {k: v[0] for k, v in frag.items()} == {"r": RIG, "g": ch["guest_pk"], "d": ch["grant_id"],
                                                      "h": "1" if household else "0", "n": ch["board_name"],
                                                      "k": ch["rig_pk"]}
        img = cv2.imdecode(np.frombuffer(base64.b64decode(o["qr_png"].split(",", 1)[1]), np.uint8),
                           cv2.IMREAD_COLOR)
        from trainer.routes.identity import _decode_qr
        assert _decode_qr(img) == url
    # a board name with spaces and symbols survives the trip
    assert unquote("a%20b%26c") == "a b&c"


def test_hello_says_which_challenge_is_open(board):
    c, _ = board
    assert c.get("/api/control/v1/hello").json()["guest_nonce"] is None
    o = c.post("/guest/open").json()
    assert c.get("/api/control/v1/hello").json()["guest_nonce"] == o["nonce"]
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch)})
    assert c.get("/api/control/v1/hello").json()["guest_nonce"] is None     # answered: not waiting
    o = c.post("/guest/open").json()
    c.post("/guest/cancel", json={"nonce": o["nonce"], "host_key": o["host_key"]})
    assert c.get("/api/control/v1/hello").json()["guest_nonce"] is None


def _end_event(parent, grant_id, *, url="http://testserver/api/guest/v1/end", method="POST", venue=RIG,
               created=None, kind=27235):
    evt = {"kind": kind, "created_at": int(created if created is not None else time.time()), "content": "",
           "tags": [["u", url], ["method", method], ["d", grant_id], ["venue", venue]]}
    return identity.sign_event(parent, evt)


def test_end_by_the_parent_works_and_a_replay_or_foreign_signer_does_not(board):
    c, out = board
    from trainer.tests.test_guest_roster import guest
    assert guest(c, seed="visitor").status_code == 200
    (g,) = c.get("/guest/list").json()["guests"]
    from trainer.tests.test_guest_endpoints import _parent
    parent = _parent("visitor")

    def end(evt):
        return c.post("/api/guest/v1/end", json={"event": evt})
    for bad, code in ((_end_event(_key("stranger"), g["grant_id"]), "wrong_signer"),
                      (_end_event(parent, g["grant_id"], created=time.time() - 600), "stale"),
                      (_end_event(parent, g["grant_id"], url="http://evil.example/api/guest/v1/end"), "wrong_url"),
                      (_end_event(parent, g["grant_id"], url="http://testserver/api/guest/v1/accept"), "wrong_url"),
                      (_end_event(parent, g["grant_id"], method="GET"), "bad_tags"),
                      (_end_event(parent, g["grant_id"], venue="seat-n2"), "wrong_venue"),
                      (_end_event(parent, g["grant_id"], kind=1), "wrong_kind"),
                      (_end_event(parent, "0" * 32), "unknown_pass")):
        r = end(bad)
        assert r.status_code in (403, 404, 422) and r.json()["code"] == code, (code, r.text)
    assert _ctx(c).player_signed_in("Jöhn")
    good = _end_event(parent, g["grant_id"])
    r = end(good)
    assert r.status_code == 200, r.text
    assert not _ctx(c).player_signed_in("Jöhn")
    r = end(good)
    assert r.status_code == 409 and r.json()["code"] == "replayed"
    # a household pass ends the same way, by its own parent
    _resident(c)
    m, _ = _member(c)
    assert end(_end_event(_key("member"), m["grant_id"])).status_code == 200
    assert not _ctx(c).player_signed_in("Bea")
    logs = "".join(p.read_text() for p in out.rglob("*.jsonl"))
    assert "guest_end_refused" in logs and _key("member").npub not in logs


# ── OCD only: toward central a member is a local player ─────────────────────────────────────

def test_a_household_members_games_upload_under_their_npub_with_their_pass(tmp_path):
    """The member's own npub and signed pass go with their games; the board's key never."""
    from trainer.central_client import Submitter
    from trainer.outbox import Outbox
    from trainer.tests.test_identity_keyed_uploads import _Client
    client = _Client()
    sub = Submitter(client, Outbox(str(tmp_path)), auto_flush=False)
    c = TestClient(_app(tmp_path, sub))
    _resident(c)
    _member(c)
    assert _ctx(c).central_identity("Bea") == ""           # reads by name still say: no key here
    _ctx(c).post_board({"player": "Bea", "game_mode": "count_up", "metric": 5.0, "rig_id": RIG})
    sub.flush()
    (hs,) = [p for k, p in client.sent if k == "highscore" and p["player"] == "Bea"]
    assert hs["player_npub"] == _key("member").npub
    assert hs["player_pass"]["tags"][0][0] == "d" and identity.verify_event(hs["player_pass"])
    body = json.dumps(hs)
    assert "guest_sk" not in body and "nsec1" not in body


def test_a_ranked_game_with_a_household_member_is_not_posted_to_central(tmp_path):
    from trainer.tests.test_guest_uploads import _EloSub, _finish_ranked
    sub = _EloSub()
    c = TestClient(_app(tmp_path, sub))
    _resident(c)
    _member(c)
    run = _finish_ranked(c, "Alex", "Bea")
    assert sub.elo == []
    smry = next(g for g in _ctx(c).stats.games() if g["run_id"] == run).get("summary") or {}
    assert smry.get("elo_status") == "local"


def test_a_former_guest_who_moves_in_is_a_member_not_a_locked_guest(board):
    """Someone who played here as a guest (pass now ended) and then moves in under the same name:
    from the household pass on they are a member — not locked, not refused as a guest."""
    c, _ = board
    from trainer.tests.test_guest_roster import guest
    _resident(c)
    assert guest(c, name="Bea", seed="member").status_code == 200
    (g,) = c.get("/guest/list").json()["guests"]
    c.post("/guest/end", json={"grant_id": g["grant_id"]})
    assert _ctx(c).player_guest_locked("Bea")
    _member(c, "Bea", seed="member")
    assert not _ctx(c).player_is_guest("Bea") and not _ctx(c).player_guest_locked("Bea")
    assert _ctx(c).player_signed_in("Bea")
    s = c.get("/identity/status", params={"player": "Bea"}).json()
    assert s["household"] is True and s.get("guest") is not True
    assert c.post("/identity/forget", json={"player": "Bea"}).json()["code"] == "household_name"
    assert c.get("/roster").json()["players"][0].get("guest") is not True


def test_an_open_board_refuses_a_household_end_without_the_host_key(board):
    c, _ = board
    _resident(c)
    member, _ = _member(c)
    refused = c.post("/guest/end", json={"grant_id": member["grant_id"]})
    assert refused.status_code == 403
    assert refused.json()["detail"] == (
        "This household pass can be ended from the board screen that added it, "
        "from the member's own phone, or after setting an admin PIN (Settings)."
    )
    assert _ctx(c).player_signed_in("Bea")
    ended = _end_member(c, member)
    assert ended.status_code == 200 and ended.json()["ended_ts"] is not None
    assert not _ctx(c).player_signed_in("Bea")


def test_an_open_board_still_ends_a_guest_pass_without_a_host_key(board):
    from trainer.tests.test_guest_roster import guest
    c, _ = board
    assert guest(c).status_code == 200
    (g,) = c.get("/guest/list").json()["guests"]
    assert c.post("/guest/end", json={"grant_id": g["grant_id"]}).status_code == 200


def test_a_fresh_guest_open_cannot_end_another_members_household_pass(board):
    """POST /guest/open is open to any LAN device and returns a fresh nonce and host key.
    Those keys belong to that new slot, so they must not end a household pass already on the board."""
    c, _ = board
    _resident(c)
    member, _ = _member(c)
    fresh = c.post("/guest/open").json()
    refused = c.post("/guest/end", json={"grant_id": member["grant_id"], "nonce": fresh["nonce"],
                                         "host_key": fresh["host_key"]})
    assert refused.status_code == 403, refused.text
    assert _ctx(c).player_signed_in("Bea")
    live = [g for g in c.get("/guest/list").json()["guests"] if g["grant_id"] == member["grant_id"]]
    assert live and live[0].get("ended_ts") is None


def test_another_grants_slot_key_cannot_end_this_household_pass(board):
    """Each household pass keeps the host key of the slot that confirmed it. Another member's
    real slot key is not that key, so it cannot end this pass."""
    c, _ = board
    _resident(c)
    bea, _ = _member(c, "Bea", seed="member")
    cara, _ = _member(c, "Cara", seed="cara")
    refused = c.post("/guest/end", json={"grant_id": bea["grant_id"], "nonce": cara["nonce"],
                                         "host_key": cara["host_key"]})
    assert refused.status_code == 403, refused.text
    assert _ctx(c).player_signed_in("Bea") and _ctx(c).player_signed_in("Cara")


def test_a_pin_board_refuses_a_fresh_open_key_for_a_household_end(board):
    """On a PIN board a household end without the slot key still needs an admin. A fresh
    /guest/open key is not that slot key, so the PIN gate answers and the pass stays live."""
    c, _ = board
    owner = _resident(c, "Alex")
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": "2580"}).status_code == 200
    o, ch = _open_household(c)
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"],
                                                "event": member_phone(ch, name="Bea")}).status_code == 200
    tok = c.post("/api/admin/v1/unlock", json={"npub": owner, "pin": "2580"}).json()["token"]
    approved = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"]},
                      headers={"X-OCD-Admin": tok})
    assert approved.status_code == 200, approved.text
    gid = approved.json()["grant_id"]
    before = c.get("/api/admin/v1/state").json()
    fresh = c.post("/guest/open").json()
    refused = c.post("/guest/end", json={"grant_id": gid, "nonce": fresh["nonce"],
                                         "host_key": fresh["host_key"]})
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "admin_pin"
    assert _ctx(c).player_signed_in("Bea")
    after = c.get("/api/admin/v1/state").json()
    assert after["owner"] == before["owner"]
    assert after["admins"] == before["admins"]


def test_a_residents_tap_after_two_minutes_still_adds_the_arrival(board):
    """The pass arrived in time; the resident looked up late. Like the host's Add for a guest, the
    tap still works once a pass has arrived (a new code or Not them drops the slot)."""
    c, _ = board
    alex = _resident(c)
    o, ch = _open_household(c)
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": member_phone(ch)})
    _ctx(c).guests._challenge.opened -= 300
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"], "approver": alex})
    assert r.status_code == 200, r.text


def test_a_local_name_is_never_merged_without_the_board_asking(board):
    """The board asks. Someone who moves in under a name
    that already plays here without an ID: the board asks; nothing merges without "Same person"."""
    c, out = board
    alex = _resident(c)
    # a plain local player: a board-made ID nobody backed up, asked the same way
    assert c.post("/roster", json={"player": "Bea"}).status_code == 200
    o, ch = _open_household(c)
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": member_phone(ch)}).json() == {"ok": True}
    p = c.get("/guest/pending").json()
    assert p["state"] == "arrived" and p["collides"] is False and p["local_name"] is True
    tap = {"nonce": o["nonce"], "host_key": o["host_key"], "approver": alex}
    r = c.post("/guest/household/approve", json=tap)
    assert r.status_code == 409 and r.json()["code"] == "local_name"            # not merged by default
    assert _ctx(c).player_state("Bea") == "key" and not _ctx(c).player_is_household("Bea")
    r = c.post("/guest/household/approve", json={**tap, "merge": True})          # "Same person"
    assert r.status_code == 200 and r.json()["display"] == "Bea"
    assert _ctx(c).player_npub("Bea") == _key("member").npub


def test_a_new_name_keeps_the_local_players_games_apart(board):
    c, out = board
    alex = _resident(c)
    assert c.post("/roster", json={"player": "Bea"}).status_code == 200
    o, ch = _open_household(c)
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": member_phone(ch)})
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                                  "approver": alex, "display_name": "Bea H"})
    assert r.status_code == 200 and r.json()["display"] == "Bea H"
    assert _ctx(c).player_signed_in("Bea H") and not _ctx(c).player_is_household("Bea")
    # a merge flag with a new name merges nothing: the new name is not a local player's
    assert _ctx(c).player_npub("Bea") != _key("member").npub


def test_on_a_pin_protected_board_a_residents_tap_approves_no_household_pass(board):
    """Once the owner has a PIN, the tap approves nothing; an admin's PIN does."""
    c, _out = board
    owner = _resident(c, "Alex")
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": "2580"}).status_code == 200
    o, ch = _open_household(c)
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": member_phone(ch, name="Bea")})
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"], "approver": owner})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"
    tok = c.post("/api/admin/v1/unlock", json={"npub": owner, "pin": "2580"}).json()["token"]
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"]},
               headers={"X-OCD-Admin": tok})
    assert r.status_code == 200, r.text


def test_a_non_ascii_host_key_is_refused_not_a_server_error(board):
    """A host key that is not the slot's is refused. A non-ASCII value is still a wrong key,
    so cancel and a household end answer 4xx rather than crashing the compare."""
    c, _ = board
    o = c.post("/guest/open").json()
    cancel = c.post("/guest/cancel", json={"nonce": o["nonce"], "host_key": "é"})
    assert 400 <= cancel.status_code < 500, cancel.text
    assert c.get("/guest/pending").json()["state"] != "none"

    _resident(c)
    member, _ = _member(c)
    # Same character length as the stored key, so the length check does not skip the compare.
    ended = c.post("/guest/end", json={"grant_id": member["grant_id"], "nonce": member["nonce"],
                                       "host_key": "é" * len(member["host_key"])})
    assert 400 <= ended.status_code < 500, ended.text
    assert _ctx(c).player_signed_in("Bea")
