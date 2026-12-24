"""Export one holder's archive from stats.db. S1 seals it; S2 must read it back.

The plain text is manifest, then 1716, 1703, 1701, 1706 (each by created_at, then
event id), then mm lines, then legacy lines for runs with no 1701. Stated bounds
for the large board are EXPORT_PEAK_BYTES and EXPORT_SECONDS.
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import time
import tracemalloc
from pathlib import Path

import pytest

from trainer import guest_pass as gp
from trainer import identity, result_event, rig_key
from trainer.archive_envelope import InvalidArchive, open_archive
from trainer.bindings import Bindings
from trainer.games.x01 import X01
from trainer.identity import bech32_encode, normalize_player
from trainer.stats import export_events
from trainer.stats.export_events import export_archive
from trainer.stats.restore_events import _fold, restore_archive
from trainer.stats.store import StatsStore

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"
PLAYED = 1790000600
ENDED = 1790001500
PASS_AT = 1790000400
SIGN_AT = 1790001500
GID = "r-" + "ab" * 12
GID_OTHER = "r-" + "cd" * 12
LEGACY = "r-20260801-0007"
LEGACY_FREE = "r-20260801-0008"
LEGACY_OTHER = "r-other-holder-0001"
LIVE = "r-live-unsigned-0001"
SECRET = "cap-SECRET-TOKEN"
VOID_MM = 424242.0
ARCHIVE_SK = bytes(range(32))
CREATED = 1790002000
# S1.seal takes the whole plaintext (AES-GCM tags the gzip of the payload).
# These bounds are the export call only: 2_000 results and 50_000 throws.
EXPORT_PEAK_BYTES = 64 * 1024 * 1024
EXPORT_SECONDS = 20.0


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


def _phone(signer: identity.Identity, k: str, name: str) -> dict[str, object]:
    guest = identity.generate()[1].pubkey_xonly.hex()
    tags = gp.build_tags("d" * 16, guest, RIG, PASS_AT + 36000, name, "n" * 16)
    return _event(identity.sign_event(signer, {
        "kind": gp.KIND_PASS, "created_at": PASS_AT,
        "content": "ocd-consent:v1:" + k, "tags": tags,
    }))


def _dart(i: int, score: str, round_idx: int) -> dict[str, object]:
    return {
        "id": i, "score": score, "ring": None, "bounce": 0, "voided": 0,
        "context": {"thrower": "Ada", "leg": 1}, "round_idx": round_idx,
    }


def _nine() -> list[dict[str, object]]:
    scores = ["T20", "T20", "T20", "T20", "T20", "T20", "T20", "T19", "D12"]
    rows = [_dart(0, "T1", 0)]
    rows[0]["voided"] = 1
    for n, score in enumerate(scores, start=1):
        rows.append(_dart(n, score, round_idx=(n - 1) // 3))
    return rows


def _exec(store: StatsStore, sql: str, params: tuple[object, ...]) -> None:
    with store._db:
        store._db.execute(sql, params)


def _sign(store: StatsStore, throws: list[dict[str, object]], seat: object,
          key: rig_key.RigKey, *, gid: str, created: int, ended: float) -> dict[str, object]:
    evt = result_event.sign_or_amend(
        store, X01(501, True), [{"run_id": gid, "config": {"start": 501, "double_out": True}}],
        throws, [seat], rig_id=RIG, rig_key=key,
        played_ts=float(PLAYED), ended_ts=ended, outcome="finished",
        clock_synced_at_start=True, clock_synced_now=True,
        created_at=created, received_ts=float(created))
    if evt is None:
        raise AssertionError("sign")
    return evt


def _add_kept(store: StatsStore, run_id: str) -> None:
    """Nine scoring darts. The first carries coordinates and a capture id."""
    scores = ["T20", "T20", "T20", "T20", "T20", "T20", "T20", "T19", "D12"]
    rings = ["triple"] * 7 + ["triple", "double"]
    sectors = [20] * 7 + [19, 12]
    for i, score in enumerate(scores):
        proposed = {"x": 1.5, "y": -2.5} if i == 0 else None
        store.add_throw(
            run_id, i // 3, (i % 3) + 1, float(1_000_000_000 + i), score, sectors[i], rings[i],
            float(i + 1), -2.0, proposed, "auto", False, False,
            {"thrower": "Ada", "dart_origin": "camera"} if i == 0 else {"thrower": "Ada"},
            model_version="tipnet-v12" if i == 0 else None,
            confidence=0.5 if i == 0 else None,
            miss_mass=0.25 if i == 0 else None,
            capture_id=SECRET if i == 0 else None,
            calibration_id="a1b2c3d4e5f60718" if i == 0 else None)


def _void_one(store: StatsStore, run_id: str) -> None:
    store.add_throw(
        run_id, 0, 1, 1.0, "T1", 1, "triple", VOID_MM, VOID_MM, None, "auto", False, False,
        {}, capture_id=SECRET + "-void")
    _exec(store, "UPDATE throws SET voided=1 WHERE run_id=? AND x_mm=?", (run_id, VOID_MM))


def _bind(out: Path, name: str, pk: str) -> None:
    """The board's name file: this local name belongs to ``pk``."""
    Bindings(str(out)).bind(name, bech32_encode("npub", bytes.fromhex(pk)), "key")


