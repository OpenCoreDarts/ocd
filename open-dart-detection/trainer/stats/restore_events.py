"""Offline restore of one decrypted NDJSON archive into stats.db.

The bytes are already plain NDJSON. This module checks each
event with the public verifier, walks the legs with the public game API, and
writes ``signed_events``, ``games`` and ``throws`` in one transaction. It reads
the board under the lock, plans outside it, then writes under the lock. It
does not call the public writers:
those commit on their own and abandon other active games.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
import unicodedata
from collections.abc import Iterable, Iterator, Mapping
from typing import NoReturn
from dataclasses import dataclass, field

from trainer.game_resume import _rebuild_game
from trainer.identity import bech32_encode, normalize_player
from trainer.ocd_verify import (
    ResultView,
    RulesError,
    base_run,
    canonical_json,
    check_event,
    check_retirement,
    effective_end,
    latest_version,
    parse_legs,
    token_throw,
    verify_amendment,
    verify_result,
)
from trainer.session import context_outcome
from trainer.stats.store import StatsStore, _signed_row

MAX_PLAIN_BYTES = 64 * 1024 * 1024
MAX_LINE_BYTES = 64 * 1024
# The board is 451 mm across. A coordinate past this margin is not a dart.
_MM_ABS_MAX = 1000.0
# Unix seconds through ~2096. A legacy clock outside this is not a timestamp.
_UNIX_MAX = 4_000_000_000.0
# A game metric (darts, points) past this is not a score.
_METRIC_ABS_MAX = 1_000_000.0
_SCORE_MAX = 16
# SQLite INTEGER is signed 64-bit.
_SQL_INT = 2**63 - 1
# One kept coordinate per dart token already seen for that gid. A 64 KiB event
# line cannot carry this many tokens: the shortest visit is four bytes ("0:0|")
# and the event envelope sits on top, so 16384 is past any genuine line. The
# restore keeps no more than the tokens the file's own events described. There
# is no total cap and no legacy cap — a hostile flood is skipped, a real
# archive is not.
MAX_MM_PER_GID = 16384
_LEDGER_KINDS = frozenset({1701, 1706, 1703, 1716})
_PASS_KIND = 31210
_RULES = "ocd-rules-1"
_UNPINNED = "ocd-unpinned-0"
_KEEP_STATUS = frozenset({"finished", "abandoned", "legacy"})


class ArchiveError(Exception):
    """The NDJSON itself is not an archive. Nothing is written."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(code + ": " + detail)


def _refuse(code: str, detail: str) -> NoReturn:
    raise ArchiveError(code, detail)


class RestoreFault(Exception):
    """``fault_after`` fired. The transaction is rolled back."""


@dataclass
class RestoreReport:
    """Rows actually committed, plus every skip this import counted."""

    events_stored: int = 0
    games_written: int = 0
    throws_written: int = 0
    throws_voided: int = 0
    skipped_existing: int = 0
    skipped_invalid: int = 0
    skipped_equivocation: int = 0
    skipped_replay_mismatch: int = 0
    skipped_other_player: int = 0
    retired_rig_key: int = 0
    unknown_types: int = 0
    legacy_inserted: int = 0
    legacy_skipped: int = 0
    kept_live: int = 0
    kept_untracked: int = 0
    kept_zero: int = 0
    skipped_foreign_gid: int = 0
    skipped_mm_orphan: int = 0
    refused: dict[str, int] = field(default_factory=dict)


@dataclass
class _Mm:
    x_mm: float | None
    y_mm: float | None
    proposed_x: float | None
    proposed_y: float | None
    confidence: float | None
    miss_mass: float | None
    model_version: str | None
    calibration_id: str | None
    dart_origin: str | None
    bounce: int


@dataclass
class _LegacyThrow:
    round_idx: int
    dart_in_visit: int
    captured_ts: float
    score: str
    sector: int | None
    ring: str
    x_mm: float | None
    y_mm: float | None
    proposed_x: float | None
    proposed_y: float | None
    corrected: int
    late_add: int
    bounce: int
    context: dict[str, object]


@dataclass
class _Legacy:
    run_id: str
    mode: str
    config: dict[str, object]
    rig_id: str | None
    started_ts: float
    ended_ts: float | None
    status: str
    metric: float | None
    metric_kind: str | None
    summary: dict[str, object] | None
    throws: list[_LegacyThrow]


@dataclass
class _Parsed:
    events: list[dict[str, object]]
    mm: dict[tuple[str, int, int, int], _Mm]
    invalid: int
    unknown: int
    mm_orphan: int = 0
    mm_by_gid: dict[str, int] = field(default_factory=dict)
    # Dart tokens seen for a gid. Missing means no 1701/1706 for that gid yet.
    mm_budget: dict[str, int] = field(default_factory=dict)
    # Legacy lines are last. This is the first legacy line plus everything after it.
    tail: Iterator[str] = field(default_factory=lambda: iter(()))


@dataclass
class _Dart:
    run_id: str
    round_idx: int
    dart_in_visit: int
    captured_ts: float
    score: str
    sector: int | None
    ring: str
    x_mm: float | None
    y_mm: float | None
    proposed_x: float | None
    proposed_y: float | None
    corrected: int
    bounce: int
    model_version: str | None
    confidence: float | None
    miss_mass: float | None
    calibration_id: str | None
    context: dict[str, object]
    from_mm: bool


@dataclass
class _Walked:
    game: object
    throws: list[_Dart]
    per_player: bool


@dataclass
class _GameRow:
    run_id: str
    status: str
    tracked: int
    source_event_id: str | None
    player: str


@dataclass
class _OldThrow:
    captured_ts: float
    x_mm: float | None
    y_mm: float | None
    source: str
    backfilled: int
    score: str = ""
    voided: int = 0


def restore_archive(
    store: StatsStore,
    raw: bytes | Iterable[str],
    *,
    target_pk: str | None = None,
    local_player_name: str | None = None,
    include_legacy: bool = True,
    received_ts: float | None = None,
    fault_after: int | None = None,
) -> RestoreReport:
    """Restore one decrypted archive. ``received_ts`` is the ledger clock only.

    ``raw`` is the plain NDJSON bytes, or a stream of lines (an opened archive).
    Verification and the leg walk run before the store lock. The lock is taken
    only to re-read what the merge depends on and to write. The verifier is
    always called with ``rig_id=None`` and ``receive_ts=None``. ``fault_after``
    raises ``RestoreFault`` after that many inserts or updates and rolls the
    transaction back. It is the rollback seam for tests.
    """
    cache = _Cache()
    parsed = _parse(raw, cache)
    report = RestoreReport(
        skipped_invalid=parsed.invalid, unknown_types=parsed.unknown,
        skipped_mm_orphan=parsed.mm_orphan)
    stamp = time.time() if received_ts is None else float(received_ts)
    db = store._db
    with store._lock:
        existing = _load_existing(db)
        names_on_board = _board_names(db)
    prepared = _prepare(
        parsed, existing, names_on_board, target_pk, local_player_name,
        stamp, cache, report)
    with store._lock:
        try:
            db.execute("BEGIN IMMEDIATE")
            _commit(
                db, prepared, parsed, names_on_board, report,
                local_player_name, include_legacy, cache, fault_after)
            db.execute("COMMIT")
        except Exception:
            try:
                db.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        changed = report.throws_written + report.throws_voided
        if changed:
            store.writes += changed
    return report


# --- parse (no database) -----------------------------------------------------
def _parse(raw: bytes | Iterable[str], cache: _Cache) -> _Parsed:
    if type(raw) is bytes:
        if len(raw) > MAX_PLAIN_BYTES:
            _refuse("archive_too_large", "plain")
        if raw.strip() == b"":
            _refuse("invalid_archive", "empty")
        bodies: Iterable[str] = _byte_lines(raw)
    elif type(raw) is str or isinstance(raw, (bytearray, memoryview)):
        _refuse("invalid_archive", "bytes")
    elif isinstance(raw, Iterable):
        bodies = _text_lines(raw)
    else:
        _refuse("invalid_archive", "bytes")
    out = _Parsed(events=[], mm={}, invalid=0, unknown=0)
    saw = False
    stream = iter(bodies)
    for text in stream:
        rec = _object_text(text)
        if not saw:
            if rec.get("type") != "manifest":
                _refuse("invalid_archive", "manifest")
            _manifest(rec)
            saw = True
            continue
        kind = rec.get("type")
        if kind == "event":
            _take_event(rec, out, cache)
        elif kind == "mm":
            _take_mm(rec, out)
        elif kind == "legacy":
            # The writer puts legacy last. Drain it inside the write transaction
            # so a long genuine tail is inserted and discarded, not accumulated.
            out.tail = _tail(text, stream)
            return out
        else:
            out.unknown += 1
    if not saw:
        _refuse("invalid_archive", "empty")
    return out


