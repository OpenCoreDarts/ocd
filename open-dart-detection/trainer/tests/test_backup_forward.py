"""Backups from a newer trainer restore here.

Unknown archive members are skipped and never written. A household record keeps keys this
version does not know. A household pass whose content is a consent line restores as an ordinary
household pass; any other content is left out of that one record. A bad signature is still a
refused import.
"""
import hashlib
import inspect
import io
import json
import os
import shutil
import sqlite3
import tarfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from trainer import backup, guest_pass as gp, identity
from trainer.backup import BackupError
from trainer.guest import GuestStore
from trainer.stats.store import StatsStore

SECRET_KEY = b"RIGKEY-SECRET-M1"
SECRET_ADMIN = b'{"role":"ADMINS-SECRET"}'
SECRET_RES = b'{"who":"RESIDENT-SECRET"}'
SECRET_SK = "ff" * 32
RIG = "seat-n1"
PASSWORD = "darts at the pub"
TOKEN = b"rig_OLDBOARDTOKEN123"
GRANT_A = "aa" * 16
GRANT_B = "bb" * 16
GRANT_C = "cc" * 16
GRANT_D = "dd" * 16
CONSENT = "ocd-consent:v1:" + "ab" * 32

needs_crypto = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


def _games(stats):
    return [g["run_id"] for g in stats.games()]


def _db_bytes(tmp_path, run="A"):
    src = tmp_path / ("src-" + run)
    src.mkdir(exist_ok=True)
    store = StatsStore(str(src))
    try:
        store.new_game(run, "501", {}, "ada", RIG, 1.0)
    finally:
        store.close()
    return (src / "stats.db").read_bytes()


def _newer_db(tmp_path) -> bytes:
    """A games database a newer trainer would write: one extra table, one extra column on
    games and on throws, and a higher user_version. Closed and checkpointed, so the bytes
    are the whole database."""
    src = tmp_path / "src-newer"
    src.mkdir()
    store = StatsStore(str(src))
    try:
        store.new_game("A", "501", {}, "ada", RIG, 1.0)
        store.add_throw("A", 0, 0, 1.0, "T20", 20, "triple", 0.0, 0.0, None,
                        "manual", False, False, {})
    finally:
        store.close()
    con = sqlite3.connect(src / "stats.db")
    try:
        # signed_events is a real table now. This stand-in is a table the board does
        # not know, which is what the import must keep.
        con.execute(
            "CREATE TABLE m1_future (id TEXT PRIMARY KEY, kind INTEGER, rules TEXT, json TEXT)")
        con.execute("INSERT INTO m1_future VALUES ('e1', 1701, 'ocd-rules-1', '{}')")
        con.execute("ALTER TABLE games ADD COLUMN m1_signed_id TEXT")
        con.execute("ALTER TABLE throws ADD COLUMN m1_token TEXT")
        con.execute("UPDATE games SET m1_signed_id='e1'")
        con.execute("UPDATE throws SET m1_token='T20'")
        con.execute("PRAGMA user_version = 99")
        con.commit()
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()
    return (src / "stats.db").read_bytes()


def _kept_newer(path):
    """The newer table, the extra column values on run A, and the throw this board added after."""
    con = sqlite3.connect(path)
    try:
        rows = con.execute("SELECT id, kind, rules, json FROM m1_future").fetchall()
        signed = con.execute("SELECT m1_signed_id FROM games WHERE run_id='A'").fetchone()
        token = con.execute("SELECT m1_token FROM throws WHERE run_id='A'").fetchone()
        played = con.execute("SELECT score FROM throws WHERE run_id='B'").fetchone()
        version = con.execute("PRAGMA user_version").fetchone()
    finally:
        con.close()
    assert rows == [("e1", 1701, "ocd-rules-1", "{}")]
    assert signed is not None
    assert signed[0] == "e1"
    assert token is not None
    assert token[0] == "T20"
    assert played is not None
    assert played[0] == "S20"
    assert version is not None
    assert version[0] == 99


def _manifest(**extra) -> bytes:
    doc = {"created_ts": "2026-12-13T12:00:00Z", "games": 1, "throws": 0, "version": 1}
    doc.update(extra)
    return json.dumps(doc).encode()


def _add(tar, kind, name, data=b""):
    if kind == "file":
        raw = data if isinstance(data, bytes) else str(data).encode()
        info = tarfile.TarInfo(name)
        info.size = len(raw)
        tar.addfile(info, io.BytesIO(raw))
        return
    if kind == "dir":
        info = tarfile.TarInfo(name if str(name).endswith("/") else str(name) + "/")
        info.type = tarfile.DIRTYPE
        tar.addfile(info)
        return
    if kind == "symlink":
        info = tarfile.TarInfo(name)
        info.type = tarfile.SYMTYPE
        info.linkname = data if isinstance(data, str) else data.decode()
        tar.addfile(info)
        return
    if kind == "fifo":
        info = tarfile.TarInfo(name)
        info.type = tarfile.FIFOTYPE
        tar.addfile(info)
        return
    raise AssertionError(kind)


def _write_tar(path, members):
    with tarfile.open(path, "w:") as tar:
        for item in members:
            _add(tar, *item)


def _sealed(members, password=PASSWORD) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:") as tar:
        for item in members:
            _add(tar, *item)
    return backup.seal(buf.getvalue(), password)


def _tar_name(n, keys=False):
    return "trainer-backup-20261213-%06d%s" % (n, "-keys.tar" if keys else ".tar")


def _m1_extras():
    """Files and a directory a newer trainer writes and this one has never seen.

    keys/future.nsec is an invented keys/ member, so this still proves an unknown one is
    skipped. The board's own rig key is keys/rig.nsec and is not in this list.
    """
    return [
        ("file", "admins.json", SECRET_ADMIN),
        ("file", "keys/future.nsec", SECRET_KEY),
        ("file", "residents/" + "ab" * 16 + ".json", SECRET_RES),
        ("dir", "newer"),
        ("file", "newer/readme.txt", b"NEWER-DIR-SECRET"),
    ]


_rmtree = shutil.rmtree          # the real one: _keep_tmp switches it off for the import's folders


def _keep_tmp(monkeypatch):
    made = []
    real = backup.tempfile.mkdtemp

    def wrapped(*args, **kwargs):
        path = real(*args, **kwargs)
        made.append(path)
        return path

    monkeypatch.setattr(backup.tempfile, "mkdtemp", wrapped)
    real_rm = backup.shutil.rmtree

    def quiet(path, *args, **kwargs):
        if str(path) in made:
            return
        real_rm(path, *args, **kwargs)

    monkeypatch.setattr(backup.shutil, "rmtree", quiet)
    return made


