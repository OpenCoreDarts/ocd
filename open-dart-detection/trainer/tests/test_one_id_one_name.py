"""One Player ID = one name, bound both ways. Switching from a key on another board to a guest pass
uses the same binding.

  1. "Remove my ID" deletes only the secret key: the name stays bound to the npub (a tombstone).
  2. A bound name is reserved for its npub; that npub arriving again by any route gets its name.
  3. A bound name with no live proof (removed key, ended guest, ended or set-aside household pass) is
     ONE closed state: it cannot be played without the phone, and it is not a resident.
"""
import json
import time

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.tests.test_guest_endpoints import phone
from trainer.tests.test_guest_roster import _Sub
from trainer.tests.test_household import _key, _member, _open_household, member_phone
from trainer.tests.test_identity import other_words, published_phrase
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"
WORDS = published_phrase()
OTHER_WORDS = other_words()


def _app(tmp_path, sub=None):
    return create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub or _Sub(),
                      telemetry_start=False, rig_id=RIG)


@pytest.fixture
def board(tmp_path):
    return TestClient(_app(tmp_path)), tmp_path


def _ctx(c):
    return c.app.state.ctx


def _homer(c):
    """Alex's key on the board from the 12 words (the first ID goes on directly), then removed."""
    r = c.post("/identity/import", json={"player": "Alex", "words": WORDS})
    assert r.status_code == 200, r.text
    npub = r.json()["npub"]
    assert c.post("/identity/forget", json={"player": "Alex"}).status_code == 200
    return npub


def _guest_arrives(c, name, parent, hours=3):
    o = c.post("/guest/open").json()
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    r = c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch, name=name, parent=parent,
                                                                                    hours=hours)})
    assert r.status_code == 200, r.text
    return o


def _confirm(c, o, display=None):
    body = {"nonce": o["nonce"], "host_key": o["host_key"]}
    if display:
        body["display_name"] = display
    return c.post("/guest/confirm", json=body)


# ── 1. the tombstone ────────────────────────────────────────────────────────────────────────

def test_remove_my_id_deletes_the_key_and_keeps_the_name_bound(board):
    c, out = board
    npub = _homer(c)
    assert identity.load(str(out), "Alex") is None                     # the secret is gone
    assert _ctx(c).bindings.npub_of("alex") == npub                    # the binding stays
    saved = json.loads((out / "bindings.json").read_text())
    assert saved["names"]["alex"]["npub"] == npub and "nsec1" not in json.dumps(saved)
    s = c.get("/identity/status", params={"player": "Alex"}).json()
    assert s["claimed"] is False and s["closed"] is True and s["locked"] is True and s["npub"] == npub


def test_the_bindings_are_in_the_plain_backup_and_come_back(tmp_path):
    from trainer import backup
    old = tmp_path / "old"
    old.mkdir()
    c = TestClient(_app(old))
    npub = _homer(c)
    dest = tmp_path / "bk"
    dest.mkdir()
    res = backup.export_archive(str(old), str(dest))
    import tarfile
    with tarfile.open(dest / res["name"]) as tf:
        assert "bindings.json" in tf.getnames()
        fh = tf.extractfile("bindings.json")
        assert fh is not None and "nsec1" not in fh.read().decode()
    new = tmp_path / "new"
    new.mkdir()
    fresh = TestClient(_app(new))
    fresh.post("/backup", json={"dir": str(dest), "daily": False})
    assert fresh.post("/backup/import", json={"name": res["name"]}).status_code == 200
    assert _ctx(fresh).bindings.npub_of("alex") == npub


def test_restoring_an_older_backup_never_unbinds_a_name(tmp_path):
    """A backup written before a name was bound must not free that name again."""
    from trainer import backup
    c = TestClient(_app(tmp_path))
    c.post("/roster", json={"player": "Carla"})
    dest = tmp_path / "bk"
    dest.mkdir()
    res = backup.export_archive(str(tmp_path), str(dest))          # no bindings yet
    npub = _homer(c)
    c.post("/backup", json={"dir": str(dest), "daily": False})
    assert c.post("/backup/import", json={"name": res["name"]}).status_code == 200
    assert _ctx(c).bindings.npub_of("alex") == npub