def _finish_legacy(store: StatsStore, run_id: str, player: str, config: dict[str, object],
                   started: float) -> None:
    store.new_game(run_id, "x01", config, player, RIG, started)
    store.add_throw(
        run_id, 0, 1, started + 10.0, "S20", 20, "single", 0.5, -99.0, None, "auto",
        False, False, {"thrower": player}, model_version="not-in-legacy")
    store.finish_game(run_id, started + 410.0, 18.0, "lower_better",
                      {"three_dart_avg": 83.5, "won": True})


def _seed(tmp: Path, name: str) -> tuple[StatsStore, str, str]:
    """Holder game on GID, plus rows the export must leave out."""
    out, store = _board(tmp, name)
    key = _key(out)
    player = identity.generate()[1]
    seat = _phone(player, key.pubkey, "Ada")
    pk = _eid_of(seat, "pubkey")
    other = identity.generate()[1]
    other_seat = _phone(other, key.pubkey, "Bea")
    other_pk = _eid_of(other_seat, "pubkey")
    throws = _nine()
    store.new_game(GID, "x01", {"start": 501, "double_out": True}, "ada", RIG, float(PLAYED))
    _void_one(store, GID)
    _add_kept(store, GID)
    _sign(store, throws, seat, key, gid=GID, created=SIGN_AT, ended=float(ENDED))
    store.finish_game(GID, float(ENDED), 18.0, "lower_better", {"won": True})
    store.add_signed_event(
        key.sign(1703, [["e", _eid(seat)], ["venue", RIG]], "", SIGN_AT + 40),
        received_ts=float(SIGN_AT + 40))
    store.add_signed_event(
        key.sign(1716, [["p", "12" * 32], ["venue", RIG]], "", SIGN_AT + 80),
        received_ts=float(SIGN_AT + 80))
    store.add_signed_event(
        key.sign(1703, [["e", "ff" * 32], ["venue", RIG]], "", SIGN_AT + 41),
        received_ts=float(SIGN_AT + 41))
    foreign = _key(tmp / (name + "-other-key"))
    store.add_signed_event(
        foreign.sign(1716, [["p", "34" * 32], ["venue", RIG]], "", SIGN_AT + 81),
        received_ts=float(SIGN_AT + 81))
    store.new_game(GID_OTHER, "x01", {"start": 501, "double_out": True}, "bea", RIG,
                   float(PLAYED))
    _sign(store, throws, other_seat, key, gid=GID_OTHER, created=SIGN_AT + 3,
          ended=float(ENDED))
    store.finish_game(GID_OTHER, float(ENDED), 18.0, "lower_better", {"won": True})
    _finish_legacy(
        store, LEGACY, "joen",
        {"start": 501, "double_out": True, "player_npubs": {"joen": pk}}, 1785500000.0)
    _finish_legacy(store, LEGACY_FREE, "ada", {"start": 501, "double_out": True}, 1785501000.0)
    _finish_legacy(
        store, LEGACY_OTHER, "bea",
        {"start": 501, "double_out": True, "player_npubs": {"bea": other_pk}}, 1785502000.0)
    _bind(out, "joen", pk)
    _bind(out, "bea", other_pk)
    store.new_game(LIVE, "x01", {"start": 501}, "ada", RIG, float(PLAYED) + 5)
    _exec(
        store,
        "INSERT INTO signed_events (event_id, kind, pubkey, created_at, event_json,"
        " source, received_ts) VALUES (?,?,?,?,?,?,?)",
        ("ab" * 32, 9999, pk, SIGN_AT, '{"id":"never-signed-junk","kind":9999}', "local", 1.0))
    _exec(
        store,
        "INSERT INTO signed_events (event_id, kind, pubkey, created_at, event_json,"
        " source, received_ts) VALUES (?,?,?,?,?,?,?)",
        ("cd" * 32, 1701, pk, SIGN_AT, "not-json", "local", 1.0))
    return store, pk, key.pubkey