def _drop(kept):
    """The patch above keeps import temps alive for the disk check. This removes them for real."""
    for d in kept:
        _rmtree(d, ignore_errors=True)


def _hits(root, needle: bytes):
    found = []
    if not root or not os.path.isdir(root):
        return found
    for dirpath, _dirs, names in os.walk(root):
        for fn in names:
            path = os.path.join(dirpath, fn)
            if path.endswith(".tar") or os.path.islink(path):
                continue
            try:
                blob = open(path, "rb").read()
            except OSError:
                continue
            if needle in blob:
                found.append(path)
    return found


def _absent(roots):
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        assert _hits(root, SECRET_KEY) == []
        assert _hits(root, SECRET_ADMIN) == []
        assert _hits(root, SECRET_RES) == []
        assert _hits(root, b"NEWER-DIR-SECRET") == []
        assert not os.path.exists(os.path.join(root, "admins.json"))
        assert not os.path.exists(os.path.join(root, "residents"))
        assert not os.path.exists(os.path.join(root, "keys", "future.nsec"))
        assert not os.path.exists(os.path.join(root, "newer"))
        assert not os.path.lexists(os.path.join(root, "newer"))


@pytest.fixture
def board(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    store.new_game("B", "501", {}, "bea", RIG, 2.0)
    try:
        yield out, dest, store
    finally:
        store.close()


def _import(out, dest, store, name, **kw):
    return backup.import_archive(str(out), str(dest), name, store, rig_id=RIG, **kw)


def test_an_unknown_member_is_skipped_and_never_written(tmp_path, board, monkeypatch):
    """Moved from test_backup.py: identities/a.nsec beside a real games database, plus the
    M1 members (admins, an unknown keys/ file, a resident file, an unknown directory)."""
    out, dest, store = board
    kept = _keep_tmp(monkeypatch)
    path = dest / _tar_name(1)
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path)),
        ("file", "manifest.json", _manifest()),
        ("file", "identities/a.nsec", b"SECRET"),
        *_m1_extras(),
    ])
    try:
        got = _import(out, dest, store, path.name)
    finally:
        for d in kept:
            backup.shutil.rmtree(d, ignore_errors=True)
    assert _games(store) == ["A"]
    assert "left_out" in got
    assert got["left_out"]["members"] == 5          # files only; the directory is not counted
    assert got["left_out"]["keys"] is True
    assert got["left_out"]["household"] == 0
    assert "identities/a.nsec" in got["left_out"]["names"]
    assert "keys/future.nsec" in got["left_out"]["names"]
    assert "admins.json" in got["left_out"]["names"]
    assert "newer/" in got["left_out"]["names"]
    # a file inside the unknown directory is its own skipped member, named in full
    assert "newer/readme.txt" in got["left_out"]["names"]
    assert any(n.startswith("residents/") for n in got["left_out"]["names"])
    _absent([str(out)] + kept)
    _drop(kept)
    assert not (out / "identities" / "a.nsec").exists()
    assert b"SECRET" not in b"".join(
        p.read_bytes() for p in out.rglob("*") if p.is_file() and not p.name.endswith(".tar"))


def test_a_newline_in_a_skipped_name_is_not_in_the_report(tmp_path, board):
    out, dest, store = board
    path = dest / _tar_name(2)
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path)),
        ("file", "manifest.json", _manifest()),
        ("file", "a\nb.json", b"x"),
    ])
    got = _import(out, dest, store, path.name)
    raw = json.dumps(got["left_out"])
    assert "\n" not in raw
    assert "a?b.json" in got["left_out"]["names"]


def test_skipped_names_are_capped(tmp_path, board, monkeypatch):
    monkeypatch.setattr(backup, "_SKIP_NAMES", 2)
    out, dest, store = board
    path = dest / _tar_name(3)
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path)),
        ("file", "manifest.json", _manifest()),
        ("file", "one.json", b"1"),
        ("file", "two.json", b"2"),
        ("file", "three.json", b"3"),
    ])
    got = _import(out, dest, store, path.name)
    assert got["left_out"]["members"] == 3
    assert len(got["left_out"]["names"]) == 2


def test_a_repeated_unknown_member_is_skipped_and_a_repeated_known_one_is_refused(tmp_path, board):
    out, dest, store = board
    db = _db_bytes(tmp_path)
    skipped = dest / _tar_name(4)
    _write_tar(skipped, [
        ("file", "stats.db", db),
        ("file", "manifest.json", _manifest()),
        ("file", "admins.json", b"1"),
        ("file", "admins.json", b"2"),
    ])
    got = _import(out, dest, store, skipped.name)
    assert got["left_out"]["members"] == 2
    assert got["left_out"]["names"].count("admins.json") == 1
    store.new_game("C", "501", {}, "cid", RIG, 3.0)
    repeated = dest / _tar_name(5)
    _write_tar(repeated, [
        ("file", "stats.db", db),
        ("file", "stats.db", db),
        ("file", "manifest.json", _manifest()),
    ])
    with pytest.raises(BackupError, match="repeats"):
        _import(out, dest, store, repeated.name)
    # the first import replaced the board's game B with the archive's game A
    assert _games(store) == ["A", "C"]


def test_a_tar_over_the_member_cap_stops_after_about_cap_headers(tmp_path, board, monkeypatch):
    monkeypatch.setattr(backup, "_MAX_MEMBERS", 3)
    out, dest, store = board
    path = dest / _tar_name(7)
    members = [("file", "stats.db", _db_bytes(tmp_path)),
               ("file", "manifest.json", _manifest())]
    members.extend(("file", "extra-%d" % i, b"x") for i in range(8))
    _write_tar(path, members)
    calls = {"n": 0}
    real_next = tarfile.TarFile.next

    def counted(self):
        calls["n"] += 1
        return real_next(self)

    monkeypatch.setattr(tarfile.TarFile, "next", counted)
    with pytest.raises(BackupError, match="too many"):
        _import(out, dest, store, path.name)
    assert calls["n"] <= 6
    assert _games(store) == ["B"]


