"""signed_events + games.source_event_id: additive, verified, idempotent."""
import json
import sqlite3

import pytest

from trainer.ocd_verify import RulesError, event_id, set_schnorr_verifier
from trainer.stats.store import StatsStore

PK = "ab" * 32
OTHER = "cd" * 32
SIG = "ef" * 64
GID = "r-" + "12" * 12


@pytest.fixture(autouse=True)
def _hook():
    set_schnorr_verifier(lambda _pk, _msg, sig: sig == SIG)
    yield
    set_schnorr_verifier(None)


def _evt(kind: int, tags: list, content: str = "", created_at: int = 1700000000,
         pubkey: str = PK, sig: str = SIG) -> dict:
    evt: dict = {
        "pubkey": pubkey,
        "created_at": created_at,
        "kind": kind,
        "tags": tags,
        "content": content,
        "sig": sig,
        "id": "",
    }
    evt["id"] = event_id(evt)
    return evt


def _result(created_at: int = 1700000000, pubkey: str = PK, gid: str = GID) -> dict:
    content = json.dumps({"rules": "ocd-rules-1", "v": 1}, sort_keys=True, separators=(",", ":"))
    return _evt(1701, [["run", gid], ["m", "x01"], ["e", "ab" * 32]], content, created_at, pubkey)