def _eid_of(evt: dict[str, object], field: str) -> str:
    raw = evt.get(field)
    if type(raw) is not str:
        raise AssertionError(field)
    return raw


def _export(store: StatsStore, path: Path, holder: str, *, include_mm: bool = True,
            include_legacy: bool = True, kdf_mode: int = 1,
            key: bytes | str = ARCHIVE_SK) -> object:
    return export_archive(
        store, str(path), holder, key, kdf_mode=kdf_mode, include_mm=include_mm,
        include_legacy=include_legacy, created_ts=CREATED, source_rig=RIG)


def _lines(path: Path, key: bytes | str = ARCHIVE_SK) -> list[str]:
    opened = open_archive(path.read_bytes(), key)
    return [line for line in opened]


def _obj(line: str) -> dict[str, object]:
    loaded: object = json.loads(line)
    if type(loaded) is not dict:
        raise AssertionError("line")
    out: dict[str, object] = {}
    for key, item in loaded.items():
        if type(key) is not str:
            raise AssertionError("key")
        out[key] = item
    return out


def _kind(line: str) -> int:
    body = _obj(line).get("event")
    if type(body) is not dict:
        raise AssertionError("event")
    kind = body.get("kind")
    if type(kind) is not int:
        raise AssertionError("kind")
    return kind


def _rows(store: StatsStore, sql: str, params: tuple[object, ...] = ()) -> list[sqlite3.Row]:
    return list(store._db.execute(sql, params))


def _game(store: StatsStore, run_id: str) -> sqlite3.Row:
    rows = _rows(store, "SELECT * FROM games WHERE run_id=?", (run_id,))
    if len(rows) != 1:
        raise AssertionError(run_id)
    return rows[0]


def _throws(store: StatsStore, run_id: str, *, voided: bool = False) -> list[sqlite3.Row]:
    if voided:
        return _rows(
            store,
            "SELECT * FROM throws WHERE run_id=? ORDER BY round_idx, dart_in_visit, id",
            (run_id,))
    return _rows(
        store,
        "SELECT * FROM throws WHERE run_id=? AND COALESCE(voided,0)=0"
        " ORDER BY round_idx, dart_in_visit, id",
        (run_id,))


def _text(row: sqlite3.Row, name: str) -> str | None:
    raw = row[name]
    if raw is None:
        return None
    if type(raw) is not str:
        raise AssertionError(name)
    return raw


def _num(row: sqlite3.Row, name: str) -> float | None:
    raw = row[name]
    if raw is None:
        return None
    if type(raw) is bool or not (type(raw) is int or type(raw) is float):
        raise AssertionError(name)
    return float(raw)


def _int(row: sqlite3.Row, name: str) -> int:
    raw = row[name]
    if type(raw) is bool or type(raw) is not int:
        raise AssertionError(name)
    return raw


def _parsed(raw: str | None) -> object:
    if raw is None:
        return None
    loaded: object = json.loads(raw)
    return loaded


# --- acceptance ----------------------------------------------------------------
def test_export_decrypts_with_s1(tmp_path: Path) -> None:
    out, store = _board(tmp_path, "one")
    key = _key(out)
    player = identity.generate()[1]
    seat = _phone(player, key.pubkey, "Ada")
    pk = _eid_of(seat, "pubkey")
    dest = tmp_path / "one.ocd-archive"
    try:
        store.new_game(GID, "x01", {"start": 501, "double_out": True}, "ada", RIG, float(PLAYED))
        evt = _sign(store, _nine(), seat, key, gid=GID, created=SIGN_AT, ended=float(ENDED))
        export_archive(store, str(dest), pk, ARCHIVE_SK, created_ts=CREATED)
        lines = _lines(dest)
        manifest = _obj(lines[0])
        assert manifest.get("type") == "manifest"
        assert manifest.get("source_rig") == RIG
        event = _obj(lines[1])
        body = event.get("event")
        if type(body) is not dict:
            raise AssertionError("event")
        assert body.get("id") == _eid(evt)
    finally:
        store.close()


def test_manifest_key_order_matches_the_empty_appendix_shape(tmp_path: Path) -> None:
    _out, store = _board(tmp_path, "empty")
    dest = tmp_path / "empty.ocd-archive"
    holder = "ab" * 32
    try:
        export_archive(store, str(dest), holder, ARCHIVE_SK, created_ts=CREATED, source_rig=RIG)
        manifest = _obj(_lines(dest)[0])
        assert list(manifest) == [
            "counts", "created_ts", "holder_pk", "source_rig", "type", "v"]
        counts = manifest.get("counts")
        if type(counts) is not dict:
            raise AssertionError("counts")
        assert list(counts) == ["events", "legacy", "mm"]
        assert counts == {"events": 0, "legacy": 0, "mm": 0}
        assert manifest.get("holder_pk") == holder
        assert manifest.get("v") == 1
    finally:
        store.close()