def test_a_manifest_search_in_a_tar_over_the_cap_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "_MAX_MEMBERS", 3)
    path = tmp_path / "many.tar"
    members = [("file", "stats.db", _db_bytes(tmp_path)),
               ("file", "manifest.json", _manifest())]
    members.extend(("file", "extra-%d" % i, b"x") for i in range(8))
    _write_tar(path, members)
    with pytest.raises(BackupError, match="too many"):
        backup._read_manifest(str(path))


def test_unknown_members_still_count_toward_the_member_cap(tmp_path, board, monkeypatch):
    monkeypatch.setattr(backup, "_MAX_MEMBERS", 2)
    out, dest, store = board
    path = dest / _tar_name(6)
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path)),
        ("file", "manifest.json", _manifest()),
        ("file", "admins.json", b"1"),
    ])
    with pytest.raises(BackupError, match="too many"):
        _import(out, dest, store, path.name)
    assert _games(store) == ["B"]


def test_an_unknown_member_that_is_a_link_or_a_special_file_or_dotdot_is_still_fatal(tmp_path, board):
    out, dest, store = board
    db = _db_bytes(tmp_path)
    man = _manifest()
    cases = [
        ([("file", "stats.db", db), ("file", "manifest.json", man),
          ("symlink", "residents/link", "/etc/passwd")], "link"),
        ([("file", "stats.db", db), ("file", "manifest.json", man),
          ("fifo", "future.bin")], "link"),
        ([("file", "stats.db", db), ("file", "manifest.json", man),
          ("file", "residents/../../x", b"nope")], "not allowed"),
        ([("file", "stats.db", db), ("file", "manifest.json", man),
          ("file", "/tmp/admins.json", b"nope")], "absolute"),
    ]
    for i, (members, why) in enumerate(cases):
        path = dest / _tar_name(20 + i)
        _write_tar(path, members)
        with pytest.raises(BackupError, match=why):
            _import(out, dest, store, path.name)
        assert _games(store) == ["B"]
        assert not (out / "residents").exists()


def test_a_household_shaped_member_over_the_size_cap_is_still_fatal(tmp_path, board):
    out, dest, store = board
    path = dest / _tar_name(7)
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path)),
        ("file", "manifest.json", _manifest()),
        ("file", "household/%s.json" % GRANT_A, b"{" + b"x" * (backup._HOUSEHOLD_MAX + 8)),
    ])
    with pytest.raises(BackupError, match="too large"):
        _import(out, dest, store, path.name)
    assert _games(store) == ["B"]


def test_a_known_non_key_inside_the_locked_part_is_still_fatal(tmp_path, board):
    out, dest, store = board
    path = dest / _tar_name(8, keys=True)
    blob = _sealed([
        ("file", "keys/central-token", TOKEN),
        ("file", "stats.db", b"not-a-key"),
    ])
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path)),
        ("file", "manifest.json", _manifest(rig_id=RIG, keys="sealed")),
        ("file", "keys.enc", blob),
    ])
    with pytest.raises(BackupError, match="hold something else"):
        _import(out, dest, store, path.name, password=PASSWORD)
    assert _games(store) == ["B"]
    assert not (out / ".central-token").exists()


def test_locked_and_open_keys_together_are_still_refused(tmp_path, board):
    out, dest, store = board
    path = dest / _tar_name(9, keys=True)
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path)),
        ("file", "manifest.json", _manifest(rig_id=RIG, keys="sealed")),
        ("file", "keys/central-token", TOKEN),
        ("file", "keys.enc", _sealed([("file", "keys/central-token", TOKEN)])),
    ])
    with pytest.raises(BackupError, match="both locked and open"):
        _import(out, dest, store, path.name, password=PASSWORD)
    assert _games(store) == ["B"]


def test_a_link_inside_the_locked_part_refuses_the_import(tmp_path, board, monkeypatch):
    """Unknown files inside the locked part are not why this import stops: the link is."""
    out, dest, store = board
    kept = _keep_tmp(monkeypatch)
    path = dest / _tar_name(10, keys=True)
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path)),
        ("file", "manifest.json", _manifest(rig_id=RIG, keys="sealed", key_files=1)),
        ("file", "keys.enc", _sealed([
            ("file", "keys/central-token", TOKEN),
            ("file", "keys/future.nsec", SECRET_KEY),
            ("file", "admins.json", SECRET_ADMIN),
            ("dir", "newer"),
            ("symlink", "keys/escape", "/etc/passwd"),
        ])),
    ])
    try:
        with pytest.raises(BackupError, match="link"):
            _import(out, dest, store, path.name, password=PASSWORD)
    finally:
        for d in kept:
            backup.shutil.rmtree(d, ignore_errors=True)
    assert _games(store) == ["B"]
    assert not (out / ".central-token").exists()
    _drop(kept)


def test_an_unknown_file_inside_the_locked_part_is_not_on_disk(tmp_path, board, monkeypatch):
    out, dest, store = board
    kept = _keep_tmp(monkeypatch)
    path = dest / _tar_name(11, keys=True)
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path)),
        ("file", "manifest.json", _manifest(rig_id=RIG, keys="sealed", key_files=1)),
        ("file", "keys.enc", _sealed([
            ("file", "keys/central-token", TOKEN),
            ("file", "keys/future.nsec", SECRET_KEY),
            ("file", "admins.json", SECRET_ADMIN),
            ("dir", "newer"),
        ])),
        *_m1_extras(),
    ])
    try:
        got = _import(out, dest, store, path.name, password=PASSWORD)
    finally:
        for d in kept:
            backup.shutil.rmtree(d, ignore_errors=True)
    assert (out / ".central-token").read_bytes() == TOKEN
    assert got["left_out"]["keys"] is True
    # inner keys/future.nsec and admins.json, plus the four unknown files beside the locked part
    assert got["left_out"]["members"] == 6
    assert "keys/future.nsec" in got["left_out"]["names"]
    assert "admins.json" in got["left_out"]["names"]
    skipped = got["left_out"]["names"]
    assert not any(name in got["replaced"] for name in skipped)
    assert got["replaced"] == ["stats.db"]
    restored = json.dumps(got["keys"])
    assert not any(name in restored for name in skipped)
    assert got["keys"]["board_key"] is True and got["keys"]["players"] == 0
    _absent([str(out)] + kept)
    _drop(kept)


