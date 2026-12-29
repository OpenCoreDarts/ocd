"""Freeing a closed name, and the same person bringing their own
ID for a name the board made an ID for.

A name in the closed state — bound to an npub, no key here, no live pass — can be freed: the old
binding is retired (kept in bindings.json, never deleted: the old npub's history stays reachable), the
name is free, and a new board-made ID is made for it. Someone who lives here approves (their tap), as
for every other resident action; a board where nobody lives frees it at the board (as a new ID goes on
directly there). The old npub coming back later by any route does NOT get the name back: it is asked
for a new name, and the board says plainly that the old name was given to someone else.

A household arrival under the name of a board-made ID that was never backed up is asked
"the same person?"; "Same person" sets the board-made key aside (never deleted) and the name becomes
the arrival's. The same for that person typing their own 12 words for the name.
"""
import json
import os

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.bindings import Bindings, merge_into
from trainer.tests.test_household import _key, _open_household, member_phone
from trainer.tests.test_one_id_one_name import WORDS, OTHER_WORDS, _app, _confirm, _ctx, _guest_arrives

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


def _npub_of(out, name) -> str:
    ident = identity.load(str(out), name)
    assert ident is not None, name
    return ident.npub


def _words_of(out, name) -> str:
    words = identity.load_words(str(out), name)
    assert words is not None, name
    return words


@pytest.fixture
def board(tmp_path):
    return TestClient(_app(tmp_path)), tmp_path


def _elog(c):
    try:
        return [json.loads(line) for line in open(_ctx(c).elog_path).read().splitlines()]
    except OSError:
        return []


def _closed_homer(c):
    """Alex's key from his words, then removed: the name is closed."""
    npub = c.post("/identity/import", json={"player": "Alex", "words": WORDS}).json()["npub"]
    assert c.post("/identity/forget", json={"player": "Alex"}).status_code == 200
    assert _ctx(c).player_state("Alex") == "closed"
    return npub


# ── Free this name ───────────────────────────────────────────────────────────────────────────

def test_a_closed_name_is_freed_and_gets_a_new_id(board):
    c, out = board
    old = _closed_homer(c)
    r = c.post("/identity/free", json={"player": "Alex"})
    assert r.status_code == 200, r.text
    ctx = _ctx(c)
    new = r.json()["npub"]
    assert new != old and ctx.player_state("Alex") == "key" and _npub_of(out, "Alex") == new
    assert ctx.bindings.made_here(new) and ctx.bindings.npub_of("Alex") == new
    (ret,) = [x for x in ctx.bindings.retired() if x["npub"] == old]
    assert ret["name"] == "alex" and ret["why"] == "freed"
    freed = [e for e in _elog(c) if e["type"] == "identity_name_freed"]
    assert freed and freed[0]["player"] == "alex" and freed[0]["old_npub"] == old
    assert c.post("/game/new", json={"mode": "count_up", "player": "Alex"}).status_code == 200


def test_the_old_binding_is_kept_in_the_file_never_deleted(board):
    c, out = board
    old = _closed_homer(c)
    c.post("/identity/free", json={"player": "Alex"})
    raw = json.load(open(os.path.join(str(out), "bindings.json")))
    assert any(r["npub"] == old and r["name"] == "alex" for r in raw["retired"])


def test_only_a_closed_name_can_be_freed(board):
    c, _ = board
    c.post("/roster", json={"player": "Carla"})                       # a key here
    r = c.post("/identity/free", json={"player": "Carla"})
    assert r.status_code == 409 and r.json()["code"] == "not_closed"
    assert c.post("/identity/free", json={"player": "Nobody"}).status_code == 409


