"""Local backup: games, the roster, highscores, groups and calibration. Nothing else leaves the board."""
import io
import json
import os
import tarfile
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from trainer import backup
from trainer.backup import BackupError
from trainer.roster import Roster
from trainer.stats.store import StatsStore


def _read(tar, member) -> bytes:
    f = tar.extractfile(member)
    assert f is not None, "%s is not a file" % member
    return f.read()


def _throw(stats, run_id, score="T20"):
    stats.add_throw(run_id, 0, 0, 1.0, score, 20, "triple", 0.0, 0.0, None,
                    "manual", False, False, {})


def _games(stats):
    return [g["run_id"] for g in stats.games()]


def _tar(path, members):
    with tarfile.open(path, "w:") as tar:
        for name, data in members:
            raw = data if isinstance(data, bytes) else data.encode()
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            tar.addfile(info, io.BytesIO(raw))


def test_round_trip_of_a_live_database(tmp_path, monkeypatch):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    (out / "identities").mkdir()
    (out / "identities" / "ada.nsec").write_text("SECRET WORDS")
    (out / ".central-token").write_text("TOKEN")
    (out / "highscores.json").write_text("{}")
    (out / "players.json").write_text(json.dumps([
        {"name": "ada", "npub": None, "last_seen": 1, "color": "#ff00aa"}]))
    cal = out / "calibration" / "cam0"
    cal.mkdir(parents=True)
    (cal / "calibration.json").write_text(json.dumps({"cam": 0}))

    store = StatsStore(str(out))
    opens = []
    orig = StatsStore._open_unlocked

    def wrapped(self):
        opens.append(os.path.exists(self.path + "-wal"))
        return orig(self)

    monkeypatch.setattr(StatsStore, "_open_unlocked", wrapped)
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        _throw(store, "A", "T20")
        info = backup.export_archive(str(out), str(dest))
        with tarfile.open(dest / info["name"], "r:") as tar:
            names = set(tar.getnames())
        assert names == {"stats.db", "players.json", "highscores.json", "manifest.json",
                         "calibration/cam0/calibration.json"}
        assert info["games"] == 1 and info["throws"] == 1

        store.new_game("C", "501", {}, "bea", "rig", 2.0)
        _throw(store, "C", "S20")
        (out / "players.json").write_text("[]")
        (cal / "calibration.json").write_text(json.dumps({"cam": 9}))
        roster = Roster(str(out))
        assert roster.recent() == []

        got = backup.import_archive(str(out), str(dest), info["name"], store, roster=roster)
        assert _games(store) == ["A"]
        assert store.throws("A")[0]["score"] == "T20"
        assert roster.recent()[0]["name"] == "ada"
        assert roster.color("ada") == "#ff00aa"
        assert json.loads((cal / "calibration.json").read_text())["cam"] == 0
        assert opens[-1] is False
        aside = out / got["aside"]
        assert aside.is_dir()
        old = sqlite3_games(aside / "stats.db")
        assert old == ["A", "C"]
        assert got["replaced"] == ["stats.db", "players.json", "highscores.json", "calibration"]
    finally:
        store.close()


def sqlite3_games(path):
    import sqlite3
    con = sqlite3.connect(path)
    try:
        return [r[0] for r in con.execute("SELECT run_id FROM games ORDER BY started_ts")]
    finally:
        con.close()