def test_a_damaged_known_member_is_still_refused(tmp_path, board):
    out, dest, store = board
    db = _db_bytes(tmp_path)
    man = _manifest(rig_id=RIG, keys="plain")
    cases = [
        ([("file", "stats.db", db), ("file", "manifest.json", man),
          ("file", "keys/central-token", b"two words")], "board key"),
        ([("file", "stats.db", db), ("file", "manifest.json", man),
          ("file", "keys/board_pair.json", b"[1]")], "pairing"),
        ([("file", "stats.db", db), ("file", "manifest.json", man),
          ("file", "keys/identities/ada.nsec", b"SECRET WORDS")], "player key"),
        ([("file", "stats.db", b"nope"), ("file", "manifest.json", man)], "damaged or not a database"),
        ([("file", "stats.db", db), ("file", "manifest.json", man),
          ("file", "players.json", b"{")], "not JSON"),
    ]
    for i, (members, why) in enumerate(cases):
        path = dest / _tar_name(40 + i, keys=True)
        _write_tar(path, members)
        store.new_game("K%d" % i, "501", {}, "ada", RIG, 3.0 + i)
        before = _games(store)
        with pytest.raises(BackupError, match=why):
            _import(out, dest, store, path.name)
        assert _games(store) == before


def test_list_archives_lists_an_m1_archive(tmp_path, board):
    _out, dest, _store = board
    path = dest / _tar_name(12)
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path)),
        ("file", "manifest.json", _manifest()),
        *_m1_extras(),
    ])
    listed = backup.list_archives(str(dest))
    assert listed[0]["name"] == path.name
    assert listed[0]["games"] == 1
    assert listed[0]["created_ts"] == "2026-12-13T12:00:00Z"


def test_an_unknown_directory_alone_is_not_left_out(tmp_path, board):
    """An empty directory this version does not know is not something left out."""
    out, dest, store = board
    path = dest / _tar_name(18)
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path)),
        ("file", "manifest.json", _manifest()),
        ("dir", "newer"),
    ])
    got = _import(out, dest, store, path.name)
    assert "left_out" not in got
    assert not (out / "newer").exists()


def test_a_clean_import_has_no_left_out_key(tmp_path, board):
    out, dest, store = board
    path = dest / _tar_name(13)
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path)),
        ("file", "manifest.json", _manifest()),
    ])
    got = _import(out, dest, store, path.name)
    assert "left_out" not in got


def _parent(seed="member"):
    return identity.Identity(hashlib.sha256(seed.encode()).digest())


def _record(*, grant, content="", rig=RIG, name="Bea", extra=None, guest_sk=None, created=1_700_000_000):
    parent = _parent()
    guest = identity.Identity(hashlib.sha256(("guest-" + grant).encode()).digest())
    gpk = guest.pubkey_xonly.hex()
    nonce = "ab" * 16
    evt = identity.sign_event(parent, {
        "kind": gp.KIND_PASS, "created_at": created, "content": content,
        "tags": gp.build_tags(grant, gpk, rig, None, name, nonce),
    })
    rec = {
        "grant_id": grant, "display": name, "name": name, "parent_npub": parent.npub,
        "guest_pk": gpk, "exp": None, "confirmed_ts": created + 100, "ended_ts": None,
        "event": evt, "guest_sk": guest_sk, "permanent": True, "approved_by": parent.npub,
    }
    if extra:
        rec.update(extra)
    return rec


def _dump(rec) -> bytes:
    return json.dumps(rec).encode()


@needs_crypto
def test_lan_check_rejects_consent_content_and_keeps_its_signature():
    """No `rig_pk` is the released board: consent content is `bad_event`. The key argument
    is optional and defaults to None, so a caller that does not pass it keeps that answer."""
    params = list(inspect.signature(gp.check).parameters.values())
    assert [p.name for p in params] == [
        "evt", "rig_id", "guest_pk_hex", "nonce_hex", "now", "allow_permanent", "rig_pk"]
    assert params[-1].default is None
    rec = _record(grant=GRANT_A, content=CONSENT)
    evt = rec["event"]
    with pytest.raises(gp.PassError) as e:
        gp.check(evt, rig_id=RIG, guest_pk_hex=rec["guest_pk"], nonce_hex="ab" * 16,
                  now=1_700_000_050, allow_permanent=True)
    assert e.value.code == "bad_event"
    # content is judged before tags: a non-empty content with bad tags is bad_event, not bad_tags
    bad_tags = identity.sign_event(_parent(), {
        "kind": gp.KIND_PASS, "created_at": 1_700_000_000, "content": "x",
        "tags": [["guest", rec["guest_pk"]], ["d", GRANT_A]],
    })
    with pytest.raises(gp.PassError) as e2:
        gp.check(bad_tags, rig_id=RIG, guest_pk_hex=rec["guest_pk"], nonce_hex="ab" * 16,
                  now=1_700_000_050, allow_permanent=True)
    assert e2.value.code == "bad_event"


@needs_crypto
def test_the_four_household_content_rows_and_a_tampered_consent_pass(tmp_path, board):
    out, dest, store = board
    empty = _record(grant=GRANT_A, content="")
    consent = _record(grant=GRANT_B, content=CONSENT, extra={"consent": "yes", "rig_pk": "cd" * 32})
    other = _record(grant=GRANT_C, content="hello from a newer board")
    aside = _record(grant=GRANT_D, content=CONSENT, rig="rig-other",
                    extra={"consent": "yes", "rig_pk": "ef" * 32})
    raw_b = _dump(consent)
    path = dest / _tar_name(14)
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path)),
        ("file", "manifest.json", _manifest()),
        ("file", "household/%s.json" % GRANT_A, _dump(empty)),
        ("file", "household/%s.json" % GRANT_B, raw_b),
        ("file", "household/%s.json" % GRANT_C, _dump(other)),
        ("file", "household/%s.json" % GRANT_D, _dump(aside)),
    ])
    got = _import(out, dest, store, path.name)
    assert got["left_out"]["household"] == 1
    assert got["left_out"]["members"] == 0
    assert "household/%s.json" % GRANT_C in got["left_out"]["names"]
    assert (out / "household" / ("%s.json" % GRANT_A)).is_file()
    assert (out / "household" / ("%s.json" % GRANT_B)).read_bytes() == raw_b
    assert not (out / "household" / ("%s.json" % GRANT_C)).exists()
    assert (out / "household" / ("%s.json" % GRANT_D)).is_file()
    guests = GuestStore(str(out), RIG)
    member_a = guests.entry(GRANT_A)
    assert member_a is not None
    assert member_a.aside is None and member_a.live(1_800_000_000)
    member_b = guests.entry(GRANT_B)
    assert member_b is not None
    assert member_b.aside is None and member_b.permanent
    assert guests.entry(GRANT_C) is None
    member_d = guests.entry(GRANT_D)
    assert member_d is not None
    assert member_d.aside == "other_board"
    assert not member_d.live(1_800_000_000)
    # uppercase hex is not the consent line: left out, the import still completes
    upper = _record(grant=GRANT_C, content="ocd-consent:v1:" + "AB" * 32)
    path2 = dest / _tar_name(15)
    _write_tar(path2, [
        ("file", "stats.db", _db_bytes(tmp_path, "U")),
        ("file", "manifest.json", _manifest()),
        ("file", "household/%s.json" % GRANT_A, _dump(empty)),
        ("file", "household/%s.json" % GRANT_C, _dump(upper)),
    ])
    got2 = _import(out, dest, store, path2.name)
    assert got2["left_out"]["household"] == 1
    assert not (out / "household" / ("%s.json" % GRANT_C)).exists()


