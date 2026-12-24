"""Offline restore of one decrypted NDJSON archive into stats.db.

Signing uses a scratch directory. The store under test never holds ``.rig-key``.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import tracemalloc
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import cast

import pytest

from trainer import guest_pass as gp
from trainer import identity, result_event, rig_key
from trainer.games.cricket import Cricket
from trainer.games.multiplayer import MultiPlayer
from trainer.games.teams import TeamGame
from trainer.games.x01 import X01
from trainer.identity import bech32_encode, normalize_player
from trainer.ocd_verify import RulesError
from trainer.stats.restore_events import (
    ArchiveError,
    RestoreFault,
    RestoreReport,
    restore_archive,
)
from trainer.stats.store import StatsStore
import trainer.stats.restore_events as restore_mod

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"
PLAYED = 1790000600
ENDED = 1790001500
PASS_AT = 1790000400
SIGN_AT = 1790001500
GID = "r-" + "ab" * 12
GID2 = "r-" + "cd" * 12
FIXTURE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "pass_vectors.json"


def _board(tmp: Path, name: str) -> tuple[Path, StatsStore]:
    out = tmp / name
    out.mkdir()
    return out, StatsStore(str(out))


def _key(out: Path) -> rig_key.RigKey:
    key = rig_key.load_or_create(str(out))
    if key is None:
        raise AssertionError("board key")
    return key


def _event(value: object) -> dict[str, object]:
    if type(value) is not dict:
        raise AssertionError("event")
    out: dict[str, object] = {}
    for key, item in value.items():
        if type(key) is not str:
            raise AssertionError("event key")
        out[key] = item
    return out


def _eid(evt: dict[str, object]) -> str:
    eid = evt.get("id")
    if type(eid) is not str:
        raise AssertionError("event id")
    return eid


def _dart(i: int, score: str, thrower: str = "Ada", leg: int = 1,
          round_idx: int = 0) -> dict[str, object]:
    return {
        "id": i, "score": score, "ring": None, "bounce": 0, "voided": 0,
        "context": {"thrower": thrower, "leg": leg}, "round_idx": round_idx,
    }


def _nine() -> list[dict[str, object]]:
    scores = ["T20", "T20", "T20", "T20", "T20", "T20", "T20", "T19", "D12"]
    rows = [_dart(0, "T1")]
    rows[0]["voided"] = 1
    for n, score in enumerate(scores, start=1):
        rows.append(_dart(n, score, round_idx=(n - 1) // 3))
    return rows


def _phone(signer: identity.Identity, k: str, name: str) -> dict[str, object]:
    guest = identity.generate()[1].pubkey_xonly.hex()
    tags = gp.build_tags(
        "d" * 16, guest, RIG, PASS_AT + 36000, name, "n" * 16)
    # build_tags wants hex ids; the other tests use token_hex. Fixed ids are fine
    # as long as the signature covers them. token length is checked by the pass
    # checker, so use the same shape the live tests use.
    return _event(identity.sign_event(signer, {
        "kind": gp.KIND_PASS, "created_at": PASS_AT,
        "content": "ocd-consent:v1:" + k, "tags": tags,
    }))


def _sign(store: StatsStore, game: object, throws: list[dict[str, object]],
          seats: list[object], key: rig_key.RigKey, *, gid: str = GID,
          outcome: str = "finished", start_sync: bool = True,
          created: int = SIGN_AT) -> dict[str, object]:
    store.new_game(gid + "-p0", "x01", {"start": 301}, "Ada", RIG, float(PLAYED))
    evt = result_event.sign_or_amend(
        store, game, [{"run_id": gid + "-p0", "config": {"start": 301}}],
        throws, seats, rig_id=RIG, rig_key=key,
        played_ts=float(PLAYED), ended_ts=float(ENDED), outcome=outcome,
        clock_synced_at_start=start_sync, clock_synced_now=True,
        created_at=created, received_ts=float(created))
    if evt is None:
        raise AssertionError("sign")
    return evt


def _solo(tmp: Path, name: str, *, gid: str = GID, who: str = "Jöhn",
          outcome: str = "finished", start_sync: bool = True,
          anon: bool = False, corrected: bool = False) -> tuple[dict[str, object], str]:
    out, store = _board(tmp, name)
    try:
        key = _key(out)
        seat: object = None
        pk = ""
        if not anon:
            player = identity.generate()[1]
            signed = _phone(player, key.pubkey, who)
            seat = signed
            raw_pk = signed.get("pubkey")
            if type(raw_pk) is not str:
                raise AssertionError("seat")
            pk = raw_pk
        throws = _nine()
        if corrected:
            throws[1]["corrected"] = 1
        evt = _sign(
            store, X01(501, True), throws, [seat], key, gid=gid, outcome=outcome,
            start_sync=start_sync)
        return evt, pk
    finally:
        store.close()


def _pack(records: Sequence[object], *, blank: bool = False) -> bytes:
    manifest: dict[str, object] = {
        "type": "manifest", "v": 1, "holder_pk": None, "created_ts": 1,
        "source_rig": RIG, "counts": {"events": len(records)},
    }
    lines = [json.dumps(manifest)]
    if blank:
        lines.append("")
    for rec in records:
        lines.append(json.dumps(rec))
    return ("\n".join(lines) + "\n").encode()


def _ev(evt: dict[str, object]) -> dict[str, object]:
    return {"type": "event", "event": evt}


def _go(tmp: Path, records: Sequence[object], *, blank: bool = False,
        target_pk: str | None = None, local_player_name: str | None = None,
        include_legacy: bool = True) -> tuple[StatsStore, RestoreReport]:
    _path, store = _board(tmp, "dst")
    report = restore_archive(
        store, _pack(records, blank=blank), target_pk=target_pk,
        local_player_name=local_player_name, include_legacy=include_legacy)
    return store, report


def _empty(store: StatsStore) -> None:
    assert store.games() == []
    assert _count(store, "signed_events") == 0
    assert _count(store, "throws") == 0


def _count(store: StatsStore, table: str) -> int:
    if table not in ("signed_events", "throws", "games"):
        raise AssertionError(table)
    row = store._db.execute("SELECT COUNT(*) AS n FROM " + table).fetchone()
    if row is None:
        raise AssertionError(table)
    n = row["n"]
    if type(n) is not int:
        raise AssertionError(table)
    return n


def _source(store: StatsStore, eid: str) -> str | None:
    row = store._db.execute(
        "SELECT source FROM signed_events WHERE event_id=?", (eid,)).fetchone()
    if row is None:
        return None
    src = row["source"]
    return src if type(src) is str else None


def _kind_ids(store: StatsStore, kind: int) -> list[str]:
    found: list[str] = []
    for row in store._db.execute(
            "SELECT event_id FROM signed_events WHERE kind=? ORDER BY event_id", (kind,)):
        eid = row["event_id"]
        if type(eid) is str:
            found.append(eid)
    return found


def _refuses(store: StatsStore, raw: object, code: str, detail: str) -> None:
    with pytest.raises(ArchiveError) as caught:
        restore_archive(store, cast(bytes, raw))
    err = caught.value
    assert type(err) is ArchiveError
    assert err.code == code
    assert err.detail == detail
    _empty(store)


def _vector(name: str) -> dict[str, object]:
    loaded: object = json.loads(FIXTURE.read_text(encoding="utf-8"))
    if type(loaded) is not dict:
        raise AssertionError("fixture")
    for value in loaded.values():
        if type(value) is not list:
            continue
        for row in value:
            if type(row) is not dict or row.get("name") != name:
                continue
            return _event(row.get("event"))
    raise AssertionError(name)


def _suffix(pk: str) -> str:
    npub = bech32_encode("npub", bytes.fromhex(pk))
    return hashlib.sha256(npub.strip().lower().encode()).hexdigest()[:4]


def _exec(store: StatsStore, sql: str, params: tuple[object, ...]) -> None:
    with store._db:
        store._db.execute(sql, params)


def _catchup(tmp: Path, name: str, *, gid: str = GID,
             seats: list[object] | None = None) -> dict[str, object]:
    out, store = _board(tmp, name)
    try:
        key = _key(out)
        game = MultiPlayer("x01", ["Left", "Right"], {"start": 40, "double_out": True})
        throws = [
            _dart(1, "D20", "Left", round_idx=0),
            _dart(2, "MISS", "Right", round_idx=1),
            _dart(3, "MISS", "Right", round_idx=1),
            _dart(4, "MISS", "Right", round_idx=1),
        ]
        return _sign(store, game, throws, seats if seats is not None else [None, None],
                     key, gid=gid)
    finally:
        store.close()


# --- acceptance ----------------------------------------------------------------
def test_fresh_finished_x01_inserts_game_throws_and_event(tmp_path: Path) -> None:
    evt, pk = _solo(tmp_path, "sign", who="Jöhn")
    store, report = _go(
        tmp_path, [_ev(evt)], blank=True, target_pk=pk, local_player_name="Local Ada")
    try:
        assert report.events_stored == 1
        assert report.games_written == 1
        assert report.throws_written == 9
        assert report.skipped_invalid == 0
        assert report.unknown_types == 0
        assert report.refused == {}
        rows = store.games()
        assert len(rows) == 1
        game = rows[0]
        assert game["run_id"] == GID
        assert game["player"] == "local ada"
        assert game["player"] == normalize_player("Local Ada")
        assert game["status"] == "finished"
        assert game["source_event_id"] == _eid(evt)
        assert game["metric"] == 9.0
        assert game["metric_kind"] == "lower_better"
        assert game["rig_id"] == RIG
        assert game["config"]["ranked"] is False
        assert _source(store, _eid(evt)) == "archive"
        thrown = store.throws(GID)
        assert len(thrown) == 9
        assert [row["round_idx"] for row in thrown] == [0, 0, 0, 1, 1, 1, 2, 2, 2]
        assert [row["dart_in_visit"] for row in thrown] == [1, 2, 3, 1, 2, 3, 1, 2, 3]
        assert thrown[0]["context"]["remaining_before"] == 501
        for row in thrown:
            assert row["source"] == "event_restore"
            assert row["backfilled"] == 1
            assert row["corrected"] == 0
            assert row["late_add"] == 0
            assert row["bounce"] == 0
            assert row["voided"] == 0
            assert PLAYED < row["captured_ts"] < ENDED
    finally:
        store.close()


def test_second_import_changes_nothing(tmp_path: Path) -> None:
    evt, pk = _solo(tmp_path, "sign")
    raw = _pack([_ev(evt)])
    _path, store = _board(tmp_path, "dst")
    try:
        first = restore_archive(store, raw, target_pk=pk, local_player_name="Local Ada")
        assert first.throws_written == 9
        ids = [row["id"] for row in store.throws(GID)]
        assert len(ids) == 9
        second = restore_archive(store, raw, target_pk=pk, local_player_name="Local Ada")
        assert second.skipped_existing == 1
        assert second.throws_written == 0
        assert second.throws_voided == 0
        assert second.games_written == 0
        assert [row["id"] for row in store.throws(GID)] == ids
        assert [row["voided"] for row in store.throws(GID)] == [0] * 9
    finally:
        store.close()


def test_newer_1706_voids_only_event_restore_throws(tmp_path: Path) -> None:
    out, scratch = _board(tmp_path, "sign")
    try:
        key = _key(out)
        throws = _nine()
        root = _sign(scratch, X01(501, True), throws, [None], key)
        throws[1]["corrected"] = 1
        amended = _sign(scratch, X01(501, True), throws, [None], key, created=SIGN_AT + 10)
        assert amended["kind"] == 1706
    finally:
        scratch.close()
    _path, store = _board(tmp_path, "dst")
    try:
        restore_archive(store, _pack([_ev(root)]), local_player_name="Ada")
        original = [row["id"] for row in store.throws(GID)]
        assert len(original) == 9
        planted = store.add_throw(
            GID, 9, 1, 50.0, "S1", 1, "single", None, None, None,
            "restore", False, False, {}, backfilled=True)
        report = restore_archive(store, _pack([_ev(amended)]), local_player_name="Ada")
        assert report.throws_voided == 9
        by_id = {row["id"]: row for row in store.throws(GID)}
        for old in original:
            assert old in by_id
            assert by_id[old]["voided"] == 1
            assert by_id[old]["source"] == "event_restore"
        assert planted in by_id
        assert by_id[planted]["voided"] == 0
        assert by_id[planted]["source"] == "restore"
        live = [row for row in store.throws(GID) if row["voided"] == 0 and row["source"] == "event_restore"]
        assert len(live) == 9
        assert sum(1 for row in live if row["corrected"] == 1) == 1
        game = [row for row in store.games() if row["run_id"] == GID][0]
        assert game["source_event_id"] == _eid(root)
        assert game["source_event_id"] != _eid(amended)
        assert _source(store, _eid(amended)) == "archive"
    finally:
        store.close()


def test_live_throws_are_kept_when_source_event_id_is_already_the_root(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    _path, store = _board(tmp_path, "dst")
    try:
        store.new_game(GID, "x01", {}, "ada", RIG, float(PLAYED))
        thrown = store.add_throw(
            GID, 0, 1, 111.0, "T20", 20, "triple", 4.5, 6.5, None,
            "auto", False, False, {}, backfilled=False)
        store.set_source_event_id(GID, _eid(evt))
        report = restore_archive(store, _pack([_ev(evt)]))
        assert report.kept_live == 1
        assert report.throws_written == 0
        assert report.throws_voided == 0
        assert report.games_written == 0
        rows = store.throws(GID)
        assert len(rows) == 1
        assert rows[0]["id"] == thrown
        assert rows[0]["voided"] == 0
        assert rows[0]["captured_ts"] == 111.0
        assert rows[0]["x_mm"] == 4.5
        assert rows[0]["backfilled"] == 0
        game = store.games()[0]
        assert game["status"] == "active"
        assert game["source_event_id"] == _eid(evt)
        assert _source(store, _eid(evt)) == "archive"
    finally:
        store.close()


def test_central_row_upgrades_in_place(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    _path, store = _board(tmp_path, "dst")
    try:
        store.new_game(GID, "x01", {}, "ada", RIG, float(PLAYED))
        old = store.add_throw(
            GID, 0, 1, 222.0, "T20", 20, "triple", 8.0, 9.0, None,
            "restore", False, False, {}, backfilled=True)
        _exec(store, "UPDATE games SET status='legacy' WHERE run_id=?", (GID,))
        report = restore_archive(store, _pack([_ev(evt)]))
        assert report.throws_voided == 1
        assert report.throws_written == 9
        rows = store.throws(GID)
        assert len(rows) == 10
        kept = [row for row in rows if row["id"] == old]
        assert len(kept) == 1
        assert kept[0]["voided"] == 1
        assert kept[0]["captured_ts"] == 222.0
        assert kept[0]["x_mm"] == 8.0
        fresh = [row for row in rows if row["voided"] == 0]
        assert len(fresh) == 9
        assert fresh[0]["captured_ts"] == 222.0
        assert fresh[0]["x_mm"] == 8.0
        assert fresh[0]["source"] == "event_restore"
        game = [row for row in store.games() if row["run_id"] == GID][0]
        assert game["status"] == "finished"
        assert game["source_event_id"] == _eid(evt)
    finally:
        store.close()


def test_tracked_zero_row_is_not_replaced(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    _path, store = _board(tmp_path, "dst")
    try:
        store.new_game(GID, "x01", {}, "ada", RIG, float(PLAYED))
        _exec(store, "UPDATE games SET tracked=0 WHERE run_id=?", (GID,))
        report = restore_archive(store, _pack([_ev(evt)]))
        assert report.kept_untracked == 1
        assert report.kept_zero == 0
        assert report.games_written == 0
        assert report.throws_written == 0
        rows = store.games(include_untracked=True)
        assert len(rows) == 1
        assert rows[0]["tracked"] == 0
        assert rows[0]["status"] == "active"
        assert store.throws(GID) == []
        assert _source(store, _eid(evt)) == "archive"
    finally:
        store.close()


def test_import_does_not_abandon_another_active_game(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    _path, store = _board(tmp_path, "dst")
    try:
        store.new_game("other-run", "x01", {}, "ada", RIG, 1.0)
        restore_archive(store, _pack([_ev(evt)]))
        other = [row for row in store.games() if row["run_id"] == "other-run"]
        assert len(other) == 1
        assert other[0]["status"] == "active"
        imported = [row for row in store.games() if row["run_id"] == GID]
        assert len(imported) == 1
        assert imported[0]["status"] == "finished"
    finally:
        store.close()


def test_abandoned_event_is_not_active_and_has_no_throws(tmp_path: Path) -> None:
    out, scratch = _board(tmp_path, "sign")
    try:
        key = _key(out)
        evt = _sign(scratch, X01(501, True), [_dart(1, "T20")], [None], key, outcome="abandoned")
    finally:
        scratch.close()
    store, report = _go(tmp_path, [_ev(evt)])
    try:
        assert report.throws_written == 0
        assert report.games_written == 1
        rows = store.games()
        assert len(rows) == 1
        assert rows[0]["run_id"] == GID
        assert rows[0]["status"] == "abandoned"
        assert all(row["status"] != "active" for row in rows)
        assert store.throws(GID) == []
        assert _source(store, _eid(evt)) == "archive"
    finally:
        store.close()


def test_replay_mismatch_writes_no_game(tmp_path: Path) -> None:
    bad = _vector("replay wrong win")
    good, _pk = _solo(tmp_path, "sign", anon=True, gid=GID2)
    bad_gid = "r-3409fdfb137ecd37ed3d4fb0"
    store, report = _go(tmp_path, [_ev(bad), _ev(good)])
    try:
        assert report.skipped_replay_mismatch == 1
        assert report.refused.get("replay_mismatch") == 1
        assert [row["run_id"] for row in store.games()] == [GID2]
        assert store.throws(bad_gid) == []
        assert _source(store, _eid(bad)) == "archive"
        assert len(store.throws(GID2)) == 9
    finally:
        store.close()


def test_equivocation_stores_neither_root(tmp_path: Path) -> None:
    out, scratch = _board(tmp_path, "sign")
    try:
        key = _key(out)
        first = key.sign(1701, [["v", "1"], ["run", GID], ["m", "x01"]], "one", SIGN_AT)
        second = key.sign(1701, [["v", "1"], ["run", GID], ["m", "x01"]], "two", SIGN_AT + 1)
        other = identity.generate()[1].pubkey_xonly.hex()
        retired = key.sign(1716, [["p", other], ["venue", RIG]], "", SIGN_AT)
    finally:
        scratch.close()
    store, report = _go(tmp_path, [_ev(first), _ev(second), _ev(retired)])
    try:
        assert report.skipped_equivocation == 1
        assert report.games_written == 0
        assert store.games() == []
        assert _source(store, _eid(first)) is None
        assert _source(store, _eid(second)) is None
        assert _kind_ids(store, 1716) == [_eid(retired)]
    finally:
        store.close()


def test_retired_key_skips_later_result(tmp_path: Path) -> None:
    out, scratch = _board(tmp_path, "sign")
    try:
        key = _key(out)
        other = identity.generate()[1].pubkey_xonly.hex()
        retired = key.sign(1716, [["p", other], ["venue", RIG]], "", SIGN_AT - 100)
        evt = _sign(scratch, X01(501, True), _nine(), [None], key)
    finally:
        scratch.close()
    path, store = _board(tmp_path, "dst")
    try:
        report = restore_archive(store, _pack([_ev(retired), _ev(evt)]))
        assert report.retired_rig_key == 1
        assert report.games_written == 0
        assert store.games() == []
        assert _kind_ids(store, 1716) == [_eid(retired)]
        assert _source(store, _eid(evt)) == "archive"
        assert not (path / ".rig-key").exists()
    finally:
        store.close()


def test_retirement_seen_at_commit_is_rechecked(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A 1716 that lands after planning is applied before the game is written."""
    out, scratch = _board(tmp_path, "sign")
    try:
        key = _key(out)
        other = identity.generate()[1].pubkey_xonly.hex()
        retired = _event(key.sign(1716, [["p", other], ["venue", RIG]], "", SIGN_AT - 100))
        evt = _sign(scratch, X01(501, True), _nine(), [None], key)
    finally:
        scratch.close()
    real = restore_mod._load_existing
    seen = {"n": 0}

    def wrapped(db: sqlite3.Connection) -> restore_mod._Existing:
        seen["n"] += 1
        got = real(db)
        if seen["n"] >= 2:
            eid = retired.get("id")
            if type(eid) is str:
                got.ids.add(eid)
            got.events.append(retired)
        return got

    monkeypatch.setattr(restore_mod, "_load_existing", wrapped)
    _path, store = _board(tmp_path, "dst")
    try:
        report = restore_archive(store, _pack([_ev(evt)]))
        assert report.retired_rig_key == 1
        assert report.games_written == 0
        assert store.games() == []
    finally:
        store.close()