def test_event_order_is_retirement_end_result_amendment(tmp_path: Path) -> None:
    out, store = _board(tmp_path, "order")
    key = _key(out)
    player = identity.generate()[1]
    seat = _phone(player, key.pubkey, "Ada")
    pk = _eid_of(seat, "pubkey")
    throws = _nine()
    dest = tmp_path / "order.ocd-archive"
    try:
        store.new_game(GID, "x01", {"start": 501, "double_out": True}, "ada", RIG, float(PLAYED))
        _add_kept(store, GID)
        _sign(store, throws, seat, key, gid=GID, created=SIGN_AT, ended=float(ENDED))
        amended = _sign(store, throws, seat, key, gid=GID, created=SIGN_AT + 1, ended=float(ENDED) + 1)
        assert amended.get("kind") == 1706
        store.finish_game(GID, float(ENDED), 18.0, "lower_better", {"won": True})
        # Insert the later end first. Output order is created_at, then id, inside the kind.
        store.add_signed_event(
            key.sign(1703, [["e", _eid(seat)], ["venue", RIG]], "", SIGN_AT + 60),
            received_ts=1.0)
        store.add_signed_event(
            key.sign(1703, [["e", _eid(seat)], ["venue", RIG]], "", SIGN_AT + 40),
            received_ts=1.0)
        store.add_signed_event(
            key.sign(1716, [["p", "12" * 32], ["venue", RIG]], "", SIGN_AT + 80),
            received_ts=1.0)
        _bind(out, "joen", pk)
        _finish_legacy(store, LEGACY, "joen", {"start": 501, "double_out": True}, 1785500000.0)
        _export(store, dest, pk)
        lines = _lines(dest)
        kinds = [_kind(line) for line in lines if _obj(line).get("type") == "event"]
        assert kinds == [1716, 1703, 1703, 1701, 1706]
        ends = [_obj(line) for line in lines if _kind_is(line, 1703)]
        assert _created(ends[0]) < _created(ends[1])
        types = [_obj(line).get("type") for line in lines]
        assert types[0] == "manifest"
        assert types[-2] == "mm"
        assert types[-1] == "legacy"
        assert "mm" not in types[: types.index("mm")]
        empty_out, empty = _board(tmp_path, "order-dst")
        del empty_out
        try:
            report = restore_archive(
                empty, lines, target_pk=pk, local_player_name="Ada")
            assert report.skipped_mm_orphan == 0
        finally:
            empty.close()
    finally:
        store.close()


def _kind_is(line: str, kind: int) -> bool:
    body = _obj(line)
    if body.get("type") != "event":
        return False
    return _kind(line) == kind


def _created(line: dict[str, object]) -> int:
    body = line.get("event")
    if type(body) is not dict:
        raise AssertionError("event")
    created = body.get("created_at")
    if type(created) is not int:
        raise AssertionError("created_at")
    return created


def test_holder_filter_omits_another_player(tmp_path: Path) -> None:
    store, pk, _rig = _seed(tmp_path, "hold")
    dest = tmp_path / "hold.ocd-archive"
    try:
        _export(store, dest, pk)
        plain = "".join(_lines(dest))
        other = _rows(store, "SELECT event_id FROM signed_events WHERE gid=?", (GID_OTHER,))
        assert len(other) == 1
        assert other[0]["event_id"] not in plain
        assert GID_OTHER not in plain
    finally:
        store.close()


def test_unrelated_end_and_retirement_are_omitted(tmp_path: Path) -> None:
    store, pk, rig = _seed(tmp_path, "refs")
    dest = tmp_path / "refs.ocd-archive"
    try:
        _export(store, dest, pk)
        plain = "".join(_lines(dest))
        for row in _rows(store, "SELECT event_id, kind, pubkey, event_json FROM signed_events"):
            eid = row["event_id"]
            if type(eid) is not str:
                continue
            kind = row["kind"]
            if kind == 1703 and "ff" * 32 in str(row["event_json"]):
                assert eid not in plain
            if kind == 1716 and row["pubkey"] != rig:
                assert eid not in plain
            if kind == 1716 and row["pubkey"] == rig:
                assert eid in plain
            if kind == 1703 and _eid_in_tags(str(row["event_json"])):
                assert eid in plain
    finally:
        store.close()


