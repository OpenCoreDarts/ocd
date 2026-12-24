"""A board-made ID that never left the board is not locked by a restore.

A plain or daily backup holds no player keys. Restored onto a new card, a board-made ID used to come
back closed, and only "Free this name" helped — splitting the player's stats into "(previous ID)". A
board-made ID that NEVER LEFT the board (its 12 words were never shown, no key backup ever held it,
its key was never removed) has no other owner: on a restore without its key the board makes it a new
board-made ID under the same name and treats it as the same player LOCALLY (`binding_continued`). An ID
that did leave stays closed, as before.

"Never left" is recorded per npub in bindings.json, which is in every plain backup: `kept_here` (made
by the board, every way out watched since) and `left_board` (the words were shown, a key backup took
it, the key was removed). Absent means left: a board-made binding from before the record is closed
after a restore (fail closed).
"""
import json
import os
import tarfile
import time

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of, _show
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"
WORDS = ("abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon "
         "abandon about")


def _app(out):
    return create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                      telemetry_start=False, rig_id=RIG)


def _ctx(c):
    return c.app.state.ctx


def _elog(c):
    try:
        return [json.loads(line) for line in open(_ctx(c).elog_path).read().splitlines()]
    except OSError:
        return []


def _game(s, run, ts, npub=None, player="Carla", metric=40.0):
    norm = identity.normalize_player(player)
    cfg = {"player_npubs": {norm: npub}} if npub else {}
    s.new_game(run, "count_up", cfg, player, RIG, ts)
    ctx = {"thrower_npub": npub} if npub else {}
    for k in range(3):
        s.add_throw(run, 1, k + 1, ts + k, "T20", 20, "triple", 0.0, 100.0, None, "manual", False, False, ctx)
    s.finish_game(run_id=run, ended_ts=ts + 5, metric=metric, metric_kind="higher_better", summary={})


@pytest.fixture
def board(tmp_path):
    return TestClient(_app(tmp_path)), tmp_path


def _restore(c, out, tmp_path_factory, keys=False, dest=None):
    """Export from this board (plain unless `keys`), import on a fresh card, restart it."""
    dest = dest or str(tmp_path_factory.mktemp("bk"))
    assert c.post("/backup", json={"dir": dest, "daily": False}).status_code == 200
    arc = c.post("/backup/export", json={"keys": keys})
    assert arc.status_code == 200, arc.text
    fresh = tmp_path_factory.mktemp("fresh")
    f = TestClient(_app(fresh))
    assert f.post("/backup", json={"dir": dest, "daily": False}).status_code == 200
    r = f.post("/backup/import", json={"name": arc.json()["name"]})
    assert r.status_code == 200, r.text
    return TestClient(_app(fresh)), fresh, r.json()


# ── the record ──────────────────────────────────────────────────────────────────────────────

def test_a_board_made_id_is_recorded_as_never_left(board):
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    b = _ctx(c).bindings
    assert b.never_left(_npub_of(out, "Carla"))


def test_an_id_that_came_from_outside_never_counts_as_never_left(board):
    c, out = board
    assert c.post("/identity/import", json={"player": "Alex", "words": WORDS}).status_code == 200
    assert not _ctx(c).bindings.never_left(_npub_of(out, "Alex"))


def test_showing_the_words_marks_the_id_as_left(board):
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    npub = _npub_of(out, "Carla")
    _show(c, "Carla")
    b = _ctx(c).bindings
    assert not b.never_left(npub) and b.left_board(npub) == "words_shown"


def test_asking_without_showing_leaves_it_never_left(board):
    """The display token alone shows nothing: only the redeemed showing counts."""
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    assert c.post("/identity/backup", json={"player": "Carla"}).status_code == 200
    assert _ctx(c).bindings.never_left(_npub_of(out, "Carla"))


def test_a_key_backup_marks_every_board_made_id_it_holds_as_left_in_its_own_copy(board, tmp_path_factory):
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    c.post("/roster", json={"player": "Cora"})
    carla, cora = _npub_of(out, "Carla"), _npub_of(out, "Cora")
    dest = str(tmp_path_factory.mktemp("bk"))
    c.post("/backup", json={"dir": dest, "daily": False})
    name = c.post("/backup/export", json={"keys": True}).json()["name"]
    b = _ctx(c).bindings
    assert b.left_board(carla) == "key_backup" and b.left_board(cora) == "key_backup"
    with tarfile.open(os.path.join(dest, name)) as t:
        fh = t.extractfile("bindings.json")
        assert fh is not None
        inner = json.load(fh)                                        # the archive itself says so
    assert set(inner["left_board"]) == {carla, cora}