@needs_crypto
def test_a_tampered_or_unbound_or_damaged_pass_refuses_the_import(tmp_path, board):
    out, dest, store = board
    db = _db_bytes(tmp_path)
    good = _dump(_record(grant=GRANT_A, content=""))
    consent = _record(grant=GRANT_B, content=CONSENT)
    tampered = json.loads(json.dumps(consent))
    tampered["event"]["content"] = "ocd-consent:v1:" + "cd" * 32
    swapped = _record(grant=GRANT_B, content="hello")
    tags = swapped["event"]["tags"]
    bad_tags = identity.sign_event(_parent(), {
        "kind": gp.KIND_PASS, "created_at": 1_700_000_000, "content": "hello",
        "tags": [tags[1], tags[0]] + tags[2:],
    })
    bad_tags_rec = dict(swapped, event=bad_tags)
    unbound = _record(grant=GRANT_A, content="hello")
    unbound["grant_id"] = GRANT_B
    unbound["event"] = _record(grant=GRANT_A, content="hello")["event"]
    damaged = _record(grant=GRANT_B, content="hello", guest_sk=SECRET_SK)
    flipped = _record(grant=GRANT_B, content="")
    sig = flipped["event"]["sig"]
    flipped["event"]["sig"] = ("0" if sig[0] != "0" else "1") + sig[1:]
    cases = {
        "tampered": (_dump(tampered), "does not verify"),
        "bad tags": (_dump(bad_tags_rec), "does not verify"),
        "unbound": (_dump(unbound), "does not verify"),
        "damaged": (_dump(damaged), "carries a key"),
        "bad signature": (_dump(flipped), "does not verify"),
    }
    for i, (why, (blob, message)) in enumerate(cases.items()):
        path = dest / _tar_name(60 + i)
        _write_tar(path, [
            ("file", "stats.db", db),
            ("file", "manifest.json", _manifest()),
            ("file", "household/%s.json" % GRANT_A, good),
            ("file", "household/%s.json" % GRANT_B, blob),
        ])
        store.new_game("Z%d" % i, "501", {}, "zed", RIG, 9.0 + i)
        before = _games(store)
        with pytest.raises(BackupError, match=message):
            _import(out, dest, store, path.name)
        assert _games(store) == before, why
        assert not (out / "household" / ("%s.json" % GRANT_A)).exists(), why
        assert not (out / "household" / ("%s.json" % GRANT_B)).exists(), why


@needs_crypto
def test_unknown_content_is_not_the_verdict_when_the_tags_are_bad():
    """A signed pass with bad tags and a strange content refuses, it is not 'left out'."""
    parent = _parent()
    evt = identity.sign_event(parent, {
        "kind": gp.KIND_PASS, "created_at": 1_700_000_000, "content": "hello",
        "tags": [["d", GRANT_A], ["guest", "ab" * 32]],
    })
    with pytest.raises(gp.PassError, match="^bad_tags$"):
        gp.check_stored(evt, rig_id=RIG, guest_pk_hex="ab" * 32, nonce_hex="ab" * 16,
                        now=1_700_000_050, grant_id=GRANT_A, parent_npub=parent.npub)
    assert not issubclass(gp.StoredContentUnknown, gp.PassError)


@needs_crypto
def test_export_import_export_keeps_unknown_household_keys(tmp_path, capsys):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", RIG, 1.0)
        good = _record(grant=GRANT_A, content=CONSENT, guest_sk=SECRET_SK,
                       extra={"consent": {"ok": True}, "rig_pk": "ab" * 32})
        bad = {"grant_id": GRANT_B, "permanent": False}
        hh = out / "household"
        hh.mkdir()
        (hh / ("%s.json" % GRANT_A)).write_text(json.dumps(good))
        (hh / ("%s.json" % GRANT_B)).write_text(json.dumps(bad))
        (hh / "notes.txt").write_text("not a record")
        # a secret name or an nsec value is left out; consent and rig_pk on the good record stay
        for gid, extra in (
            (GRANT_C, {"nsec": "x"}),
            (GRANT_D, {"board_sk": "x"}),
            ("ee" * 16, {"label": "nsec1" + "q" * 58}),
        ):
            (hh / ("%s.json" % gid)).write_text(json.dumps(_record(grant=gid, content=CONSENT, extra=extra)))
        info = backup.export_archive(str(out), str(dest))
        logged = capsys.readouterr().out
        assert info["household_left_out"] == 4
        assert "household record" in logged
        with tarfile.open(dest / info["name"]) as tar:
            member = tar.extractfile("household/%s.json" % GRANT_A)
            assert member is not None
            packed = json.loads(member.read())
            names = tar.getnames()
        assert "household/%s.json" % GRANT_B not in names
        for gid in (GRANT_C, GRANT_D, "ee" * 16):
            assert "household/%s.json" % gid not in names
        assert packed["consent"] == {"ok": True} and packed["rig_pk"] == "ab" * 32
        assert packed["guest_sk"] is None
        assert SECRET_SK.encode() not in (dest / info["name"]).read_bytes()
        fresh = tmp_path / "fresh"
        fresh.mkdir()
        fresh_store = StatsStore(str(fresh))
        try:
            backup.import_archive(str(fresh), str(dest), info["name"], fresh_store, rig_id=RIG)
            again = backup.export_archive(
                str(fresh), str(dest),
                now=datetime.now(timezone.utc) + timedelta(seconds=61))
        finally:
            fresh_store.close()
        with tarfile.open(dest / again["name"]) as tar:
            member2 = tar.extractfile("household/%s.json" % GRANT_A)
            assert member2 is not None
            packed2 = json.loads(member2.read())
        assert packed2["consent"] == {"ok": True} and packed2["rig_pk"] == "ab" * 32
        assert "household_left_out" not in again
    finally:
        store.close()


