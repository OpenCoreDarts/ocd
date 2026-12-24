"""Every normalised player name maps to its own key file, and an old board still finds its keys."""
import hashlib
import json
import os
import stat

import pytest
from fastapi.testclient import TestClient

from trainer import backup, identity
from trainer.identity import _key_path, generate, load, save
from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.tests.test_every_player_an_id import _ClaimSub
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


def _legacy_path(out_dir, player):
    norm = identity.normalize_player(player)
    safe = __import__("re").sub(r"[^a-z0-9_-]", "", norm) or "player"
    if safe != norm:
        safe += "-" + hashlib.sha256(norm.encode()).hexdigest()[:6]
    return os.path.join(out_dir, "identities", safe + ".nsec")


def test_the_collision_pair_maps_to_two_files(tmp_path):
    zoe = "Zoë"
    hashed = hashlib.sha256(identity.normalize_player(zoe).encode()).hexdigest()[:6]
    twin = "zo-" + hashed
    assert _key_path(str(tmp_path), zoe) != _key_path(str(tmp_path), twin)
    _, a = generate()
    _, b = generate()
    save(str(tmp_path), zoe, a)
    save(str(tmp_path), twin, b)
    held_zoe = load(str(tmp_path), zoe)
    held_twin = load(str(tmp_path), twin)
    assert held_zoe is not None and held_zoe.npub == a.npub
    assert held_twin is not None and held_twin.npub == b.npub
    names = sorted(os.listdir(tmp_path / "identities"))
    assert len([n for n in names if n.endswith(".nsec")]) == 2


def test_an_old_layout_board_finds_every_key_after_start(tmp_path):
    _, ident_ann = generate()
    _, ident_zoe = generate()
    ident_dir = tmp_path / "identities"
    ident_dir.mkdir()
    (ident_dir / "ann.nsec").write_text(ident_ann.nsec)
    zoe_legacy = os.path.basename(_legacy_path(str(tmp_path), "Zoë"))
    (ident_dir / zoe_legacy).write_text(ident_zoe.nsec)
    (tmp_path / "bindings.json").write_text(json.dumps({
        "v": 1,
        "names": {
            "ann": {"npub": ident_ann.npub, "name": "ann"},
            "zoë": {"npub": ident_zoe.npub, "name": "Zoë"},
        },
    }))
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                              submitter=_ClaimSub(), telemetry_start=False, rig_id="seat-n1"))
    assert c.get("/status").status_code == 200
    held_ann = load(str(tmp_path), "ann")
    held_zoe = load(str(tmp_path), "Zoë")
    assert held_ann is not None and held_ann.npub == ident_ann.npub
    assert held_zoe is not None and held_zoe.npub == ident_zoe.npub
    assert os.path.isfile(_key_path(str(tmp_path), "ann"))
    assert os.path.isfile(_key_path(str(tmp_path), "Zoë"))
    assert not (ident_dir / "ann.nsec").exists() or _key_path(str(tmp_path), "ann").endswith("ann.nsec")


def test_an_old_ascii_key_is_found_when_only_the_file_names_the_player(tmp_path):
    _, ident = generate()
    ident_dir = tmp_path / "identities"
    ident_dir.mkdir()
    (ident_dir / "ann.nsec").write_text(ident.nsec)
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                              submitter=_ClaimSub(), telemetry_start=False, rig_id="seat-n1"))
    assert c.get("/status").status_code == 200
    held = load(str(tmp_path), "ann")
    assert held is not None and held.npub == ident.npub
    assert os.path.isfile(_key_path(str(tmp_path), "ann"))
    path = c.app.state.ctx.elog_path
    lines = [json.loads(line) for line in open(path) if line.strip()] if os.path.exists(path) else []
    renamed = [e for e in lines if e.get("type") == "identity_key_renamed"]
    assert renamed
    assert renamed[0].get("old") == "ann.nsec"
    assert renamed[0].get("new") == os.path.basename(_key_path(str(tmp_path), "ann"))
    assert ident.nsec not in json.dumps(renamed)