def _tail(first: str, rest: Iterator[str]) -> Iterator[str]:
    yield first
    yield from rest


def _byte_lines(raw: bytes) -> Iterator[str]:
    start = 0
    size = len(raw)
    while start <= size:
        nl = raw.find(b"\n", start)
        if nl < 0:
            chunk = raw[start:]
            start = size + 1
        else:
            chunk = raw[start:nl]
            start = nl + 1
        if chunk.endswith(b"\r"):
            chunk = chunk[:-1]
        if chunk.strip() == b"":
            if start > size:
                break
            continue
        if len(chunk) > MAX_LINE_BYTES:
            _refuse("invalid_archive", "line")
        try:
            yield chunk.decode("utf-8")
        except UnicodeDecodeError:
            _refuse("corrupt_payload", "utf-8")
        if start > size:
            break


def _text_lines(raw: Iterable[object]) -> Iterator[str]:
    for item in raw:
        if type(item) is not str:
            _refuse("invalid_archive", "bytes")
        line = item[:-1] if item.endswith("\n") else item
        if line.endswith("\r"):
            line = line[:-1]
        if line.strip() == "":
            continue
        try:
            size = len(line.encode("utf-8"))
        except UnicodeError:
            _refuse("corrupt_payload", "utf-8")
        if size > MAX_LINE_BYTES:
            _refuse("invalid_archive", "line")
        yield line


def _object_text(text: str) -> dict[str, object]:
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, RecursionError, ValueError, OverflowError):
        _refuse("corrupt_payload", "json")
    obj = _as_dict(parsed)
    if obj is None:
        _refuse("corrupt_payload", "object")
    return obj


def _manifest(obj: dict[str, object]) -> None:
    version = obj.get("v")
    if type(version) is not int or version != 1:
        _refuse("invalid_archive", "version")
    holder = obj.get("holder_pk", False)
    if not _holder_ok(holder):
        _refuse("invalid_archive", "holder_pk")
    created = obj.get("created_ts")
    if type(created) is not int:
        _refuse("invalid_archive", "created_ts")


def _holder_ok(holder: object) -> bool:
    if holder is None:
        return True
    return type(holder) is str and len(holder) == 64 and _hex(holder)


def _take_event(rec: dict[str, object], out: _Parsed, cache: _Cache) -> None:
    evt = _as_dict(rec.get("event"))
    if evt is None:
        out.invalid += 1
        return
    checked = cache.check(evt)
    if checked is None:
        out.invalid += 1
        return
    kind = checked.get("kind")
    if type(kind) is not int or kind not in _LEDGER_KINDS:
        out.invalid += 1
        return
    out.events.append(evt)
    _note_run(evt, out, cache)


def _note_run(evt: dict[str, object], out: _Parsed, cache: _Cache) -> None:
    grouped = _group(evt)
    if grouped is None:
        return
    gid = grouped[1]
    slots = _dart_slots(cache.body(evt))
    held = out.mm_budget.get(gid)
    if held is None or slots > held:
        out.mm_budget[gid] = slots


def _dart_slots(body: dict[str, object]) -> int:
    """How many dart tokens this event's legs describe. 0 when they do not parse."""
    legs = body.get("legs")
    if type(legs) is not list or not legs:
        return 0
    total = 0
    for leg in legs:
        obj = _as_dict(leg)
        if obj is None:
            return 0
        text = obj.get("t")
        if type(text) is not str or text == "":
            return 0
        parts = text.split("|")
        if any(part == "" for part in parts):
            return 0
        for part in parts:
            seat, colon, rest = part.partition(":")
            if colon != ":" or rest == "" or not seat.isdigit():
                return 0
            toks = rest.split(",")
            if not toks or any(tok == "" for tok in toks):
                return 0
            total += len(toks)
            if total >= MAX_MM_PER_GID:
                return MAX_MM_PER_GID
    return total


def _take_mm(rec: dict[str, object], out: _Parsed) -> None:
    gid = rec.get("gid")
    throws = rec.get("throws")
    if type(gid) is not str or gid == "" or type(throws) is not list:
        out.invalid += 1
        return
    budget = out.mm_budget.get(gid)
    if budget is None:
        # mm follows the 1701/1706 it annotates. A gid not seen yet is not stored.
        out.mm_orphan += 1
        return
    ceiling = budget if budget < MAX_MM_PER_GID else MAX_MM_PER_GID
    for item in throws:
        one = _as_dict(item)
        if one is None:
            out.invalid += 1
            continue
        leg, visit, dart = _idx(one.get("leg")), _idx(one.get("visit")), _idx(one.get("dart"))
        if leg is None or visit is None or dart is None:
            out.invalid += 1
            continue
        key = (gid, leg, visit, dart)
        if key in out.mm:
            continue
        per = out.mm_by_gid.get(gid, 0)
        if per >= ceiling:
            out.invalid += 1
            continue
        origin = one.get("dart_origin")
        model = one.get("model_version")
        cal = one.get("calibration_id")
        out.mm[key] = _Mm(
            x_mm=_coord(one.get("x_mm"), out), y_mm=_coord(one.get("y_mm"), out),
            proposed_x=_coord(one.get("proposed_x_mm"), out),
            proposed_y=_coord(one.get("proposed_y_mm"), out),
            confidence=_unit(one.get("confidence"), out),
            miss_mass=_unit(one.get("miss_mass"), out),
            model_version=model if type(model) is str else None,
            calibration_id=cal if type(cal) is str else None,
            dart_origin=origin if type(origin) is str else None,
            bounce=1 if one.get("bounce") in (1, True) else 0)
        out.mm_by_gid[gid] = per + 1


def _one_legacy(rec: dict[str, object]) -> _Legacy | None:
    game = _as_dict(rec.get("game"))
    throws = rec.get("throws")
    if game is None or type(throws) is not list:
        return None
    run_id = game.get("run_id")
    mode = game.get("mode")
    started = _clock(game.get("started_ts"))
    if type(run_id) is not str or run_id == "" or type(mode) is not str or started is None:
        return None
    if not _metric_ok(game.get("metric")) or not _clock_ok(game.get("ended_ts")):
        return None
    built: list[_LegacyThrow] = []
    for item in throws:
        one = _as_dict(item)
        dart = None if one is None else _legacy_throw(one)
        if dart is None:
            return None
        built.append(dart)
    status = game.get("status")
    if type(status) is not str or status not in _KEEP_STATUS:
        status = "legacy"
    rig = game.get("rig_id")
    kind = game.get("metric_kind")
    summary = _as_dict(game.get("summary"))
    # metric and ended_ts were accepted by _metric_ok / _clock_ok above.
    return _Legacy(
        run_id=run_id, mode=mode, config=_strkey(game.get("config")),
        rig_id=rig if type(rig) is str else None,
        started_ts=started, ended_ts=_num(game.get("ended_ts")), status=status,
        metric=_num(game.get("metric")),
        metric_kind=kind if type(kind) is str else None,
        summary=summary, throws=built)


def _legacy_throw(one: dict[str, object]) -> _LegacyThrow | None:
    score, ring = one.get("score"), one.get("ring")
    captured = _clock(one.get("captured_ts"))
    rnd, dart = _idx(one.get("round_idx")), _idx(one.get("dart_in_visit"))
    if (type(score) is not str or len(score) > _SCORE_MAX or type(ring) is not str
            or len(ring) > _SCORE_MAX or captured is None or rnd is None or dart is None):
        return None
    sector = one.get("sector")
    if type(sector) is int and (isinstance(sector, bool) or abs(sector) > _SQL_INT):
        return None
    x_mm, x_ok = _optional_mm(one.get("x_mm"))
    y_mm, y_ok = _optional_mm(one.get("y_mm"))
    proposed_x, px_ok = _optional_mm(one.get("proposed_x_mm"))
    proposed_y, py_ok = _optional_mm(one.get("proposed_y_mm"))
    if not (x_ok and y_ok and px_ok and py_ok):
        return None
    ctx = _as_dict(one.get("context")) or {}
    return _LegacyThrow(
        round_idx=rnd, dart_in_visit=dart, captured_ts=captured, score=score,
        sector=sector if type(sector) is int else None, ring=ring,
        x_mm=x_mm, y_mm=y_mm, proposed_x=proposed_x, proposed_y=proposed_y,
        corrected=1 if one.get("corrected") in (1, True) else 0,
        late_add=1 if one.get("late_add") in (1, True) else 0,
        bounce=1 if one.get("bounce") in (1, True) else 0,
        context=_plain_dict(ctx))


# --- plan outside the lock, write inside it -----------------------------------
_REAL_LATEST = latest_version


@dataclass
class _Ready:
    pubkey: str
    gid: str
    view: ResultView
    winner: dict[str, object]
    root: dict[str, object]
    root_id: str
    winner_id: str
    created: int
    walked: _Walked | None
    shape: str
    display: list[str]
    npubs: dict[str, str]
    ids: dict[str, object]
    stored: dict[str, object]
    engine: dict[str, object]
    shared: str
    rig_id: str | None
    target_pk: str | None
    local_player_name: str | None