def test_a_plain_backup_marks_nothing(board, tmp_path_factory):
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    dest = str(tmp_path_factory.mktemp("bk"))
    c.post("/backup", json={"dir": dest, "daily": False})
    assert c.post("/backup/export", json={}).status_code == 200
    assert _ctx(c).bindings.never_left(_npub_of(out, "Carla"))


def test_removing_a_board_made_key_marks_it_as_left(board):
    """A deliberate Remove my ID is not a lost card: the name stays closed (fail closed)."""
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    npub = _npub_of(out, "Carla")
    assert c.post("/identity/forget", json={"player": "Carla"}).status_code == 200
    assert _ctx(c).bindings.left_board(npub) == "removed"


def test_the_record_survives_a_reload_and_the_plain_backup_merge(board, tmp_path_factory):
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    c.post("/roster", json={"player": "Cora"})
    carla, cora = _npub_of(out, "Carla"), _npub_of(out, "Cora")
    _show(c, "Cora")
    f, fresh, _ = _restore(c, out, tmp_path_factory)
    raw = json.load(open(os.path.join(str(fresh), "bindings.json")))
    assert carla in raw["kept_here"] and cora in raw["kept_here"]
    assert raw["left_board"][cora]["why"] == "words_shown"


# ── the restore ─────────────────────────────────────────────────────────────────────────────

def test_a_plain_restore_continues_a_never_left_id_under_the_same_name(board, tmp_path_factory):
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    old = _npub_of(out, "Carla")
    _game(StatsStore(str(out)), "c-1", 2000.0, npub=old, metric=90.0)
    f, fresh, info = _restore(c, out, tmp_path_factory)
    ctx = _ctx(f)
    assert ctx.player_state("Carla") == "key"
    new = _npub_of(fresh, "Carla")
    assert new != old and ctx.bindings.npub_of("Carla") == new
    assert ctx.bindings.never_left(new) and ctx.bindings.made_here(new)
    assert identity.load_words(str(fresh), "Carla") is not None      # Back up ID works for the new one
    assert info["ids"]["continued"] == ["Carla"]
    # the same player locally: no "(previous ID)", the old games are Carla's
    assert ctx.previous_ids() == {}
    _game(StatsStore(str(fresh)), "c-2", time.time() + 60, npub=new, metric=50.0)
    sp = f.get("/stats/player", params={"player": "Carla", "mode": "count_up"}).json()
    assert sp["window"]["current"] == 2
    players = {p["player"] for p in f.get("/stats/board").json()["players"]}
    assert players == {"carla"}
    # logged with short hashes only: never a full npub
    ev = [e for e in _elog(f) if e["type"] == "binding_continued"]
    assert len(ev) == 1 and ev[0]["old"] == identity.central_key(old) and ev[0]["new"] == identity.central_key(new)
    assert old not in json.dumps(ev[0]) and new not in json.dumps(ev[0])
    # kept, never deleted: the old npub's record is in bindings.json, retired as continued
    assert ctx.bindings.is_retired("Carla", old)
    assert [r["why"] for r in ctx.bindings.retired() if r["npub"] == old] == ["continued"]


def test_an_id_whose_words_were_shown_stays_closed_after_a_plain_restore(board, tmp_path_factory):
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    _show(c, "Carla")
    f, fresh, info = _restore(c, out, tmp_path_factory)
    assert _ctx(f).player_state("Carla") == "closed" and identity.load(str(fresh), "Carla") is None
    assert info["ids"]["continued"] == []


def test_a_removed_board_made_key_stays_closed_after_a_plain_restore(board, tmp_path_factory):
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    c.post("/identity/forget", json={"player": "Carla"})
    f, _fresh, _ = _restore(c, out, tmp_path_factory)
    assert _ctx(f).player_state("Carla") == "closed"


def test_a_key_backup_restore_brings_the_same_id_back_and_continues_nothing(board, tmp_path_factory):
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    old = _npub_of(out, "Carla")
    f, fresh, info = _restore(c, out, tmp_path_factory, keys=True)
    assert _npub_of(fresh, "Carla") == old and info["ids"]["continued"] == []