def test_import_leaves_roster_and_calibration_when_the_archive_has_none(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        info = backup.export_archive(str(out), str(dest))
        (out / "players.json").write_text(json.dumps([{"name": "bea", "last_seen": 1}]))
        cal = out / "calibration" / "cam0"
        cal.mkdir(parents=True)
        (cal / "calibration.json").write_text(json.dumps({"cam": 1}))
        roster = Roster(str(out))
        backup.import_archive(str(out), str(dest), info["name"], store, roster=roster)
        assert roster.recent()[0]["name"] == "bea"
        assert json.loads((cal / "calibration.json").read_text())["cam"] == 1
    finally:
        store.close()


def test_path_traversal_and_unexpected_members_are_refused(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        info = backup.export_archive(str(out), str(dest))
        with pytest.raises(BackupError):
            backup.import_archive(str(out), str(dest), "../" + info["name"], store)
        with pytest.raises(BackupError):
            backup.import_archive(str(out), str(dest), info["name"] + "/../../etc/passwd", store)

        outside = tmp_path / "outside.tar"
        outside.write_bytes((dest / info["name"]).read_bytes())
        link = dest / "trainer-backup-20260102-000000.tar"
        os.symlink(outside, link)
        with pytest.raises(BackupError):
            backup.resolve_archive(str(dest), link.name)

        escape = dest / "trainer-backup-20260104-000000.tar"
        _tar(escape, [("../stats.db", b"x")])
        with pytest.raises(BackupError):
            backup.import_archive(str(out), str(dest), escape.name, store)

        linked = dest / "trainer-backup-20260105-000000.tar"
        with tarfile.open(linked, "w:") as tar:
            info_m = tarfile.TarInfo("stats.db")
            info_m.type = tarfile.SYMTYPE
            info_m.linkname = "/etc/passwd"
            tar.addfile(info_m)
        with pytest.raises(BackupError, match="link"):
            backup.import_archive(str(out), str(dest), linked.name, store)
        assert _games(store) == ["A"]
    finally:
        store.close()


def test_failed_install_puts_the_previous_copies_back(tmp_path, monkeypatch):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    (out / "players.json").write_text(json.dumps([{"name": "ada", "last_seen": 1}]))
    store = StatsStore(str(out))
    calls = {"n": 0}
    orig = backup._replace_file

    def boom(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] >= 2:
            raise OSError("no space")
        return orig(*args, **kwargs)

    monkeypatch.setattr(backup, "_replace_file", boom)
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        info = backup.export_archive(str(out), str(dest))
        store.new_game("B", "501", {}, "bea", "rig", 2.0)
        with pytest.raises(BackupError, match="previous copies are back"):
            backup.import_archive(str(out), str(dest), info["name"], store)
        assert _games(store) == ["A", "B"]
        store.new_game("D", "501", {}, "cy", "rig", 3.0)
        assert "D" in _games(store)
    finally:
        store.close()


def test_daily_does_nothing_until_a_folder_is_set(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        assert backup.run_daily(str(out)) == 0
        assert list(dest.glob("*.tar")) == []

        backup.save_config(str(out), str(dest), daily=False)
        assert backup.run_daily(str(out)) == 0
        assert list(dest.glob("*.tar")) == []

        backup.save_config(str(out), str(dest), daily=True)
        shutil_rm = dest
        os.rename(dest, tmp_path / "unplugged")
        assert backup.run_daily(str(out)) == 0
        assert list((tmp_path / "unplugged").glob("*.tar")) == []
        os.rename(tmp_path / "unplugged", shutil_rm)

        assert backup.run_daily(str(out)) == 0
        assert len(list(dest.glob("trainer-backup-*.tar"))) == 1
    finally:
        store.close()


def test_prune_keeps_the_newest_fourteen(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        for i in range(16):
            backup.export_archive(str(out), str(dest), now=base + timedelta(days=i), daily=True)
        names = sorted(p.name for p in dest.glob("*.tar"))
        assert len(names) == 14
        assert names[0] == "trainer-backup-20260103-000000.tar"
        assert names[-1] == "trainer-backup-20260116-000000.tar"
    finally:
        store.close()


def test_a_manual_export_never_deletes_older_archives(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        first = backup.export_archive(str(out), str(dest), now=base, daily=True)["name"]
        manuals = []
        for i in range(backup.KEEP_MANUAL_ARCHIVES + 2):
            manuals.append(backup.export_archive(
                str(out), str(dest), now=base + timedelta(days=i + 1))["name"])
        names = sorted(p.name for p in dest.glob("*.tar"))
        assert first in names
        assert manuals[0] not in names
        assert manuals[1] not in names
        for n in manuals[2:]:
            assert n in names
        assert len(names) == 1 + backup.KEEP_MANUAL_ARCHIVES
    finally:
        store.close()


def test_manual_archives_are_pruned_among_themselves(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        daily = backup.export_archive(str(out), str(dest), now=base, daily=True)["name"]
        manuals = []
        for i in range(backup.KEEP_MANUAL_ARCHIVES + 3):
            manuals.append(backup.export_archive(
                str(out), str(dest),
                now=base + timedelta(minutes=i + 1))["name"])
        names = set(p.name for p in dest.glob("*.tar"))
        assert daily in names
        dropped = manuals[:3]
        kept = manuals[3:]
        assert len(kept) == backup.KEEP_MANUAL_ARCHIVES
        for n in dropped:
            assert n not in names
        for n in kept:
            assert n in names
    finally:
        store.close()


def test_a_manual_export_within_a_minute_is_refused(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        backup.export_archive(str(out), str(dest), now=base)
        with pytest.raises(BackupError) as caught:
            backup.export_archive(str(out), str(dest), now=base + timedelta(seconds=30))
        assert caught.value.status == 429
        assert "minute" in str(caught.value)
        later = backup.export_archive(str(out), str(dest), now=base + timedelta(seconds=60))
        assert later["name"]
    finally:
        store.close()


def test_a_manual_export_does_not_push_out_daily_archives(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        daily = []
        for i in range(14):
            daily.append(backup.export_archive(
                str(out), str(dest), now=base + timedelta(days=i), daily=True)["name"])
        for i in range(5):
            backup.export_archive(str(out), str(dest), now=base + timedelta(days=20 + i))
        newest_daily = backup.export_archive(
            str(out), str(dest), now=base + timedelta(days=40), daily=True)["name"]
        names = set(p.name for p in dest.glob("*.tar"))
        assert daily[0] not in names
        for n in daily[1:]:
            assert n in names
        assert newest_daily in names
        manuals = [n for n in names if n not in daily and n != newest_daily]
        assert len(manuals) == 5
    finally:
        store.close()


def test_folder_must_already_exist_and_not_be_the_data_dir(tmp_path):
    out = tmp_path / "data"
    out.mkdir()
    with pytest.raises(BackupError):
        backup.save_config(str(out), "relative/backups", True)
    with pytest.raises(BackupError):
        backup.save_config(str(out), str(out), True)
    missing = tmp_path / "nope"
    with pytest.raises(BackupError, match="does not exist"):
        backup.save_config(str(out), str(missing), True)
    sub = out / "backups"
    sub.mkdir()
    cfg = backup.save_config(str(out), str(sub), True)
    assert cfg["dir"] == os.path.realpath(sub)


def test_routes_export_during_daily_off_and_refuse_import_in_a_game(tmp_path, mk_app):
    dest = tmp_path / "backups"
    dest.mkdir()
    app = mk_app()
    ctx = app.state.ctx
    ctx.stats.new_game("A", "501", {}, "ada", "rig", 1.0)
    _throw(ctx.stats, "A")
    (tmp_path / "players.json").write_text(json.dumps([
        {"name": "ada", "npub": None, "last_seen": 1}]))
    client = TestClient(app)

    ctx.local_lb.add({"game_mode": "x01", "metric": 40.0, "player": "ada", "run_id": "A"}, "t")
    club = ctx.groups.add("club", "Club")
    saved = client.post("/backup", json={"dir": str(dest), "daily": False})
    assert saved.status_code == 200
    assert saved.json()["daily"] is False
    exported = client.post("/backup/export")
    assert exported.status_code == 200, exported.text
    name = exported.json()["name"]
    assert (dest / name).is_file()

    ctx.stats.new_game("B", "501", {}, "bea", "rig", 2.0)
    ctx.local_lb.add({"game_mode": "x01", "metric": 90.0, "player": "bea", "run_id": "B"}, "t")
    ctx.groups.remove(club["hash"])
    app.state.test_hooks["st"].game = type("G", (), {"is_over": False})()
    refused = client.post("/backup/import", json={"name": name})
    assert refused.status_code == 409
    assert "finish it" in refused.json()["detail"]
    assert _games(ctx.stats) == ["A", "B"]
    assert list(tmp_path.glob("replaced-*")) == []

    app.state.test_hooks["st"].game = None
    # a visit still on screen is not idle either
    app.state.test_hooks["st"].visit_buf = [{"x": 1}]
    still = client.post("/backup/import", json={"name": name})
    assert still.status_code == 409
    app.state.test_hooks["st"].visit_buf = []

    sneaky = client.post("/backup/import", json={"name": "../" + name})
    assert sneaky.status_code == 400

    brought = client.post("/backup/import", json={"name": name})
    assert brought.status_code == 200, brought.text
    assert _games(ctx.stats) == ["A"]
    assert brought.json()["games"] == 1
    # the board's live objects, not just the files — the next game tags and ranks with these
    assert [r["player"] for r in ctx.local_lb.top("x01", 10)] == ["ada"]
    assert [g["hash"] for g in ctx.groups.list()] == [club["hash"]]


def test_import_reloads_calibration_onto_the_live_board(tmp_path, mk_app):
    dest = tmp_path / "backups"
    dest.mkdir()
    cal = tmp_path / "calibration" / "cam0"
    cal.mkdir(parents=True)
    (cal / "calibration.json").write_text(json.dumps({"cam": 0, "h": [1]}))
    app = mk_app()
    ctx = app.state.ctx
    client = TestClient(app)
    assert client.post("/backup", json={"dir": str(dest), "daily": True}).status_code == 200
    exported = client.post("/backup/export")
    assert exported.status_code == 200, exported.text
    name = exported.json()["name"]
    (cal / "calibration.json").write_text(json.dumps({"cam": 2}))
    calls = []

    class _Source:
        def reload(self):
            calls.append("reload")

    ctx.st.throw_source = _Source()
    brought = client.post("/backup/import", json={"name": name})
    assert brought.status_code == 200, brought.text
    assert json.loads((cal / "calibration.json").read_text())["cam"] == 0
    assert calls == ["reload"]
    assert "calibration" in brought.json()["replaced"]


def test_highscores_and_groups_round_trip_and_reload_in_memory(tmp_path):
    """Moving to a new SD card must not cost the local leaderboard or the group memberships."""
    from trainer.boards import Groups
    from trainer.leaderboard import LocalLeaderboard
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        lb = LocalLeaderboard(str(out))
        lb.add({"game_mode": "x01", "metric": 61.2, "player": "ada", "run_id": "A"}, "t1")
        groups = Groups(str(out))
        joined = groups.add("club night", "Club")
        info = backup.export_archive(str(out), str(dest))
        with tarfile.open(dest / info["name"], "r:") as tar:
            names = set(tar.getnames())
        assert {"highscores.json", "groups.json"} <= names

        lb.add({"game_mode": "x01", "metric": 99.0, "player": "bea", "run_id": "B"}, "t2")
        groups.remove(joined["hash"])
        got = backup.import_archive(str(out), str(dest), info["name"], store,
                                    leaderboard=lb, groups=groups)
        assert [r["player"] for r in lb.top("x01", 10)] == ["ada"]
        assert [g["hash"] for g in groups.list()] == [joined["hash"]]
        assert "highscores.json" in got["replaced"] and "groups.json" in got["replaced"]
        aside = out / got["aside"]
        assert {"bea"} <= {r["player"] for r in
                           json.loads((aside / "highscores.json").read_text())["x01"]}
        assert json.loads((aside / "groups.json").read_text()) == []
    finally:
        store.close()


def test_an_archive_without_highscores_or_groups_leaves_them(tmp_path):
    """A 0.9.142 archive has neither file: importing it must not wipe either."""
    from trainer.boards import Groups
    from trainer.leaderboard import LocalLeaderboard
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        info = backup.export_archive(str(out), str(dest))
        lb = LocalLeaderboard(str(out))
        lb.add({"game_mode": "x01", "metric": 50.0, "player": "ada", "run_id": "A"}, "t")
        groups = Groups(str(out))
        groups.add("pub", "Pub")
        got = backup.import_archive(str(out), str(dest), info["name"], store,
                                    leaderboard=lb, groups=groups)
        assert got["replaced"] == ["stats.db"]
        assert [r["player"] for r in lb.top("x01", 10)] == ["ada"]
        assert len(groups.list()) == 1
        assert len(json.loads((out / "groups.json").read_text())) == 1
    finally:
        store.close()


@pytest.mark.parametrize("name,body", [
    ("highscores.json", "[]"),
    ("highscores.json", '{"x01": {"player": "ada"}}'),
    ("highscores.json", '{"x01": ["not a row"]}'),
    ("groups.json", "{}"),
    ("groups.json", '[{"name": "no hash"}]'),
    ("groups.json", "not json"),
])
def test_a_malformed_highscores_or_groups_file_refuses_the_whole_import(tmp_path, name, body):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        info = backup.export_archive(str(out), str(dest))
        bad = dest / "trainer-backup-20990101-000000.tar"
        with tarfile.open(dest / info["name"], "r:") as src:
            members = [(m.name, _read(src, m)) for m in src.getmembers()]
        _tar(bad, members + [(name, body)])
        store.new_game("B", "501", {}, "bea", "rig", 2.0)
        with pytest.raises(BackupError):
            backup.import_archive(str(out), str(dest), bad.name, store)
        assert _games(store) == ["A", "B"]
        assert list(out.glob("replaced-*")) == []
    finally:
        store.close()


def _archive_of(dest, name, db_path):
    """A hand-made archive holding only `db_path` as stats.db (plus a manifest)."""
    with tarfile.open(dest / name, "w:") as tar:
        tar.add(str(db_path), arcname="stats.db")
        raw = json.dumps({"version": 1}).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size = len(raw)
        tar.addfile(info, io.BytesIO(raw))


def test_a_backup_from_an_older_schema_imports_and_keeps_working(tmp_path):
    """A backup written before the 0.7.45 columns existed: the store migrates it on reopen,
    so the next dart writes instead of failing on a missing column."""
    import sqlite3
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        old = tmp_path / "old.db"
        con = sqlite3.connect(old)
        for (sql,) in sqlite3.connect(str(out / "stats.db")).execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND sql IS NOT NULL"):
            con.execute(sql)
        con.execute("INSERT INTO games(run_id, mode, config, player, rig_id, started_ts, status)"
                    " VALUES ('OLD', '501', '{}', 'ada', 'rig', 1.0, 'finished')")
        con.commit()
        # drop the two newest columns the way an old rig never had them
        for col in ("miss_mass", "confidence"):
            con.execute("ALTER TABLE throws DROP COLUMN %s" % col)
        con.commit()
        con.close()
        _archive_of(dest, "trainer-backup-20200101-000000.tar", old)

        backup.import_archive(str(out), str(dest), "trainer-backup-20200101-000000.tar", store)
        assert _games(store) == ["OLD"]
        store.new_game("NEXT", "501", {}, "ada", "rig", 2.0)
        _throw(store, "NEXT")
        assert store.throws("NEXT")[0]["score"] == "T20"
    finally:
        store.close()


def test_a_corrupt_database_is_refused_with_a_readable_error(tmp_path, mk_app):
    """Not a 500: the tablet shows the detail, and the board keeps its own games."""
    dest = tmp_path / "backups"
    dest.mkdir()
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"SQLite format 3\x00" + b"\x07" * 4000)
    _archive_of(dest, "trainer-backup-20200101-000000.tar", bad)
    app = mk_app()
    ctx = app.state.ctx
    ctx.stats.new_game("A", "501", {}, "ada", "rig", 1.0)
    client = TestClient(app)
    assert client.post("/backup", json={"dir": str(dest), "daily": True}).status_code == 200

    got = client.post("/backup/import", json={"name": "trainer-backup-20200101-000000.tar"})
    assert got.status_code == 400, got.text
    assert "database" in got.json()["detail"]
    assert _games(ctx.stats) == ["A"]
    assert list(tmp_path.glob("replaced-*")) == []


def test_a_game_running_when_the_backup_was_taken_is_offered_for_resume(tmp_path, mk_app):
    """The daily copy can land mid-game. After import that game is the board's unfinished
    game again — offered, never auto-started."""
    dest = tmp_path / "backups"
    dest.mkdir()
    app = mk_app()
    ctx = app.state.ctx
    client = TestClient(app)
    assert client.post("/backup", json={"dir": str(dest), "daily": True}).status_code == 200
    ctx.stats.new_game("MID", "x01", {"players": ["ada"]}, "ada", "rig", 1.0)
    _throw(ctx.stats, "MID", "T20")
    name = client.post("/backup/export").json()["name"]
    ctx.stats.finish_game("MID", 3.0, 60.0, "higher_better", {})
    assert client.get("/game/resumable").json().get("resumable") in (None, False)

    assert client.post("/backup/import", json={"name": name}).status_code == 200
    offered = client.get("/game/resumable").json()
    assert offered.get("resumable"), offered
    assert ctx.st.game is None


def test_set_aside_copies_are_never_deleted(tmp_path):
    """Never throw away data: every import's previous copies stay in their own folder."""
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        name = backup.export_archive(str(out), str(dest))["name"]
        for _ in range(5):
            backup.import_archive(str(out), str(dest), name, store)
        assert len(list(out.glob("replaced-*"))) == 5
    finally:
        store.close()


def test_the_daily_job_fails_loudly_on_a_real_error(tmp_path, capsys):
    """Nothing to do exits 0; a database that cannot be copied exits 1 so the unit shows failed."""
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    assert backup.main(["--out-dir", str(out)]) == 0
    backup.save_config(str(out), str(dest), True)
    (out / "stats.db").write_bytes(b"not a database at all" * 100)
    assert backup.main(["--out-dir", str(out)]) == 1
    assert list(dest.glob("trainer-backup-*")) == []


# --- key backups (0.9.145) ------------------------------------------------------------------
_NSEC = "nsec1" + "q" * 58
_NSEC_B = "nsec1" + "p" * 58


def _keyed_board(root, name, token="rig_OLDBOARDTOKEN123"):
    out = root / name
    out.mkdir()
    (out / ".central-token").write_text(token)
    os.chmod(out / ".central-token", 0o600)
    (out / "board_pair.json").write_text(json.dumps({"status": "active", "pair_token": "pt-1"}))
    (out / "identities").mkdir()
    (out / "identities" / "ada.nsec").write_text(_NSEC)
    return out


def _mode(p):
    return os.stat(p).st_mode & 0o777


def test_a_key_backup_moves_the_board_to_a_new_card(tmp_path):
    """The new card enrolled itself under a derived id; importing the old
    board's key backup puts its key, pairing and player keys back and records its id."""
    from trainer.__main__ import _resolve_rig_id
    old = _keyed_board(tmp_path, "old")
    dest = tmp_path / "backups"
    dest.mkdir()
    store = StatsStore(str(old))
    try:
        store.new_game("A", "501", {}, "ada", "seat-n2", 1.0)
        info = backup.export_archive(str(old), str(dest), keys_rig_id="seat-n2")
    finally:
        store.close()
    assert info["name"].endswith("-keys.tar")
    assert _mode(dest / info["name"]) == 0o600
    assert info["keys"] == {"rig_id": "seat-n2", "sealed": False, "board_key": True,
                            "pairing": True, "players": 1, "board_key_in_config": False}
    with tarfile.open(dest / info["name"]) as tar:
        assert {"keys/central-token", "keys/board_pair.json",
                "keys/identities/ada.nsec"} <= set(tar.getnames())

    new = tmp_path / "new"
    new.mkdir()
    (new / ".central-token").write_text("rig_NEWCARDTOKEN456")
    machine = tmp_path / "machine-id"
    machine.write_text("7d7d7d7d7d7d00000000000000000000\n")
    from trainer.__main__ import _keyed_rig_id
    new_id = _keyed_rig_id("7d7d7d7d7d7d00000000000000000000")
    assert _resolve_rig_id("auto", str(new), str(machine)) == new_id
    store = StatsStore(str(new))
    try:
        got = backup.import_archive(str(new), str(dest), info["name"], store,
                                    rig_id=new_id, rig_id_auto=True)
        assert _games(store) == ["A"]
    finally:
        store.close()
    assert got["keys"]["action"] == "restore" and got["keys"]["restart"] is True
    assert (new / ".central-token").read_text() == "rig_OLDBOARDTOKEN123"
    assert _mode(new / ".central-token") == 0o600
    from trainer.identity import key_path
    assert _mode(key_path(str(new), "ada")) == 0o600
    assert json.loads((new / "board_pair.json").read_text())["pair_token"] == "pt-1"
    # The new card's own key is set aside, never deleted.
    assert (new / got["aside"] / ".central-token").read_text() == "rig_NEWCARDTOKEN456"
    # Next start: the restored id wins over the new machine id; a configured id still wins.
    assert _resolve_rig_id("auto", str(new), str(machine)) == "seat-n2"
    assert _resolve_rig_id("someone-else", str(new), str(machine)) == "someone-else"


def test_a_password_seals_the_keys_and_only_the_keys(tmp_path):
    out = _keyed_board(tmp_path, "data")
    dest = tmp_path / "backups"
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "seat-n2", 1.0)
        info = backup.export_archive(str(out), str(dest), keys_rig_id="seat-n2",
                                     password="darts at the pub")
        raw = (dest / info["name"]).read_bytes()
        assert b"rig_OLDBOARDTOKEN123" not in raw and _NSEC.encode() not in raw
        with tarfile.open(dest / info["name"]) as tar:
            names = set(tar.getnames())
        assert "keys.enc" in names and not any(n.startswith("keys/") for n in names)
        listed = backup.list_archives(str(dest))[0]
        assert listed["keys"] == "sealed" and listed["rig_id"] == "seat-n2" and listed["games"] == 1

        (out / ".central-token").write_text("rig_CHANGED")
        store.new_game("B", "501", {}, "bea", "seat-n2", 2.0)
        for pw, why in (("", "locked"), ("wrong password!", "wrong key password")):
            with pytest.raises(BackupError, match=why):
                backup.import_archive(str(out), str(dest), info["name"], store,
                                      rig_id="seat-n2", password=pw)
            assert _games(store) == ["A", "B"]                # nothing was touched
            assert (out / ".central-token").read_text() == "rig_CHANGED"
        got = backup.import_archive(str(out), str(dest), info["name"], store,
                                    rig_id="seat-n2", password="darts at the pub")
        assert got["keys"]["action"] == "same"
        assert (out / ".central-token").read_text() == "rig_OLDBOARDTOKEN123"
        assert not (out / backup.RESTORED_RIG_ID).exists()
    finally:
        store.close()


def test_a_short_password_or_a_password_without_keys_is_refused(tmp_path):
    out = _keyed_board(tmp_path, "data")
    dest = tmp_path / "backups"
    dest.mkdir()
    StatsStore(str(out)).close()
    with pytest.raises(BackupError, match="at least 8"):
        backup.export_archive(str(out), str(dest), keys_rig_id="seat-n2", password="short")
    with pytest.raises(BackupError, match="only applies"):
        backup.export_archive(str(out), str(dest), password="long enough pw")
    assert backup.list_archives(str(dest)) == []


def test_no_crypto_library_says_so_and_plain_keys_still_work(tmp_path, monkeypatch):
    import sys
    out = _keyed_board(tmp_path, "data")
    dest = tmp_path / "backups"
    dest.mkdir()
    StatsStore(str(out)).close()
    monkeypatch.setitem(sys.modules, "cryptography.hazmat.primitives.ciphers.aead", None)
    with pytest.raises(BackupError, match="python3-cryptography") as e:
        backup.export_archive(str(out), str(dest), keys_rig_id="seat-n2", password="long enough pw")
    assert e.value.status == 501
    assert backup.export_archive(str(out), str(dest), keys_rig_id="seat-n2")["keys"]["sealed"] is False


def test_a_configured_other_id_gets_player_keys_only(tmp_path):
    """DT_RIG_ID names a different board: switching its key would 403 a working board."""
    old = _keyed_board(tmp_path, "old")
    dest = tmp_path / "backups"
    dest.mkdir()
    StatsStore(str(old)).close()
    info = backup.export_archive(str(old), str(dest), keys_rig_id="seat-n2")
    new = tmp_path / "new"
    new.mkdir()
    (new / ".central-token").write_text("rig_KEEPME")
    store = StatsStore(str(new))
    try:
        got = backup.import_archive(str(new), str(dest), info["name"], store,
                                    rig_id="toms-rig", rig_id_auto=False)
    finally:
        store.close()
    assert got["keys"]["action"] == "set_config" and got["keys"]["rig_id"] == "seat-n2"
    assert got["keys"]["board_key"] is False and got["keys"]["pairing"] is False
    assert got["keys"]["players"] == 1
    assert (new / ".central-token").read_text() == "rig_KEEPME"
    assert not (new / "board_pair.json").exists()
    assert not (new / backup.RESTORED_RIG_ID).exists()
    from trainer.identity import key_path
    assert open(key_path(str(new), "ada")).read() == _NSEC


def test_an_existing_player_key_is_set_aside_not_lost(tmp_path):
    old = _keyed_board(tmp_path, "old")
    (old / "identities" / "bea.nsec").write_text(_NSEC_B)
    dest = tmp_path / "backups"
    dest.mkdir()
    StatsStore(str(old)).close()
    info = backup.export_archive(str(old), str(dest), keys_rig_id="seat-n2")
    new = tmp_path / "new"
    (new / "identities").mkdir(parents=True)
    (new / "identities" / "ada.nsec").write_text(_NSEC_B)
    (new / "identities" / "cid.nsec").write_text(_NSEC)
    store = StatsStore(str(new))
    try:
        got = backup.import_archive(str(new), str(dest), info["name"], store, rig_id="seat-n2")
    finally:
        store.close()
    from trainer.identity import key_path
    assert open(key_path(str(new), "ada")).read() == _NSEC
    assert (new / got["aside"] / "identities" / "ada.nsec").read_text() == _NSEC_B
    assert open(key_path(str(new), "cid")).read() == _NSEC      # not in the archive: kept
    assert open(key_path(str(new), "bea")).read() == _NSEC_B


@pytest.mark.parametrize("member,body,why", [
    ("keys/central-token", "two words", "board key"),
    ("keys/board_pair.json", "[1]", "pairing"),
    ("keys/identities/ada.nsec", "SECRET WORDS", "player key"),
    ("keys/identities/../x.nsec", _NSEC, "not allowed"),
])
def test_a_damaged_key_refuses_the_whole_import(tmp_path, member, body, why):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "seat-n2", 1.0)
        info = backup.export_archive(str(out), str(dest))
        with tarfile.open(dest / info["name"]) as tar:
            db = _read(tar, "stats.db")
        bad = dest / "trainer-backup-20200101-000000-keys.tar"
        _tar(bad, [("stats.db", db), (member, body),
                   ("manifest.json", json.dumps({"rig_id": "seat-n2", "keys": "plain"}))])
        store.new_game("B", "501", {}, "bea", "seat-n2", 2.0)
        with pytest.raises(BackupError, match=why):
            backup.import_archive(str(out), str(dest), bad.name, store, rig_id="seat-n2")
        assert _games(store) == ["A", "B"]
        assert not (out / ".central-token").exists()
    finally:
        store.close()


def test_the_daily_run_never_writes_keys_and_never_prunes_a_key_backup(tmp_path):
    out = _keyed_board(tmp_path, "data")
    dest = tmp_path / "backups"
    dest.mkdir()
    StatsStore(str(out)).close()
    backup.save_config(str(out), str(dest), True)
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    kept = backup.export_archive(str(out), str(dest), now=t0, keys_rig_id="seat-n2")["name"]
    for i in range(backup.KEEP_ARCHIVES + 2):
        backup.export_archive(str(out), str(dest), now=t0 + timedelta(days=i + 1), daily=True)
    assert backup.run_daily(str(out)) == 0
    names = sorted(os.listdir(dest))
    assert kept in names
    plain = [n for n in names if not n.endswith("-keys.tar")]
    assert len(plain) == backup.KEEP_ARCHIVES
    for n in plain:
        with tarfile.open(dest / n) as tar:
            assert not any(m.startswith("keys") for m in tar.getnames())


def test_an_unwritable_folder_names_the_user_and_the_fix(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root writes anywhere")
    out = tmp_path / "data"
    out.mkdir()
    locked = tmp_path / "locked"
    locked.mkdir()
    os.chmod(locked, 0o500)
    try:
        with pytest.raises(BackupError, match="sudo chown") as e:
            backup.check_dir(str(locked), str(out))
        assert backup._user() in str(e.value)
    finally:
        os.chmod(locked, 0o700)


def test_a_failed_key_export_leaves_bindings_as_they_were(tmp_path, mk_app):
    from trainer import identity
    if not identity.AVAILABLE:
        pytest.skip("crypto libraries not installed")
    dest = tmp_path / "backups"
    dest.mkdir()
    app = mk_app()
    client = TestClient(app)
    assert client.post("/identity/new", json={"player": "Ann"}).status_code == 200
    npub = client.get("/identity/status", params={"player": "Ann"}).json()["npub"]
    assert client.post("/backup", json={"dir": str(dest), "daily": False}).status_code == 200
    before = app.state.ctx.bindings.left_board(npub)
    short = client.post("/backup/export", json={"keys": True, "password": "abc"})
    assert short.status_code == 400
    assert app.state.ctx.bindings.left_board(npub) == before
    assert list(dest.glob("*.tar")) == []


def test_routes_export_and_import_keys_without_logging_the_password(tmp_path, mk_app, capsys):
    dest = tmp_path / "backups"
    dest.mkdir()
    app = mk_app()
    ctx = app.state.ctx
    ctx.stats.new_game("A", "501", {}, "ada", ctx.rig_id, 1.0)
    (tmp_path / ".central-token").write_text("rig_ROUTETOKEN789")
    client = TestClient(app)
    assert client.post("/backup", json={"dir": str(dest), "daily": False}).status_code == 200
    short = client.post("/backup/export", json={"keys": True, "password": "abc"})
    assert short.status_code == 400 and "at least 8" in short.json()["detail"]
    made = client.post("/backup/export", json={"keys": True, "password": "pub night 42"})
    assert made.status_code == 200, made.text
    name = made.json()["name"]
    assert made.json()["keys"]["sealed"] is True and made.json()["keys"]["board_key"] is True
    listed = client.get("/backup").json()["archives"]
    assert listed[0]["name"] == name and listed[0]["keys"] == "sealed"

    locked = client.post("/backup/import", json={"name": name})
    assert locked.status_code == 400 and "locked" in locked.json()["detail"]
    brought = client.post("/backup/import", json={"name": name, "password": "pub night 42"})
    assert brought.status_code == 200, brought.text
    assert brought.json()["keys"]["action"] == "same"
    logged = capsys.readouterr()
    assert "pub night 42" not in logged.out + logged.err
    assert "rig_ROUTETOKEN789" not in logged.out + logged.err


def test_plain_export_still_takes_no_body(tmp_path, mk_app):
    dest = tmp_path / "backups"
    dest.mkdir()
    app = mk_app()
    app.state.ctx.stats.new_game("A", "501", {}, "ada", "rig", 1.0)
    client = TestClient(app)
    client.post("/backup", json={"dir": str(dest), "daily": False})
    made = client.post("/backup/export")
    assert made.status_code == 200 and "keys" not in made.json()
    assert not made.json()["name"].endswith("-keys.tar")


def test_plain_export_route_refuses_a_second_export_within_a_minute(tmp_path, mk_app):
    dest = tmp_path / "backups"
    dest.mkdir()
    app = mk_app()
    app.state.ctx.stats.new_game("A", "501", {}, "ada", "rig", 1.0)
    client = TestClient(app)
    client.post("/backup", json={"dir": str(dest), "daily": False})
    first = client.post("/backup/export")
    assert first.status_code == 200
    again = client.post("/backup/export")
    assert again.status_code == 429
    assert "minute" in again.json()["detail"]
    names = [p.name for p in dest.glob("trainer-backup-*.tar")]
    assert first.json()["name"] in names
    assert len(names) == 1


def test_a_key_backup_the_board_cannot_read_says_how_to_fix_it(tmp_path, monkeypatch):
    """Copied in with `sudo cp`, a 0600 key backup belongs to root: say whose it must be."""
    out = _keyed_board(tmp_path, "data")
    dest = tmp_path / "backups"
    dest.mkdir()
    StatsStore(str(out)).close()
    name = backup.export_archive(str(out), str(dest), keys_rig_id="seat-n2")["name"]
    real_open = tarfile.open

    def denied(path=None, *a, **k):
        if path is not None and str(path).endswith(name):
            raise PermissionError(13, "Permission denied")
        return real_open(path, *a, **k)
    monkeypatch.setattr(backup.tarfile, "open", denied)
    assert backup.list_archives(str(dest))[0]["unreadable"] is True
    store = StatsStore(str(out))
    try:
        with pytest.raises(BackupError, match="sudo chown") as e:
            backup.import_archive(str(out), str(dest), name, store, rig_id="seat-n2")
        assert e.value.status == 400 and name in str(e.value)
    finally:
        store.close()


def test_a_guest_key_is_never_in_a_backup(tmp_path):
    """Identity: a guest pass's key lives in guests/ and never leaves the board."""
    os.makedirs(tmp_path / "guests")
    (tmp_path / "guests" / "g1.json").write_text(json.dumps({"guest_sk": "ff" * 32}))
    os.makedirs(tmp_path / "identities")
    (tmp_path / "identities" / "alex.nsec").write_text("nsec1x")
    names = [n for _p, n in backup._collect_keys(str(tmp_path))]
    assert names and not any("guest" in n for n in names)


def test_a_restored_guest_row_shows_locked(tmp_path):
    """A backup brings players.json (with a guest row) but no pass file: the guest is locked."""
    pytest.importorskip("coincurve")
    from trainer.tests.test_guest_roster import _Sub
    from trainer.tests.test_identity_endpoints import _frames
    from trainer.server import create_app
    r = Roster(str(tmp_path))
    r.remember_guest(type("E", (), {"display": "Jöhn", "parent_npub": "npub1x", "grant_id": "g1", "exp": 9e9})())
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=_Sub(),
                              telemetry_start=False, rig_id="seat-n1"))
    s = c.get("/identity/status", params={"player": "Jöhn"}).json()
    assert s["guest"] is True and s["locked"] is True


@pytest.mark.parametrize("member", [
    "keys/identities//pwn.nsec",
    "keys//identities/pwn.nsec",
    "keys/rig-aside//" + ("ab" * 32) + ".nsec",
])
def test_a_key_member_with_an_empty_path_segment_is_refused(tmp_path, member):
    """An empty segment used to pass validation, then _key_dest sliced a leading slash
    and wrote outside the data folder."""
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    outside = tmp_path / "outside"
    out.mkdir()
    dest.mkdir()
    outside.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "seat-n2", 1.0)
        info = backup.export_archive(str(out), str(dest))
        with tarfile.open(dest / info["name"]) as tar:
            db_file = tar.extractfile("stats.db")
            assert db_file is not None
            db = db_file.read()
        bad = dest / "trainer-backup-20200101-000000-keys.tar"
        _tar(bad, [("stats.db", db), (member, _NSEC),
                   ("manifest.json", json.dumps({"rig_id": "seat-n2", "keys": "plain"}))])
        before = {p.relative_to(tmp_path) for p in tmp_path.rglob("*") if p.is_file()}
        with pytest.raises(BackupError):
            backup.import_archive(str(out), str(dest), bad.name, store, rig_id="seat-n2")
        after = {p.relative_to(tmp_path) for p in tmp_path.rglob("*") if p.is_file()}
        leaked = [p for p in after - before if not str(p).startswith("data/")
                  and not str(p).startswith("backups/")]
        assert leaked == []
        assert list(outside.iterdir()) == []
        assert not (tmp_path / "pwn.nsec").exists()
        assert not (out / "pwn.nsec").exists()
        assert _games(store) == ["A"]
    finally:
        store.close()


def test_plain_manual_archives_are_pruned_and_key_archives_are_not(tmp_path):
    out = _keyed_board(tmp_path, "data")
    dest = tmp_path / "backups"
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "seat-n2", 1.0)
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        manuals = []
        keys = []
        for i in range(backup.KEEP_MANUAL_ARCHIVES + 2):
            manuals.append(backup.export_archive(
                str(out), str(dest), now=base + timedelta(minutes=i + 1))["name"])
            keys.append(backup.export_archive(
                str(out), str(dest), now=base + timedelta(minutes=i + 1, seconds=30),
                keys_rig_id="seat-n2")["name"])
        names = set(p.name for p in dest.glob("*.tar"))
        assert manuals[0] not in names
        assert manuals[1] not in names
        for n in manuals[2:]:
            assert n in names
        for n in keys:
            assert n in names
    finally:
        store.close()


def test_a_new_manual_key_export_is_refused_when_twenty_are_already_there(tmp_path):
    out = _keyed_board(tmp_path, "data")
    dest = tmp_path / "backups"
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "seat-n2", 1.0)
        for i in range(backup.KEEP_KEY_ARCHIVES):
            (dest / ("trainer-backup-20260101-%06d-keys.tar" % i)).write_bytes(b"x")
        with pytest.raises(BackupError, match="There are 20 key backups"):
            backup.export_archive(str(out), str(dest), keys_rig_id="seat-n2")
        assert len(list(dest.glob("*-keys.tar"))) == backup.KEEP_KEY_ARCHIVES
    finally:
        store.close()


def test_a_plain_export_does_not_hold_off_a_key_export(tmp_path):
    """The one-minute gap is per kind: a plain export must not block a key export, or the reverse."""
    out = _keyed_board(tmp_path, "data")
    dest = tmp_path / "backups"
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "seat-n2", 1.0)
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        backup.export_archive(str(out), str(dest), now=base)
        keys = backup.export_archive(
            str(out), str(dest), now=base + timedelta(seconds=10), keys_rig_id="seat-n2")
        assert keys["name"].endswith("-keys.tar")
        with pytest.raises(BackupError) as caught:
            backup.export_archive(
                str(out), str(dest), now=base + timedelta(seconds=20), keys_rig_id="seat-n2")
        assert caught.value.status == 429
        plain = backup.export_archive(str(out), str(dest), now=base + timedelta(seconds=70))
        assert plain["name"]
        again = backup.export_archive(
            str(out), str(dest), now=base + timedelta(seconds=80), keys_rig_id="seat-n2")
        assert again["name"].endswith("-keys.tar")
    finally:
        store.close()