@dataclass
class _Prepared:
    rows: list[tuple[object, ...]]
    ready: list[_Ready]
    names: dict[str, set[str]]
    prior_ids: set[str]
    prior_events: list[dict[str, object]]
    file_gids: set[str]
    earliest: dict[str, int]


class _Cache:
    """One check_event / content parse per event id for this restore."""

    def __init__(self) -> None:
        self.ok: dict[str, dict[str, object]] = {}
        self.bad: set[str] = set()
        self.bodies: dict[str, dict[str, object]] = {}
        self.seen_body: set[str] = set()

    def check(self, evt: dict[str, object]) -> dict[str, object] | None:
        eid = _id(evt)
        key = eid if eid is not None else str(id(evt))
        if key in self.bad:
            return None
        hit = self.ok.get(key)
        if hit is not None:
            return hit
        try:
            raw = check_event(evt)
        except RulesError:
            self.bad.add(key)
            return None
        got = _as_dict(raw)
        if got is None:
            self.bad.add(key)
            return None
        self.ok[key] = got
        return got

    def body(self, evt: dict[str, object]) -> dict[str, object]:
        eid = _id(evt)
        key = eid if eid is not None else str(id(evt))
        if key in self.seen_body:
            return self.bodies[key]
        got = _content(evt)
        self.bodies[key] = got
        self.seen_body.add(key)
        return got


def _prepare(
    parsed: _Parsed,
    existing: _Existing,
    names: dict[str, set[str]],
    target_pk: str | None,
    local_player_name: str | None,
    stamp: float,
    cache: _Cache,
    report: RestoreReport,
) -> _Prepared:
    for evt in existing.events:
        cache.check(evt)
    equiv = _equiv_keys(list(existing.events) + list(parsed.events), cache)
    dropped = _equivocated(parsed.events, equiv)
    report.skipped_equivocation += len(dropped)
    kept = [evt for evt in parsed.events if _group(evt) not in dropped]
    rows: list[tuple[object, ...]] = []
    for evt in kept:
        checked = cache.check(evt)
        if checked is None:
            continue
        rows.append(_signed_row(checked, source="archive", received_ts=stamp))
    ends, known = _pass_index(list(existing.events) + list(parsed.events), cache)
    groups = _groups(kept, existing.events, dropped)
    earliest = _retire_index(list(existing.events) + list(parsed.events))
    prior_ids = set(existing.ids)
    ready: list[_Ready] = []
    for key in sorted(groups):
        item = _plan_group(
            groups[key], ends, known, target_pk, local_player_name, names,
            prior_ids, parsed.mm, earliest, cache, report)
        if item is not None:
            ready.append(item)
    file_gids = {
        key[1] for evt in parsed.events
        if (key := _group(evt)) is not None and _kind(evt) == 1701}
    return _Prepared(
        rows=rows, ready=ready, names=names, prior_ids=prior_ids,
        prior_events=list(existing.events), file_gids=file_gids, earliest=earliest)