def test_a_board_made_binding_from_before_the_record_stays_closed(board, tmp_path_factory):
    """Nothing durable proves such a key's words were never shown (the decision log is in /dev/shm):
    it counts as left."""
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    path = os.path.join(str(out), "bindings.json")
    raw = json.load(open(path))
    raw.pop("kept_here", None)
    raw.pop("left_board", None)
    json.dump(raw, open(path, "w"))
    c2 = TestClient(_app(out))                                      # an older build wrote the file
    assert not _ctx(c2).bindings.never_left(_npub_of(out, "Carla"))
    f, _fresh, _ = _restore(c2, out, tmp_path_factory)
    assert _ctx(f).player_state("Carla") == "closed"


def test_a_newer_key_backup_in_the_folder_keeps_the_names_closed(board, tmp_path_factory, monkeypatch):
    """A key backup written after the plain one may hold the key: restore that one instead. The board
    cannot tell which keys a (locked) key backup holds, so it continues nobody (fail closed)."""
    from trainer import backup
    monkeypatch.setattr(backup, "MANUAL_GAP_S", 0)
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    dest = str(tmp_path_factory.mktemp("bk"))
    c.post("/backup", json={"dir": dest, "daily": False})
    plain = c.post("/backup/export", json={}).json()["name"]
    time.sleep(1.1)                                     # archive names carry the second
    assert c.post("/backup/export", json={"keys": True, "password": "correct horse"}).status_code == 200
    fresh = tmp_path_factory.mktemp("fresh")
    f = TestClient(_app(fresh))
    f.post("/backup", json={"dir": dest, "daily": False})
    r = f.post("/backup/import", json={"name": plain})
    assert r.status_code == 200, r.text
    assert r.json()["ids"]["continued"] == [] and r.json()["ids"]["newer_key_backup"] is True
    assert _ctx(f).player_state("Carla") == "closed"
    assert any(e["type"] == "binding_continue_skipped" for e in _elog(f))


def test_a_renamed_never_left_player_keeps_every_name(board, tmp_path_factory):
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    old = _npub_of(out, "Carla")
    _game(StatsStore(str(out)), "c-1", 2000.0, npub=old)
    assert c.post("/identity/rename", json={"player": "Carla", "new_name": "Carlotta"}).status_code == 200
    f, fresh, info = _restore(c, out, tmp_path_factory)
    ctx = _ctx(f)
    new = _npub_of(fresh, "Carlotta")
    assert info["ids"]["continued"] == ["Carlotta"]
    assert ctx.bindings.npub_of("Carlotta") == new and ctx.bindings.npub_of("Carla") == new
    assert ctx.name_aliases() == {"carla": "carlotta"}
    sp = f.get("/stats/player", params={"player": "Carlotta", "mode": "count_up"}).json()
    assert sp["window"]["current"] == 1


def test_a_continued_name_freed_later_files_both_old_ids_as_previous(board, tmp_path_factory):
    """Continued, then lost for real (removed, words lost) and freed: both of that person's IDs are the
    previous holder's, never the new one's."""
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    old = _npub_of(out, "Carla")
    _game(StatsStore(str(out)), "c-1", 2000.0, npub=old)
    f, fresh, _ = _restore(c, out, tmp_path_factory)
    mid = _npub_of(fresh, "Carla")
    _game(StatsStore(str(fresh)), "c-2", time.time() - 30, npub=mid)
    assert f.post("/identity/forget", json={"player": "Carla"}).status_code == 200
    r = f.post("/identity/free", json={"player": "Carla"})
    assert r.status_code == 200, r.text
    sp = f.get("/stats/player", params={"player": "Carla (previous ID)", "mode": "count_up"}).json()
    assert sp["window"]["current"] == 2


# ── the one-time nudge: back up your players' IDs once ──────────────────────────────────────

def test_the_backup_screen_nudges_once_while_a_board_made_id_never_left(board, tmp_path_factory):
    c, out = board
    assert c.get("/backup").json()["ids_nudge"] is False             # nobody to back up
    c.post("/roster", json={"player": "Carla"})
    assert c.get("/backup").json()["ids_nudge"] is True
    assert c.post("/backup/nudge", json={"answer": "not_now"}).status_code == 200
    assert c.get("/backup").json()["ids_nudge"] is False
    c.post("/roster", json={"player": "Cora"})
    assert c.get("/backup").json()["ids_nudge"] is False             # once per board, not per player