def test_migrate_renames_an_ascii_stem_with_no_name_list(tmp_path):
    _, ident = generate()
    ident_dir = tmp_path / "identities"
    ident_dir.mkdir()
    (ident_dir / "ann.nsec").write_text(ident.nsec)
    identity.migrate_key_files(str(tmp_path))
    held = load(str(tmp_path), "ann")
    assert held is not None and held.npub == ident.npub
    assert os.path.isfile(_key_path(str(tmp_path), "ann"))
    assert not (ident_dir / "ann.nsec").exists()


def test_an_old_ascii_key_with_no_record_is_found_after_start(tmp_path):
    _, ident = generate()
    ident_dir = tmp_path / "identities"
    ident_dir.mkdir()
    (ident_dir / "ann.nsec").write_text(ident.nsec)
    assert not (tmp_path / "bindings.json").exists()
    assert not (tmp_path / "players.json").exists()
    assert not (tmp_path / "stats.db").exists()
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                              submitter=_ClaimSub(), telemetry_start=False, rig_id="seat-n1"))
    assert c.get("/status").status_code == 200
    held = load(str(tmp_path), "Ann")
    assert held is not None and held.npub == ident.npub
    assert os.path.isfile(_key_path(str(tmp_path), "ann"))
    assert not (ident_dir / "ann.nsec").exists()


def test_a_hashed_old_stem_with_no_record_stays_and_is_logged(tmp_path):
    _, ident = generate()
    ident_dir = tmp_path / "identities"
    ident_dir.mkdir()
    stray = ident_dir / "zo-2752b8.nsec"
    stray.write_text(ident.nsec)
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                              submitter=_ClaimSub(), telemetry_start=False, rig_id="seat-n1"))
    assert c.get("/status").status_code == 200
    assert stray.is_file()
    assert stray.read_text() == ident.nsec
    assert load(str(tmp_path), "zo-2752b8") is None
    path = c.app.state.ctx.elog_path
    lines = [json.loads(line) for line in open(path) if line.strip()] if os.path.exists(path) else []
    assert any(e.get("type") == "identity_key_unmatched" and e.get("file") == "zo-2752b8.nsec"
               for e in lines)


def test_a_player_named_like_a_hashed_stem_does_not_get_that_key(tmp_path):
    _, ident = generate()
    ident_dir = tmp_path / "identities"
    ident_dir.mkdir()
    stray = ident_dir / "zo-2752b8.nsec"
    stray.write_text(ident.nsec)
    assert not (tmp_path / "bindings.json").exists()
    assert not (tmp_path / "players.json").exists()
    assert not (tmp_path / "stats.db").exists()
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                              submitter=_ClaimSub(), telemetry_start=False, rig_id="seat-n1"))
    assert c.get("/status").status_code == 200
    assert stray.is_file()
    assert load(str(tmp_path), "zo-2752b8") is None
    status = c.get("/identity/status", params={"player": "zo-2752b8"})
    assert status.status_code == 200
    assert status.json().get("claimed") is False
    assert c.app.state.ctx.bindings.npub_of("zo-2752b8") != ident.npub


def test_an_unmatched_old_file_stays_and_is_logged(tmp_path):
    _, ident = generate()
    ident_dir = tmp_path / "identities"
    ident_dir.mkdir()
    stray = ident_dir / (_key_path(str(tmp_path), "nobody").rsplit("/", 1)[-1])
    stray.write_text(ident.nsec)
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                              submitter=_ClaimSub(), telemetry_start=False, rig_id="seat-n1"))
    assert c.get("/status").status_code == 200
    assert stray.is_file()
    assert stray.read_text() == ident.nsec
    path = c.app.state.ctx.elog_path
    lines = [json.loads(line) for line in open(path) if line.strip()] if os.path.exists(path) else []
    assert any(e.get("type") == "identity_key_unmatched" for e in lines)