def _commit(
    db: sqlite3.Connection,
    prepared: _Prepared,
    parsed: _Parsed,
    fresh_names_snapshot: dict[str, set[str]],
    report: RestoreReport,
    local_player_name: str | None,
    include_legacy: bool,
    cache: _Cache,
    fault_after: int | None,
) -> None:
    del fresh_names_snapshot
    state = {"n": 0}
    fresh = _load_existing(db)
    names_now = _board_names(db)
    if fresh.ids != prepared.prior_ids or names_now != prepared.names:
        _refresh(prepared, fresh, names_now, parsed, cache, report)
    for row in prepared.rows:
        _write(
            db,
            "INSERT OR IGNORE INTO signed_events (event_id, kind, pubkey, created_at,"
            " gid, corrects_id, pass_id, mode, rules, event_json, source, received_ts)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            row, report, state, fault_after, "events_stored")
    games = _index_games(db)
    throws = _index_throws(db)
    pubkeys = _pubkeys(list(prepared.prior_events) + list(parsed.events))
    claimed: dict[str, str] = {}
    for item in prepared.ready:
        _apply(
            db, item, games, throws, pubkeys, claimed, prepared.prior_events,
            prepared.prior_ids, parsed.mm, report, state, fault_after)
    _legacy_rows(
        db, parsed.tail, include_legacy, local_player_name, prepared.file_gids,
        fresh, report, state, fault_after)


def _plan_group(
    events: list[dict[str, object]],
    ends: Mapping[str, int],
    known: Mapping[str, str],
    target_pk: str | None,
    local_player_name: str | None,
    names_on_board: dict[str, set[str]],
    stored_ids: set[str],
    mm: Mapping[tuple[str, int, int, int], _Mm],
    earliest: Mapping[str, int],
    cache: _Cache,
    report: RestoreReport,
) -> _Ready | None:
    events = _dedupe(events)
    gid = _gid_of(events)
    if gid is None:
        return None
    pubkey = _group(events[0])
    signer = pubkey[0] if pubkey is not None else ""
    roots = [evt for evt in events if _kind(evt) == 1701]
    amends = [evt for evt in events if _kind(evt) == 1706]
    root = roots[0] if len(roots) == 1 else None
    if root is None:
        for amend in amends:
            if _id(amend) in stored_ids:
                continue
            _count_verify_failure(amend, None, ends, known, report)
        return None
    try:
        picked = _pick_latest(root, amends)
    except RulesError as err:
        _count_code(report, err.code)
        return None
    winner = _as_dict(picked)
    if winner is None:
        return None
    view = _verify(winner, root, ends, known, report)
    if view is None:
        return None
    created = winner.get("created_at")
    if type(created) is not int:
        return None
    if not view.time_unknown and not _key_open(view.pubkey, created, earliest):
        report.retired_rig_key += 1
        return None
    if target_pk is not None and target_pk not in _seat_pks(view):
        report.skipped_other_player += 1
        return None
    winner_id = _id(winner)
    root_id = _id(root)
    if winner_id is None or root_id is None:
        return None
    item = _Ready(
        pubkey=signer or view.pubkey, gid=gid, view=view, winner=winner, root=root,
        root_id=root_id, winner_id=winner_id, created=created, walked=None,
        shape="rows", display=[], npubs={}, ids={}, stored={}, engine={}, shared="",
        rig_id=None, target_pk=target_pk, local_player_name=local_player_name)
    if not _fill(item, names_on_board, mm, cache, report):
        return None
    return item


def _fill(
    item: _Ready,
    names: dict[str, set[str]],
    mm: Mapping[tuple[str, int, int, int], _Mm],
    cache: _Cache,
    report: RestoreReport,
) -> bool:
    body = cache.body(item.winner)
    display, npubs, ids = _names(
        item.view, item.target_pk, item.local_player_name, names)
    engine, stored, _starter, decider = _configs(body, item.view, display)
    stored["player_npubs"] = npubs
    stored["player_ids"] = ids
    rig = body.get("rig")
    item.display = display
    item.npubs = npubs
    item.ids = ids
    item.stored = stored
    item.engine = engine
    item.shared = _shared_player(item.view, display, item.target_pk, item.local_player_name)
    item.rig_id = rig if type(rig) is str else None
    if item.view.outcome == "abandoned":
        item.shape = "abandoned"
        item.walked = None
        return True
    walked = _try_walk(
        item.view, item.gid, body, engine, display, npubs, mm, decider)
    if item.view.rules == _UNPINNED:
        if walked is None or not _over(walked.game):
            item.shape = "unpinned_legacy"
            item.walked = None
            return True
        item.shape = "rows"
        item.walked = walked
        return True
    if walked is None or not _agrees(walked.game, item.view):
        report.skipped_replay_mismatch += 1
        return False
    item.shape = "rows"
    item.walked = walked
    return True


def _refresh(
    prepared: _Prepared,
    fresh: _Existing,
    names_now: dict[str, set[str]],
    parsed: _Parsed,
    cache: _Cache,
    report: RestoreReport,
) -> None:
    extra = [evt for evt in fresh.events if (_id(evt) or "") not in prepared.prior_ids]
    for evt in extra:
        cache.check(evt)
        if _kind(evt) != 1716:
            continue
        try:
            view = check_retirement(evt)
        except RulesError:
            continue
        prev = prepared.earliest.get(view.signer)
        if prev is None or view.created_at < prev:
            prepared.earliest[view.signer] = view.created_at
    kept: list[_Ready] = []
    for item in prepared.ready:
        if not item.view.time_unknown and not _key_open(
                item.view.pubkey, item.created, prepared.earliest):
            report.retired_rig_key += 1
            continue
        if names_now != prepared.names:
            if not _fill(item, names_now, parsed.mm, cache, report):
                continue
        kept.append(item)
    prepared.ready = kept
    prepared.names = names_now


def _apply(
    db: sqlite3.Connection,
    item: _Ready,
    games: dict[str, list[_GameRow]],
    throws: dict[str, list[_OldThrow]],
    pubkeys: dict[str, str],
    claimed: dict[str, str],
    prior: list[dict[str, object]],
    stored_ids: set[str],
    mm: Mapping[tuple[str, int, int, int], _Mm],
    report: RestoreReport,
    state: dict[str, int],
    fault_after: int | None,
) -> None:
    del mm
    rows = games.get(item.gid, [])
    if _conflicts(item.gid, item.pubkey, rows, pubkeys, prior, claimed):
        report.skipped_foreign_gid += 1
        return
    facts = _family_throws(item.gid, games, throws)
    action = _classify(rows, facts, item.winner_id, item.root_id, stored_ids)
    if action == "untracked":
        report.kept_untracked += 1
        return
    if action == "live":
        report.kept_live += 1
        return
    if action == "existing":
        report.skipped_existing += 1
        return
    if action == "zero":
        report.kept_zero += 1
        return
    if item.shape == "abandoned":
        _void_previous(db, item.gid, action, report, state, fault_after, rows)
        game, per_player = _flag(item.view.mode, item.engine)
        _emit_rows(
            db, item.view, item.gid, item.display, item.stored, game, per_player, None,
            "abandoned", item.root_id, item.rig_id, item.shared, report, state, fault_after,
            {row.run_id for row in rows})
        claimed[item.gid] = item.pubkey
        return
    if item.shape == "unpinned_legacy":
        _void_previous(db, item.gid, action, report, state, fault_after, rows)
        _emit_legacy_row(
            db, item.view, item.gid, item.stored, item.root_id, item.rig_id, item.shared,
            report, state, fault_after, item.gid in {row.run_id for row in rows})
        claimed[item.gid] = item.pubkey
        return
    walked = item.walked
    if walked is None:
        return
    if action in ("central", "amend"):
        _copy_captures(
            walked.throws, _capture_map(item.gid, games, throws),
            match_score=(action == "amend"))
    _void_previous(db, item.gid, action, report, state, fault_after, rows)
    _emit_rows(
        db, item.view, item.gid, item.display, item.stored, walked.game, walked.per_player,
        walked.throws, item.view.outcome, item.root_id, item.rig_id, item.shared,
        report, state, fault_after, {row.run_id for row in rows})
    claimed[item.gid] = item.pubkey


def _conflicts(
    gid: str,
    pubkey: str,
    rows: list[_GameRow],
    pubkeys: dict[str, str],
    prior: list[dict[str, object]],
    claimed: dict[str, str],
) -> bool:
    owner = claimed.get(gid)
    if owner is not None and owner != pubkey:
        return True
    for row in rows:
        src = row.source_event_id
        if src is None:
            continue
        other = pubkeys.get(src)
        if other is not None and other != pubkey:
            return True
    for evt in prior:
        key = _group(evt)
        if key is None or _kind(evt) not in (1701, 1706):
            continue
        other, egid = key
        if other == pubkey:
            continue
        if egid == gid or base_run(egid) == gid or base_run(gid) == egid:
            return True
    return False


def _pick_latest(root: dict[str, object], amends: list[dict[str, object]]) -> object:
    current = latest_version
    if current is not _REAL_LATEST:
        return current(root, amends)
    return _latest_offline(root, amends)


def _latest_offline(root: dict[str, object], amends: list[dict[str, object]]) -> object:
    best_at = root.get("created_at")
    raw_id = root.get("id")
    if type(best_at) is not int or type(raw_id) is not str:
        return None
    best: dict[str, object] = root
    best_id = raw_id
    for item in amends:
        try:
            verify_amendment(item, root)
        except RulesError:
            continue
        at = item.get("created_at")
        iid = item.get("id")
        if type(at) is not int or type(iid) is not str:
            continue
        if at > best_at or (at == best_at and iid < best_id):
            best = item
            best_at = at
            best_id = iid
    return best


def _equiv_keys(
    events: list[dict[str, object]], cache: _Cache,
) -> set[tuple[str, str]]:
    groups: dict[tuple[str, str], set[str]] = {}
    for evt in events:
        if _kind(evt) != 1701:
            continue
        checked = cache.check(evt)
        if checked is None or checked.get("kind") != 1701:
            continue
        pubkey = checked.get("pubkey")
        eid = checked.get("id")
        gid = _tag(checked, "run")
        if type(pubkey) is not str or type(eid) is not str or gid is None:
            continue
        groups.setdefault((pubkey, gid), set()).add(eid)
    return {key for key, ids in groups.items() if len(ids) >= 2}


def _pass_index(
    events: list[dict[str, object]], cache: _Cache,
) -> tuple[dict[str, int], dict[str, str]]:
    known: dict[str, str] = {}
    passes: list[dict[str, object]] = []
    ends_by: dict[str, list[dict[str, object]]] = {}
    best: dict[str, int] = {}
    for evt in events:
        kind = _kind(evt)
        if kind == 1703:
            pid = _end_pid(evt)
            if pid is not None:
                ends_by.setdefault(pid, []).append(evt)
            continue
        if kind not in (1701, 1706) or cache.check(evt) is None:
            continue
        created = evt.get("created_at")
        for embedded in _passes_of(evt, cache):
            _adopt_pass(embedded, known, passes)
            pid = embedded.get("id")
            if type(pid) is str and type(created) is int:
                prev = best.get(pid)
                if prev is None or created > prev:
                    best[pid] = created
    ends: dict[str, int] = {}
    for embedded in passes:
        pid = embedded.get("id")
        if type(pid) is not str:
            continue
        try:
            end = effective_end(
                embedded, ends_by.get(pid, []), max_result_ts=best.get(pid))
        except RulesError:
            continue
        if type(end) is int:
            ends[pid] = end
    return ends, known


def _adopt_pass(
    embedded: dict[str, object], known: dict[str, str], passes: list[dict[str, object]],
) -> None:
    eid = embedded.get("id")
    if type(eid) is not str or eid in known:
        return
    try:
        ok = check_event(embedded, kinds={_PASS_KIND})
    except RulesError:
        return
    checked = _as_dict(ok)
    if checked is None:
        return
    try:
        known[eid] = canonical_json(checked)
    except (RulesError, TypeError, ValueError):
        return
    passes.append(checked)


def _passes_of(evt: dict[str, object], cache: _Cache) -> list[dict[str, object]]:
    raw = cache.body(evt).get("passes")
    if type(raw) is not list:
        return []
    return [item for item in (_as_dict(one) for one in raw) if item is not None]


def _end_pid(evt: dict[str, object]) -> str | None:
    tags = evt.get("tags")
    if type(tags) is not list or not tags:
        return None
    first = tags[0]
    if type(first) is not list or len(first) != 2 or first[0] != "e":
        return None
    pid = first[1]
    return pid if type(pid) is str else None


def _retire_index(events: list[dict[str, object]]) -> dict[str, int]:
    earliest: dict[str, int] = {}
    for evt in events:
        if _kind(evt) != 1716:
            continue
        try:
            view = check_retirement(evt)
        except RulesError:
            continue
        prev = earliest.get(view.signer)
        if prev is None or view.created_at < prev:
            earliest[view.signer] = view.created_at
    return earliest


def _key_open(pubkey: str, created: int, earliest: Mapping[str, int]) -> bool:
    dropped = earliest.get(pubkey)
    if dropped is None:
        return True
    return created <= dropped


def _pubkeys(events: list[dict[str, object]]) -> dict[str, str]:
    found: dict[str, str] = {}
    for evt in events:
        eid = _id(evt)
        pk = evt.get("pubkey")
        if eid is not None and type(pk) is str:
            found[eid] = pk
    return found


def _index_games(db: sqlite3.Connection) -> dict[str, list[_GameRow]]:
    found: dict[str, list[_GameRow]] = {}
    for row in db.execute(
            "SELECT run_id, status, tracked, source_event_id, player FROM games"):
        run_id = row["run_id"]
        if type(run_id) is not str:
            continue
        status = row["status"] if type(row["status"]) is str else "legacy"
        tracked = row["tracked"]
        source = row["source_event_id"]
        player = row["player"] if type(row["player"]) is str else ""
        item = _GameRow(
            run_id=run_id, status=status,
            tracked=int(tracked) if type(tracked) is int else 1,
            source_event_id=source if type(source) is str else None,
            player=player)
        base = base_run(run_id)
        found.setdefault(base, []).append(item)
        if run_id != base:
            found.setdefault(run_id, []).append(item)
    return found


def _index_throws(db: sqlite3.Connection) -> dict[str, list[_OldThrow]]:
    found: dict[str, list[_OldThrow]] = {}
    for row in db.execute(
            "SELECT run_id, source, backfilled, voided, captured_ts, x_mm, y_mm, score"
            " FROM throws ORDER BY id"):
        run_id = row["run_id"]
        if type(run_id) is not str:
            continue
        voided = row["voided"]
        source = row["source"] if type(row["source"]) is str else ""
        back = row["backfilled"]
        ts = _num(row["captured_ts"])
        score = row["score"] if type(row["score"]) is str else ""
        found.setdefault(run_id, []).append(_OldThrow(
            captured_ts=ts if ts is not None else 0.0,
            x_mm=_num(row["x_mm"]), y_mm=_num(row["y_mm"]), source=source,
            backfilled=int(back) if type(back) is int else 0,
            score=score, voided=1 if voided in (1, True) else 0))
    return found


def _family_throws(
    gid: str, games: Mapping[str, list[_GameRow]], throws: Mapping[str, list[_OldThrow]],
) -> list[_OldThrow]:
    facts: list[_OldThrow] = []
    seen: set[str] = set()
    for row in games.get(gid, []):
        if row.run_id in seen:
            continue
        seen.add(row.run_id)
        for item in throws.get(row.run_id, []):
            if item.voided == 0:
                facts.append(item)
    return facts


def _capture_map(
    gid: str, games: Mapping[str, list[_GameRow]], throws: Mapping[str, list[_OldThrow]],
) -> dict[str, list[tuple[float, float | None, float | None, str]]]:
    grouped: dict[str, list[tuple[float, float | None, float | None, str]]] = {}
    seen: set[str] = set()
    runs = [row.run_id for row in games.get(gid, [])]
    if gid not in runs:
        runs.append(gid)
    for run_id in runs:
        if run_id in seen:
            continue
        seen.add(run_id)
        bucket: list[tuple[float, float | None, float | None, str]] = []
        for item in throws.get(run_id, []):
            if item.voided != 0:
                continue
            bucket.append((item.captured_ts, item.x_mm, item.y_mm, item.score))
        if bucket:
            grouped[run_id] = bucket
    return grouped


def _verify(
    winner: dict[str, object],
    root: dict[str, object],
    ends: Mapping[str, int],
    known: Mapping[str, str],
    report: RestoreReport,
) -> ResultView | None:
    try:
        if winner is root or _kind(winner) == 1701:
            return verify_result(
                winner, rig_id=None, receive_ts=None, ends=ends, known_passes=known)
        return verify_amendment(
            winner, root, rig_id=None, receive_ts=None, ends=ends, known_passes=known)
    except RulesError as err:
        _count_code(report, err.code)
        if err.code == "replay_mismatch":
            report.skipped_replay_mismatch += 1
        return None


def _count_verify_failure(
    amend: dict[str, object],
    root: dict[str, object] | None,
    ends: Mapping[str, int],
    known: Mapping[str, str],
    report: RestoreReport,
) -> None:
    try:
        verify_amendment(amend, root, rig_id=None, receive_ts=None, ends=ends, known_passes=known)
    except RulesError as err:
        _count_code(report, err.code)
        if err.code == "replay_mismatch":
            report.skipped_replay_mismatch += 1


def _flag(mode: str, engine: dict[str, object]) -> tuple[object | None, bool]:
    try:
        game = _rebuild_game(mode, engine)
    except Exception:
        teams = engine.get("teams")
        return None, type(teams) is list and bool(teams) and not engine.get("elo")
    return game, bool(getattr(game, "per_player_stats", False))


def _try_walk(
    view: ResultView,
    gid: str,
    body: dict[str, object],
    engine: dict[str, object],
    display: list[str],
    npubs: dict[str, str],
    mm: Mapping[tuple[str, int, int, int], _Mm],
    decider: int | None,
) -> _Walked | None:
    try:
        return _walk(view, gid, body, engine, display, npubs, mm, decider)
    except Exception:
        return None


def _walk(
    view: ResultView,
    gid: str,
    body: dict[str, object],
    engine: dict[str, object],
    display: list[str],
    npubs: dict[str, str],
    mm: Mapping[tuple[str, int, int, int], _Mm],
    decider: int | None,
) -> _Walked | None:
    seats = len(view.seats)
    game = _rebuild_game(view.mode, engine)
    parsed = parse_legs(body.get("legs"), seats)
    per_player = bool(getattr(game, "per_player_stats", False))
    legged = bool(getattr(game, "legged", False))
    n_total = sum(len(visit.tokens) for leg in parsed for visit in leg.visits)
    played, ended = float(view.played_ts), float(view.ended_ts)
    darts: list[_Dart] = []
    ordinal = 0
    visit_no = 0
    first = True
    for leg_idx, leg in enumerate(parsed):
        if seats > 1 and not _seat_ok(game, leg.s):
            return None
        for visit_idx, visit in enumerate(leg.visits):
            if not first:
                _pull(game)
            first = False
            if seats > 1 and not _seat_ok(game, visit.seat):
                return None
            for dart_idx, tok in enumerate(visit.tokens):
                pre = _context(game)
                _stamp(pre, display, npubs, visit.seat, legged, leg_idx)
                mark = mm.get((gid, leg_idx, visit_idx, dart_idx))
                evs = game.apply_throw(token_throw(tok))
                if type(evs) is not list:
                    return None
                pre.update(_plain_dict(context_outcome(evs)))
                _decider(game, evs, decider)
                darts.append(_dart_row(
                    gid, per_player, visit.seat, visit_no, dart_idx, tok, pre, mark,
                    _synthetic(ordinal, n_total, played, ended)))
                ordinal += 1
            visit_no += 1
    _finish_pulls(game)
    return _Walked(game=game, throws=darts, per_player=per_player)


def _seat_ok(game: object, want: int) -> bool:
    cur = getattr(game, "cur", None)
    return type(cur) is int and cur == want


def _pull(game: object) -> None:
    fn = getattr(game, "new_visit", None)
    if callable(fn):
        fn()


def _finish_pulls(game: object) -> None:
    from trainer.games.base import catch_up_display, display_held
    if display_held(game):
        catch_up_display(game)
    if not _over(game):
        _pull(game)


def _decider(game: object, evs: list[object], decider: int | None) -> None:
    if decider is None or not hasattr(game, "leg_starter"):
        return
    if not any(getattr(ev, "type", None) == "decider" for ev in evs):
        return
    players = getattr(game, "players", None)
    n_seats = len(players) if type(players) is list and players else 1
    pick = int(decider) % n_seats
    setattr(game, "leg_starter", pick)
    setattr(game, "cur", pick)


def _context(game: object) -> dict[str, object]:
    fn = getattr(game, "throw_context", None)
    if not callable(fn):
        return {}
    raw = fn()
    return _plain_dict(raw) if type(raw) is dict else {}


def _stamp(
    pre: dict[str, object], display: list[str], npubs: dict[str, str],
    seat: int, legged: bool, leg_idx: int,
) -> None:
    if 0 <= seat < len(display):
        pre["thrower"] = display[seat]
        npub = npubs.get(_fold(display[seat]))
        if npub is not None:
            pre["thrower_npub"] = npub
    if legged:
        pre["leg"] = leg_idx + 1


def _dart_row(
    gid: str, per_player: bool, seat: int, visit_no: int, dart_idx: int, tok: str,
    pre: dict[str, object], mark: _Mm | None, captured: float,
) -> _Dart:
    throw = token_throw(tok)
    origin = None if mark is None else mark.dart_origin
    if origin is not None:
        pre["dart_origin"] = origin
    return _Dart(
        run_id=f"{gid}-p{seat}" if per_player else gid,
        round_idx=visit_no,
        dart_in_visit=dart_idx + 1, captured_ts=captured, score=throw.score,
        sector=throw.sector if type(throw.sector) is int else None, ring=throw.ring,
        x_mm=None if mark is None else mark.x_mm, y_mm=None if mark is None else mark.y_mm,
        proposed_x=None if mark is None else mark.proposed_x,
        proposed_y=None if mark is None else mark.proposed_y,
        corrected=1 if tok.endswith("!") else 0,
        bounce=0 if mark is None else mark.bounce,
        model_version=None if mark is None else mark.model_version,
        confidence=None if mark is None else mark.confidence,
        miss_mass=None if mark is None else mark.miss_mass,
        calibration_id=None if mark is None else mark.calibration_id,
        context=pre, from_mm=mark is not None)


def _agrees(game: object, view: ResultView) -> bool:
    if not _over(game):
        return False
    replayed = view.replayed
    if replayed is None:
        return True
    return _winner_seat(game, len(view.seats)) == replayed.win


def _over(game: object) -> bool:
    return getattr(game, "is_over", None) is True


def _winner_seat(game: object, n_seats: int) -> int | None:
    winner = getattr(game, "_winner", None)
    if type(winner) is int:
        return winner
    subs = getattr(game, "games", None)
    if type(subs) is list and len(subs) == n_seats and n_seats > 1:
        finished: list[int] = []
        for sub in subs:
            if getattr(sub, "won", None) is True:
                darts = getattr(sub, "darts", None)
                if type(darts) is int:
                    finished.append(darts)
        if finished and sum(1 for n in finished if n == min(finished)) >= 2:
            return None
        return _state_winner(game)
    if getattr(game, "won", None) is True:
        return 0
    return None


def _state_winner(game: object) -> int | None:
    fn = getattr(game, "state", None)
    if not callable(fn):
        return None
    state = fn()
    if type(state) is not dict:
        return None
    name = state.get("winner")
    players = getattr(game, "players", None)
    if type(name) is not str or type(players) is not list:
        return None
    for i, player in enumerate(players):
        if player == name:
            return i
    return None


# --- names and config ---------------------------------------------------------
def _names(
    view: ResultView,
    target_pk: str | None,
    local_player_name: str | None,
    names_on_board: dict[str, set[str]],
) -> tuple[list[str], dict[str, str], dict[str, object]]:
    raw: list[str] = []
    for seat in view.seats:
        if seat.pk is not None and seat.pk == target_pk and local_player_name:
            raw.append(local_player_name)
        elif seat.anon or not seat.name:
            raw.append("Player %d" % (seat.seat + 1))
        else:
            raw.append(seat.name)
    norms = [_fold(name) for name in raw]
    grouped: dict[str, list[int]] = {}
    for i, seat in enumerate(view.seats):
        if seat.anon or not seat.pk:
            continue
        grouped.setdefault(norms[i], []).append(i)
    for idxs in grouped.values():
        foreign = [i for i in idxs if _foreign(norms[i], view.seats[i].pk, names_on_board)]
        shared = len(idxs) >= 2
        if not shared and not foreign:
            continue
        protected = next((i for i in idxs if view.seats[i].pk == target_pk), None)
        if protected is None and shared:
            protected = min(idxs)
        for i in idxs:
            pk = view.seats[i].pk
            if type(pk) is not str or i == protected:
                continue
            raw[i] = _visible(raw[i]).strip() + " #" + _name_tag(pk)
    npubs: dict[str, str] = {}
    ids: dict[str, object] = {}
    for i, seat in enumerate(view.seats):
        if seat.anon or not seat.pk:
            continue
        npub = _npub(seat.pk)
        if npub is None:
            continue
        key = _fold(raw[i])
        npubs[key] = npub
        ids[key] = {"npub": npub, "name": seat.name or raw[i]}
    return raw, npubs, ids


def _foreign(norm: str, pk: str | None, names_on_board: dict[str, set[str]]) -> bool:
    """A seat whose folded name is already on this board, and whose npub is not."""
    if norm not in names_on_board:
        return False
    known = names_on_board[norm]
    if pk is None:
        return True
    npub = _npub(pk)
    if npub is not None and npub in known:
        return False
    return True


def _visible(name: str) -> str:
    folded = unicodedata.normalize("NFKC", name)
    return "".join(ch for ch in folded if unicodedata.category(ch) != "Cf")


def _fold(name: str) -> str:
    return normalize_player(_visible(name))


def _name_tag(pk: str) -> str:
    """First 4 hex of sha256(npub): the same suffix central shows, without its package."""
    npub = _npub(pk) or ""
    digest = hashlib.sha256(npub.strip().lower().encode()).hexdigest()
    return digest[:4]


def _npub(pk: str) -> str | None:
    try:
        return bech32_encode("npub", bytes.fromhex(pk))
    except (ValueError, TypeError):
        return None


def _configs(
    body: dict[str, object], view: ResultView, display: list[str],
) -> tuple[dict[str, object], dict[str, object], int | None, int | None]:
    engine = _strkey(body.get("mp"))
    engine["ranked"] = bool(view.ranked)
    legs = body.get("legs")
    starter: int | None = None
    decider: int | None = None
    if type(legs) is list and legs:
        first = _as_dict(legs[0])
        s = None if first is None else first.get("s")
        if type(s) is int and not isinstance(s, bool):
            starter = s
            engine["leg_starter"] = s
        ltw = engine.get("legs_to_win")
        if (view.mode == "match501" and type(ltw) is int and not isinstance(ltw, bool)
                and len(legs) == 2 * ltw - 1):
            last = _as_dict(legs[-1])
            last_s = None if last is None else last.get("s")
            if type(last_s) is int and not isinstance(last_s, bool):
                decider = last_s
                engine["decider_starter"] = last_s
    if not engine.get("teams"):
        engine["players"] = list(display)
    stored = dict(engine)
    stored["players"] = list(display)
    return engine, stored, starter, decider


def _emit_rows(
    db: sqlite3.Connection,
    view: ResultView,
    gid: str,
    display: list[str],
    stored: dict[str, object],
    game: object | None,
    per_player: bool,
    throws: list[_Dart] | None,
    status: str,
    root_id: str,
    rig_id: str | None,
    shared: str,
    report: RestoreReport,
    state: dict[str, int],
    fault_after: int | None,
    present: set[str] | None = None,
) -> None:
    if status not in ("finished", "abandoned"):
        status = "legacy"
    targets = _targets(gid, display, per_player, shared)
    have = _family(db, gid) if present is None else present
    for run_id, player in targets:
        metric, kind, summary = _metrics(game, run_id, gid, per_player)
        _upsert_game(
            db, run_id, view.mode, _with_names(stored, display), player, rig_id,
            float(view.played_ts), float(view.ended_ts), status, metric, kind, summary,
            root_id, run_id in have, report, state, fault_after)
    if not throws:
        return
    for dart in throws:
        _insert_throw(db, dart, report, state, fault_after)


def _targets(
    gid: str, display: list[str], per_player: bool, shared: str,
) -> list[tuple[str, str]]:
    if not per_player:
        return [(gid, shared)]
    return [(f"{gid}-p{i}", _fold(name)) for i, name in enumerate(display)]


def _shared_player(
    view: ResultView, display: list[str], target_pk: str | None, local_player_name: str | None,
) -> str:
    if (target_pk is not None and local_player_name
            and any(seat.pk == target_pk for seat in view.seats)):
        return _fold(local_player_name)
    if display:
        return _fold(display[0])
    return "player 1"


def _emit_legacy_row(
    db: sqlite3.Connection,
    view: ResultView,
    gid: str,
    stored: dict[str, object],
    root_id: str,
    rig_id: str | None,
    shared: str,
    report: RestoreReport,
    state: dict[str, int],
    fault_after: int | None,
    present: bool | None = None,
) -> None:
    there = gid in _family(db, gid) if present is None else present
    _upsert_game(
        db, gid, view.mode, stored, shared, rig_id, float(view.played_ts), float(view.ended_ts),
        "legacy", None, None, None, root_id, there, report, state, fault_after)


def _metrics(
    game: object | None, run_id: str, gid: str, per_player: bool,
) -> tuple[float | None, str | None, dict[str, object] | None]:
    if game is None:
        return None, None, None
    subject: object = game
    if per_player and run_id.startswith(gid + "-p"):
        tail = run_id[len(gid) + 2:]
        seat = int(tail) if tail.isdecimal() else -1
        subs = getattr(game, "games", None)
        players = getattr(game, "players", None)
        if (type(subs) is list and type(players) is list and len(subs) == len(players)
                and 0 <= seat < len(subs)):
            subject = subs[seat]
    metric = _num(getattr(subject, "metric", None))
    kind = getattr(subject, "metric_kind", None)
    fn = getattr(subject, "state", None)
    summary = _plain_dict(fn()) if callable(fn) else None
    if type(summary) is not dict:
        summary = None
    return metric, kind if type(kind) is str else None, summary


def _with_names(stored: dict[str, object], display: list[str]) -> dict[str, object]:
    out = dict(stored)
    out["players"] = list(display)
    return out


# --- merge --------------------------------------------------------------------
def _classify(
    rows: list[_GameRow], throws: list[_OldThrow], winner_id: str, root_id: str,
    stored_ids: set[str],
) -> str:
    if any(row.tracked == 0 for row in rows):
        return "untracked"
    if any(item.backfilled == 0 for item in throws):
        return "live"
    # The winner id can be stored for a group that wrote no game (wrong target,
    # replay skip). "existing" is only a row that already cites this root.
    if winner_id in stored_ids and any(row.source_event_id == root_id for row in rows):
        return "existing"
    if not rows:
        return "fresh"
    # A later finish of an abandoned restore already has a source id. That is an
    # amend, not a zero-throw keep.
    if (not throws and any(row.status != "legacy" for row in rows)
            and not any(row.source_event_id for row in rows)):
        return "zero"
    if any(item.source == "event_restore" for item in throws):
        return "amend"
    if any(row.source_event_id for row in rows):
        return "amend"
    return "central"


def _family(db: sqlite3.Connection, gid: str) -> set[str]:
    return {row.run_id for row in _game_rows(db, gid)}


def _game_rows(db: sqlite3.Connection, gid: str) -> list[_GameRow]:
    found: list[_GameRow] = []
    for row in db.execute(
            "SELECT run_id, status, tracked, source_event_id, player FROM games"):
        run_id = row["run_id"]
        if type(run_id) is not str:
            continue
        base = base_run(run_id)
        if run_id != gid and base != gid:
            continue
        status = row["status"] if type(row["status"]) is str else "legacy"
        tracked = row["tracked"]
        source = row["source_event_id"]
        player = row["player"] if type(row["player"]) is str else ""
        found.append(_GameRow(
            run_id=run_id, status=status,
            tracked=int(tracked) if type(tracked) is int else 1,
            source_event_id=source if type(source) is str else None,
            player=player))
    return found


def _throw_facts(db: sqlite3.Connection, gid: str) -> list[_OldThrow]:
    facts, _ids = _throw_query(db, gid)
    return facts


def _old_throws(
    db: sqlite3.Connection, gid: str,
) -> dict[str, list[tuple[float, float | None, float | None, str]]]:
    grouped: dict[str, list[tuple[float, float | None, float | None, str]]] = {}
    runs = {row.run_id for row in _game_rows(db, gid)}
    if gid not in runs:
        runs.add(gid)
    for run_id in runs:
        bucket: list[tuple[float, float | None, float | None, str]] = []
        for row in db.execute(
                "SELECT captured_ts, x_mm, y_mm, score FROM throws WHERE run_id=?"
                " AND COALESCE(voided,0)=0 ORDER BY id", (run_id,)):
            ts = _num(row["captured_ts"])
            if ts is None:
                continue
            score = row["score"] if type(row["score"]) is str else ""
            bucket.append((ts, _num(row["x_mm"]), _num(row["y_mm"]), score))
        if bucket:
            grouped[run_id] = bucket
    return grouped


def _throw_query(db: sqlite3.Connection, gid: str) -> tuple[list[_OldThrow], list[str]]:
    facts: list[_OldThrow] = []
    runs: list[str] = []
    for row in _game_rows(db, gid):
        runs.append(row.run_id)
        for item in db.execute(
                "SELECT source, backfilled, voided FROM throws WHERE run_id=?", (row.run_id,)):
            if item["voided"] in (1, True):
                continue
            source = item["source"] if type(item["source"]) is str else ""
            back = item["backfilled"]
            facts.append(_OldThrow(
                captured_ts=0.0, x_mm=None, y_mm=None, source=source,
                backfilled=int(back) if type(back) is int else 0))
    return facts, runs


def _copy_captures(
    throws: list[_Dart],
    old: Mapping[str, list[tuple[float, float | None, float | None, str]]],
    *,
    match_score: bool = False,
) -> None:
    cursor: dict[str, int] = {}
    for dart in throws:
        index = cursor.get(dart.run_id, 0)
        cursor[dart.run_id] = index + 1
        bucket = old.get(dart.run_id)
        if bucket is None or index >= len(bucket):
            continue
        ts, x_mm, y_mm, score = bucket[index]
        if match_score and score != dart.score:
            continue
        dart.captured_ts = ts
        if not dart.from_mm:
            dart.x_mm, dart.y_mm = x_mm, y_mm


def _void_previous(
    db: sqlite3.Connection,
    gid: str,
    action: str,
    report: RestoreReport,
    state: dict[str, int],
    fault_after: int | None,
    rows: list[_GameRow] | None = None,
) -> None:
    if action not in ("amend", "central"):
        return
    targets = _game_rows(db, gid) if rows is None else rows
    for row in targets:
        if action == "amend":
            sql = ("UPDATE throws SET voided=1 WHERE run_id=? AND source='event_restore'"
                   " AND COALESCE(backfilled,0)=1 AND COALESCE(voided,0)=0")
        else:
            sql = ("UPDATE throws SET voided=1 WHERE run_id=? AND COALESCE(backfilled,0)=1"
                   " AND COALESCE(source,'')!='event_restore' AND COALESCE(voided,0)=0")
        _write(db, sql, (row.run_id,), report, state, fault_after, "throws_voided")


# --- sql ----------------------------------------------------------------------
def _insert_event(
    db: sqlite3.Connection,
    evt: dict[str, object],
    received_ts: float,
    report: RestoreReport,
    state: dict[str, int],
    fault_after: int | None,
) -> None:
    checked = check_event(evt, kinds=_LEDGER_KINDS)
    row = _signed_row(checked, source="archive", received_ts=received_ts)
    _write(
        db,
        "INSERT OR IGNORE INTO signed_events (event_id, kind, pubkey, created_at,"
        " gid, corrects_id, pass_id, mode, rules, event_json, source, received_ts)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        row, report, state, fault_after, "events_stored")


def _upsert_game(
    db: sqlite3.Connection,
    run_id: str,
    mode: str,
    config: dict[str, object],
    player: str,
    rig_id: str | None,
    started: float,
    ended: float,
    status: str,
    metric: float | None,
    metric_kind: str | None,
    summary: dict[str, object] | None,
    root_id: str,
    exists: bool,
    report: RestoreReport,
    state: dict[str, int],
    fault_after: int | None,
) -> None:
    blob = json.dumps(_plain(config))
    summed = None if summary is None else json.dumps(_plain(summary))
    if exists:
        _write(
            db,
            "UPDATE games SET mode=?, config=?, player=?, rig_id=?, started_ts=?, ended_ts=?,"
            " status=?, metric=?, metric_kind=?, summary=?, source_event_id=? WHERE run_id=?",
            (mode, blob, player, rig_id, started, ended, status, metric, metric_kind, summed,
             root_id, run_id),
            report, state, fault_after, "games_written")
        return
    _write(
        db,
        "INSERT INTO games (run_id, mode, config, player, rig_id, started_ts, ended_ts,"
        " status, metric, metric_kind, summary, tracked, source_event_id)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?)",
        (run_id, mode, blob, player, rig_id, started, ended, status, metric, metric_kind,
         summed, root_id),
        report, state, fault_after, "games_written")


def _insert_throw(
    db: sqlite3.Connection, dart: _Dart, report: RestoreReport,
    state: dict[str, int], fault_after: int | None,
) -> None:
    _write(
        db,
        "INSERT INTO throws (run_id, round_idx, dart_in_visit, captured_ts, score, sector,"
        " ring, x_mm, y_mm, proposed_x_mm, proposed_y_mm, source, corrected, late_add,"
        " backfilled, bounce, model_version, confidence, miss_mass, context, capture_id,"
        " calibration_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (dart.run_id, dart.round_idx, dart.dart_in_visit, dart.captured_ts, dart.score,
         dart.sector, dart.ring, dart.x_mm, dart.y_mm, dart.proposed_x, dart.proposed_y,
         "event_restore", dart.corrected, 0, 1, dart.bounce, dart.model_version,
         dart.confidence, dart.miss_mass, json.dumps(dart.context), None, dart.calibration_id),
        report, state, fault_after, "throws_written")


def _game_present(db: sqlite3.Connection, run_id: str) -> bool:
    row = db.execute("SELECT 1 FROM games WHERE run_id=? LIMIT 1", (run_id,)).fetchone()
    return row is not None


def _legacy_rows(
    db: sqlite3.Connection,
    lines: Iterable[str],
    include_legacy: bool,
    local_player_name: str | None,
    file_gids: set[str],
    existing: _Existing,
    report: RestoreReport,
    state: dict[str, int],
    fault_after: int | None,
) -> None:
    """Insert legacy one record at a time. The lines are not retained.

    Called inside the open transaction, so ``fault_after`` still rolls the
    legacy rows back with the events. Peak memory is one record: presence is a
    primary-key lookup, not a set of every run id in the file.
    """
    signed = set(file_gids)
    signed.update(existing.gids)
    bad = 0
    for text in lines:
        rec = _object_text(text)
        if rec.get("type") != "legacy":
            bad += 1
            continue
        item = _one_legacy(rec)
        if item is None:
            bad += 1
            continue
        if not include_legacy:
            report.legacy_skipped += 1
            continue
        if not local_player_name:
            report.legacy_skipped += 1
            continue
        base = base_run(item.run_id)
        if _game_present(db, item.run_id) or base in signed:
            report.legacy_skipped += 1
            continue
        player = normalize_player(local_player_name)
        summary = None if item.summary is None else json.dumps(_plain(item.summary))
        _write(
            db,
            "INSERT INTO games (run_id, mode, config, player, rig_id, started_ts, ended_ts,"
            " status, metric, metric_kind, summary, tracked, source_event_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,1,NULL)",
            (item.run_id, item.mode, json.dumps(_plain(item.config)), player, item.rig_id,
             item.started_ts, item.ended_ts, item.status, item.metric, item.metric_kind, summary),
            report, state, fault_after, "legacy_inserted")
        for dart in item.throws:
            _write(
                db,
                "INSERT INTO throws (run_id, round_idx, dart_in_visit, captured_ts, score, sector,"
                " ring, x_mm, y_mm, proposed_x_mm, proposed_y_mm, source, corrected, late_add,"
                " backfilled, bounce, context, capture_id)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (item.run_id, dart.round_idx, dart.dart_in_visit, dart.captured_ts, dart.score,
                 dart.sector, dart.ring, dart.x_mm, dart.y_mm, dart.proposed_x, dart.proposed_y,
                 "archive_legacy", dart.corrected, dart.late_add, 1, dart.bounce,
                 json.dumps(dart.context), None),
                report, state, fault_after, "throws_written")
    report.skipped_invalid = report.skipped_invalid + bad