def test_a_key_backup_ends_the_nudge(board, tmp_path_factory):
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    dest = str(tmp_path_factory.mktemp("bk"))
    c.post("/backup", json={"dir": dest, "daily": False})
    c.post("/backup/export", json={"keys": True})
    assert c.get("/backup").json()["ids_nudge"] is False


def test_the_nudge_answer_must_be_known(board):
    c, _ = board
    assert c.post("/backup/nudge", json={"answer": "whatever"}).status_code == 422


# ── a board shaped like the own, through a plain restore ─────────────────────────

def test_a_rig_a_shaped_board_through_a_plain_restore(tmp_path_factory):
    """Every kind of name a real board holds, built through the app, then a daily (plain) backup
    restored onto a new card: only the board-made IDs that never left come back as keys; every other
    ID stays closed, as before."""
    from trainer.tests.test_guest_endpoints import phone
    from trainer.tests.test_household import _key, _member, _resident
    out = tmp_path_factory.mktemp("seat-n1")
    c = TestClient(_app(out))
    s = StatsStore(str(out))
    for n in ("Alex", "Carla", "Cora", "Eve", "Finn"):
        assert c.post("/roster", json={"player": n}).status_code == 200
    npub = {n: _npub_of(out, n) for n in ("Alex", "Carla", "Cora", "Eve", "Finn")}
    _game(s, "alex-1", 2000.0, npub=npub["Alex"], player="Alex", metric=60.0)
    _show(c, "Carla")                                                 # left: words shown
    assert c.post("/identity/rename", json={"player": "Cora", "new_name": "Dorothea"}).status_code == 200
    assert c.post("/identity/forget", json={"player": "Eve"}).status_code == 200      # left: removed
    _game(s, "finn-1", 2100.0, npub=npub["Finn"], player="Finn", metric=30.0)
    c.post("/identity/forget", json={"player": "Finn"})
    owner = _resident(c, "Owner")                                     # the board's own key (how key)
    assert c.post("/identity/free", json={"player": "Finn", "approver": owner}).status_code == 200
    finn2 = _npub_of(out, "Finn")                                     # a new board-made ID, never left
    _member(c, "Bea", approver=owner)                                 # a household member
    o = c.post("/guest/open").json()                                  # a guest, ended
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch, name="Jöhn", parent=_key("v"))})
    g = c.post("/guest/confirm", json={"nonce": o["nonce"], "host_key": o["host_key"]}).json()
    c.post("/guest/end", json={"grant_id": g["grant_id"]})
    _game(s, "gus-1", 1000.0, npub=_key("g1").npub, player="Gus")      # a name two IDs played under
    _game(s, "gus-2", 1100.0, npub=_key("g2").npub, player="Gus")

    f, fresh, info = _restore(c, out, tmp_path_factory)
    ctx = _ctx(f)
    state = {n: ctx.player_state(n) for n in ("Owner", "Alex", "Carla", "Dorothea", "Cora", "Eve", "Finn",
                                              "Bea", "Jöhn", "Gus")}
    assert sorted(info["ids"]["continued"]) == ["Alex", "Dorothea", "Finn"]
    assert state["Alex"] == state["Dorothea"] == state["Finn"] == "key"
    assert state["Owner"] == state["Carla"] == state["Eve"] == state["Jöhn"] == "closed"
    assert state["Cora"] == "closed"            # an old name stays a name, filed under Dorothea
    assert state["Bea"] in ("household", "closed") and not ctx.bindings.made_here(ctx.bindings.npub_of("Bea"))
    assert state["Gus"] == "plain" and ctx.bindings.is_open("Gus")
    assert _npub_of(fresh, "Alex") != npub["Alex"] and _npub_of(fresh, "Finn") != finn2
    # Alex's old games are Alex's; Finn's games before the free stay the previous ID's
    assert f.get("/stats/player", params={"player": "Alex", "mode": "count_up"}).json()["window"]["current"] == 1
    assert f.get("/stats/player", params={"player": "Finn (previous ID)",
                                          "mode": "count_up"}).json()["window"]["current"] == 1
    assert f.get("/backup").json()["ids_nudge"] is True               # the new IDs live only here