def test_tu_result_restores_without_receive_ts(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True, start_sync=False)
    store, report = _go(tmp_path, [_ev(evt)])
    try:
        assert report.refused == {}
        assert report.retired_rig_key == 0
        assert report.games_written == 1
        rows = store.games()
        assert len(rows) == 1
        assert rows[0]["run_id"] == GID
        assert rows[0]["status"] == "finished"
    finally:
        store.close()


def test_cricket_is_one_games_row(tmp_path: Path) -> None:
    out, scratch = _board(tmp_path, "sign")
    try:
        key = _key(out)
        close = ["T20", "T19", "T18", "T17", "T16", "T15", "50", "25"]
        throws = [_dart(n + 1, score, round_idx=n // 3) for n, score in enumerate(close)]
        game = Cricket(players=["Ada"], variant="score", targets_mode="standard")
        evt = _sign(scratch, game, throws, [None], key)
    finally:
        scratch.close()
    store, _report = _go(tmp_path, [_ev(evt)])
    try:
        rows = store.games()
        assert [row["run_id"] for row in rows] == [GID]
        assert rows[0]["status"] == "finished"
    finally:
        store.close()


def test_per_player_mode_writes_one_row_per_seat(tmp_path: Path) -> None:
    evt = _catchup(tmp_path, "sign")
    store, report = _go(tmp_path, [_ev(evt)])
    try:
        assert report.skipped_replay_mismatch == 0
        rows = store.games()
        assert {row["run_id"] for row in rows} == {GID + "-p0", GID + "-p1"}
        assert {row["player"] for row in rows} == {"player 1", "player 2"}
        assert {row["status"] for row in rows} == {"finished"}
        for row in rows:
            assert row["status"] != "active"
            assert row["config"]["player_npubs"] == {}
    finally:
        store.close()


def test_team_game_rows_follow_the_open_path(tmp_path: Path) -> None:
    out, scratch = _board(tmp_path, "sign")
    try:
        key = _key(out)
        game = TeamGame("x01", [["A", "C"], ["B", "D"]], {
            "start": 501, "double_out": True,
        }, name="x01")
        throws = [_dart(1, "T20", "A"), _dart(2, "T20", "B", round_idx=1)]
        evt = _sign(scratch, game, throws, [None, None, None, None], key, outcome="abandoned")
    finally:
        scratch.close()
    store, _report = _go(tmp_path, [_ev(evt)])
    try:
        rows = store.games()
        assert {row["run_id"] for row in rows} == {GID + "-p%d" % i for i in range(4)}
        assert {row["status"] for row in rows} == {"abandoned"}
        assert {row["player"] for row in rows} == {"player %d" % i for i in range(1, 5)}
        for i in range(4):
            assert store.throws(GID + "-p%d" % i) == []
    finally:
        store.close()


def test_personal_shared_row_uses_the_local_name(tmp_path: Path) -> None:
    out, scratch = _board(tmp_path, "sign")
    try:
        key = _key(out)
        bea = identity.generate()[1]
        seat = _phone(bea, key.pubkey, "Bea")
        pk = seat.get("pubkey")
        if type(pk) is not str:
            raise AssertionError("seat")
        game = MultiPlayer(
            "x01", ["Ada", "Bea"], {"start": 40, "double_out": True},
            legs_to_win=2, elo=True, name="match501", ranked=True)
        throws = [
            _dart(1, "D20", "Ada", leg=1, round_idx=0),
            _dart(2, "D20", "Bea", leg=2, round_idx=1),
            _dart(3, "D20", "Bea", leg=3, round_idx=2),
        ]
        evt = _sign(scratch, game, throws, [None, seat], key)
    finally:
        scratch.close()
    store, _report = _go(
        tmp_path, [_ev(evt)], target_pk=pk, local_player_name="Bea Local")
    try:
        rows = store.games()
        assert [row["run_id"] for row in rows] == [GID]
        assert rows[0]["player"] == "bea local"
        assert rows[0]["status"] == "finished"
        assert rows[0]["config"]["ranked"] is True
    finally:
        store.close()


def test_legacy_skipped_when_a_1701_exists(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    legacy = {
        "type": "legacy",
        "game": {
            "run_id": GID + "-p9", "mode": "x01", "config": {}, "player": "Foreign Person",
            "started_ts": 10, "status": "finished",
        },
        "throws": [{
            "round_idx": 0, "dart_in_visit": 1, "captured_ts": 11,
            "score": "T20", "ring": "triple",
        }],
    }
    store, report = _go(
        tmp_path, [_ev(evt), legacy], local_player_name="Jöhn")
    try:
        assert report.legacy_skipped == 1
        assert report.legacy_inserted == 0
        assert GID + "-p9" not in {row["run_id"] for row in store.games()}
        assert _count(store, "throws") == 9
        sources = [row["source"] for row in store.throws(GID)]
        assert sources == ["event_restore"] * 9
    finally:
        store.close()


def test_legacy_forces_the_local_player(tmp_path: Path) -> None:
    legacy = {
        "type": "legacy",
        "game": {
            "run_id": "legacy-run", "mode": "x01", "config": {"start": 501},
            "player": "Foreign Person", "started_ts": 10, "ended_ts": 20,
            "status": "active",
        },
        "throws": [{
            "round_idx": 0, "dart_in_visit": 1, "captured_ts": 11,
            "score": "T20", "sector": 20, "ring": "triple",
        }],
    }
    store, report = _go(tmp_path, [legacy], local_player_name="Jöhn")
    try:
        assert report.legacy_inserted == 1
        assert report.legacy_skipped == 0
        rows = store.games()
        assert len(rows) == 1
        assert rows[0]["run_id"] == "legacy-run"
        assert rows[0]["player"] == normalize_player("Jöhn")
        assert rows[0]["player"] != "foreign person"
        assert rows[0]["status"] == "legacy"
        thrown = store.throws("legacy-run")
        assert len(thrown) == 1
        assert thrown[0]["source"] == "archive_legacy"
        assert thrown[0]["backfilled"] == 1
        assert _count(store, "signed_events") == 0
    finally:
        store.close()


def test_opponent_name_collision_gets_a_tag(tmp_path: Path) -> None:
    out, scratch = _board(tmp_path, "sign")
    try:
        key = _key(out)
        left = identity.generate()[1]
        right = identity.generate()[1]
        seat0 = _phone(left, key.pubkey, "Ada")
        seat1 = _phone(right, key.pubkey, "Ada")
        pk0 = seat0.get("pubkey")
        pk1 = seat1.get("pubkey")
        if type(pk0) is not str or type(pk1) is not str:
            raise AssertionError("seat")
        game = MultiPlayer("x01", ["Left", "Right"], {"start": 40, "double_out": True})
        throws = [
            _dart(1, "D20", "Left", round_idx=0),
            _dart(2, "MISS", "Right", round_idx=1),
            _dart(3, "MISS", "Right", round_idx=1),
            _dart(4, "MISS", "Right", round_idx=1),
        ]
        evt = _sign(scratch, game, throws, [seat0, seat1], key)
    finally:
        scratch.close()
    store, _report = _go(tmp_path, [_ev(evt)], target_pk=pk0, local_player_name="Ada")
    try:
        players = {row["run_id"]: row["player"] for row in store.games()}
        assert players[GID + "-p0"] == "ada"
        assert players[GID + "-p1"] == "ada #" + _suffix(pk1)
        assert players[GID + "-p0"] != players[GID + "-p1"]
    finally:
        store.close()


def test_rollback_leaves_the_db_unchanged(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    path, store = _board(tmp_path, "dst")
    try:
        store.new_game("sentinel", "x01", {}, "ada", RIG, 1.0)
        store._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        before = (path / "stats.db").read_bytes()
        snap = _snap(store)
        with pytest.raises(RestoreFault) as caught:
            restore_archive(store, _pack([_ev(evt)]), fault_after=1)
        assert type(caught.value) is RestoreFault
        store._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        assert (path / "stats.db").read_bytes() == before
        assert _snap(store) == snap
        assert [row["run_id"] for row in store.games()] == ["sentinel"]
        with pytest.raises(RestoreFault) as late:
            restore_archive(store, _pack([_ev(evt)]), fault_after=6)
        assert type(late.value) is RestoreFault
        store._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        assert (path / "stats.db").read_bytes() == before
        assert _snap(store) == snap
        assert [row["run_id"] for row in store.games()] == ["sentinel"]
    finally:
        store.close()


# --- raises -------------------------------------------------------------------
def test_line_over_64kib_is_invalid_archive(tmp_path: Path) -> None:
    _path, store = _board(tmp_path, "dst")
    try:
        _refuses(store, b"x" * (64 * 1024 + 1), "invalid_archive", "line")
    finally:
        store.close()


def test_plain_over_64mib_is_archive_too_large(tmp_path: Path) -> None:
    _path, store = _board(tmp_path, "dst")
    try:
        _refuses(store, b"x" * (64 * 1024 * 1024 + 1), "archive_too_large", "plain")
    finally:
        store.close()


def test_not_bytes_is_invalid_archive(tmp_path: Path) -> None:
    _path, store = _board(tmp_path, "dst")
    try:
        _refuses(store, "nope", "invalid_archive", "bytes")
    finally:
        store.close()


def test_empty_is_invalid_archive(tmp_path: Path) -> None:
    _path, store = _board(tmp_path, "dst")
    try:
        _refuses(store, b"", "invalid_archive", "empty")
        _refuses(store, b"\n", "invalid_archive", "empty")
    finally:
        store.close()


def test_bad_json_is_corrupt_payload(tmp_path: Path) -> None:
    _path, store = _board(tmp_path, "dst")
    try:
        raw = b'{"type":"manifest","v":1,"holder_pk":null,"created_ts":1}\n{'
        _refuses(store, raw, "corrupt_payload", "json")
    finally:
        store.close()


def test_non_object_is_corrupt_payload(tmp_path: Path) -> None:
    _path, store = _board(tmp_path, "dst")
    try:
        _refuses(store, b"[]\n", "corrupt_payload", "object")
    finally:
        store.close()


def test_bad_utf8_is_corrupt_payload(tmp_path: Path) -> None:
    _path, store = _board(tmp_path, "dst")
    try:
        _refuses(store, b"\xff", "corrupt_payload", "utf-8")
    finally:
        store.close()


def test_first_line_must_be_manifest(tmp_path: Path) -> None:
    _path, store = _board(tmp_path, "dst")
    try:
        _refuses(store, b'{"type":"event"}\n', "invalid_archive", "manifest")
    finally:
        store.close()


def test_manifest_version_must_be_1(tmp_path: Path) -> None:
    _path, store = _board(tmp_path, "dst")
    try:
        raw = b'{"type":"manifest","v":2,"holder_pk":null,"created_ts":1}\n'
        _refuses(store, raw, "invalid_archive", "version")
    finally:
        store.close()


def test_holder_pk_must_be_hex_or_null(tmp_path: Path) -> None:
    _path, store = _board(tmp_path, "dst")
    try:
        missing = b'{"type":"manifest","v":1,"created_ts":1}\n'
        _refuses(store, missing, "invalid_archive", "holder_pk")
        bad = b'{"type":"manifest","v":1,"holder_pk":"Ada","created_ts":1}\n'
        _refuses(store, bad, "invalid_archive", "holder_pk")
    finally:
        store.close()


def test_created_ts_must_be_int(tmp_path: Path) -> None:
    _path, store = _board(tmp_path, "dst")
    try:
        raw = b'{"type":"manifest","v":1,"holder_pk":null,"created_ts":true}\n'
        _refuses(store, raw, "invalid_archive", "created_ts")
    finally:
        store.close()


# --- counters -----------------------------------------------------------------
def test_unknown_type_is_counted(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    store, report = _go(tmp_path, [{"type": "widget"}, _ev(evt)])
    try:
        assert report.unknown_types == 1
        assert [row["run_id"] for row in store.games()] == [GID]
    finally:
        store.close()


def test_bad_event_is_skipped_invalid(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    bad = {"type": "event", "event": {"id": "no"}}
    store, report = _go(tmp_path, [bad, _ev(evt)])
    try:
        assert report.skipped_invalid == 1
        assert [row["run_id"] for row in store.games()] == [GID]
        assert _count(store, "signed_events") == 1
    finally:
        store.close()


def test_wrong_kind_is_skipped_invalid(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True, gid=GID2)
    player = identity.generate()[1]
    odd = _event(identity.sign_event(player, {
        "kind": 1, "created_at": SIGN_AT, "content": "", "tags": [],
    }))
    store, report = _go(tmp_path, [_ev(odd), _ev(evt)])
    try:
        assert report.skipped_invalid == 1
        assert _source(store, _eid(odd)) is None
        assert [row["run_id"] for row in store.games()] == [GID2]
    finally:
        store.close()


def test_other_player_is_skipped(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    store, report = _go(tmp_path, [_ev(evt)], target_pk="ab" * 32)
    try:
        assert report.skipped_other_player == 1
        assert report.games_written == 0
        assert store.games() == []
        assert _source(store, _eid(evt)) == "archive"
    finally:
        store.close()


def test_walk_disagreement_is_replay_mismatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)

    def disagree(_game: object, _view: object) -> bool:
        return False

    monkeypatch.setattr(restore_mod, "_agrees", disagree)
    store, report = _go(tmp_path, [_ev(evt)])
    try:
        assert report.skipped_replay_mismatch == 1
        assert report.refused == {}
        assert store.games() == []
        assert _source(store, _eid(evt)) == "archive"
        assert store.throws(GID) == []
    finally:
        store.close()


def test_visit_seat_mismatch_writes_no_game(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    evt = _catchup(tmp_path, "sign")
    real = restore_mod._rebuild_game

    def wrapped(mode: str, cfg: dict[str, object]) -> object:
        game = real(mode, cfg)

        class Proxy:
            def __init__(self) -> None:
                self.cur = 99

            def __getattr__(self, item: str) -> object:
                return getattr(game, item)

        return Proxy()

    monkeypatch.setattr(restore_mod, "_rebuild_game", wrapped)
    store, report = _go(tmp_path, [_ev(evt)])
    try:
        assert report.skipped_replay_mismatch == 1
        assert report.refused == {}
        assert store.games() == []
        assert _source(store, _eid(evt)) == "archive"
    finally:
        store.close()


def test_walk_exception_is_replay_mismatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    finished, _pk = _solo(tmp_path, "fin", anon=True, gid=GID)
    out, scratch = _board(tmp_path, "sign2")
    try:
        key = _key(out)
        abandoned = _sign(
            scratch, X01(501, True), [_dart(1, "T20")], [None], key, gid=GID2,
            outcome="abandoned")
    finally:
        scratch.close()

    def boom(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("walk")

    monkeypatch.setattr(restore_mod, "_walk", boom)
    store, report = _go(tmp_path, [_ev(finished), _ev(abandoned)])
    try:
        assert report.skipped_replay_mismatch == 1
        assert report.refused == {}
        assert [row["run_id"] for row in store.games()] == [GID2]
        assert store.throws(GID) == []
        assert _source(store, _eid(finished)) == "archive"
    finally:
        store.close()


def test_unpinned_unfinished_is_one_legacy_row(tmp_path: Path) -> None:
    out, scratch = _board(tmp_path, "sign")
    try:
        key = _key(out)
        game = TeamGame("x01", [["A", "C"], ["B", "D"]], {
            "start": 501, "double_out": True,
        }, name="x01")
        throws = [_dart(1, "T20", "A"), _dart(2, "T20", "B", round_idx=1)]
        evt = _sign(scratch, game, throws, [None, None, None, None], key)
    finally:
        scratch.close()
    store, report = _go(tmp_path, [_ev(evt)])
    try:
        assert report.throws_written == 0
        rows = store.games()
        assert len(rows) == 1
        assert rows[0]["run_id"] == GID
        assert rows[0]["status"] == "legacy"
        assert store.throws(GID) == []
        assert _source(store, _eid(evt)) == "archive"
    finally:
        store.close()


def test_mm_copies_coordinates_and_missing_stays_null(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    mark = {
        "type": "mm", "gid": GID, "throws": [{
            "leg": 0, "visit": 0, "dart": 0, "x_mm": 1.5, "y_mm": -2.5,
            "proposed_x_mm": 1.0, "proposed_y_mm": -2.0, "confidence": 0.9,
            "miss_mass": 0.1, "model_version": "m1", "calibration_id": "cal",
            "dart_origin": "cam0", "bounce": True,
        }],
    }
    store, _report = _go(tmp_path, [_ev(evt), mark])
    try:
        thrown = store.throws(GID)
        assert thrown[0]["x_mm"] == 1.5
        assert thrown[0]["y_mm"] == -2.5
        assert thrown[0]["proposed_x_mm"] == 1.0
        assert thrown[0]["proposed_y_mm"] == -2.0
        assert thrown[0]["confidence"] == 0.9
        assert thrown[0]["miss_mass"] == 0.1
        assert thrown[0]["model_version"] == "m1"
        assert thrown[0]["calibration_id"] == "cal"
        assert thrown[0]["bounce"] == 1
        assert thrown[0]["context"]["dart_origin"] == "cam0"
        assert thrown[1]["x_mm"] is None
        assert thrown[1]["y_mm"] is None
        assert thrown[1]["bounce"] == 0
        assert "dart_origin" not in thrown[1]["context"]
    finally:
        store.close()


def test_mm_malformed_does_not_drop_the_event(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    store, report = _go(tmp_path, [{"type": "mm", "gid": 1, "throws": []}, _ev(evt)])
    try:
        assert report.skipped_invalid == 1
        assert [row["run_id"] for row in store.games()] == [GID]
        assert len(store.throws(GID)) == 9
    finally:
        store.close()


def test_legacy_inserts_when_absent(tmp_path: Path) -> None:
    legacy = {
        "type": "legacy",
        "game": {
            "run_id": "legacy-run", "mode": "x01", "config": {}, "player": "Foreign Person",
            "started_ts": 10, "ended_ts": 20, "status": "finished",
        },
        "throws": [{
            "round_idx": 0, "dart_in_visit": 1, "captured_ts": 11,
            "score": "T20", "ring": "triple",
        }],
    }
    store, report = _go(tmp_path, [legacy], local_player_name="Ada")
    try:
        assert report.legacy_inserted == 1
        assert report.legacy_skipped == 0
        rows = store.games()
        assert rows[0]["status"] == "finished"
        assert rows[0]["player"] == "ada"
    finally:
        store.close()


def test_legacy_skipped_without_a_local_name(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    legacy = {
        "type": "legacy",
        "game": {
            "run_id": "legacy-run", "mode": "x01", "config": {}, "player": "Foreign",
            "started_ts": 10, "status": "finished",
        },
        "throws": [{
            "round_idx": 0, "dart_in_visit": 1, "captured_ts": 11,
            "score": "T20", "ring": "triple",
        }],
    }
    store, report = _go(tmp_path, [_ev(evt), legacy])
    try:
        assert report.legacy_skipped == 1
        assert report.legacy_inserted == 0
        assert "legacy-run" not in {row["run_id"] for row in store.games()}
        assert [row["run_id"] for row in store.games() if row["run_id"] == GID] == [GID]
    finally:
        store.close()


def test_include_legacy_false_skips(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    legacy = {
        "type": "legacy",
        "game": {
            "run_id": "legacy-run", "mode": "x01", "config": {}, "player": "Foreign",
            "started_ts": 10, "status": "finished",
        },
        "throws": [{
            "round_idx": 0, "dart_in_visit": 1, "captured_ts": 11,
            "score": "T20", "ring": "triple",
        }],
    }
    store, report = _go(
        tmp_path, [_ev(evt), legacy], local_player_name="Ada", include_legacy=False)
    try:
        assert report.legacy_skipped == 1
        assert report.legacy_inserted == 0
        assert "legacy-run" not in {row["run_id"] for row in store.games()}
        assert GID in {row["run_id"] for row in store.games()}
    finally:
        store.close()


def test_zero_throw_non_legacy_is_kept(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    _path, store = _board(tmp_path, "dst")
    try:
        store.new_game(GID, "x01", {}, "ada", RIG, 1.0)
        _exec(store, "UPDATE games SET status='abandoned' WHERE run_id=?", (GID,))
        report = restore_archive(store, _pack([_ev(evt)]))
        assert report.kept_zero == 1
        assert report.throws_written == 0
        assert report.games_written == 0
        rows = store.games()
        assert len(rows) == 1
        assert rows[0]["status"] == "abandoned"
        assert rows[0]["source_event_id"] is None
        assert store.throws(GID) == []
        assert _source(store, _eid(evt)) == "archive"
    finally:
        store.close()


def test_orphan_amendment_stores_the_event_and_no_game(tmp_path: Path) -> None:
    out, scratch = _board(tmp_path, "sign")
    try:
        key = _key(out)
        throws = _nine()
        _sign(scratch, X01(501, True), throws, [None], key)
        throws[1]["corrected"] = 1
        amended = _sign(scratch, X01(501, True), throws, [None], key, created=SIGN_AT + 10)
        good = _sign(
            scratch, X01(501, True), _nine(), [None], key, gid=GID2)
    finally:
        scratch.close()
    store, report = _go(tmp_path, [_ev(amended), _ev(good)])
    try:
        assert report.refused.get("bad_event") == 1
        assert report.skipped_replay_mismatch == 0
        assert GID not in {row["run_id"] for row in store.games()}
        assert GID2 in {row["run_id"] for row in store.games()}
        assert _source(store, _eid(amended)) == "archive"
    finally:
        store.close()


def test_latest_version_refusal_keeps_the_event(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)

    def boom(_root: object, _amendments: object, receipts: object = None) -> object:
        raise RulesError("bad_event", "version")

    monkeypatch.setattr(restore_mod, "latest_version", boom)
    store, report = _go(tmp_path, [_ev(evt)])
    try:
        assert report.refused.get("bad_event") == 1
        assert report.skipped_replay_mismatch == 0
        assert store.games() == []
        assert _source(store, _eid(evt)) == "archive"
    finally:
        store.close()


def test_non_dict_winner_writes_no_game(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    evt, _pk = _solo(tmp_path, "sign", anon=True)

    def nope(_root: object, _amendments: object, receipts: object = None) -> object:
        return "nope"

    monkeypatch.setattr(restore_mod, "latest_version", nope)
    store, report = _go(tmp_path, [_ev(evt)])
    try:
        assert report.refused == {}
        assert report.skipped_replay_mismatch == 0
        assert store.games() == []
        assert store.throws(GID) == []
        assert _source(store, _eid(evt)) == "archive"
    finally:
        store.close()


def test_board_name_collision_gets_a_tag(tmp_path: Path) -> None:
    evt, pk = _solo(tmp_path, "sign", who="Ada")
    _path, store = _board(tmp_path, "dst")
    try:
        store.new_game("board-ada", "x01", {
            "player_npubs": {"ada": "npub1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq"},
        }, "ada", RIG, 1.0)
        report = restore_archive(store, _pack([_ev(evt)]))
        assert report.games_written == 1
        imported = [row for row in store.games() if row["run_id"] == GID]
        assert len(imported) == 1
        assert imported[0]["player"] == "ada #" + _suffix(pk)
        assert imported[0]["player"] != "ada"
    finally:
        store.close()


def test_untargeted_name_collision_keeps_the_lowest_seat(tmp_path: Path) -> None:
    out, scratch = _board(tmp_path, "sign")
    try:
        key = _key(out)
        left = identity.generate()[1]
        right = identity.generate()[1]
        seat0 = _phone(left, key.pubkey, "Ada")
        seat1 = _phone(right, key.pubkey, "Ada")
        pk1 = seat1.get("pubkey")
        if type(pk1) is not str:
            raise AssertionError("seat")
        game = MultiPlayer("x01", ["Left", "Right"], {"start": 40, "double_out": True})
        throws = [
            _dart(1, "D20", "Left", round_idx=0),
            _dart(2, "MISS", "Right", round_idx=1),
            _dart(3, "MISS", "Right", round_idx=1),
            _dart(4, "MISS", "Right", round_idx=1),
        ]
        evt = _sign(scratch, game, throws, [seat0, seat1], key)
    finally:
        scratch.close()
    store, _report = _go(tmp_path, [_ev(evt)])
    try:
        players = {row["run_id"]: row["player"] for row in store.games()}
        assert players[GID + "-p0"] == "ada"
        assert players[GID + "-p1"] == "ada #" + _suffix(pk1)
    finally:
        store.close()


def test_team_rebuild_failure_still_writes_one_row_per_seat(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out, scratch = _board(tmp_path, "sign")
    try:
        key = _key(out)
        game = TeamGame("x01", [["A", "C"], ["B", "D"]], {
            "start": 501, "double_out": True,
        }, name="x01")
        evt = _sign(
            scratch, game, [_dart(1, "T20", "A")], [None, None, None, None], key,
            outcome="abandoned")
    finally:
        scratch.close()

    def boom(_mode: object, _cfg: object) -> object:
        raise RuntimeError("rebuild")

    monkeypatch.setattr(restore_mod, "_rebuild_game", boom)
    store, _report = _go(tmp_path, [_ev(evt)])
    try:
        rows = store.games()
        assert {row["run_id"] for row in rows} == {GID + "-p%d" % i for i in range(4)}
        assert {row["status"] for row in rows} == {"abandoned"}
    finally:
        store.close()


def _snap(store: StatsStore) -> tuple[list[tuple[object, ...]], list[tuple[object, ...]], list[str]]:
    games = [tuple(row) for row in store._db.execute(
        "SELECT run_id, status, player FROM games ORDER BY run_id")]
    throws = [tuple(row) for row in store._db.execute(
        "SELECT id, run_id, score, voided FROM throws ORDER BY id")]
    events: list[str] = []
    for row in store._db.execute("SELECT event_id FROM signed_events ORDER BY event_id"):
        eid = row["event_id"]
        if type(eid) is str:
            events.append(eid)
    return games, throws, events


def _dart_obj(score: str, visit: int) -> restore_mod._Dart:
    return restore_mod._Dart(
        GID, 0, visit, 50.0, score, None, "triple", None, None, None, None,
        0, 0, None, None, None, None, {}, False)


# --- review -------------------------------------------------------------------
def test_wrong_target_then_right_target_writes_the_game(tmp_path: Path) -> None:
    evt, pk = _solo(tmp_path, "sign", who="Jöhn")
    raw = _pack([_ev(evt)])
    _path, store = _board(tmp_path, "dst")
    try:
        first = restore_archive(store, raw, target_pk="ab" * 32, local_player_name="Local Ada")
        assert first.skipped_other_player == 1
        assert store.games() == []
        second = restore_archive(store, raw, target_pk=pk, local_player_name="Local Ada")
        assert second.games_written == 1
        assert second.skipped_existing == 0
        rows = store.games()
        assert [row["run_id"] for row in rows] == [GID]
        assert rows[0]["player"] == "local ada"
        assert len(store.throws(GID)) == 9
    finally:
        store.close()


def test_verify_and_walk_run_without_the_store_lock(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    evt, pk = _solo(tmp_path, "sign", who="Jöhn")
    _path, store = _board(tmp_path, "dst")
    seen: dict[str, bool | None] = {"verify": None, "walk": None}
    real_verify = restore_mod.verify_result
    real_walk = restore_mod._walk

    def verify(*args: object, **kwargs: object) -> object:
        seen["verify"] = store._lock.locked()
        fn = cast(Callable[..., object], real_verify)
        return fn(*args, **kwargs)

    def walk(*args: object, **kwargs: object) -> object:
        seen["walk"] = store._lock.locked()
        fn = cast(Callable[..., object], real_walk)
        return fn(*args, **kwargs)

    monkeypatch.setattr(restore_mod, "verify_result", verify)
    monkeypatch.setattr(restore_mod, "_walk", walk)
    try:
        restore_archive(store, _pack([_ev(evt)]), target_pk=pk, local_player_name="Ada")
        assert seen["verify"] is False
        assert seen["walk"] is False
        assert [row["run_id"] for row in store.games()] == [GID]
    finally:
        store.close()


def test_pass_end_and_retirement_work_is_linear(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """n results × n ends × n retirements must not call the Schnorr helpers n² times."""
    import trainer.ocd_verify as verify_mod

    n = 4
    out, scratch = _board(tmp_path, "sign")
    try:
        key = _key(out)
        passes: list[dict[str, object]] = []
        events: list[dict[str, object]] = []
        for i in range(n):
            player = identity.generate()[1]
            signed = _phone(player, key.pubkey, "P%d" % i)
            passes.append(signed)
            gid = "r-" + ("%024x" % i)
            events.append(_sign(
                scratch, X01(501, True), _nine(), [signed], key, gid=gid))
            pid = signed.get("id")
            if type(pid) is not str:
                raise AssertionError("pass id")
            events.append(key.sign(1703, [["e", pid], ["venue", RIG]], "", SIGN_AT + i))
            events.append(key.sign(
                1716, [["p", "ab" * 32], ["venue", RIG]], "", SIGN_AT + 100 + i))
    finally:
        scratch.close()
    calls = {"end": 0, "retire": 0, "content": 0}
    real_end = verify_mod.check_pass_end
    real_retire = verify_mod.check_retirement
    real_content = restore_mod._content

    def count_end(*args: object, **kwargs: object) -> object:
        calls["end"] += 1
        return real_end(*args, **kwargs)

    def count_retire(*args: object, **kwargs: object) -> object:
        calls["retire"] += 1
        return real_retire(*args, **kwargs)

    def count_content(evt: dict[str, object]) -> dict[str, object]:
        calls["content"] += 1
        return real_content(evt)

    monkeypatch.setattr(verify_mod, "check_pass_end", count_end)
    monkeypatch.setattr(verify_mod, "check_retirement", count_retire)
    monkeypatch.setattr(restore_mod, "_content", count_content)
    _path, store = _board(tmp_path, "dst")
    try:
        restore_archive(store, _pack([_ev(evt) for evt in events]), local_player_name="Ada")
    finally:
        store.close()
    # One check per end, per retirement, and per event body. n² is 16 / 48.
    assert calls["end"] <= n + 2
    assert calls["retire"] <= n + 2
    assert calls["content"] <= len(events) + n


def test_scale_archive_restores_within_bound(tmp_path: Path) -> None:
    """2000 signed results, 1000 passes, 200 ends and 200 retirements."""
    out, _scratch = _board(tmp_path, "sign")
    key = _key(out)
    passes: list[dict[str, object]] = []
    for i in range(1000):
        player = identity.generate()[1]
        passes.append(_phone(player, key.pubkey, "S%d" % (i % 50)))
    records: list[dict[str, object]] = []
    for i in range(200):
        pid = passes[i].get("id")
        if type(pid) is not str:
            raise AssertionError("pass")
        records.append(_ev(key.sign(1703, [["e", pid], ["venue", RIG]], "", SIGN_AT + i)))
        records.append(_ev(key.sign(
            1716, [["p", "cd" * 32], ["venue", RIG]], "", SIGN_AT + 500 + i)))
    for i in range(2000):
        gid = "r-" + ("%024x" % (i + 1))
        content = json.dumps({"passes": [passes[i % 1000]]}, separators=(",", ":"))
        records.append(_ev(key.sign(1701, [["run", gid]], content, SIGN_AT + 1000 + i)))
    raw = _pack(records)
    _path, store = _board(tmp_path, "dst")
    try:
        started = time.perf_counter()
        report = restore_archive(store, raw)
        elapsed = time.perf_counter() - started
        assert report.events_stored == 2000 + 400
        assert elapsed < 5.0, elapsed
    finally:
        store.close()


def test_genuine_archive_restores_every_mm_and_legacy(tmp_path: Path) -> None:
    """20,000 dart coordinates across 200 games, and 5,000 legacy games, all land."""
    out, scratch = _board(tmp_path, "sign")
    records: list[dict[str, object]] = []
    try:
        key = _key(out)
        throws = [_dart(i + 1, "S1", round_idx=i // 3) for i in range(100)]
        for n in range(200):
            gid = "r-" + ("%024x" % (n + 1))
            evt = _sign(scratch, X01(100, False), throws, [None], key, gid=gid)
            records.append(_ev(evt))
            marks = [{
                "leg": 0, "visit": i // 3, "dart": i % 3, "x_mm": 1.0, "y_mm": 2.0,
            } for i in range(100)]
            records.append({"type": "mm", "gid": gid, "throws": marks})
    finally:
        scratch.close()
    for n in range(5000):
        records.append({
            "type": "legacy",
            "game": {
                "run_id": "L%08d" % n, "mode": "x01", "config": {}, "player": "Ada",
                "started_ts": 1, "status": "finished",
            },
            "throws": [],
        })
    _path, store = _board(tmp_path, "dst")
    try:
        report = restore_archive(store, _pack(records), local_player_name="Ada")
        marked = store._db.execute(
            "SELECT COUNT(*) AS n FROM throws WHERE x_mm IS NOT NULL").fetchone()
        legacy_games = store._db.execute(
            "SELECT COUNT(*) AS n FROM games WHERE source_event_id IS NULL").fetchone()
        if marked is None or legacy_games is None:
            raise AssertionError("count")
        assert report.legacy_inserted == 5000
        assert report.skipped_mm_orphan == 0
        assert report.skipped_invalid == 0
        assert marked["n"] == 20000
        assert legacy_games["n"] == 5000
    finally:
        store.close()


def test_mm_orphan_is_a_counted_skip(tmp_path: Path) -> None:
    """An mm line before its event, or for a gid this file never signed, is not stored."""
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    early = {
        "type": "mm", "gid": GID, "throws": [
            {"leg": 0, "visit": 0, "dart": 0, "x_mm": 9.0, "y_mm": 9.0},
        ],
    }
    unknown = {
        "type": "mm", "gid": "r-" + "ff" * 12, "throws": [
            {"leg": 0, "visit": 0, "dart": 0, "x_mm": 8.0, "y_mm": 8.0},
        ],
    }
    store, report = _go(tmp_path, [early, _ev(evt), unknown], local_player_name="Ada")
    try:
        assert report.skipped_mm_orphan == 2
        assert report.skipped_invalid == 0
        thrown = store.throws(GID)
        assert len(thrown) == 9
        assert all(row["x_mm"] is None for row in thrown)
    finally:
        store.close()


def test_streamed_mm_and_legacy_peak_stays_bounded(tmp_path: Path) -> None:
    size = 32 * 1024 * 1024
    manifest = '{"type":"manifest","v":1,"holder_pk":null,"created_ts":1}\n'
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    event_line = json.dumps(_ev(evt)) + "\n"

    def one_gid() -> Iterator[str]:
        yield manifest
        yield event_line
        produced = 0
        n = 0
        while produced < size:
            text = (
                '{"type":"mm","gid":"%s","throws":[{"leg":0,"visit":0,"dart":%d,'
                '"x_mm":1.0,"y_mm":1.0}]}\n' % (GID, n)
            )
            produced += len(text)
            n += 1
            yield text

    def unknown_gids(counter: dict[str, int]) -> Iterator[str]:
        yield manifest
        produced = 0
        n = 0
        while produced < size:
            text = (
                '{"type":"mm","gid":"g%08d","throws":[{"leg":0,"visit":0,"dart":0,'
                '"x_mm":1.0,"y_mm":1.0}]}\n' % n
            )
            produced += len(text)
            n += 1
            yield text
        counter["n"] = n

    def legacy_lines(counter: dict[str, int]) -> Iterator[str]:
        yield manifest
        produced = 0
        n = 0
        while produced < size:
            text = (
                '{"type":"legacy","game":{"run_id":"L%08d","mode":"x01","config":{},'
                '"player":"Ada","started_ts":1,"status":"finished"},"throws":[]}\n' % n
            )
            produced += len(text)
            n += 1
            yield text
        counter["n"] = n

    def peak(lines: Iterator[str], name: str) -> tuple[int, RestoreReport]:
        _path, store = _board(tmp_path, name)
        tracemalloc.start()
        try:
            report = restore_archive(store, lines, local_player_name="Ada")
            _cur, high = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
            store.close()
        return high, report

    mm_peak, mm_report = peak(one_gid(), "mm")
    unknown_n: dict[str, int] = {"n": 0}
    orphan_peak, orphan_report = peak(unknown_gids(unknown_n), "orphan")
    legacy_n: dict[str, int] = {"n": 0}
    legacy_peak, legacy_report = peak(legacy_lines(legacy_n), "legacy")
    assert mm_peak <= size * 2, mm_peak
    assert mm_report.skipped_mm_orphan == 0
    assert orphan_peak <= size * 2, orphan_peak
    assert orphan_report.skipped_mm_orphan == unknown_n["n"]
    assert legacy_peak <= size * 2, legacy_peak
    assert legacy_report.legacy_inserted == legacy_n["n"]


def test_forged_stored_pass_does_not_block_the_real_result(tmp_path: Path) -> None:
    evt, pk = _solo(tmp_path, "sign", who="Jöhn")
    body = json.loads(evt["content"] if type(evt["content"]) is str else "")
    if type(body) is not dict or type(body.get("passes")) is not list:
        raise AssertionError("passes")
    real = dict(body["passes"][0])
    real["content"] = "forged-pass"
    forged = {
        "id": "ab" * 32, "pubkey": "cd" * 32, "created_at": 10, "kind": 1701,
        "tags": [["run", "r-" + "ef" * 12]],
        "content": json.dumps({"passes": [real]}),
        "sig": "11" * 32,
    }
    _path, store = _board(tmp_path, "dst")
    try:
        _exec(
            store,
            "INSERT INTO signed_events (event_id, kind, pubkey, created_at, gid,"
            " event_json, source, received_ts) VALUES (?,?,?,?,?,?,?,?)",
            ("ab" * 32, 1701, "cd" * 32, 10, "r-" + "ef" * 12,
             json.dumps(forged), "local", 10.0))
        report = restore_archive(
            store, _pack([_ev(evt)]), target_pk=pk, local_player_name="Local Ada")
        assert report.refused == {}
        rows = store.games()
        assert [row["run_id"] for row in rows] == [GID]
        assert rows[0]["player"] == "local ada"
    finally:
        store.close()


def test_other_signer_same_gid_is_foreign(tmp_path: Path) -> None:
    first, _pk = _anon_signed(tmp_path, "a", GID)
    second, _pk2 = _anon_signed(tmp_path, "b", GID)
    _path, store = _board(tmp_path, "dst")
    try:
        restore_archive(store, _pack([_ev(first)]), local_player_name="Ada")
        report = restore_archive(store, _pack([_ev(second)]), local_player_name="Bea")
        assert getattr(report, "skipped_foreign_gid", 0) == 1
        rows = store.games()
        assert len(rows) == 1
        assert rows[0]["source_event_id"] == _eid(first)
        assert rows[0]["player"] == "player 1"
        live = [row for row in store.throws(GID) if row["voided"] == 0]
        assert len(live) == 9
    finally:
        store.close()


def test_seat_suffix_row_of_another_signer_is_foreign(tmp_path: Path) -> None:
    victim = _catchup(tmp_path, "victim")
    attacker, _pk = _anon_signed(tmp_path, "attacker", GID)
    _path, store = _board(tmp_path, "dst")
    try:
        restore_archive(store, _pack([_ev(victim)]), local_player_name="Ada")
        before = {row["run_id"]: row["player"] for row in store.games()}
        report = restore_archive(store, _pack([_ev(attacker)]), local_player_name="Bea")
        assert getattr(report, "skipped_foreign_gid", 0) == 1
        after = {row["run_id"]: row["player"] for row in store.games()}
        assert after == before
        assert GID + "-p0" in after
    finally:
        store.close()


def test_two_signers_in_one_file_do_not_overwrite(tmp_path: Path) -> None:
    first, pk1 = _anon_signed(tmp_path, "a", GID)
    second, pk2 = _anon_signed(tmp_path, "b", GID)
    lower = first if pk1 < pk2 else second
    _path, store = _board(tmp_path, "dst")
    try:
        report = restore_archive(
            store, _pack([_ev(first), _ev(second)]), local_player_name="Ada")
        assert getattr(report, "skipped_foreign_gid", 0) == 1
        assert report.throws_voided == 0
        rows = store.games()
        assert len(rows) == 1
        assert rows[0]["source_event_id"] == _eid(lower)
        assert len([row for row in store.throws(GID) if row["voided"] == 0]) == 9
    finally:
        store.close()


def test_non_finite_and_huge_numbers_do_not_escape(tmp_path: Path) -> None:
    assert restore_mod._num(float("nan")) is None
    assert restore_mod._num(float("inf")) is None
    assert restore_mod._num(-(10 ** 10000)) is None
    assert restore_mod._plain(float("nan")) is None
    assert restore_mod._plain(float("-inf")) is None
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    huge = "9" * 4000
    mm = {
        "type": "mm", "gid": GID, "throws": [
            {"leg": 0, "visit": 0, "dart": 0, "x_mm": 1.0, "y_mm": 0},
            {"leg": 0, "visit": 0, "dart": 1, "x_mm": 5000, "y_mm": 0},
            {"leg": 0, "visit": 0, "dart": 2, "x_mm": int(huge), "y_mm": 1},
        ],
    }
    legacy = {
        "type": "legacy",
        "game": {
            "run_id": "legacy-huge", "mode": "x01", "config": {}, "player": "Ada",
            "started_ts": 10, "status": "finished", "metric": 2 ** 63,
        },
        "throws": [{
            "round_idx": 0, "dart_in_visit": 1, "captured_ts": int(huge),
            "score": "T20", "ring": "triple",
        }],
    }
    raw = _pack([_ev(evt), mm, legacy]).replace(b'"x_mm": 1.0', b'"x_mm": 1e9999', 1)
    _path, store = _board(tmp_path, "dst")
    report = restore_archive(store, raw, local_player_name="Ada")
    try:
        assert report.skipped_invalid >= 1
        thrown = store.throws(GID)
        assert thrown[0]["x_mm"] is None
        assert thrown[1]["x_mm"] is None
        assert thrown[2]["x_mm"] is None
        assert "legacy-huge" not in {row["run_id"] for row in store.games()}
    finally:
        store.close()


def test_unbound_local_name_is_not_taken_by_an_archive_seat(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", who="Mum")
    _path, store = _board(tmp_path, "dst")
    try:
        store.new_game("local-mum", "x01", {}, "Mum", RIG, 1.0)
        restore_archive(store, _pack([_ev(evt)]))
        imported = [row for row in store.games() if row["run_id"] == GID]
        assert len(imported) == 1
        assert imported[0]["player"] != "mum"
        assert imported[0]["player"].startswith("mum #")
    finally:
        store.close()


def test_format_character_name_collides(tmp_path: Path) -> None:
    evt, _pk = _solo(tmp_path, "sign", who="M\u200bum")
    _path, store = _board(tmp_path, "dst")
    try:
        store.new_game("local-mum", "x01", {}, "Mum", RIG, 1.0)
        restore_archive(store, _pack([_ev(evt)]))
        imported = [row for row in store.games() if row["run_id"] == GID][0]
        assert "\u200b" not in imported["player"]
        assert imported["player"].startswith("mum #")
    finally:
        store.close()


def test_abandoned_with_source_event_id_accepts_a_later_finish(tmp_path: Path) -> None:
    out, scratch = _board(tmp_path, "sign")
    try:
        key = _key(out)
        abandoned = _sign(
            scratch, X01(501, True), [_dart(1, "T20")], [None], key, outcome="abandoned")
        finished = _sign(
            scratch, X01(501, True), _nine(), [None], key, outcome="finished",
            created=SIGN_AT + 30)
        assert finished["kind"] == 1706
    finally:
        scratch.close()
    _path, store = _board(tmp_path, "dst")
    try:
        first = restore_archive(store, _pack([_ev(abandoned)]), local_player_name="Ada")
        assert first.games_written == 1
        row = store.games()[0]
        assert row["status"] == "abandoned"
        assert row["source_event_id"] == _eid(abandoned)
        assert store.throws(GID) == []
        second = restore_archive(store, _pack([_ev(finished)]), local_player_name="Ada")
        assert second.kept_zero == 0
        assert second.throws_written == 9
        updated = [one for one in store.games() if one["run_id"] == GID][0]
        assert updated["status"] == "finished"
        assert updated["source_event_id"] == _eid(abandoned)
        assert len(store.throws(GID)) == 9
    finally:
        store.close()


def test_amend_copies_capture_only_when_the_score_is_unchanged() -> None:
    changed = _dart_obj("T19", 1)
    kept = _dart_obj("T20", 2)
    restore_mod._copy_captures(
        [changed, kept],
        {GID: [(10.0, 8.0, 9.0, "T20"), (11.0, 3.0, 4.0, "T20")]},
        match_score=True)
    assert changed.x_mm is None
    assert changed.captured_ts == 50.0
    assert kept.x_mm == 3.0
    assert kept.captured_ts == 11.0


def test_nested_line_is_archive_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(restore_mod, "MAX_LINE_BYTES", 400_000)
    n = 80_000
    raw = (
        b'{"type":"manifest","v":' + (b"[" * n) + b"1" + (b"]" * n)
        + b',"holder_pk":null,"created_ts":1}\n'
    )
    _path, store = _board(tmp_path, "dst")
    try:
        with pytest.raises(ArchiveError) as caught:
            restore_archive(store, raw)
        assert type(caught.value) is ArchiveError
        assert caught.value.code == "corrupt_payload"
        _empty(store)
    finally:
        store.close()


def test_huge_int_line_is_archive_error(tmp_path: Path) -> None:
    raw = (
        b'{"type":"manifest","v":1,"holder_pk":null,"created_ts":' + (b"9" * 5000) + b"}\n"
    )
    _path, store = _board(tmp_path, "dst")
    try:
        with pytest.raises(ArchiveError) as caught:
            restore_archive(store, raw)
        assert type(caught.value) is ArchiveError
        assert caught.value.code == "corrupt_payload"
        assert caught.value.detail == "json"
        _empty(store)
    finally:
        store.close()


def test_content_recursion_is_archive_error() -> None:
    deep = "[" * 80000 + "1" + "]" * 80000
    with pytest.raises(ArchiveError) as caught:
        restore_mod._content({"content": deep})
    assert caught.value.code == "corrupt_payload"
    with pytest.raises(ArchiveError) as loaded:
        restore_mod._loads_dict(deep)
    assert loaded.value.code == "corrupt_payload"


def test_count_verify_failure_replay_mismatch_is_counted(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out, scratch = _board(tmp_path, "sign")
    try:
        key = _key(out)
        throws = _nine()
        _sign(scratch, X01(501, True), throws, [None], key)
        throws[1]["corrected"] = 1
        amended = _sign(
            scratch, X01(501, True), throws, [None], key, created=SIGN_AT + 10)
        assert amended["kind"] == 1706
    finally:
        scratch.close()
    real = restore_mod.verify_amendment

    def boom(evt: object, orig: object, **kwargs: object) -> object:
        if orig is None:
            raise RulesError("replay_mismatch", "walk")
        fn = cast(Callable[..., object], real)
        return fn(evt, orig, **kwargs)

    monkeypatch.setattr(restore_mod, "verify_amendment", boom)
    _path, store = _board(tmp_path, "dst")
    try:
        good, _pk = _anon_signed(tmp_path, "good", GID2)
        report = restore_archive(store, _pack([_ev(amended), _ev(good)]))
        assert report.skipped_replay_mismatch == 1
        assert report.refused.get("replay_mismatch") == 1
        assert GID not in {row["run_id"] for row in store.games()}
        assert [row["run_id"] for row in store.games() if row["run_id"] == GID2] == [GID2]
        assert _source(store, _eid(amended)) == "archive"
    finally:
        store.close()


def test_mm_over_cap_is_a_counted_skip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A second mm entry past the per-gid cap is skipped, and its coordinate is not stored."""
    monkeypatch.setattr(restore_mod, "MAX_MM_PER_GID", 1)
    evt, _pk = _solo(tmp_path, "sign", anon=True)
    mm = {
        "type": "mm", "gid": GID, "throws": [
            {"leg": 0, "visit": 0, "dart": 0, "x_mm": 1.0, "y_mm": 2.0},
            {"leg": 0, "visit": 0, "dart": 1, "x_mm": 3.0, "y_mm": 4.0},
        ],
    }
    store, report = _go(tmp_path, [_ev(evt), mm], local_player_name="Ada")
    try:
        assert report.skipped_invalid == 1
        thrown = store.throws(GID)
        assert thrown[0]["x_mm"] == 1.0
        assert thrown[1]["x_mm"] is None
    finally:
        store.close()


def _anon_signed(tmp: Path, name: str, gid: str) -> tuple[dict[str, object], str]:
    out, scratch = _board(tmp, name)
    try:
        key = _key(out)
        evt = _sign(scratch, X01(501, True), _nine(), [None], key, gid=gid)
        return evt, key.pubkey
    finally:
        scratch.close()