def test_old_stats_db_gains_the_table_and_a_second_open_changes_nothing(tmp_path) -> None:
    db_path = tmp_path / "stats.db"
    con = sqlite3.connect(db_path)
    con.executescript("""
      CREATE TABLE games (
        run_id TEXT PRIMARY KEY, mode TEXT NOT NULL, config TEXT, player TEXT NOT NULL,
        rig_id TEXT, started_ts REAL NOT NULL, ended_ts REAL,
        status TEXT NOT NULL DEFAULT 'active', metric REAL, metric_kind TEXT, summary TEXT,
        tracked INTEGER NOT NULL DEFAULT 1);
      CREATE TABLE throws (
        id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, round_idx INTEGER NOT NULL,
        dart_in_visit INTEGER NOT NULL, captured_ts REAL NOT NULL, score TEXT NOT NULL,
        sector INTEGER, ring TEXT NOT NULL, x_mm REAL, y_mm REAL, proposed_x_mm REAL,
        proposed_y_mm REAL, source TEXT, corrected INTEGER DEFAULT 0, late_add INTEGER DEFAULT 0,
        voided INTEGER DEFAULT 0, backfilled INTEGER DEFAULT 0, bounce INTEGER DEFAULT 0,
        model_version TEXT, context TEXT, calibration_id TEXT, confidence REAL,
        miss_mass REAL, capture_id TEXT);
    """)
    con.execute(
        "INSERT INTO games (run_id, mode, player, started_ts, status, tracked)"
        " VALUES ('pub-pi-session-3','x01','ann',1.0,'finished',1)")
    con.commit()
    con.close()

    store = StatsStore(str(tmp_path))
    try:
        assert store._conn is not None
        gcols = {r[1] for r in store._conn.execute("PRAGMA table_info(games)")}
        assert "source_event_id" in gcols
        names = {r[0] for r in store._conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','index')")}
        assert {"signed_events", "ix_signed_events_gid", "ix_signed_events_kind",
                "ix_signed_events_pass"} <= names
        row = store._conn.execute(
            "SELECT run_id, source_event_id FROM games WHERE run_id='pub-pi-session-3'"
        ).fetchone()
        assert row[0] == "pub-pi-session-3" and row[1] is None
        assert store.add_signed_event(_result(), received_ts=1.5) is True
        store.close()

        def master() -> list:
            c = sqlite3.connect(db_path)
            try:
                return c.execute(
                    "SELECT type, name, sql FROM sqlite_master ORDER BY type, name"
                ).fetchall()
            finally:
                c.close()

        before = master()
        again = StatsStore(str(tmp_path))
        try:
            again.close()
        finally:
            pass
        assert master() == before
        kept = StatsStore(str(tmp_path))
        try:
            got = kept.signed_events_for_gid(GID)
            assert [e["id"] for e in got] == [_result()["id"]]
            assert kept._conn is not None
            row2 = kept._conn.execute(
                "SELECT run_id FROM games WHERE run_id='pub-pi-session-3'").fetchone()
            assert row2[0] == "pub-pi-session-3"
        finally:
            kept.close()
    finally:
        if store._conn is not None:
            store.close()


def test_add_signed_event_refuses_what_does_not_verify(tmp_path) -> None:
    store = StatsStore(str(tmp_path))
    try:
        assert store._conn is not None
        bad = _result()
        bad["sig"] = "00" * 64
        with pytest.raises(RulesError) as ei:
            store.add_signed_event(bad, received_ts=1.0)
        assert ei.value.code == "bad_event"
        kind1 = _evt(1, [])
        with pytest.raises(RulesError) as ei2:
            store.add_signed_event(kind1, received_ts=1.0)
        assert ei2.value.code == "wrong_kind"
        assert store._conn.execute("SELECT COUNT(*) FROM signed_events").fetchone()[0] == 0
    finally:
        store.close()


def test_add_signed_event_is_idempotent_and_keeps_the_first_row(tmp_path) -> None:
    store = StatsStore(str(tmp_path))
    try:
        assert store._conn is not None
        evt = _result()
        assert store.add_signed_event(evt, received_ts=1.5, source="local") is True
        assert store.add_signed_event(evt, received_ts=9.0, source="relay") is False
        row = store._conn.execute(
            "SELECT received_ts, source, rules, mode, gid, pass_id, corrects_id"
            " FROM signed_events").fetchone()
        assert row[0] == 1.5 and row[1] == "local"
        assert row[2] == "ocd-rules-1" and row[3] == "x01" and row[4] == GID
        # a 1701 `e` tag is a seat pass, not pass_id
        assert row[5] is None and row[6] is None
        stored = json.loads(store._conn.execute(
            "SELECT event_json FROM signed_events").fetchone()[0])
        assert stored["id"] == evt["id"]
    finally:
        store.close()


def test_root_result_is_the_earliest_1701_for_that_key(tmp_path) -> None:
    store = StatsStore(str(tmp_path))
    try:
        assert store._conn is not None
        early = _result(created_at=1700000000)
        late = _result(created_at=1700000100)
        other_pk = _result(pubkey=OTHER)
        other_gid = _result(gid="r-" + "34" * 12)
        amend = _evt(
            1706,
            [["run", GID], ["m", "x01"], ["corrects", early["id"]]],
            json.dumps({"rules": "ocd-rules-1"}, separators=(",", ":"), sort_keys=True),
            created_at=1700000200,
        )
        plain = _evt(1701, [["run", GID], ["m", "x01"]], "not-json", created_at=1700000300)
        end = _evt(1703, [["e", "11" * 32], ["venue", "seat-n1"]], "", created_at=1700000400)
        for evt in (late, other_pk, other_gid, amend, plain, end, early):
            assert store.add_signed_event(evt, received_ts=2.0) is True
        root = store.root_result(PK, GID)
        assert root is not None and root["id"] == early["id"]
        other_root = store.root_result(OTHER, GID)
        assert other_root is not None and other_root["id"] == other_pk["id"]
        moved = store.root_result(PK, "r-" + "34" * 12)
        assert moved is not None and moved["id"] == other_gid["id"]
        assert store.root_result(PK, "missing") is None
        ids = [e["id"] for e in store.signed_events_for_gid(GID)]
        # other_pk shares GID, so the ledger for that run includes it. other_gid and the
        # 1703 do not.
        assert set(ids) == {early["id"], other_pk["id"], late["id"], amend["id"], plain["id"]}
        assert ids.index(early["id"]) < ids.index(late["id"]) < ids.index(amend["id"])
        assert end["id"] not in ids and other_gid["id"] not in ids
        cols = {
            r[0]: r for r in store._conn.execute(
                "SELECT event_id, rules, pass_id, corrects_id, gid FROM signed_events")
        }
        assert cols[plain["id"]][1] is None
        assert cols[end["id"]][2] == "11" * 32 and cols[end["id"]][4] is None
        assert cols[amend["id"]][3] == early["id"]
    finally:
        store.close()


def test_new_game_leaves_source_event_id_null(tmp_path) -> None:
    store = StatsStore(str(tmp_path))
    try:
        assert store._conn is not None
        store.new_game("r-" + "ab" * 12, "x01", {}, "ann", "rig", 1.0)
        row = store._conn.execute("SELECT source_event_id FROM games").fetchone()
        assert row[0] is None
    finally:
        store.close()
