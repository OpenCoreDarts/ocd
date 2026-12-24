"""Export one holder's `.ocd-archive` from the rows already in stats.db.

S1 seals gzip of the whole plaintext: AES-GCM cannot check the file one chunk
at a time, so ``seal`` takes bytes and this module builds one buffer. The rows
themselves are read in batches. A second connection opens a deferred read
snapshot and rolls it back when the read finishes. ``store._lock`` is not taken.
WAL lets the scorer's ``BEGIN IMMEDIATE`` commit while that snapshot is open, so
scoring does not stall. One snapshot, rather than several short transactions,
keeps a 1706 with the 1701 it amends.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import NoReturn, cast

from trainer.archive_envelope import InvalidArchive, seal
from trainer.identity import bech32_encode
from trainer.ocd_verify import RulesError, base_run
from trainer.stats.restore_events import _fold
from trainer.stats.store import StatsStore

_HEX = frozenset("0123456789abcdef")
_KIND_ORDER = {1716: 0, 1703: 1, 1701: 2, 1706: 3}
_RESULTS = frozenset({1701, 1706})
_LEGACY_STATUS = frozenset({"finished", "abandoned", "legacy"})
_BATCH = 64


@dataclass(frozen=True)
class ExportReport:
    """Lines written, and finished games left out because no name binding points at the holder."""

    events: int
    mm: int
    legacy: int
    legacy_unowned: int


def export_archive(
    store: StatsStore,
    path: str,
    holder_pk: str,
    key_or_passphrase: bytes | str,
    *,
    kdf_mode: int = 1,
    include_mm: bool = True,
    include_legacy: bool = True,
    created_ts: int | None = None,
    source_rig: str | None = None,
) -> ExportReport:
    """Write ``path`` for ``holder_pk``. The previous file stays if the replace fails.

    ``holder_pk`` is 64 lowercase hex. There is no whole-board export. ``kdf_mode``
    1 is the default; mode 2 is the caller's passphrase, at least 8 characters,
    which S1 checks. ``include_mm`` and ``include_legacy`` default to true.
    A legacy game is written only when ``games.player`` folds to a name this board
    already binds to the holder. ``legacy_unowned`` counts the ones with no binding.
    """
    holder = _holder_pk(holder_pk)
    holder_npub = bech32_encode("npub", bytes.fromhex(holder))
    when = int(time.time()) if created_ts is None else created_ts
    conn = _snapshot(store.path)
    try:
        body = _read(conn, holder, holder_npub, os.path.dirname(store.path),
                     include_mm, include_legacy)
    finally:
        _close_snapshot(conn)
    rig = source_rig if source_rig is not None else _source_rig(body.events)
    # S1.seal is annotated to take bytes. The AES-GCM tag covers the gzip of
    # that whole buffer, so the plaintext cannot be fed in incrementally.
    plain = bytes(_plain(body, holder, when, rig))
    blob = seal(plain, kdf_mode, key_or_passphrase, created_ts=when)
    del plain
    _write_atomic(path, blob)
    return ExportReport(len(body.events), len(body.mm), len(body.legacy), body.unowned)


def _holder_pk(value: str) -> str:
    if type(value) is not str or len(value) != 64 or any(ch not in _HEX for ch in value):
        _refuse("holder_pk")
    return value


def _refuse(detail: str) -> NoReturn:
    raise InvalidArchive(detail)


def _snapshot(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    # Deferred BEGIN is a read snapshot. It does not block a writer.
    conn.execute("BEGIN")
    return conn


def _close_snapshot(conn: sqlite3.Connection) -> None:
    try:
        conn.rollback()
    except sqlite3.Error:
        pass
    conn.close()


@dataclass
class _Event:
    kind: int
    created_at: int
    event_id: str
    raw: bytes
    gid: str | None


@dataclass
class _Body:
    events: list[_Event]
    mm: dict[str, bytes]
    legacy: list[bytes]
    winners: dict[str, _Event]
    unowned: int


def _read(conn: sqlite3.Connection, holder: str, holder_npub: str, out_dir: str,
          include_mm: bool, include_legacy: bool) -> _Body:
    results, blocked, authors, passes = _results(conn, holder)
    refs = _refs(conn, authors, passes)
    events = results + refs
    events.sort(key=lambda item: (_KIND_ORDER[item.kind], item.created_at, item.event_id))
    winners = _winners(results)
    mm = _mm_lines(conn, winners) if include_mm else {}
    legacy: list[bytes] = []
    unowned = 0
    if include_legacy:
        signed = {item.gid for item in results if item.gid is not None}
        bound = _name_bindings(conn, out_dir, signed)
        legacy, unowned = _legacy_lines(conn, holder_npub, blocked, bound)
    return _Body(events=events, mm=mm, legacy=legacy, winners=winners, unowned=unowned)


def _results(conn: sqlite3.Connection, holder: str,
             ) -> tuple[list[_Event], set[str], set[str], set[str]]:
    """Included 1701/1706, every signed base (1701 or 1706), authors, and pass ids."""
    kept: list[_Event] = []
    blocked: set[str] = set()
    authors: set[str] = set()
    passes: set[str] = set()
    cur = conn.execute(
        "SELECT event_id, kind, created_at, pubkey, gid, event_json FROM signed_events"
        " WHERE kind IN (1701, 1706)")
    for row in _batches(cur):
        gid = _base(_col_str(row, "gid"))
        if gid is not None:
            # A signed run is not also copied as an unsigned legacy game.
            blocked.add(gid)
        event = _event_dict(_col_str(row, "event_json"))
        if event is None:
            continue
        parsed = _parsed_event(event, row)
        if parsed is None or parsed.kind not in _RESULTS:
            continue
        body = _content(event)
        if body is None or not _seated(body, holder):
            continue
        if gid is None:
            gid = _base(_str(body.get("gid")))
        kept.append(_Event(parsed.kind, parsed.created_at, parsed.event_id, parsed.raw, gid))
        author = _str(event.get("pubkey"))
        if author is not None:
            authors.add(author)
        passes.update(_pass_ids(body, event))
    return kept, blocked, authors, passes


def _refs(conn: sqlite3.Connection, authors: set[str], passes: set[str]) -> list[_Event]:
    """1703 whose pass the holder played, and 1716 of a rig key that signed one."""
    kept: list[_Event] = []
    cur = conn.execute(
        "SELECT event_id, kind, created_at, pubkey, gid, event_json FROM signed_events"
        " WHERE kind IN (1703, 1716)")
    for row in _batches(cur):
        event = _event_dict(_col_str(row, "event_json"))
        if event is None:
            continue
        parsed = _parsed_event(event, row)
        if parsed is None:
            continue
        if parsed.kind == 1703 and not _hits(passes, _tag_values(event, "e")):
            continue
        if parsed.kind == 1716 and not _retirement_of(authors, event):
            continue
        if parsed.kind not in (1703, 1716):
            continue
        kept.append(_Event(parsed.kind, parsed.created_at, parsed.event_id, parsed.raw, None))
    return kept


def _retirement_of(authors: set[str], event: dict[str, object]) -> bool:
    # The signer is the key being retired. ``p`` is the replacement key.
    author = _str(event.get("pubkey"))
    if author is not None and author in authors:
        return True
    return _hits(authors, _tag_values(event, "p"))


def _winners(results: list[_Event]) -> dict[str, _Event]:
    """Latest included 1701/1706 per base run. Its legs are the mm index."""
    out: dict[str, _Event] = {}
    for item in results:
        gid = item.gid
        if gid is None:
            continue
        held = out.get(gid)
        if held is None or (item.created_at, item.event_id) >= (held.created_at, held.event_id):
            out[gid] = item
    return out


def _mm_lines(conn: sqlite3.Connection, winners: dict[str, _Event]) -> dict[str, bytes]:
    if not winners:
        return {}
    out: dict[str, bytes] = {}
    cur = conn.execute(
        "SELECT run_id, id, round_idx, dart_in_visit, x_mm, y_mm, proposed_x_mm,"
        " proposed_y_mm, bounce, model_version, confidence, miss_mass, calibration_id,"
        " context FROM throws WHERE COALESCE(voided, 0) = 0"
        " ORDER BY run_id, round_idx, dart_in_visit, id")
    current: str | None = None
    bucket: list[sqlite3.Row] = []
    for row in _batches(cur):
        base = _base(_col_str(row, "run_id"))
        if base is None:
            continue
        if current is None:
            current = base
        if base != current:
            _flush_mm(out, current, bucket, winners)
            bucket = []
            current = base
        bucket.append(row)
    if current is not None:
        _flush_mm(out, current, bucket, winners)
    return out


def _flush_mm(out: dict[str, bytes], gid: str, rows: list[sqlite3.Row],
              winners: dict[str, _Event]) -> None:
    winner = winners.get(gid)
    if winner is None or not rows:
        return
    event = _event_dict(winner.raw.decode("utf-8"))
    body = None if event is None else _content(event)
    slots = () if body is None else _slots(body)
    rows.sort(key=_throw_key)
    throws: list[dict[str, object]] = []
    for index, row in enumerate(rows):
        if index >= len(slots):
            break
        item = _mm_throw(row, slots[index])
        if item is not None:
            throws.append(item)
    if not throws:
        return
    line = {"type": "mm", "gid": gid, "throws": throws}
    out[gid] = (json.dumps(line, separators=(",", ":")) + "\n").encode("utf-8")


def _mm_throw(row: sqlite3.Row, slot: tuple[int, int, int]) -> dict[str, object] | None:
    x_mm, y_mm = _float(_col(row, "x_mm")), _float(_col(row, "y_mm"))
    proposed_x, proposed_y = _float(_col(row, "proposed_x_mm")), _float(_col(row, "proposed_y_mm"))
    confidence, miss = _float(_col(row, "confidence")), _float(_col(row, "miss_mass"))
    model, cal = _col_str(row, "model_version"), _col_str(row, "calibration_id")
    origin = _origin(_col_str(row, "context"))
    bounce = _float(_col(row, "bounce"))
    bounced = bounce == 1.0
    if all(item is None for item in (x_mm, y_mm, proposed_x, proposed_y, confidence, miss, model, cal, origin)) and not bounced:
        return None
    leg, visit, dart = slot
    item: dict[str, object] = {"leg": leg, "visit": visit, "dart": dart}
    _put(item, "x_mm", x_mm)
    _put(item, "y_mm", y_mm)
    _put(item, "proposed_x_mm", proposed_x)
    _put(item, "proposed_y_mm", proposed_y)
    if origin is not None:
        item["dart_origin"] = origin
    _put(item, "confidence", confidence)
    _put(item, "miss_mass", miss)
    if model is not None:
        item["model_version"] = model
    if cal is not None:
        item["calibration_id"] = cal
    if bounced:
        item["bounce"] = 1
    return item


def _put(item: dict[str, object], name: str, value: float | None) -> None:
    if value is not None:
        item[name] = value


def _legacy_lines(conn: sqlite3.Connection, holder_npub: str, blocked: set[str],
                  bound: dict[str, set[str]]) -> tuple[list[bytes], int]:
    lines: list[bytes] = []
    unowned = 0
    cur = conn.execute(
        "SELECT run_id, mode, config, player, rig_id, started_ts, ended_ts, status,"
        " metric, metric_kind, summary FROM games ORDER BY started_ts, run_id")
    for row in _batches(cur):
        take = _legacy_take(row, holder_npub, blocked, bound)
        if take == "unowned":
            unowned = unowned + 1
            continue
        if take != "owned":
            continue
        line = _legacy_line(conn, row)
        if line is not None:
            lines.append(line)
    return lines, unowned


def _legacy_take(row: sqlite3.Row, holder_npub: str, blocked: set[str],
                 bound: dict[str, set[str]]) -> str:
    """``owned`` when the folded player name is bound only to this holder.

    A signed run is not a legacy game. No binding is ``unowned``. A binding to
    any other npub is left out and not counted as unowned.
    """
    run_id = _col_str(row, "run_id")
    mode = _col_str(row, "mode")
    status = _col_str(row, "status")
    started = _float(_col(row, "started_ts"))
    if (run_id is None or run_id == "" or mode is None or started is None
            or status not in _LEGACY_STATUS):
        return "skip"
    base = _base(run_id)
    if base is not None and base in blocked:
        return "skip"
    found = bound.get(_fold(_col_str(row, "player") or ""))
    if not found:
        return "unowned"
    if found != {holder_npub}:
        return "other"
    return "owned"


def _legacy_line(conn: sqlite3.Connection, row: sqlite3.Row) -> bytes | None:
    run_id = _col_str(row, "run_id")
    mode = _col_str(row, "mode")
    status = _col_str(row, "status")
    started = _float(_col(row, "started_ts"))
    if (run_id is None or run_id == "" or mode is None or started is None
            or status not in _LEGACY_STATUS):
        return None
    game: dict[str, object] = {
        "run_id": run_id,
        "mode": mode,
        "config": _object(_col_str(row, "config")),
        "player": _col_str(row, "player") or "",
        "started_ts": started,
        "status": status,
    }
    rig = _col_str(row, "rig_id")
    if rig is not None:
        game["rig_id"] = rig
    ended = _float(_col(row, "ended_ts"))
    if ended is not None:
        game["ended_ts"] = ended
    metric = _float(_col(row, "metric"))
    if metric is not None:
        game["metric"] = metric
    kind = _col_str(row, "metric_kind")
    if kind is not None:
        game["metric_kind"] = kind
    summary = _summary(_col_str(row, "summary"))
    if summary is not None:
        game["summary"] = summary
    throws = _legacy_throws(conn, run_id)
    line = {"type": "legacy", "game": game, "throws": throws}
    return (json.dumps(line, separators=(",", ":")) + "\n").encode("utf-8")


def _name_bindings(conn: sqlite3.Connection, out_dir: str,
                   signed: set[str]) -> dict[str, set[str]]:
    """Folded local name -> npubs the board already records for it.

    Read-only. The sources are the ones the board trusts: ``bindings.json``,
    a non-guest ``players.json`` row, a ``residents/`` record, ``player_npubs``
    on a signed game of this holder, and a player key file. A legacy row's own
    ``player_npubs`` is not a binding. Nothing here takes ``store._lock``.
    """
    bound: dict[str, set[str]] = {}
    names: set[str] = set()
    _bind_json_names(bound, names, out_dir)
    _bind_roster(bound, names, out_dir)
    _bind_residents(bound, names, out_dir)
    _bind_signed_configs(conn, bound, names, signed)
    _bind_key_files(bound, names, out_dir)
    return bound


def _note(bound: dict[str, set[str]], names: set[str], name: str, npub: str) -> None:
    if not npub.startswith("npub1"):
        return
    folded = _fold(name)
    if folded == "":
        return
    found = bound.get(folded)
    if found is None:
        found = set()
        bound[folded] = found
    found.add(npub)
    names.add(name)


def _bind_json_names(bound: dict[str, set[str]], names: set[str], out_dir: str) -> None:
    body = _as_dict(_load_json(os.path.join(out_dir, "bindings.json")))
    if body is None:
        return
    table = _as_dict(body.get("names"))
    if table is None:
        return
    for key, item in table.items():
        entry = _as_dict(item)
        if entry is None:
            continue
        npub = entry.get("npub")
        if type(npub) is not str:
            continue
        _note(bound, names, key, npub)
        shown = entry.get("name")
        if type(shown) is str and shown != "":
            _note(bound, names, shown, npub)


def _bind_roster(bound: dict[str, set[str]], names: set[str], out_dir: str) -> None:
    raw = _load_json(os.path.join(out_dir, "players.json"))
    if type(raw) is not list:
        return
    for item in raw:
        row = _as_dict(item)
        if row is None or row.get("guest") is True:
            continue
        name, npub = row.get("name"), row.get("npub")
        if type(name) is str and type(npub) is str:
            _note(bound, names, name, npub)


def _bind_residents(bound: dict[str, set[str]], names: set[str], out_dir: str) -> None:
    folder = os.path.join(out_dir, "residents")
    try:
        entries = os.listdir(folder)
    except OSError:
        return
    for entry in entries:
        if not entry.endswith(".json"):
            continue
        body = _as_dict(_load_json(os.path.join(folder, entry)))
        if body is None:
            continue
        name, npub = body.get("name"), body.get("npub")
        if type(name) is str and type(npub) is str:
            _note(bound, names, name, npub)


def _bind_signed_configs(conn: sqlite3.Connection, bound: dict[str, set[str]],
                         names: set[str], signed: set[str]) -> None:
    cur = conn.execute("SELECT run_id, player, config FROM games")
    for row in _batches(cur):
        player = _col_str(row, "player")
        if player:
            names.add(player)
        run_id = _col_str(row, "run_id")
        base = None if run_id is None else _base(run_id)
        if base is None or base not in signed:
            continue
        book = _as_dict(_object(_col_str(row, "config")).get("player_npubs"))
        if book is None:
            continue
        for key, value in book.items():
            if type(value) is str:
                _note(bound, names, key, value)


def _bind_key_files(bound: dict[str, set[str]], names: set[str], out_dir: str) -> None:
    from trainer import identity
    if not identity.AVAILABLE:
        return
    for path in identity.key_files(out_dir):
        ident = identity.load_file(path)
        if ident is None:
            continue
        name = _key_name(out_dir, path, names)
        if name is not None:
            _note(bound, names, name, ident.npub)


def _key_name(out_dir: str, path: str, names: set[str]) -> str | None:
    """The local name whose key file is ``path``, the same match the board uses."""
    from trainer import identity
    legacy = getattr(identity, "_legacy_key_path", None)
    for name in sorted(names):
        if identity.key_path(out_dir, name) == path:
            return name
        if legacy is not None and legacy(out_dir, name) == path:
            return name
    if not path.endswith(".nsec"):
        return None
    stem = os.path.basename(path)[:-len(".nsec")]
    if (stem and legacy is not None and legacy(out_dir, stem) == path
            and not identity.stem_ends_in_hash(stem)):
        return stem
    if stem != "" and identity.key_path(out_dir, stem) == path:
        return stem
    return None


def _load_json(path: str) -> object:
    try:
        with open(path, encoding="utf-8") as handle:
            loaded: object = json.load(handle)
    except (OSError, ValueError):
        return None
    return loaded


def _legacy_throws(conn: sqlite3.Connection, run_id: str) -> list[dict[str, object]]:
    cur = conn.execute(
        "SELECT round_idx, dart_in_visit, captured_ts, score, sector, ring, x_mm, y_mm,"
        " proposed_x_mm, proposed_y_mm, corrected, late_add, bounce, context FROM throws"
        " WHERE run_id=? AND COALESCE(voided, 0) = 0"
        " ORDER BY round_idx, dart_in_visit, id",
        (run_id,))
    out: list[dict[str, object]] = []
    for row in _batches(cur):
        item = _legacy_throw(row)
        if item is not None:
            out.append(item)
    return out


def _legacy_throw(row: sqlite3.Row) -> dict[str, object] | None:
    score, ring = _col_str(row, "score"), _col_str(row, "ring")
    captured = _float(_col(row, "captured_ts"))
    rnd, dart = _int(_col(row, "round_idx")), _int(_col(row, "dart_in_visit"))
    if score is None or ring is None or captured is None or rnd is None or dart is None:
        return None
    item: dict[str, object] = {
        "round_idx": rnd,
        "dart_in_visit": dart,
        "captured_ts": captured,
        "score": score,
        "ring": ring,
        "x_mm": _float(_col(row, "x_mm")),
        "y_mm": _float(_col(row, "y_mm")),
        "corrected": 1 if _flag(_col(row, "corrected")) else 0,
        "late_add": 1 if _flag(_col(row, "late_add")) else 0,
        "bounce": 1 if _flag(_col(row, "bounce")) else 0,
        "context": _object(_col_str(row, "context")),
    }
    sector = _int(_col(row, "sector"))
    if sector is not None:
        item["sector"] = sector
    _put(item, "proposed_x_mm", _float(_col(row, "proposed_x_mm")))
    _put(item, "proposed_y_mm", _float(_col(row, "proposed_y_mm")))
    return item


def _plain(body: _Body, holder: str, created_ts: int, source_rig: str) -> bytearray:
    counts = {"events": len(body.events), "mm": len(body.mm), "legacy": len(body.legacy)}
    manifest = {
        "counts": counts,
        "created_ts": created_ts,
        "holder_pk": holder,
        "source_rig": source_rig,
        "type": "manifest",
        "v": 1,
    }
    plain = bytearray()
    plain.extend(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    plain.extend(b"\n")
    for item in body.events:
        plain.extend(b'{"type":"event","event":')
        plain.extend(item.raw)
        plain.extend(b"}\n")
    for item in sorted(body.winners.values(), key=lambda ev: (ev.created_at, ev.event_id)):
        gid = item.gid
        if gid is None:
            continue
        line = body.mm.get(gid)
        if line is not None:
            plain.extend(line)
    for line in body.legacy:
        plain.extend(line)
    return plain


def _source_rig(events: list[_Event]) -> str:
    for item in events:
        event = _event_dict(item.raw.decode("utf-8"))
        body = None if event is None else _content(event)
        rig = None if body is None else body.get("rig")
        if type(rig) is str and rig != "":
            return rig
    return ""


def _write_atomic(path: str, blob: bytes) -> None:
    partial = path + ".partial"
    fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        view = memoryview(blob)
        while len(view):
            wrote = os.write(fd, view)
            view = view[wrote:]
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        _unlink(partial)
        raise
    os.close(fd)
    try:
        os.replace(partial, path)
    except BaseException:
        _unlink(partial)
        raise


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def _batches(cur: sqlite3.Cursor) -> Iterator[sqlite3.Row]:
    while True:
        rows = cur.fetchmany(_BATCH)
        if not rows:
            return
        for row in rows:
            yield row


@dataclass
class _Parsed:
    kind: int
    created_at: int
    event_id: str
    raw: bytes


def _parsed_event(event: dict[str, object], row: sqlite3.Row) -> _Parsed | None:
    raw_text = _col_str(row, "event_json")
    if raw_text is None or "\n" in raw_text or "\r" in raw_text:
        return None
    kind = event.get("kind")
    if type(kind) is not int or isinstance(kind, bool):
        kind = _int(_col(row, "kind"))
    created = event.get("created_at")
    if type(created) is not int or isinstance(created, bool):
        created = _int(_col(row, "created_at"))
    eid = _str(event.get("id"))
    if eid is None:
        eid = _col_str(row, "event_id")
    if type(kind) is not int or type(created) is not int or eid is None:
        return None
    if kind not in _KIND_ORDER:
        return None
    return _Parsed(kind, created, eid, raw_text.encode("utf-8"))


def _event_dict(raw: str | None) -> dict[str, object] | None:
    if raw is None or raw == "":
        return None
    try:
        loaded: object = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return _as_dict(loaded)


def _content(event: dict[str, object]) -> dict[str, object] | None:
    raw = event.get("content")
    if type(raw) is not str or raw == "":
        return {}
    try:
        loaded: object = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return _as_dict(loaded)


def _seated(body: dict[str, object], holder: str) -> bool:
    seats = body.get("pl")
    if type(seats) is not list:
        return False
    for seat in seats:
        one = _as_dict(seat)
        if one is None or one.get("anon") is True:
            continue
        if one.get("pk") == holder:
            return True
    return False


def _pass_ids(body: dict[str, object], event: dict[str, object]) -> set[str]:
    found: set[str] = set()
    seats = body.get("pl")
    if type(seats) is list:
        for seat in seats:
            one = _as_dict(seat)
            if one is None:
                continue
            pid = _str(one.get("pass"))
            if pid is not None:
                found.add(pid)
    embedded = body.get("passes")
    if type(embedded) is list:
        for item in embedded:
            one = _as_dict(item)
            if one is None:
                continue
            pid = _str(one.get("id"))
            if pid is not None:
                found.add(pid)
    found.update(_tag_values(event, "e"))
    return found


def _tag_values(event: dict[str, object], name: str) -> list[str]:
    tags = event.get("tags")
    if type(tags) is not list:
        return []
    out: list[str] = []
    for tag in tags:
        if type(tag) is not list or len(tag) < 2 or tag[0] != name:
            continue
        value = tag[1]
        if type(value) is str and value != "":
            out.append(value)
    return out


def _hits(wanted: set[str], values: list[str]) -> bool:
    return any(value in wanted for value in values)


def _slots(body: dict[str, object]) -> tuple[tuple[int, int, int], ...]:
    legs = body.get("legs")
    if type(legs) is not list or not legs:
        return ()
    out: list[tuple[int, int, int]] = []
    for leg_idx, leg in enumerate(legs):
        one = _as_dict(leg)
        if one is None:
            return ()
        text = one.get("t")
        if type(text) is not str or text == "":
            return ()
        parts = text.split("|")
        if any(part == "" for part in parts):
            return ()
        for visit_idx, part in enumerate(parts):
            seat, colon, rest = part.partition(":")
            if colon != ":" or rest == "" or not seat.isdigit():
                return ()
            toks = rest.split(",")
            if not toks or any(tok == "" for tok in toks):
                return ()
            for dart_idx in range(len(toks)):
                out.append((leg_idx, visit_idx, dart_idx))
    return tuple(out)


def _origin(raw: str | None) -> str | None:
    body = _object(raw)
    origin = body.get("dart_origin")
    return origin if type(origin) is str else None


def _object(raw: str | None) -> dict[str, object]:
    if raw is None or raw == "":
        return {}
    try:
        loaded: object = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    body = _as_dict(loaded)
    return {} if body is None else body


def _summary(raw: str | None) -> dict[str, object] | None:
    if raw is None or raw == "":
        return None
    try:
        loaded: object = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return _as_dict(loaded)


def _as_dict(value: object) -> dict[str, object] | None:
    if type(value) is not dict:
        return None
    out: dict[str, object] = {}
    for key, item in value.items():
        if type(key) is not str:
            return None
        out[key] = item
    return out


def _throw_key(row: sqlite3.Row) -> tuple[int, int, int]:
    rnd = _int(_col(row, "round_idx"))
    dart = _int(_col(row, "dart_in_visit"))
    ident = _int(_col(row, "id"))
    return (rnd if rnd is not None else 0, dart if dart is not None else 0,
            ident if ident is not None else 0)


def _base(run_id: str | None) -> str | None:
    if run_id is None or run_id == "":
        return None
    try:
        return base_run(run_id)
    except RulesError:
        return None


def _col(row: sqlite3.Row, name: str) -> object:
    return cast(object, row[name])


def _col_str(row: sqlite3.Row, name: str) -> str | None:
    return _str(_col(row, name))


def _str(value: object) -> str | None:
    return value if type(value) is str and value != "" else None


def _int(value: object) -> int | None:
    if type(value) is bool or type(value) is not int:
        return None
    return value


def _float(value: object) -> float | None:
    if type(value) is bool or not (type(value) is int or type(value) is float):
        return None
    return float(value)


def _flag(value: object) -> bool:
    return value in (1, True)