def _eid_in_tags(raw: str) -> bool:
    loaded: object = json.loads(raw)
    if type(loaded) is not dict:
        return False
    tags = loaded.get("tags")
    if type(tags) is not list or not tags:
        return False
    first = tags[0]
    return type(first) is list and len(first) >= 2 and first[1] != "ff" * 32


def test_voided_active_junk_and_signed_run_are_omitted(tmp_path: Path) -> None:
    store, pk, _rig = _seed(tmp_path, "drop")
    dest = tmp_path / "drop.ocd-archive"
    try:
        _export(store, dest, pk)
        plain = "".join(_lines(dest))
        assert "424242" not in plain
        assert LIVE not in plain
        assert "never-signed-junk" not in plain
        assert "not-json" not in plain
        assert ("cd" * 32) not in plain
        legacy_ids = [
            str(_obj(line).get("game")) for line in _lines(dest)
            if _obj(line).get("type") == "legacy"]
        assert GID not in "".join(legacy_ids)
        assert LEGACY_OTHER not in plain
        assert LEGACY in plain
        assert LEGACY_FREE not in plain
    finally:
        store.close()


def test_include_mm_false_omits_mm_lines(tmp_path: Path) -> None:
    store, pk, _rig = _seed(tmp_path, "nomm")
    dest = tmp_path / "nomm.ocd-archive"
    try:
        assert _throws(store, GID)[0]["x_mm"] == 1.0
        _export(store, dest, pk, include_mm=False)
        lines = _lines(dest)
        assert all(_obj(line).get("type") != "mm" for line in lines)
        counts = _obj(lines[0]).get("counts")
        if type(counts) is not dict:
            raise AssertionError("counts")
        assert counts.get("mm") == 0
    finally:
        store.close()


def test_file_mode_is_0600_and_replace_is_atomic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store, pk, _rig = _seed(tmp_path, "atom")
    dest = tmp_path / "atom.ocd-archive"
    try:
        _export(store, dest, pk, include_mm=False, include_legacy=False)
        assert os.stat(dest).st_mode & 0o777 == 0o600
        previous = dest.read_bytes()

        def _boom(src: str, dst: str) -> None:
            del src, dst
            raise OSError("disk")

        monkeypatch.setattr(os, "replace", _boom)
        with pytest.raises(OSError, match="disk"):
            _export(store, dest, pk, include_mm=False, include_legacy=False)
        assert dest.read_bytes() == previous
        assert not (tmp_path / "atom.ocd-archive.partial").exists()
    finally:
        store.close()


def test_export_file_contains_no_nsec(tmp_path: Path) -> None:
    store, pk, _rig = _seed(tmp_path, "sec")
    dest = tmp_path / "sec.ocd-archive"
    try:
        _export(store, dest, pk)
        plain = "".join(_lines(dest))
        assert "nsec" not in plain
        assert "nsec1" not in plain
        assert ARCHIVE_SK.hex() not in plain
        assert SECRET not in plain
        assert SECRET + "-void" not in plain
    finally:
        store.close()


def test_holder_pk_must_be_64_lowercase_hex(tmp_path: Path) -> None:
    _out, store = _board(tmp_path, "bad")
    dest = tmp_path / "bad.ocd-archive"
    try:
        with pytest.raises(InvalidArchive):
            export_archive(store, str(dest), "AB" * 32, ARCHIVE_SK, created_ts=CREATED)
        assert not dest.exists()
        assert not Path(str(dest) + ".partial").exists()
    finally:
        store.close()


def test_passphrase_export_opens_with_s1(tmp_path: Path) -> None:
    store, pk, _rig = _seed(tmp_path, "phrase")
    dest = tmp_path / "phrase.ocd-archive"
    phrase = "passphrase-ok"
    try:
        _export(store, dest, pk, kdf_mode=2, key=phrase, include_mm=False, include_legacy=False)
        manifest = _obj(_lines(dest, phrase)[0])
        assert manifest.get("holder_pk") == pk
    finally:
        store.close()


def test_export_does_not_hold_the_store_lock(tmp_path: Path) -> None:
    store, pk, _rig = _seed(tmp_path, "lock")
    dest = tmp_path / "lock.ocd-archive"

    def _boom(signum: int, frame: object) -> None:
        del signum, frame
        raise AssertionError("export held the store lock")

    previous = signal.signal(signal.SIGALRM, _boom)
    signal.alarm(5)
    store._lock.acquire()
    try:
        _export(store, dest, pk, include_mm=False, include_legacy=False)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
        store._lock.release()
        store.close()