# ── a key backup imported after a continuation (or before the plain restore) ──────────────────

def _two_files(c, tmp_path_factory, password=""):
    """A plain backup, then a key backup of the same board, in two folders (the plain one never sees
    the key file beside it). Returns (plain folder, plain name, key folder, key name)."""
    plain_dir, keys_dir = str(tmp_path_factory.mktemp("plain")), str(tmp_path_factory.mktemp("keys"))
    assert c.post("/backup", json={"dir": plain_dir, "daily": False}).status_code == 200
    plain = c.post("/backup/export", json={}).json()["name"]
    assert c.post("/backup", json={"dir": keys_dir, "daily": False}).status_code == 200
    body = {"keys": True, **({"password": password} if password else {})}
    r = c.post("/backup/export", json=body)
    assert r.status_code == 200, r.text
    return plain_dir, plain, keys_dir, r.json()["name"]


def _import(f, folder, name, password=""):
    assert f.post("/backup", json={"dir": folder, "daily": False}).status_code == 200
    r = f.post("/backup/import", json={"name": name, **({"password": password} if password else {})})
    assert r.status_code == 200, r.text
    return r.json()


def _retired_npubs(out):
    d = os.path.join(str(out), "identities", "retired")
    found = {}
    for n in sorted(os.listdir(d)) if os.path.isdir(d) else ():
        if n.endswith(".nsec"):
            ident = identity.load_file(os.path.join(d, n))
            assert ident is not None
            found[ident.npub] = os.stat(os.path.join(d, n)).st_mode & 0o777
    return found


@pytest.mark.parametrize("password", ["", "correct horse"])
def test_an_older_key_backup_after_a_continuation_sets_the_old_key_aside(board, tmp_path_factory, password):
    """The plain file was written before the key backup and restored first: Carla is continued under
    a new ID. Importing the key backup afterwards must not put the OLD key back under her name (the
    binding names the new one): the old key goes to identities/retired/, 0600, kept, and the name
    keeps its newer ID."""
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    old = _npub_of(out, "Carla")
    plain_dir, plain, keys_dir, keys = _two_files(c, tmp_path_factory, password)
    fresh = tmp_path_factory.mktemp("fresh")
    f = TestClient(_app(fresh))
    assert _import(f, plain_dir, plain)["ids"]["continued"] == ["Carla"]
    new = _npub_of(fresh, "Carla")
    assert new != old

    info = _import(f, keys_dir, keys, password)
    ctx = _ctx(f)
    assert _npub_of(fresh, "Carla") == new                       # the key under the name is the new one
    assert ctx.bindings.npub_of("Carla") == new and ctx.player_state("Carla") == "key"
    assert identity.load_words(str(fresh), "Carla") is not None   # the new key's kept words survive
    assert _retired_npubs(fresh) == {old: 0o600}                  # the old key: kept, set aside
    assert info["ids"]["continued"] == []                         # no third ID
    assert info["ids"]["kept_newer"] == ["Carla"]                 # said plainly
    assert info["keys"]["players"] == 0                           # no player's key came back
    ev = [e for e in _elog(f) if e["type"] == "key_set_aside"]
    assert len(ev) == 1 and ev[0]["key"] == identity.central_key(old)
    assert ev[0]["kept"] == identity.central_key(new)
    for text in (json.dumps(ev), json.dumps(info)):
        assert old not in text and new not in text and "nsec1" not in text
    # still the same after a restart
    f2 = TestClient(_app(fresh))
    assert _npub_of(fresh, "Carla") == new and _ctx(f2).player_state("Carla") == "key"
    assert sum(1 for e in _elog(f2) if e["type"] == "binding_continued") == 1