# ── 2. one name per npub, and the name is reserved ─────────────────────────────────────────

def test_a_removed_key_comes_back_by_a_guest_pass_under_its_own_name(board):
    """The delayed switch: the same npub later, by a guest pass, is the same person — its bound
    name, whatever the phone signed and whatever the host typed."""
    c, _ = board
    npub = _homer(c)
    o = _guest_arrives(c, "Max", identity.from_mnemonic(WORDS))
    p = c.get("/guest/pending").json()
    assert p["name"] == "Alex" and p["collides"] is False
    r = _confirm(c, o, display="Somebody Else")
    assert r.status_code == 200, r.text
    assert r.json()["display"] == "Alex" and r.json()["name"] == "Max"     # the signed name stays as signed
    assert _ctx(c).player_npub("Alex") == npub and _ctx(c).player_state("Alex") == "guest"


def test_a_bound_name_is_not_given_to_another_id(board):
    c, _ = board
    _homer(c)
    o = _guest_arrives(c, "Alex", _key("stranger"))
    assert c.get("/guest/pending").json()["collides"] is True
    r = _confirm(c, o)
    assert r.status_code == 409 and r.json()["code"] == "name_in_use"


def test_a_plain_player_cannot_take_a_bound_name(board):
    c, _ = board
    _homer(c)
    r = c.post("/roster", json={"player": "alex"})
    assert r.status_code == 409 and r.json()["code"] == "name_bound"


def test_one_npub_never_sits_under_two_names(board):
    """A guest "tester" whose npub then moves in as "alex" keeps that guest name, never a second one."""
    c, _ = board
    c.post("/identity/new", json={"player": "Alex"})                   # a resident to tap
    bea = _key("member")
    o = _guest_arrives(c, "tester", bea)
    assert _confirm(c, o).status_code == 200
    g = next(g for g in c.get("/guest/list").json()["guests"] if g["display"] == "tester")
    c.post("/guest/end", json={"grant_id": g["grant_id"]})
    m, _ = _member(c, "alex", seed="member")
    assert m["display"] == "tester"
    assert _ctx(c).bindings.names_of(bea.npub) == ["tester"]


def test_a_live_pass_of_the_same_npub_is_not_taken_twice(board):
    c, _ = board
    o = _guest_arrives(c, "tester", _key("visitor2"))
    assert _confirm(c, o).status_code == 200
    o2 = _guest_arrives(c, "tester", _key("visitor2"))
    r = _confirm(c, o2)
    assert r.status_code == 409 and r.json()["code"] == "already_here"


def test_the_words_of_a_known_npub_go_under_its_bound_name(board):
    c, out = board
    npub = _homer(c)
    r = c.post("/identity/import", json={"player": "Someone", "words": WORDS})
    assert r.status_code == 200, r.text
    assert r.json()["npub"] == npub and r.json()["player"] == "Alex"
    held = identity.load(str(out), "Alex")
    assert held is not None and held.npub == npub and identity.load(str(out), "Someone") is None


def test_words_of_another_id_for_a_bound_name_are_refused(board):
    c, _ = board
    _homer(c)
    r = c.post("/identity/import", json={"player": "Alex", "words": OTHER_WORDS})
    assert r.status_code == 409 and r.json()["code"] == "name_bound"


def test_a_new_id_for_a_bound_name_is_refused(board):
    c, _ = board
    _homer(c)
    r = c.post("/identity/new", json={"player": "Alex"})
    assert r.status_code == 409 and r.json()["code"] == "name_bound"