def test_round_trip_matches_holder_rows(tmp_path: Path) -> None:
    store, pk, _rig = _seed(tmp_path, "src")
    dest = tmp_path / "src.ocd-archive"
    _out, empty = _board(tmp_path, "dst")
    del _out
    try:
        exported = _export(store, dest, pk)
        assert getattr(exported, "legacy_unowned", None) == 1
        lines = _lines(dest)
        report = restore_archive(empty, lines, target_pk=pk, local_player_name="Ada")
        assert report.skipped_mm_orphan == 0
        _assert_events(store, empty)
        _assert_signed_game(store, empty)
        _assert_signed_throws(store, empty)
        _assert_legacy(store, empty, LEGACY, "joen")
        assert _rows(empty, "SELECT 1 FROM games WHERE run_id=?", (LEGACY_FREE,)) == []
        assert _rows(empty, "SELECT 1 FROM games WHERE run_id=?", (GID_OTHER,)) == []
        assert _rows(empty, "SELECT 1 FROM games WHERE run_id=?", (LEGACY_OTHER,)) == []
        assert _rows(empty, "SELECT 1 FROM games WHERE run_id=?", (LIVE,)) == []
        again = restore_archive(empty, lines, target_pk=pk, local_player_name="Ada")
        assert again.events_stored == 0
        assert again.games_written == 0
        assert again.throws_written == 0
        assert again.legacy_inserted == 0
        _assert_events(store, empty)
    finally:
        store.close()
        empty.close()


def _assert_events(src: StatsStore, dst: StatsStore) -> None:
    kept = (
        "event_id", "kind", "pubkey", "created_at", "gid", "corrects_id",
        "pass_id", "mode", "rules", "event_json")
    src_rows = _rows(src, "SELECT * FROM signed_events WHERE kind IN (1701,1706,1703,1716)")
    want = [row for row in src_rows if _kept_event(row)]
    got = _rows(dst, "SELECT * FROM signed_events ORDER BY created_at, event_id")
    assert len(got) == len(want)
    want.sort(key=lambda row: (int(row["created_at"]), str(row["event_id"])))
    for src_row, dst_row in zip(want, got, strict=True):
        for name in kept:
            assert dst_row[name] == src_row[name]
        assert dst_row["source"] == "archive"
        assert dst_row["source"] != src_row["source"]
        assert dst_row["received_ts"] != src_row["received_ts"]


def _kept_event(row: sqlite3.Row) -> bool:
    raw = row["event_json"]
    if type(raw) is not str:
        return False
    try:
        json.loads(raw)
    except json.JSONDecodeError:
        return False
    if row["kind"] == 1701 and row["gid"] == GID_OTHER:
        return False
    if row["kind"] == 1703 and "ff" * 32 in raw:
        return False
    if row["kind"] == 1716 and "34" * 32 in raw:
        return False
    return row["kind"] in (1701, 1706, 1703, 1716) and row["gid"] != GID_OTHER


def _assert_signed_game(src: StatsStore, dst: StatsStore) -> None:
    a, b = _game(src, GID), _game(dst, GID)
    for name in ("run_id", "mode", "player", "rig_id", "status", "tracked", "source_event_id"):
        assert b[name] == a[name]
    assert _num(b, "started_ts") == _num(a, "started_ts")
    assert _num(b, "ended_ts") == _num(a, "ended_ts")
    assert b["player"] == normalize_player("Ada")
    # Replay rebuilds config, metric, metric_kind, and summary. They are not a copy.
    assert _parsed(_text(b, "config")) != _parsed(_text(a, "config"))


def _assert_signed_throws(src: StatsStore, dst: StatsStore) -> None:
    origin = _throws(src, GID)
    restored = _throws(dst, GID)
    assert len(origin) == 9
    assert len(restored) == 9
    played, ended = float(PLAYED), float(ENDED)
    for i, (a, b) in enumerate(zip(origin, restored, strict=True)):
        for name in (
                "round_idx", "dart_in_visit", "score", "sector", "ring",
                "x_mm", "y_mm", "proposed_x_mm", "proposed_y_mm", "bounce",
                "model_version", "confidence", "miss_mass", "calibration_id", "corrected"):
            assert b[name] == a[name], name
        assert _context(b).get("dart_origin") == _context(a).get("dart_origin")
        synthetic = played + (ended - played) * (i + 1) / 10
        got = _num(b, "captured_ts")
        assert got is not None and abs(got - synthetic) < 1e-6
        assert got != _num(a, "captured_ts")
        assert b["source"] == "event_restore"
        assert _int(b, "backfilled") == 1
        assert b["capture_id"] is None