def test_a_renamed_continued_player_keeps_the_new_id_when_the_old_key_backup_comes_in(board, tmp_path_factory):
    """The old key's file is named after the OLD name: the name moved on, the key still goes aside."""
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    old = _npub_of(out, "Carla")
    plain_dir, plain, keys_dir, keys = _two_files(c, tmp_path_factory)
    fresh = tmp_path_factory.mktemp("fresh")
    f = TestClient(_app(fresh))
    _import(f, plain_dir, plain)
    assert f.post("/identity/rename", json={"player": "Carla", "new_name": "Carlotta"}).status_code == 200
    new = _npub_of(fresh, "Carlotta")
    info = _import(f, keys_dir, keys)
    ctx = _ctx(f)
    assert ctx.bindings.npub_of("Carlotta") == new and ctx.bindings.npub_of("Carla") == new
    assert identity.load(str(fresh), "Carla") is None             # nothing back under the old name
    assert _retired_npubs(fresh) == {old: 0o600}
    assert info["ids"]["kept_newer"] == ["Carlotta"]


def test_a_key_backup_still_brings_back_a_key_whose_name_is_still_its_own(board, tmp_path_factory):
    """Only a key whose name now belongs to another ID goes aside: Cora (her words were shown, so she
    stayed closed after the plain restore) comes back with her own key."""
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    c.post("/roster", json={"player": "Cora"})
    _show(c, "Cora")
    cora = _npub_of(out, "Cora")
    plain_dir, plain, keys_dir, keys = _two_files(c, tmp_path_factory)
    fresh = tmp_path_factory.mktemp("fresh")
    f = TestClient(_app(fresh))
    assert _import(f, plain_dir, plain)["ids"]["continued"] == ["Carla"]
    assert _ctx(f).player_state("Cora") == "closed"
    info = _import(f, keys_dir, keys)
    assert _npub_of(fresh, "Cora") == cora and _ctx(f).player_state("Cora") == "key"
    assert info["ids"]["kept_newer"] == ["Carla"] and info["keys"]["players"] == 1


@pytest.mark.parametrize("restart", [False, True])
def test_a_key_backup_imported_first_then_an_older_plain_one_continues_nobody(board, tmp_path_factory, restart):
    """The reverse order: the key backup brings Carla's own key back; the older plain file (written
    when the key had never left) must not make her a new ID."""
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    old = _npub_of(out, "Carla")
    plain_dir, plain, keys_dir, keys = _two_files(c, tmp_path_factory)
    fresh = tmp_path_factory.mktemp("fresh")
    f = TestClient(_app(fresh))
    _import(f, keys_dir, keys)
    assert _npub_of(fresh, "Carla") == old
    if restart:
        f = TestClient(_app(fresh))
    info = _import(f, plain_dir, plain)
    assert info["ids"]["continued"] == []
    assert _npub_of(fresh, "Carla") == old and _ctx(f).bindings.npub_of("Carla") == old
    assert not any(e["type"] == "binding_continued" for e in _elog(f))


def test_a_key_that_came_in_from_a_key_backup_is_recorded_as_left(board, tmp_path_factory):
    """Whatever the file's own records say (an archive edited, or written by another build): a key
    that arrived from a key backup has been off the board, so a later plain restore never continues it."""
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    old = _npub_of(out, "Carla")
    _plain_dir, _plain, keys_dir, keys = _two_files(c, tmp_path_factory)
    path = os.path.join(keys_dir, keys)                      # strip the archive's own "left" record
    work = str(tmp_path_factory.mktemp("edit"))
    with tarfile.open(path) as t:
        t.extractall(work, filter="data")
    raw = json.load(open(os.path.join(work, "bindings.json")))
    raw["left_board"] = {}
    json.dump(raw, open(os.path.join(work, "bindings.json"), "w"))
    with tarfile.open(path + ".new", "w") as t:
        for n in sorted(os.listdir(work)):
            t.add(os.path.join(work, n), arcname=n)
    os.chmod(path + ".new", 0o600)
    os.replace(path + ".new", path)
    fresh = tmp_path_factory.mktemp("fresh")
    f = TestClient(_app(fresh))
    _import(f, keys_dir, keys)
    assert _ctx(f).bindings.left_board(old) == "key_backup"


def test_a_continuation_never_replaces_a_key_that_is_on_the_board(board):
    """continue_never_left asks the key files themselves: an npub whose key is here is never continued,
    even when its name reads closed for another reason."""
    from trainer import board_ids
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    old = _npub_of(out, "Carla")
    ctx = _ctx(c)
    ctx.player_state = lambda name: "closed"                # pretend: the name reads closed
    assert board_ids.continue_never_left(ctx) == []
    assert _npub_of(out, "Carla") == old and ctx.bindings.npub_of("Carla") == old
