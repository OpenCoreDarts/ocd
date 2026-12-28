"""The signed results a board recorded, for lists somebody builds from them.

A signed result says who played. It does not say that somebody had Stats switched off, so whoever
reads the file could not know: such a game is left out here. An answer about the Global list is about
that list only and leaves nothing out.

The board may be playing meanwhile. The file is opened to read, in one snapshot, so a correction
never comes out without the result it corrects.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from trainer.stats.export_events import (
    _KIND_ORDER, _base, _batches, _col_str, _content, _Event, _event_dict, _parsed_event, _pass_ids, _refs, _str)


@dataclass(frozen=True)
class BoardResults:
    lines: tuple[str, ...]       # one event each, exactly as signed
    games: int                   # games in ``lines``
    left_out: int                # games in which a named player had Stats switched off


def board_results(db_path: Path) -> BoardResults:
    """Every 1701 and 1706 of this board, with the ends and key changes that belong to them."""
    conn = sqlite3.connect(db_path.absolute().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN")
        own = {row[0] for row in conn.execute(
            "SELECT DISTINCT pubkey FROM signed_events WHERE kind IN (1701, 1706, 1716) AND source = 'local'")}
        answers, setups = _answers(conn), _setups(conn)
        kept: list[_Event] = []
        games: set[str] = set()
        left_out: set[str] = set()
        passes: set[str] = set()
        for row in _batches(conn.execute(
                "SELECT event_id, kind, created_at, pubkey, gid, event_json FROM signed_events WHERE kind IN (1701, 1706)")):
            event = _event_dict(_col_str(row, "event_json"))
            parsed = None if event is None else _parsed_event(event, row)
            body = None if event is None else _content(event)
            if event is None or parsed is None or body is None or event.get("pubkey") not in own:
                continue
            gid = _base(_str(body.get("gid"))) or ""
            if _stats_off(body, answers.get(gid), gid in setups):
                left_out.add(gid)
                continue
            games.add(gid)
            kept.append(_Event(parsed.kind, parsed.created_at, parsed.event_id, parsed.raw, gid))
            passes.update(_pass_ids(body, event))
        authors = {pk for pk in own if pk is not None} if kept else set()
        kept += _refs(conn, authors, passes)
    finally:
        conn.close()
    kept.sort(key=lambda item: (_KIND_ORDER[item.kind], item.created_at, item.event_id))
    return BoardResults(tuple(item.raw.decode("utf-8") for item in kept), len(games), len(left_out))


def _answers(conn: sqlite3.Connection) -> dict[str, set[int]]:
    """Per game with stored answers, the seats that had Stats switched off."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='result_scopes'").fetchone() is None:
        return {}
    from trainer.result_scope import loads_scope
    out: dict[str, set[int]] = {}
    for gid, raw in conn.execute("SELECT gid, scope FROM result_scopes"):
        seats = (loads_scope(raw) or {}).get("seats")
        if isinstance(seats, dict):
            out[gid] = {int(seat) for seat, tags in seats.items() if "stats_off" in tags and seat.isdecimal()}
    return out


def _setups(conn: sqlite3.Connection) -> set[str]:
    """Games whose setup had Stats switched off for anybody. For games older than the stored answers."""
    out: set[str] = set()
    for run, raw in conn.execute("SELECT run_id, config FROM games WHERE config LIKE '%stats_off%'"):
        try:
            config = json.loads(raw)
        except ValueError:
            continue
        flags = config.get("stats_off") if isinstance(config, dict) else None
        gid = _base(run)
        if gid is not None and isinstance(flags, list) and any(flags):
            out.add(gid)
    return out


def _stats_off(body: dict[str, object], seats: set[int] | None, in_setup: bool) -> bool:
    """Stats off for a player this result names. A seat without a key shows nobody."""
    if seats is None:
        return in_setup
    players = body.get("pl")
    named = {one.get("seat") for one in players if isinstance(one, dict) and "pk" in one} if isinstance(players, list) else set()
    return bool(seats & named)