def _context(row: sqlite3.Row) -> dict[str, object]:
    raw = _text(row, "context")
    loaded: object = json.loads(raw or "{}")
    if type(loaded) is not dict:
        return {}
    out: dict[str, object] = {}
    for key, item in loaded.items():
        if type(key) is str:
            out[key] = item
    return out


def _assert_legacy(src: StatsStore, dst: StatsStore, run_id: str, archived_player: str) -> None:
    a, b = _game(src, run_id), _game(dst, run_id)
    for name in ("run_id", "mode", "rig_id", "status", "metric_kind", "tracked"):
        assert b[name] == a[name]
    assert _num(b, "started_ts") == _num(a, "started_ts")
    assert _num(b, "ended_ts") == _num(a, "ended_ts")
    assert _num(b, "metric") == _num(a, "metric")
    assert _parsed(_text(b, "config")) == _parsed(_text(a, "config"))
    assert _parsed(_text(b, "summary")) == _parsed(_text(a, "summary"))
    assert b["source_event_id"] is None
    assert b["player"] == "ada"
    assert a["player"] == archived_player
    origin, restored = _throws(src, run_id), _throws(dst, run_id)
    assert len(origin) == len(restored) == 1
    left, right = origin[0], restored[0]
    for name in (
            "round_idx", "dart_in_visit", "score", "sector", "ring",
            "x_mm", "y_mm", "proposed_x_mm", "proposed_y_mm", "corrected",
            "late_add", "bounce"):
        assert right[name] == left[name]
    assert _num(right, "captured_ts") == _num(left, "captured_ts")
    assert _context(right) == _context(left)
    assert right["source"] == "archive_legacy"
    assert left["source"] == "auto"
    assert _int(right, "backfilled") == 1
    assert right["capture_id"] is None
    assert right["model_version"] is None
    assert left["model_version"] == "not-in-legacy"


def test_unbound_legacy_is_absent(tmp_path: Path) -> None:
    """B's finished game, with no name binding, is not in A's file."""
    out, store = _board(tmp_path, "unbound")
    holder = identity.generate()[1].pubkey_xonly.hex()
    _bind(out, "ada", holder)
    dest = tmp_path / "unbound.ocd-archive"
    try:
        _finish_legacy(store, LEGACY_OTHER, "bea", {"start": 501}, 1785500000.0)
        exported = export_archive(
            store, str(dest), holder, ARCHIVE_SK, created_ts=CREATED, source_rig=RIG)
        plain = "".join(_lines(dest))
        assert LEGACY_OTHER not in plain
        assert getattr(exported, "legacy_unowned", None) == 1
    finally:
        store.close()


def test_bound_legacy_is_present(tmp_path: Path) -> None:
    """A name bindings.json gives to the holder is exported, even when the game's own book disagrees."""
    out, store = _board(tmp_path, "bound")
    holder = identity.generate()[1].pubkey_xonly.hex()
    _bind(out, "ada", holder)
    dest = tmp_path / "bound.ocd-archive"
    try:
        _finish_legacy(
            store, LEGACY, "ada",
            {"start": 501, "player_npubs": {"ada": "00" * 32}}, 1785500000.0)
        exported = export_archive(
            store, str(dest), holder, ARCHIVE_SK, created_ts=CREATED, source_rig=RIG)
        assert LEGACY in "".join(_lines(dest))
        assert getattr(exported, "legacy_unowned", None) == 0
    finally:
        store.close()


def test_name_bound_to_another_pk_is_absent(tmp_path: Path) -> None:
    """A name the board binds to someone else is left out, and is not counted as unlinked."""
    out, store = _board(tmp_path, "otherpk")
    holder = identity.generate()[1].pubkey_xonly.hex()
    other = identity.generate()[1].pubkey_xonly.hex()
    _bind(out, "bea", other)
    dest = tmp_path / "otherpk.ocd-archive"
    try:
        _finish_legacy(store, LEGACY_OTHER, "bea", {"start": 501}, 1785500000.0)
        exported = export_archive(
            store, str(dest), holder, ARCHIVE_SK, created_ts=CREATED, source_rig=RIG)
        assert LEGACY_OTHER not in "".join(_lines(dest))
        assert getattr(exported, "legacy_unowned", None) == 0
    finally:
        store.close()