def test_backup_and_restore_carry_the_new_names(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    _, ident = generate()
    save(str(out), "ann", ident)
    new_name = os.path.basename(_key_path(str(out), "ann"))
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ann", "seat-n1", 1.0)
        info = backup.export_archive(str(out), str(dest), keys_rig_id="seat-n1")
    finally:
        store.close()
    import tarfile
    with tarfile.open(dest / info["name"]) as tar:
        assert "keys/identities/" + new_name in tar.getnames()
    new = tmp_path / "new"
    new.mkdir()
    store = StatsStore(str(new))
    try:
        backup.import_archive(str(new), str(dest), info["name"], store, rig_id="seat-n1")
    finally:
        store.close()
    assert (new / "identities" / new_name).is_file()
    held = load(str(new), "ann")
    assert held is not None and held.npub == ident.npub


def _before_rename(out_dir):
    return os.path.join(out_dir, "identities", "before-rename")


def test_a_rename_keeps_the_old_bytes_in_before_rename(tmp_path):
    words, ident = generate()
    ident_dir = tmp_path / "identities"
    ident_dir.mkdir()
    nsec_bytes = ident.nsec.encode()
    words_bytes = words.encode()
    (ident_dir / "ann.nsec").write_bytes(nsec_bytes)
    (ident_dir / "ann.words").write_bytes(words_bytes)
    events = []
    identity.migrate_key_files(str(tmp_path), elog=lambda kind, **kw: events.append((kind, kw)))
    kept = ident_dir / "before-rename"
    assert kept.is_dir()
    assert stat.S_IMODE(kept.stat().st_mode) == 0o700
    assert (kept / "ann.nsec").read_bytes() == nsec_bytes
    assert (kept / "ann.words").read_bytes() == words_bytes
    assert stat.S_IMODE((kept / "ann.nsec").stat().st_mode) == 0o600
    assert stat.S_IMODE((kept / "ann.words").stat().st_mode) == 0o600
    assert os.path.isfile(_key_path(str(tmp_path), "ann"))
    assert not (ident_dir / "ann.nsec").exists()
    assert not (ident_dir / "ann.words").exists()
    backed = [kw.get("file") for kind, kw in events if kind == "identity_key_backed_up"]
    assert "ann.nsec" in backed and "ann.words" in backed
    assert ident.nsec not in json.dumps(events)
    assert words not in json.dumps(events)


def test_a_second_start_changes_nothing_in_before_rename(tmp_path):
    _, ident = generate()
    ident_dir = tmp_path / "identities"
    ident_dir.mkdir()
    (ident_dir / "ann.nsec").write_text(ident.nsec)
    identity.migrate_key_files(str(tmp_path))
    kept = ident_dir / "before-rename" / "ann.nsec"
    before = kept.read_bytes()
    mtime = kept.stat().st_mtime_ns
    identity.migrate_key_files(str(tmp_path))
    assert kept.read_bytes() == before
    assert kept.stat().st_mtime_ns == mtime
    assert os.path.isfile(_key_path(str(tmp_path), "ann"))


def test_an_existing_identical_before_rename_copy_still_renames(tmp_path):
    _, ident = generate()
    ident_dir = tmp_path / "identities"
    ident_dir.mkdir()
    (ident_dir / "ann.nsec").write_text(ident.nsec)
    kept_dir = ident_dir / "before-rename"
    kept_dir.mkdir()
    kept = kept_dir / "ann.nsec"
    kept.write_text(ident.nsec)
    events = []
    identity.migrate_key_files(str(tmp_path), elog=lambda kind, **kw: events.append((kind, kw)))
    assert kept.read_text() == ident.nsec
    held = load(str(tmp_path), "ann")
    assert held is not None and held.npub == ident.npub
    assert not (ident_dir / "ann.nsec").exists()
    assert any(kind == "identity_key_backup_exists" and kw.get("file") == "ann.nsec"
               for kind, kw in events)


def test_an_existing_different_before_rename_copy_is_not_renamed(tmp_path):
    _, ident = generate()
    ident_dir = tmp_path / "identities"
    ident_dir.mkdir()
    src = ident_dir / "ann.nsec"
    src.write_text(ident.nsec)
    kept_dir = ident_dir / "before-rename"
    kept_dir.mkdir()
    kept = kept_dir / "ann.nsec"
    kept.write_text("already-kept")
    events = []
    identity.migrate_key_files(str(tmp_path), elog=lambda kind, **kw: events.append((kind, kw)))
    assert kept.read_text() == "already-kept"
    assert src.is_file()
    assert src.read_text() == ident.nsec
    assert not os.path.isfile(_key_path(str(tmp_path), "ann"))
    assert any(kind == "identity_key_backup_differs" and kw.get("file") == "ann.nsec"
               for kind, kw in events)
    assert ident.nsec not in json.dumps(events)


def test_a_short_write_leaves_the_file_unrenamed(tmp_path, monkeypatch):
    _, ident = generate()
    ident_dir = tmp_path / "identities"
    ident_dir.mkdir()
    src = ident_dir / "ann.nsec"
    src.write_text(ident.nsec)
    real_fdopen = os.fdopen

    def short_fdopen(fd, mode="r", *args, **kwargs):
        fh = real_fdopen(fd, mode, *args, **kwargs)
        if "w" in str(mode):
            real_write = fh.write

            def short_write(data):
                chunk = data[:1] if data else data
                real_write(chunk)
                return len(data) if isinstance(data, (bytes, str)) else 0

            fh.write = short_write
        return fh

    monkeypatch.setattr(os, "fdopen", short_fdopen)
    events = []
    identity.migrate_key_files(str(tmp_path), elog=lambda kind, **kw: events.append((kind, kw)))
    assert src.is_file()
    assert src.read_text() == ident.nsec
    assert not os.path.isfile(_key_path(str(tmp_path), "ann"))
    kept = ident_dir / "before-rename" / "ann.nsec"
    assert kept.is_file()
    assert kept.read_bytes() != ident.nsec.encode()
    assert any(kind == "identity_key_backup_failed" and kw.get("file") == "ann.nsec"
               for kind, kw in events)


def test_a_failed_copy_leaves_the_file_unrenamed(tmp_path):
    _, ident = generate()
    ident_dir = tmp_path / "identities"
    ident_dir.mkdir()
    src = ident_dir / "ann.nsec"
    src.write_text(ident.nsec)
    (ident_dir / "before-rename").write_text("not-a-directory")
    events = []
    identity.migrate_key_files(str(tmp_path), elog=lambda kind, **kw: events.append((kind, kw)))
    assert src.is_file()
    assert src.read_text() == ident.nsec
    assert not os.path.isfile(_key_path(str(tmp_path), "ann"))
    assert any(kind == "identity_key_backup_failed" and kw.get("file") == "ann.nsec"
               for kind, kw in events)


def test_key_files_has_permanent_and_roster_ignore_before_rename(tmp_path):
    _, ident = generate()
    kept_dir = tmp_path / "identities" / "before-rename"
    kept_dir.mkdir(parents=True)
    (kept_dir / "ann.nsec").write_text(ident.nsec)
    assert identity.key_files(str(tmp_path)) == []
    assert identity.has_permanent(str(tmp_path)) is False
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                              submitter=_ClaimSub(), telemetry_start=False, rig_id="seat-n1"))
    assert c.get("/status").status_code == 200
    names = [r.get("name") for r in c.app.state.ctx.residents()]
    assert "ann" not in names
    assert identity.load(str(tmp_path), "ann") is None