def test_where_someone_lives_a_resident_approves(board):
    c, _ = board
    alex = c.post("/identity/new", json={"player": "Alex"}).json()["npub"]
    _closed_homer_where_someone_lives(c, alex)
    r = c.post("/identity/free", json={"player": "Ned"})
    assert r.status_code == 403 and r.json()["code"] == "not_a_resident"
    r = c.post("/identity/free", json={"player": "Ned", "approver": "npub1" + "x" * 58})
    assert r.status_code == 403
    r = c.post("/identity/free", json={"player": "Ned", "approver": alex})
    assert r.status_code == 200, r.text
    freed = [e for e in _elog(c) if e["type"] == "identity_name_freed"]
    assert freed[-1]["by"] == "alex"


def _closed_homer_where_someone_lives(c, alex):
    parked = c.post("/identity/import", json={"player": "Ned", "words": WORDS})
    assert c.post("/identity/approve", json={"pending_id": parked.json()["pending_id"],
                                             "approver": alex}).status_code == 200
    assert c.post("/identity/forget", json={"player": "Ned"}).status_code == 200


def test_the_old_npub_by_guest_pass_is_not_given_the_name_and_is_told_why(board):
    c, _ = board
    _closed_homer(c)
    c.post("/identity/free", json={"player": "Alex"})
    alex = identity.from_mnemonic(WORDS)
    o = _guest_arrives(c, "Alex", alex)
    p = c.get("/guest/pending").json()
    assert p["collides"] is True and p["bound"] is False and p["given_away"] == "Alex"
    r = _confirm(c, o)
    assert r.status_code == 409 and r.json()["code"] == "name_in_use"
    r = _confirm(c, o, display="Nia")
    assert r.status_code == 200 and r.json()["display"] == "Nia"


def test_the_old_npub_by_its_words_is_not_given_the_name_and_is_told_why(board):
    c, _ = board
    _closed_homer(c)
    c.post("/identity/free", json={"player": "Alex"})
    r = c.post("/identity/import", json={"player": "Alex", "words": WORDS})
    assert r.status_code == 409 and r.json()["code"] == "name_bound"
    assert "given to someone else" in r.json()["detail"] and r.json()["was_name"] == "Alex"
    r = c.post("/identity/import", json={"player": "Alex Senior", "words": WORDS})
    assert r.status_code == 200 and r.json()["player"] == "Alex Senior"


def test_the_old_npub_moving_in_is_not_offered_the_same_person(board):
    """The freed name's new ID is board-made and not backed up yet, but "same person?" is never
    offered to the npub the name was taken from."""
    c, _ = board
    alex = c.post("/identity/new", json={"player": "Alex"}).json()["npub"]
    _closed_homer_where_someone_lives(c, alex)
    assert c.post("/identity/free", json={"player": "Ned", "approver": alex}).status_code == 200
    o, ch = _open_household(c)
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"],
                                         "event": member_phone(ch, "Ned", identity.from_mnemonic(WORDS))})
    p = c.get("/guest/pending").json()
    assert p["collides"] is True and p["local_name"] is False and p["given_away"] == "Ned"
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                                  "approver": alex, "merge": True})
    assert r.status_code == 409 and r.json()["code"] == "name_in_use"


def test_a_restore_of_an_older_backup_never_unretires_a_name(tmp_path):
    cur, inc = str(tmp_path / "cur.json"), str(tmp_path / "inc.json")
    b = Bindings(str(tmp_path))
    old = identity.from_mnemonic(WORDS).npub
    b.bind("Alex", old, "key", ts=1.0)
    json.dump(json.load(open(b.path)), open(inc, "w"))                # the archive: before the free
    b.retire("Alex", "freed", ts=5.0)
    b.bind("Alex", identity.from_mnemonic(OTHER_WORDS).npub, "board", ts=6.0)
    json.dump(json.load(open(b.path)), open(cur, "w"))
    merge_into(inc, cur)
    merged = json.load(open(inc))
    assert merged["names"]["alex"]["npub"] != old and any(r["npub"] == old for r in merged["retired"])
    # even when the board's own new binding is gone, the archive's old one does not come back
    json.dump({**json.load(open(cur)), "names": {}}, open(cur, "w"))
    json.dump({"v": 1, "names": {"alex": {"npub": old, "name": "Alex", "since": 1.0, "how": "key"}}},
              open(inc, "w"))
    merge_into(inc, cur)
    assert "alex" not in json.load(open(inc))["names"]