@needs_crypto
def test_keep_removals_stays_ended_and_keeps_unknown_keys(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    ended = _record(grant=GRANT_A, content=CONSENT, extra={"consent": "yes", "rig_pk": "ab" * 32})
    ended["ended_ts"] = 50.0
    ended["guest_sk"] = None
    live = _record(grant=GRANT_A, content="", extra={"consent": "from-archive", "rig_pk": "cd" * 32})
    only_here = _record(grant=GRANT_B, content=CONSENT, extra={"consent": "kept", "rig_pk": "ef" * 32})
    only_here["ended_ts"] = 60.0
    only_here["guest_sk"] = None
    # an ended record that carries a secret is still a removal: an older archive must not revive it
    secret_ended = _record(grant=GRANT_C, content=CONSENT, extra={"nsec": "board-ended-nsec-field"})
    secret_ended["ended_ts"] = 70.0
    secret_ended["guest_sk"] = None
    hh = out / "household"
    hh.mkdir()
    (hh / ("%s.json" % GRANT_A)).write_text(json.dumps(ended))
    (hh / ("%s.json" % GRANT_B)).write_text(json.dumps(only_here))
    (hh / ("%s.json" % GRANT_C)).write_text(json.dumps(secret_ended))
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", RIG, 1.0)
        db = _db_bytes(tmp_path)
        path = dest / _tar_name(16)
        _write_tar(path, [
            ("file", "stats.db", db),
            ("file", "manifest.json", _manifest()),
            ("file", "household/%s.json" % GRANT_A, _dump(live)),
        ])
        backup.import_archive(str(out), str(dest), path.name, store, rig_id=RIG)
    finally:
        store.close()
    restored_a = json.loads((hh / ("%s.json" % GRANT_A)).read_text())
    restored_b = json.loads((hh / ("%s.json" % GRANT_B)).read_text())
    restored_c = json.loads((hh / ("%s.json" % GRANT_C)).read_text())
    assert restored_a["ended_ts"] == 50.0
    assert restored_a["consent"] == "from-archive" and restored_a["rig_pk"] == "cd" * 32
    assert restored_b["ended_ts"] == 60.0
    assert restored_b["consent"] == "kept" and restored_b["rig_pk"] == "ef" * 32
    assert restored_b["guest_sk"] is None
    assert restored_c["ended_ts"] == 70.0 and restored_c["nsec"] == "board-ended-nsec-field"


# Reserved names, one suffix, and the two key-shaped values. SEED and Board_SK pin case.
# has_seed / seed / secret on the kept record are the bool and null exemption; words_seen
# is a harmless name whose null must stay.
_NSEC_VALUE = "nsec1" + "q" * 58
_NCRYPT_VALUE = "ncryptsec1rest"
_SECRET_FIELDS = (
    ("nsec", "field-nsec-value"),
    ("ncryptsec", "field-ncryptsec-value"),
    ("sk", "field-sk-value"),
    ("secret", "field-secret-value"),
    ("SEED", "field-seed-value"),
    ("words", "field-words-value"),
    ("mnemonic", "field-mnemonic-value"),
    ("Board_SK", "field-suffix-value"),
    ("label", _NSEC_VALUE),
    ("note", _NCRYPT_VALUE),
)
_KEPT_SECRET_FIELDS = {"has_seed": True, "words_seen": None, "seed": None, "secret": False}


def _kept_secret_record():
    return _record(grant=GRANT_A, content=CONSENT, extra=dict(_KEPT_SECRET_FIELDS))


@needs_crypto
def test_import_leaves_out_one_secret_record_and_restores_the_rest(tmp_path, board):
    """A secret field leaves out that record. guest_sk and a bad signature still refuse."""
    out, dest, store = board
    good = _dump(_kept_secret_record())
    for i, (field, value) in enumerate(_SECRET_FIELDS):
        gid = "%032x" % (i + 1)
        run = "S%02d" % i
        path = dest / _tar_name(80 + i)
        _write_tar(path, [
            ("file", "stats.db", _db_bytes(tmp_path, run)),
            ("file", "manifest.json", _manifest()),
            ("file", "household/%s.json" % GRANT_A, good),
            ("file", "household/%s.json" % gid,
             _dump(_record(grant=gid, content=CONSENT, extra={field: value}))),
        ])
        got = _import(out, dest, store, path.name)
        assert got["left_out"]["household"] == 1, field
        assert "household/%s.json" % gid in got["left_out"]["names"], field
        assert _games(store) == [run], field
        saved = json.loads((out / "household" / ("%s.json" % GRANT_A)).read_text())
        assert saved["has_seed"] is True and saved["words_seen"] is None, field
        assert saved["seed"] is None and saved["secret"] is False, field
        assert not (out / "household" / ("%s.json" % gid)).exists(), field
        assert _hits(str(out), value.encode()) == [], field
    # guest_sk set refuses the whole import; so does a bad signature, secret field or not
    kept = _record(grant=GRANT_B, content=CONSENT, guest_sk=SECRET_SK)
    tampered = _record(grant=GRANT_B, content=CONSENT)
    sig = tampered["event"]["sig"]
    tampered["event"]["sig"] = ("0" if sig[0] != "0" else "1") + sig[1:]
    both = _record(grant=GRANT_B, content=CONSENT, extra={"nsec": "field-nsec-and-bad-sig"})
    sig2 = both["event"]["sig"]
    both["event"]["sig"] = ("0" if sig2[0] != "0" else "1") + sig2[1:]
    refused = (
        ("carries a key", kept),
        ("does not verify", tampered),
        ("does not verify", both),
    )
    for i, (message, rec) in enumerate(refused):
        path = dest / _tar_name(90 + i)
        _write_tar(path, [
            ("file", "stats.db", _db_bytes(tmp_path)),
            ("file", "manifest.json", _manifest()),
            ("file", "household/%s.json" % GRANT_A, good),
            ("file", "household/%s.json" % GRANT_B, _dump(rec)),
        ])
        store.new_game("R%d" % i, "501", {}, "zed", RIG, 20.0 + i)
        before = _games(store)
        with pytest.raises(BackupError, match=message):
            _import(out, dest, store, path.name)
        assert _games(store) == before, message
        assert not (out / "household" / ("%s.json" % GRANT_B)).exists(), message
        kept_on_disk = json.loads((out / "household" / ("%s.json" % GRANT_A)).read_text())
        assert kept_on_disk["has_seed"] is True and kept_on_disk["guest_sk"] is None, message


@needs_crypto
def test_export_leaves_out_a_secret_record_and_keeps_a_bool_or_null(tmp_path):
    """The same secret records stay out of the daily backup. A bool or null under a reserved name stays."""
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    hh = out / "household"
    hh.mkdir()
    (hh / ("%s.json" % GRANT_A)).write_text(json.dumps(_kept_secret_record()))
    for i, (field, value) in enumerate(_SECRET_FIELDS):
        gid = "%032x" % (i + 1)
        (hh / ("%s.json" % gid)).write_text(
            json.dumps(_record(grant=gid, content=CONSENT, extra={field: value})))
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", RIG, 1.0)
        info = backup.export_archive(str(out), str(dest))
    finally:
        store.close()
    assert info["household_left_out"] == len(_SECRET_FIELDS)
    with tarfile.open(dest / info["name"]) as tar:
        names = tar.getnames()
        member = tar.extractfile("household/%s.json" % GRANT_A)
        assert member is not None
        packed = json.loads(member.read())
        blobs = []
        for item in tar.getmembers():
            if item.isfile():
                fh = tar.extractfile(item)
                assert fh is not None
                blobs.append(fh.read())
    assert packed["has_seed"] is True and packed["words_seen"] is None
    assert packed["seed"] is None and packed["secret"] is False
    assert packed["guest_sk"] is None
    for i, (field, value) in enumerate(_SECRET_FIELDS):
        gid = "%032x" % (i + 1)
        assert "household/%s.json" % gid not in names, field
        assert all(value.encode() not in blob for blob in blobs), field


def test_end_and_rename_keep_unknown_keys(tmp_path):
    gid_h = "ab" * 16
    gid_g = "12" * 16
    household = {
        "grant_id": gid_h, "display": "Bea", "name": "Bea", "parent_npub": "npub1household",
        "guest_pk": "cd" * 32, "exp": None, "confirmed_ts": 10.0, "ended_ts": None,
        "event": {"tags": [["venue", RIG], ["d", gid_h]]}, "guest_sk": "11" * 32,
        "permanent": True, "approved_by": "npub1host", "consent": "keep-me", "rig_pk": "ee" * 32,
    }
    guest = {
        "grant_id": gid_g, "display": "Cam", "name": "Cam", "parent_npub": "npub1guest",
        "guest_pk": "ef" * 32, "exp": 9_999_999_999, "confirmed_ts": 11.0, "ended_ts": None,
        "event": {"tags": [["venue", RIG]]}, "guest_sk": "22" * 32, "note": "guest-extra",
    }
    (tmp_path / "household").mkdir()
    (tmp_path / "guests").mkdir()
    (tmp_path / "household" / ("%s.json" % gid_h)).write_text(json.dumps(household))
    (tmp_path / "guests" / ("%s.json" % gid_g)).write_text(json.dumps(guest))
    store = GuestStore(str(tmp_path), RIG)
    renamed = store.rename(gid_h, "Bea 2")
    assert renamed is not None
    assert renamed.display == "Bea 2"
    after = json.loads((tmp_path / "household" / ("%s.json" % gid_h)).read_text())
    assert after["consent"] == "keep-me" and after["rig_pk"] == "ee" * 32
    assert after["display"] == "Bea 2" and after["guest_sk"] == "11" * 32
    store.end(gid_h, 99.0)
    ended = json.loads((tmp_path / "household" / ("%s.json" % gid_h)).read_text())
    assert ended["consent"] == "keep-me" and ended["rig_pk"] == "ee" * 32
    assert ended["ended_ts"] == 99.0 and ended["guest_sk"] is None
    assert store.rename(gid_g, "Cam 2") is not None
    store.end(gid_g, 50.0)
    g = json.loads((tmp_path / "guests" / ("%s.json" % gid_g)).read_text())
    assert g["note"] == "guest-extra" and g["display"] == "Cam 2"
    assert g["ended_ts"] == 50.0 and g["guest_sk"] is None
    # a list or a string on disk is nothing to keep: end and rename replace it
    (tmp_path / "household" / ("%s.json" % gid_h)).write_text(json.dumps([1, 2]))
    (tmp_path / "guests" / ("%s.json" % gid_g)).write_text(json.dumps("just a string"))
    renamed_again = store.rename(gid_h, "Bea 3")
    assert renamed_again is not None
    assert renamed_again.display == "Bea 3"
    replaced = json.loads((tmp_path / "household" / ("%s.json" % gid_h)).read_text())
    assert replaced["display"] == "Bea 3" and "consent" not in replaced and "rig_pk" not in replaced
    store.end(gid_g, 77.0)
    g2 = json.loads((tmp_path / "guests" / ("%s.json" % gid_g)).read_text())
    assert g2["ended_ts"] == 77.0 and "note" not in g2 and "just a string" not in json.dumps(g2)


def test_no_route_calls_the_stored_record_check():
    assert hasattr(gp, "check_stored")
    routes = Path(__file__).resolve().parents[1] / "routes"
    hits = [p.name for p in routes.rglob("*.py")
            if "check_stored" in p.read_text(encoding="utf-8")
            or "StoredContentUnknown" in p.read_text(encoding="utf-8")]
    assert hits == []


def test_settings_appends_the_left_out_sentence():
    src = (Path(__file__).resolve().parents[1] / "ui/src/panes/settings.ts").read_text(encoding="utf-8")
    assert "importLeftOutLine" in src
    assert "importLeftOutLine(out.body?.left_out)" in src


def test_the_route_reports_what_it_left_out_and_logs_counts_only(tmp_path, mk_app, capsys):
    dest = tmp_path / "backups"
    dest.mkdir()
    app = mk_app()
    ctx = app.state.ctx
    ctx.stats.new_game("A", "501", {}, "ada", ctx.rig_id, 1.0)
    db = _db_bytes(tmp_path, "route")
    path = dest / _tar_name(17)
    _write_tar(path, [
        ("file", "stats.db", db),
        ("file", "manifest.json", _manifest()),
        ("file", "admins.json", SECRET_ADMIN),
        ("file", "keys/future.nsec", SECRET_KEY),
        ("dir", "newer"),
    ])
    client = TestClient(app)
    assert client.post("/backup", json={"dir": str(dest), "daily": False}).status_code == 200
    brought = client.post("/backup/import", json={"name": path.name})
    assert brought.status_code == 200, brought.text
    left = brought.json()["left_out"]
    assert left["members"] == 2 and left["keys"] is True and left["household"] == 0
    assert "admins.json" in left["names"] and "keys/future.nsec" in left["names"]
    logged = capsys.readouterr().out
    lines = [ln for ln in logged.splitlines() if "left out" in ln]
    assert len(lines) == 1
    assert "admins.json" in lines[0] and "keys/future.nsec" in lines[0]
    assert b"ADMINS-SECRET".decode() not in logged and b"RIGKEY-SECRET-M1".decode() not in logged
    events = [json.loads(ln) for ln in open(ctx.elog_path, encoding="utf-8") if ln.strip()]
    ev = [e for e in events if e.get("type") == "backup_left_out"]
    assert len(ev) == 1
    assert ev[0]["members"] == 2 and ev[0]["keys"] is True and ev[0]["household"] == 0
    dumped = json.dumps(ev[0])
    assert "admins.json" not in dumped and "future.nsec" not in dumped and "names" not in ev[0]


_NPUB = "npub1" + "q" * 58


def test_a_newer_stats_database_keeps_its_extra_table_and_columns(tmp_path, board):
    """Import a newer games database, play on it, export again: the extra table and columns stay."""
    out, dest, store = board
    path = dest / _tar_name(70)
    _write_tar(path, [
        ("file", "stats.db", _newer_db(tmp_path)),
        ("file", "manifest.json", _manifest()),
    ])
    _import(out, dest, store, path.name)
    store.new_game("B", "501", {}, "ada", RIG, 2.0)
    store.add_throw("B", 0, 0, 2.0, "S20", 20, "single", 0.0, 0.0, None,
                    "manual", False, False, {})
    assert _games(store) == ["A", "B"]
    _kept_newer(str(out / "stats.db"))
    again = backup.export_archive(str(out), str(dest))
    with tarfile.open(dest / again["name"]) as tar:
        member = tar.extractfile("stats.db")
        assert member is not None
        raw = member.read()
    exported = tmp_path / "again.db"
    exported.write_bytes(raw)
    _kept_newer(str(exported))


def test_newer_json_rows_keep_an_extra_key(tmp_path, board):
    """An extra key on a player, a highscore, a group, and a bindings name entry is restored."""
    out, dest, store = board
    path = dest / _tar_name(71)
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path, "json")),
        ("file", "manifest.json", _manifest()),
        ("file", "players.json", json.dumps([{
            "name": "ada", "npub": None, "last_seen": 1, "color": "#ff00aa",
            "m1_field": {"x": 1},
        }]).encode()),
        ("file", "highscores.json", json.dumps(
            {"x01": [{"metric": 9, "player": "ada", "m1_field": True}]}).encode()),
        ("file", "groups.json", json.dumps(
            [{"hash": "ab" * 8, "name": "g", "m1_field": 1}]).encode()),
        ("file", "bindings.json", json.dumps({
            "names": {"ada": {"npub": _NPUB, "m1_field": 2}},
            "m1_top": {"k": "v"},
        }).encode()),
    ])
    _import(out, dest, store, path.name)
    players = json.loads((out / "players.json").read_text())
    assert players[0]["name"] == "ada"
    assert players[0]["m1_field"] == {"x": 1}
    scores = json.loads((out / "highscores.json").read_text())
    assert scores["x01"][0]["metric"] == 9
    assert scores["x01"][0]["m1_field"] is True
    groups = json.loads((out / "groups.json").read_text())
    assert groups[0]["hash"] == "ab" * 8
    assert groups[0]["m1_field"] == 1
    ada = json.loads((out / "bindings.json").read_text())["names"]["ada"]
    assert ada["npub"] == _NPUB
    assert ada["m1_field"] == 2