def test_a_private_restore_creates_incoming_0600(tmp_path, monkeypatch):
    """A restored secret must be 0600 from the first byte of the incoming file, including undo."""
    old_umask = os.umask(0o022)
    try:
        old = _keyed_board(tmp_path, "old")
        dest = tmp_path / "backups"
        dest.mkdir()
        store = StatsStore(str(old))
        try:
            store.new_game("A", "501", {}, "ada", "seat-n2", 1.0)
            info = backup.export_archive(str(old), str(dest), keys_rig_id="seat-n2")
        finally:
            store.close()

        new = tmp_path / "new"
        new.mkdir()
        (new / ".central-token").write_text("rig_NEWCARDTOKEN456")
        os.chmod(new / ".central-token", 0o600)
        seen = []
        opened = []
        real_replace = os.replace
        real_open = os.open

        def spy(src, dst):
            if str(src).endswith(".incoming") and os.path.isfile(src):
                seen.append((os.path.basename(str(dst)), os.stat(src).st_mode & 0o777))
            return real_replace(src, dst)

        def spy_open(path, flags, mode=0o777, *args, **kwargs):
            if str(path).endswith(".incoming"):
                opened.append((os.path.basename(str(path)), mode))
            return real_open(path, flags, mode, *args, **kwargs)

        monkeypatch.setattr(os, "replace", spy)
        monkeypatch.setattr(os, "open", spy_open)
        store = StatsStore(str(new))
        try:
            backup.import_archive(str(new), str(dest), info["name"], store,
                                  rig_id="seat-n2", rig_id_auto=True)
        finally:
            store.close()
        private_names = {".central-token", "ada.nsec", ".rig-key", "board_pair.json"}
        private = [mode for name, mode in seen
                   if name in private_names or name.endswith(".nsec")]
        assert private, seen
        assert all(mode == 0o600 for mode in private), seen
        created = [mode for name, mode in opened
                   if name[:-len(".incoming")] in private_names
                   or name.endswith(".nsec.incoming")]
        assert created, opened
        assert all(mode == 0o600 for mode in created), opened

        seen.clear()
        opened.clear()
        calls = {"n": 0}
        orig = backup._replace_file

        def boom(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] >= 3:
                raise OSError("no space")
            return orig(*args, **kwargs)

        monkeypatch.setattr(backup, "_replace_file", boom)
        newer = tmp_path / "newer"
        newer.mkdir()
        (newer / ".central-token").write_text("rig_NEWCARDTOKEN456")
        os.chmod(newer / ".central-token", 0o600)
        store = StatsStore(str(newer))
        try:
            with pytest.raises(BackupError, match="previous copies are back"):
                backup.import_archive(str(newer), str(dest), info["name"], store,
                                      rig_id="seat-n2", rig_id_auto=True)
        finally:
            store.close()
        undo_private = [mode for name, mode in seen
                        if name in private_names or name.endswith(".nsec")]
        assert undo_private, seen
        assert all(mode == 0o600 for mode in undo_private), seen
        undo_created = [mode for name, mode in opened
                        if name[:-len(".incoming")] in private_names
                        or name.endswith(".nsec.incoming")]
        assert undo_created, opened
        assert all(mode == 0o600 for mode in undo_created), opened
    finally:
        os.umask(old_umask)