def test_an_ended_guests_name_can_be_freed_too(tmp_path):
    """A lost phone is exactly the case: the ended pass record stays (never deleted) but no longer
    holds the name, the roster row is a player's again, and the old ID is told the name went."""
    c = TestClient(_app(tmp_path))
    old = _key("visitor9")
    o = _guest_arrives(c, "Jöhn", old)
    g = _confirm(c, o).json()
    c.post("/guest/end", json={"grant_id": g["grant_id"]})
    assert _ctx(c).player_state("Jöhn") == "closed"
    r = c.post("/identity/free", json={"player": "Jöhn"})
    assert r.status_code == 200, r.text
    ctx = _ctx(c)
    assert ctx.player_state("Jöhn") == "key" and r.json()["npub"] != old.npub
    assert not ctx.player_is_guest("Jöhn")
    row = next(x for x in c.get("/roster").json()["players"] if x["name"] == "Jöhn")
    assert not row.get("guest") and not row.get("locked")
    assert ctx.guests.entry(g["grant_id"]) is not None                 # the record stays
    o = _guest_arrives(c, "Jöhn", old)
    p = c.get("/guest/pending").json()
    assert p["collides"] is True and p["given_away"] == "Jöhn"


def test_a_set_aside_members_name_can_be_freed_and_nobody_is_asked_to_scan_for_it(tmp_path):
    from trainer.tests.test_household import _restored_on_a_new_board
    fresh, _, gid = _restored_on_a_new_board(tmp_path)
    assert _ctx(fresh).player_state("Bea") == "closed"
    assert fresh.get("/guest/list").json()["new_board_id"] == 1
    r = fresh.post("/identity/free", json={"player": "Bea"})          # nobody lives here: no tap
    assert r.status_code == 200, r.text
    ctx = _ctx(fresh)
    assert ctx.player_state("Bea") == "key" and ctx.guests.member("Bea") is None
    assert fresh.get("/guest/list").json()["new_board_id"] == 0         # its set-aside pass ended
    assert ctx.guests.entry(gid) is not None                            # kept, flagged ended


def test_an_old_npub_with_an_older_name_keeps_that_one(board):
    c, _ = board
    npub = c.post("/identity/import", json={"player": "Alex", "words": WORDS}).json()["npub"]
    assert c.post("/identity/rename", json={"player": "Alex", "new_name": "Nia"}).status_code == 200
    assert c.post("/identity/forget", json={"player": "Nia"}).status_code == 200
    assert c.post("/identity/free", json={"player": "Nia"}).status_code == 200
    b = _ctx(c).bindings
    assert b.npub_of("Alex") == npub and b.display_of(npub) == "Alex"   # still theirs, still closed
    assert _ctx(c).player_state("Alex") == "closed"


# ── the same person brings their own ID for a board-made one (stays) ─────────────────

def test_a_household_arrival_under_a_board_made_name_is_asked_the_same_person(board):
    c, out = board
    alex = c.post("/identity/new", json={"player": "Alex"}).json()["npub"]
    c.post("/roster", json={"player": "Bea"})                         # a board-made ID, not backed up
    made = _npub_of(out, "Bea")
    o, ch = _open_household(c)
    bea = _key("member")
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"],
                                                "event": member_phone(ch, "Bea", bea)}).status_code == 200
    p = c.get("/guest/pending").json()
    assert p["local_name"] is True and p["collides"] is False
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"], "approver": alex})
    assert r.status_code == 409 and r.json()["code"] == "local_name"   # never merged silently
    r = c.post("/guest/household/approve", json={"nonce": o["nonce"], "host_key": o["host_key"],
                                                  "approver": alex, "merge": True})
    assert r.status_code == 200, r.text
    ctx = _ctx(c)
    assert ctx.player_state("Bea") == "household" and ctx.bindings.npub_of("Bea") == bea.npub
    assert identity.load(str(out), "Bea") is None                      # set aside, not deleted:
    kept = [f for f in os.listdir(os.path.join(str(out), "identities", "retired")) if f.endswith(".nsec")]
    assert len(kept) == 1 and (identity.load_file(os.path.join(str(out), "identities", "retired", kept[0])) or identity.from_mnemonic(WORDS)).npub == made
    assert any(x["npub"] == made and x["why"] == "same_person" for x in ctx.bindings.retired())