def _write(
    db: sqlite3.Connection,
    sql: str,
    params: tuple[object, ...] | list[object],
    report: RestoreReport,
    state: dict[str, int],
    fault_after: int | None,
    counter: str,
) -> None:
    cur = db.execute(sql, params)
    state["n"] += 1
    if fault_after is not None and state["n"] >= fault_after:
        raise RestoreFault("fault_after")
    added = cur.rowcount if type(cur.rowcount) is int and cur.rowcount > 0 else 0
    setattr(report, counter, getattr(report, counter) + added)


# --- existing ledger ----------------------------------------------------------
@dataclass
class _Existing:
    ids: set[str]
    events: list[dict[str, object]]
    gids: set[str]


def _load_existing(db: sqlite3.Connection) -> _Existing:
    ids: set[str] = set()
    events: list[dict[str, object]] = []
    gids: set[str] = set()
    for row in db.execute("SELECT event_id, event_json, gid FROM signed_events"):
        eid = row["event_id"]
        if type(eid) is str:
            ids.add(eid)
        gid = row["gid"]
        if type(gid) is str and gid != "":
            gids.add(gid)
        raw = row["event_json"]
        if type(raw) is not str:
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        evt = _as_dict(parsed)
        if evt is not None:
            events.append(evt)
    return _Existing(ids=ids, events=events, gids=gids)