def test_an_unknown_manifest_still_restores_the_known_keys(tmp_path, board):
    """Fields this version does not know, and a key_files count that includes keys/future.nsec."""
    out, dest, store = board
    path = dest / _tar_name(72, keys=True)
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path)),
        ("file", "manifest.json", _manifest(
            rig_id=RIG, keys="plain", key_files=2,
            format=2, trainer="0.12.0", rules="ocd-rules-1")),
        ("file", "keys/central-token", TOKEN),
        ("file", "keys/future.nsec", b"nsec1" + b"q" * 58),
    ])
    got = _import(out, dest, store, path.name)
    assert (out / ".central-token").read_bytes() == TOKEN
    assert not (out / "keys" / "future.nsec").exists()
    assert got["keys"]["board_key"] is True
    assert got["keys"]["players"] == 0
    assert got["left_out"]["keys"] is True
    assert "keys/future.nsec" in got["left_out"]["names"]
    assert _games(store) == ["A"]


@needs_crypto
def test_the_route_restores_a_consent_pass_without_an_error(tmp_path, mk_app):
    """One consent-content household pass for this board: 200, no error log, live, and bound."""
    dest = tmp_path / "backups"
    dest.mkdir()
    app = mk_app(rig_id=RIG)
    ctx = app.state.ctx
    rec = _record(grant=GRANT_A, content=CONSENT, rig=ctx.rig_id, name="Bea")
    path = dest / _tar_name(73)
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path, "route2")),
        ("file", "manifest.json", _manifest()),
        ("file", "household/%s.json" % GRANT_A, _dump(rec)),
    ])
    client = TestClient(app)
    assert client.post("/backup", json={"dir": str(dest), "daily": False}).status_code == 200
    brought = client.post("/backup/import", json={"name": path.name})
    assert brought.status_code == 200, brought.text
    events = []
    if os.path.isfile(ctx.elog_path):
        events = [json.loads(ln) for ln in open(ctx.elog_path, encoding="utf-8") if ln.strip()]
    assert [e for e in events if e.get("type") == "error"] == []
    listed = [g for g in ctx.guests.list(time.time()) if g["grant_id"] == GRANT_A]
    assert len(listed) == 1
    assert listed[0]["locked"] is False
    assert listed[0]["display"] == "Bea"
    assert listed[0]["permanent"] is True
    assert listed[0]["npub"] == rec["parent_npub"]
    assert ctx.bindings.npub_of("Bea") == rec["parent_npub"]