def test_name_bound_to_the_holder_and_another_npub_is_absent(tmp_path: Path) -> None:
    """The same folded name on the holder and on someone else is neither owned nor unowned."""
    out, store = _board(tmp_path, "both")
    holder = identity.generate()[1].pubkey_xonly.hex()
    other = identity.generate()[1].pubkey_xonly.hex()
    _bind(out, "Ada", holder)
    (out / "players.json").write_text(json.dumps([{
        "name": "ada",
        "npub": bech32_encode("npub", bytes.fromhex(other)),
    }]))
    assert _fold("Ada") == _fold("ada")
    dest = tmp_path / "both.ocd-archive"
    try:
        _finish_legacy(store, LEGACY, "ada", {"start": 501}, 1785500000.0)
        exported = export_archive(
            store, str(dest), holder, ARCHIVE_SK, created_ts=CREATED, source_rig=RIG)
        lines = _lines(dest)
        assert LEGACY not in "".join(lines)
        assert getattr(exported, "legacy_unowned", None) == 0
        counts = _obj(lines[0]).get("counts")
        if type(counts) is not dict:
            raise AssertionError("counts")
        assert counts.get("legacy") == 0
    finally:
        store.close()


def test_folded_legacy_name_matches_the_binding(tmp_path: Path) -> None:
    """NFKC and case go through S2's ``_fold``. A copied strip-and-lower misses the ligature."""
    assert export_events._fold is _fold
    out, store = _board(tmp_path, "fold")
    holder = identity.generate()[1].pubkey_xonly.hex()
    _bind(out, "FI", holder)
    game_player = "\ufb01"
    assert _fold(game_player) == _fold("FI")
    assert normalize_player(game_player) != _fold(game_player)
    dest = tmp_path / "fold.ocd-archive"
    try:
        _finish_legacy(
            store, LEGACY, game_player,
            {"start": 501, "player_npubs": {"x": "00" * 32}}, 1785500000.0)
        exported = export_archive(
            store, str(dest), holder, ARCHIVE_SK, created_ts=CREATED, source_rig=RIG)
        assert LEGACY in "".join(_lines(dest))
        assert getattr(exported, "legacy_unowned", None) == 0
    finally:
        store.close()


def test_large_board_stays_within_bounds(tmp_path: Path) -> None:
    _out, store = _board(tmp_path, "big")
    holder = "ab" * 32
    author = "cd" * 32
    tokens = "0:" + ",".join(["T20"] * 25)
    try:
        games: list[tuple[object, ...]] = []
        events: list[tuple[object, ...]] = []
        throws: list[tuple[object, ...]] = []
        for i in range(2000):
            gid = "r-" + f"{i:024x}"
            eid = f"{i:04x}" + "ab" * 30
            content = json.dumps({
                "pl": [{"seat": 0, "pk": holder, "name": "ada", "pass": "ee" * 32}],
                "gid": gid, "rig": RIG, "legs": [{"t": tokens}],
            }, separators=(",", ":"))
            event = json.dumps({
                "id": eid, "pubkey": author, "created_at": 1_700_000_000 + i,
                "kind": 1701, "tags": [["run", gid], ["m", "x01"]],
                "content": content, "sig": "00" * 64,
            }, separators=(",", ":"))
            games.append((gid, "x01", "{}", "ada", RIG, float(i), "finished", 1))
            events.append((eid, 1701, author, 1_700_000_000 + i, gid, event, "local", 1.0))
            for dart in range(25):
                throws.append((gid, 0, dart + 1, float(i), "T20", 20, "triple", 1.0, -2.0))
        with store._db:
            store._db.executemany(
                "INSERT INTO games (run_id, mode, config, player, rig_id, started_ts,"
                " status, tracked) VALUES (?,?,?,?,?,?,?,?)",
                games)
            store._db.executemany(
                "INSERT INTO signed_events (event_id, kind, pubkey, created_at, gid,"
                " event_json, source, received_ts) VALUES (?,?,?,?,?,?,?,?)",
                events)
            store._db.executemany(
                "INSERT INTO throws (run_id, round_idx, dart_in_visit, captured_ts, score,"
                " sector, ring, x_mm, y_mm) VALUES (?,?,?,?,?,?,?,?,?)",
                throws)
        del games, events, throws
        dest = tmp_path / "big.ocd-archive"
        tracemalloc.start()
        started = time.perf_counter()
        export_archive(
            store, str(dest), holder, ARCHIVE_SK, include_legacy=False,
            created_ts=CREATED, source_rig=RIG)
        elapsed = time.perf_counter() - started
        _current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert peak <= EXPORT_PEAK_BYTES, "peak=%d elapsed=%.3f" % (peak, elapsed)
        assert elapsed < EXPORT_SECONDS, "peak=%d elapsed=%.3f" % (peak, elapsed)
        manifest = _obj(_lines(dest)[0])
        counts = manifest.get("counts")
        if type(counts) is not dict:
            raise AssertionError("counts")
        assert counts.get("events") == 2000
        assert counts.get("mm") == 2000
    finally:
        store.close()