def _board_names(db: sqlite3.Connection) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for row in db.execute("SELECT player, config FROM games"):
        player = row["player"]
        if type(player) is not str or player == "":
            continue
        key = _fold(player)
        found.setdefault(key, set())
        cfg = _loads_dict(row["config"])
        npubs = cfg.get("player_npubs") if cfg else None
        book = npubs if type(npubs) is dict else {}
        owned = book.get(player)
        if type(owned) is not str:
            owned = book.get(key)
        if type(owned) is str:
            found[key].add(owned)
    return found


def _groups(
    kept: list[dict[str, object]],
    stored: list[dict[str, object]],
    dropped: set[tuple[str, str]],
) -> dict[tuple[str, str], list[dict[str, object]]]:
    grouped: dict[tuple[str, str], list[dict[str, object]]] = {}
    seen: dict[tuple[str, str], set[str]] = {}

    def add(evt: dict[str, object]) -> None:
        key = _group(evt)
        if key is None or key in dropped or _kind(evt) not in (1701, 1706):
            return
        eid = _id(evt)
        if eid is None:
            return
        ids = seen.setdefault(key, set())
        if eid in ids:
            return
        ids.add(eid)
        grouped.setdefault(key, []).append(evt)

    file_keys: set[tuple[str, str]] = set()
    for evt in stored:
        add(evt)
    for evt in kept:
        key = _group(evt)
        if key is not None and _kind(evt) in (1701, 1706):
            file_keys.add(key)
        add(evt)
    return {key: bucket for key, bucket in grouped.items() if key in file_keys}