def _foreign_archive(dest, name="trainer-backup-20250101-000000.tar"):
    """A file the program did not write: backup-shaped name, no manifest."""
    path = dest / name
    _tar(str(path), [("notes.txt", b"not a backup")])
    return path


def test_a_foreign_archive_does_not_block_a_manual_export(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        foreign = _foreign_archive(dest)
        info = backup.export_archive(str(out), str(dest),
                                     now=datetime(2026, 1, 2, tzinfo=timezone.utc))
        assert info["name"]
        assert foreign.is_file()
    finally:
        store.close()


def test_a_daily_export_prunes_real_dailies_and_leaves_a_foreign_file(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        foreign = _foreign_archive(dest)
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        names = []
        for i in range(16):
            names.append(backup.export_archive(
                str(out), str(dest), now=base + timedelta(days=i), daily=True)["name"])
        kept = sorted(p.name for p in dest.glob("trainer-backup-*.tar") if p.name != foreign.name)
        assert foreign.is_file()
        assert len(kept) == 14
        assert names[0] not in kept
        assert names[1] not in kept
        assert names[-1] in kept
    finally:
        store.close()


def test_an_unreadable_archive_is_not_counted_or_pruned(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        bad = dest / "trainer-backup-20250102-000000.tar"
        bad.write_bytes(b"not a tar")
        info = backup.export_archive(str(out), str(dest),
                                     now=datetime(2026, 1, 3, tzinfo=timezone.utc))
        assert info["name"]
        assert bad.is_file()
        base = datetime(2026, 1, 4, tzinfo=timezone.utc)
        for i in range(15):
            backup.export_archive(
                str(out), str(dest), now=base + timedelta(days=i), daily=True)
        assert bad.is_file()
    finally:
        store.close()


def test_a_manifest_without_a_trigger_stays_daily(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "ada", "rig", 1.0)
        old = dest / "trainer-backup-20250101-000000.tar"
        _tar(str(old), [("manifest.json", json.dumps({"games": 1, "throws": 0}))])
        base = datetime(2026, 1, 2, tzinfo=timezone.utc)
        for i in range(14):
            backup.export_archive(str(out), str(dest), now=base + timedelta(days=i), daily=True)
        assert not old.exists()
    finally:
        store.close()


def test_settings_json_goes_into_the_backup_and_the_restore(tmp_path):
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    (out / "settings.json").write_text(json.dumps({"send_dart_photos": False}))
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "Ann", "rig", 1.0)
        info = backup.export_archive(str(out), str(dest))
        with tarfile.open(dest / info["name"], "r:") as tar:
            assert "settings.json" in tar.getnames()
        (out / "settings.json").write_text(json.dumps({"send_dart_photos": True}))
        backup.import_archive(str(out), str(dest), info["name"], store)
        assert json.loads((out / "settings.json").read_text())["send_dart_photos"] is False
    finally:
        store.close()


def test_a_restored_damaged_settings_file_reads_as_off(tmp_path):
    from trainer.photo_pref import PhotoPref
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    (out / "settings.json").write_text("{not json")
    store = StatsStore(str(out))
    try:
        store.new_game("A", "501", {}, "Ann", "rig", 1.0)
        info = backup.export_archive(str(out), str(dest))
        (out / "settings.json").write_text(json.dumps({"send_dart_photos": True}))
        backup.import_archive(str(out), str(dest), info["name"], store)
        pref = PhotoPref(str(out))
        assert pref.sending() is False
        assert pref.damaged is True
    finally:
        store.close()


def test_a_backup_is_not_restored_into_a_running_calibration(tmp_path, mk_app):
    dest = tmp_path / "backups"
    dest.mkdir()
    app = mk_app()
    client = TestClient(app)
    assert client.post("/backup", json={"dir": str(dest), "daily": False}).status_code == 200
    name = client.post("/backup/export").json()["name"]
    with app.state.ctx.calibration_lock:
        r = client.post("/backup/import", json={"name": name})
    assert r.status_code == 409 and "calibration is running" in r.json()["detail"]
    assert client.post("/backup/import", json={"name": name}).status_code == 200