def test_a_backed_up_board_made_name_is_an_id_like_any_other(board):
    c, out = board
    alex = c.post("/identity/new", json={"player": "Alex"}).json()["npub"]
    c.post("/roster", json={"player": "Bea"})
    t = c.post("/identity/backup", json={"player": "Bea", "approver": alex}).json()["token"]
    shown = c.post("/identity/backup/show", json={"token": t})
    assert c.post("/identity/backup/done",
                   json={"player": "Bea", "token": t, "screen": shown.json()["screen"]}).status_code == 200
    o, ch = _open_household(c)
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": member_phone(ch, "Bea", _key("member"))})
    p = c.get("/guest/pending").json()
    assert p["collides"] is True and p["local_name"] is False


def test_their_own_words_for_a_board_made_name_take_it(board):
    c, out = board
    c.post("/roster", json={"player": "Alex"})
    made = _npub_of(out, "Alex")
    r = c.post("/identity/import", json={"player": "Alex", "words": WORDS})
    assert r.status_code == 200, r.text
    assert _npub_of(out, "Alex") == identity.from_mnemonic(WORDS).npub
    ctx = _ctx(c)
    assert not ctx.bindings.made_here(identity.from_mnemonic(WORDS).npub)
    assert any(x["npub"] == made and x["why"] == "words" for x in ctx.bindings.retired())


def test_a_guest_under_a_board_made_name_is_asked_the_same_person(board):
    c, _ = board
    c.post("/roster", json={"player": "Jöhn"})
    o = _guest_arrives(c, "Jöhn", _key("visitor7"))
    p = c.get("/guest/pending").json()
    assert p["collides"] is False and p["local_name"] is True
    assert _confirm(c, o).status_code == 409


def test_the_boards_records_never_bind_a_freed_name_back(board):
    """The old npub's darts in stats.db: a recovery (a restore forces one) leaves the freed name alone."""
    from trainer.bindings import recover_from_stats
    c, _ = board
    old = _closed_homer(c)
    ctx = _ctx(c)
    ctx.stats.new_game("r1", "count_up", {}, "alex", "seat-n1", 10.0)
    ctx.stats.add_throw("r1", 1, 1, 10.0, "S20", 20, "single", 0.0, 100.0, None, "manual", False, False,
                        {"thrower_npub": old})
    new = c.post("/identity/free", json={"player": "Alex"}).json()["npub"]
    recover_from_stats(ctx.bindings, ctx.stats, ctx.elog, force=True)
    assert ctx.bindings.npub_of("Alex") == new


def test_on_a_pin_protected_board_free_needs_an_admins_pin(tmp_path):
    """Free this name asks for an admin's PIN; the resident's tap approves nothing."""
    c = TestClient(_app(tmp_path))
    owner = c.post("/identity/new", json={"player": "tester"}).json()["npub"]
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": "2580"}).status_code == 200
    tok = {"X-OCD-Admin": c.post("/api/admin/v1/unlock", json={"npub": owner, "pin": "2580"}).json()["token"]}
    assert c.post("/identity/import", json={"player": "Bob", "words": WORDS}, headers=tok).status_code == 200
    tok = {"X-OCD-Admin": c.post("/api/admin/v1/unlock", json={"npub": owner, "pin": "2580"}).json()["token"]}
    assert c.post("/identity/forget", json={"player": "Bob"}, headers=tok).status_code == 200
    r = c.post("/identity/free", json={"player": "Bob", "approver": owner})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin"
    assert c.post("/identity/free", json={"player": "Bob"}, headers=tok).status_code == 200