def _dedupe(events: list[dict[str, object]]) -> list[dict[str, object]]:
    seen: set[str] = set()
    out: list[dict[str, object]] = []
    for evt in events:
        eid = _id(evt)
        if eid is None or eid in seen:
            continue
        seen.add(eid)
        out.append(evt)
    return out


def _gid_of(events: list[dict[str, object]]) -> str | None:
    for evt in events:
        key = _group(evt)
        if key is not None:
            return key[1]
    return None


def _equivocated(
    events: list[dict[str, object]], equiv: set[tuple[str, str]],
) -> set[tuple[str, str]]:
    hit: set[tuple[str, str]] = set()
    for evt in events:
        key = _group(evt)
        if key is not None and key in equiv and _kind(evt) in (1701, 1706):
            hit.add(key)
    return hit


# --- small readers ------------------------------------------------------------
def _content(evt: dict[str, object]) -> dict[str, object]:
    raw = evt.get("content")
    if type(raw) is not str or raw == "":
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    except (RecursionError, ValueError, OverflowError):
        _refuse("corrupt_payload", "json")
    return _as_dict(parsed) or {}


def _group(evt: object) -> tuple[str, str] | None:
    obj = _as_dict(evt)
    if obj is None or _kind(obj) not in (1701, 1706):
        return None
    pubkey = obj.get("pubkey")
    gid = _tag(obj, "run")
    if type(pubkey) is not str or gid is None:
        return None
    return pubkey, gid