def test_a_bound_name_is_given_back_before_the_same_person_question(board):
    """A known npub gets its bound name before "same person?" is asked: a removed
    key's owner moving in under their old name with games is not asked."""
    c, out = board
    ned = identity.from_mnemonic(WORDS)
    assert c.post("/identity/import", json={"player": "Ned", "words": WORDS}).status_code == 200
    parked = c.post("/identity/new", json={"player": "Alex"})
    assert parked.status_code == 409
    assert c.post("/identity/approve", json={"pending_id": parked.json()["pending_id"],
                                             "approver": ned.npub}).status_code == 200
    assert c.post("/identity/forget", json={"player": "Ned"}).status_code == 200
    o, ch = _open_household(c)
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"],
                                                "event": member_phone(ch, "Nia", ned)}).status_code == 200
    p = c.get("/guest/pending").json()
    assert p["name"] == "Ned" and p["local_name"] is False and p["collides"] is False
    alex = next(x for x in p["residents"] if x["npub"] != ned.npub)["npub"]
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"], "approver": alex})
    assert r.status_code == 200, r.text
    assert r.json()["display"] == "Ned" and _ctx(c).player_state("Ned") == "household"


# ── 3. one closed state ────────────────────────────────────────────────────────────────────

def test_a_removed_keys_name_cannot_start_a_game(board):
    c, _ = board
    _homer(c)
    assert _ctx(c).player_state("Alex") == "closed"
    r = c.post("/game/new", json={"mode": "count_up", "player": "Alex"})
    assert r.status_code == 409 and r.json()["code"] == "needs_id"
    row = next(r for r in c.get("/roster").json()["players"] if r["name"] == "Alex")
    assert row["locked"] is True and row["closed"] is True and "npub" not in row


def test_a_removed_member_is_closed_not_a_plain_player(board):
    """An ended household pass is the closed state — locked, not a resident."""
    c, _ = board
    alex = c.post("/identity/new", json={"player": "Alex"}).json()["npub"]
    m, _ = _member(c)
    assert c.post("/guest/end", json={"grant_id": m["grant_id"], "nonce": m["nonce"],
                                      "host_key": m["host_key"]}).status_code == 200
    assert _ctx(c).player_state("Bea") == "closed"
    assert not _ctx(c).player_signed_in("Bea") and [r["npub"] for r in _ctx(c).residents()] == [alex]
    row = next(r for r in c.get("/roster").json()["players"] if r["name"] == "Bea")
    assert row["locked"] is True and row["closed"] is True
    r = c.post("/game/new", json={"mode": "count_up", "player": "Bea"})
    assert r.status_code == 409


def test_an_ended_guest_is_closed_too(board):
    c, _ = board
    o = _guest_arrives(c, "Jöhn", _key("visitor3"))
    g = _confirm(c, o).json()
    c.post("/guest/end", json={"grant_id": g["grant_id"]})
    assert _ctx(c).player_state("Jöhn") == "closed"
    r = c.post("/game/new", json={"mode": "count_up", "player": "Jöhn"})
    assert r.status_code == 409 and r.json()["code"] == "guest_pass_ended"


def test_a_set_aside_member_is_closed_until_they_scan(tmp_path):
    from trainer.tests.test_household import _restored_on_a_new_board
    fresh, _, _ = _restored_on_a_new_board(tmp_path)
    assert _ctx(fresh).player_state("Bea") == "closed"
    assert fresh.post("/game/new", json={"mode": "count_up", "player": "Bea"}).status_code == 409


def test_a_plain_player_stays_plain(board):
    """A plain player stays plain; a seat placeholder does too."""
    c, _ = board
    c.post("/roster", json={"player": "Player 1"})
    assert _ctx(c).player_state("Player 1") == "plain"
    assert c.post("/game/new", json={"mode": "count_up", "player": "Player 1"}).status_code == 200


def test_the_board_rebuilds_bindings_from_its_own_records_at_start(tmp_path):
    """A board updated to this release: its key files and passes become bindings at the first start."""
    c = TestClient(_app(tmp_path))
    npub = c.post("/identity/new", json={"player": "Alex"}).json()["npub"]
    o = _guest_arrives(c, "Jöhn", _key("visitor4"))
    _confirm(c, o)
    (tmp_path / "bindings.json").unlink()
    again = TestClient(_app(tmp_path))
    b = _ctx(again).bindings
    assert b.npub_of("alex") == npub and b.npub_of("jöhn") == _key("visitor4").npub
    del again
    assert time.time()