def test_backup_and_restore_with_before_rename_keeps_the_same_live_keys(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    _, ident = generate()
    ident_dir = out / "identities"
    ident_dir.mkdir()
    (ident_dir / "ann.nsec").write_text(ident.nsec)
    identity.migrate_key_files(str(out))
    new_name = os.path.basename(_key_path(str(out), "ann"))
    live_npub = ident.npub
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ann", "seat-n1", 1.0)
        info = backup.export_archive(str(out), str(dest), keys_rig_id="seat-n1")
    finally:
        store.close()
    new = tmp_path / "new"
    new.mkdir()
    store = StatsStore(str(new))
    try:
        backup.import_archive(str(new), str(dest), info["name"], store, rig_id="seat-n1")
    finally:
        store.close()
    held = load(str(new), "ann")
    assert held is not None and held.npub == live_npub
    live = identity.key_files(str(new))
    assert live == [_key_path(str(new), "ann")]
    assert os.path.basename(live[0]) == new_name
    assert identity.has_permanent(str(new)) is True
    for path in live:
        assert "before-rename" not in path
    kept = os.path.join(_before_rename(str(new)), "ann.nsec")
    assert os.path.isfile(kept)
    restored = identity.load_file(kept)
    assert restored is not None and restored.npub == live_npub
    assert kept not in live