def _kind(evt: object) -> int | None:
    if type(evt) is not dict:
        return None
    kind = evt.get("kind")
    return kind if type(kind) is int else None


def _id(evt: dict[str, object]) -> str | None:
    eid = evt.get("id")
    return eid if type(eid) is str else None


def _tag(evt: dict[str, object], name: str) -> str | None:
    tags = evt.get("tags")
    if type(tags) is not list:
        return None
    for tag in tags:
        if type(tag) is not list or len(tag) != 2:
            continue
        if tag[0] == name and type(tag[1]) is str:
            return tag[1]
    return None


def _seat_pks(view: ResultView) -> set[str]:
    return {seat.pk for seat in view.seats if seat.pk is not None and not seat.anon}


def _as_dict(value: object) -> dict[str, object] | None:
    if type(value) is not dict:
        return None
    out: dict[str, object] = {}
    for key, item in value.items():
        if type(key) is not str:
            return None
        out[key] = item
    return out


def _strkey(value: object) -> dict[str, object]:
    obj = _as_dict(value)
    return {} if obj is None else obj


def _loads_dict(value: object) -> dict[str, object] | None:
    if type(value) is not str or value == "":
        return None
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return None
    except (RecursionError, ValueError, OverflowError):
        _refuse("corrupt_payload", "json")
    return _as_dict(parsed)


def _plain(value: object) -> object:
    if type(value) is float:
        return value if math.isfinite(value) else None
    if type(value) is int and not isinstance(value, bool):
        if abs(value) > _SQL_INT:
            return None
        return value
    if value is None or type(value) in (str, bool):
        return value
    if type(value) is list:
        return [_plain(item) for item in value]
    if type(value) is tuple:
        return [_plain(item) for item in value]
    if type(value) is dict:
        return _plain_dict(value)
    return str(value)


def _plain_dict(value: object) -> dict[str, object]:
    out: dict[str, object] = {}
    if type(value) is not dict:
        return out
    for key, item in value.items():
        if type(key) is str:
            out[key] = _plain(item)
    return out


def _num(value: object) -> float | None:
    if type(value) is bool:
        return None
    try:
        if type(value) is int:
            number = float(value)
        elif type(value) is float:
            number = value
        else:
            return None
    except OverflowError:
        return None
    if not math.isfinite(number):
        return None
    return number


def _coord(value: object, out: _Parsed) -> float | None:
    if value is None:
        return None
    number = _num(value)
    if number is None or abs(number) > _MM_ABS_MAX:
        out.invalid += 1
        return None
    return number


def _unit(value: object, out: _Parsed) -> float | None:
    if value is None:
        return None
    number = _num(value)
    if number is None or number < 0.0 or number > 1.0:
        out.invalid += 1
        return None
    return number


def _clock(value: object) -> float | None:
    number = _num(value)
    if number is None or number < 0.0 or number > _UNIX_MAX:
        return None
    return number


def _clock_ok(value: object) -> bool:
    if value is None:
        return True
    return _clock(value) is not None


def _metric_ok(value: object) -> bool:
    if value is None:
        return True
    number = _num(value)
    return number is not None and abs(number) <= _METRIC_ABS_MAX


def _optional_mm(value: object) -> tuple[float | None, bool]:
    if value is None:
        return None, True
    number = _num(value)
    if number is None or abs(number) > _MM_ABS_MAX:
        return None, False
    return number, True


def _idx(value: object) -> int | None:
    if type(value) is not int or isinstance(value, bool) or value < 0 or value > _SQL_INT:
        return None
    return value


def _hex(text: str) -> bool:
    return all(ch in "0123456789abcdef" for ch in text)


def _synthetic(k: int, n_total: int, played: float, ended: float) -> float:
    if n_total <= 0:
        return played
    return played + (ended - played) * (k + 1) / (n_total + 1)


def _count_code(report: RestoreReport, code: str) -> None:
    report.refused[code] = report.refused.get(code, 0) + 1
