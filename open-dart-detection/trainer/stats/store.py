"""Local-first statistics store — the rig's own record of every dart.

stats.db lives on --out-dir (the SD, next to the outbox and highscores.json): it is DURABLE data
under the ephemeral-storage split, never the ramdisk. The same context also rides to central on
each throw's metadata as a backup, but THIS file is the source of truth for the rig's stats.

Nothing-lost semantics: capture rows are never deleted — /undo marks `voided`, an abandoned game
keeps its throws. Methods here RAISE on failure; the SERVER wraps every call (_stats_safe) so a
stats error can never cost the dart itself.
"""
from __future__ import annotations

import json
import os
import pwd
import sqlite3
import threading
from typing import TYPE_CHECKING

from trainer.ocd_verify import RulesError, base_run, canonical_json, check_event

if TYPE_CHECKING:
    from trainer.pipeline.score import DartFacts

# The signed-event table, verbatim. Created here (not only in _SCHEMA) so an existing stats.db
# gains the table on open. games.source_event_id is the ALTER below: CREATE TABLE IF NOT
# EXISTS does not add a column to a games table that is already there.
_SIGNED_EVENTS = """
CREATE TABLE IF NOT EXISTS signed_events (
  event_id     TEXT PRIMARY KEY,              -- 64-hex NIP-01 event id
  kind         INTEGER NOT NULL,              -- 1701 | 1706 | 1703 | 1716
  pubkey       TEXT NOT NULL,                 -- 64-hex author (K or player pk)
  created_at   INTEGER NOT NULL,              -- exact Unix seconds
  gid          TEXT,                          -- base run_id (1701 / 1706)
  corrects_id  TEXT,                          -- orig 1701 event_id (1706 only)
  pass_id      TEXT,                          -- 31210 event_id (1703 only)
  mode         TEXT,                          -- canonical mode (1701 / 1706)
  rules        TEXT,                          -- "ocd-rules-1" | "ocd-unpinned-0"
  event_json   TEXT NOT NULL,                 -- exact canonical NIP-01 JSON
  source       TEXT NOT NULL DEFAULT 'local', -- 'local' | 'archive' | 'relay'
  received_ts  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_signed_events_gid  ON signed_events (gid);
CREATE INDEX IF NOT EXISTS ix_signed_events_kind ON signed_events (kind, created_at);
CREATE INDEX IF NOT EXISTS ix_signed_events_pass ON signed_events (pass_id);
"""

# Who a signed result may show, keyed by the base run. ``last_throw`` is the newest dart it
# covers: only a game that was reopened and played on past it can be restricted further.
_RESULT_SCOPES = """
CREATE TABLE IF NOT EXISTS result_scopes (
  gid          TEXT PRIMARY KEY,
  scope        TEXT NOT NULL,
  scope_tries  INTEGER NOT NULL DEFAULT 0,
  last_throw   INTEGER NOT NULL DEFAULT 0,
  unsent       INTEGER NOT NULL DEFAULT 0  -- 1: the result went to a central that did not take the scope yet
);
"""

_LEDGER_KINDS = frozenset({1701, 1706, 1703, 1716})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
  run_id      TEXT PRIMARY KEY,
  mode        TEXT NOT NULL,
  config      TEXT,
  player      TEXT NOT NULL,
  rig_id      TEXT,
  started_ts  REAL NOT NULL,
  ended_ts    REAL,
  status      TEXT NOT NULL DEFAULT 'active',
  metric      REAL,
  metric_kind TEXT,
  summary     TEXT,
  tracked     INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS throws (
  id            INTEGER PRIMARY KEY,
  run_id        TEXT NOT NULL REFERENCES games(run_id),
  round_idx     INTEGER NOT NULL,
  dart_in_visit INTEGER NOT NULL,
  captured_ts   REAL NOT NULL,
  score TEXT NOT NULL, sector INTEGER, ring TEXT NOT NULL,
  x_mm REAL, y_mm REAL,
  proposed_x_mm REAL, proposed_y_mm REAL,
  source TEXT, corrected INTEGER DEFAULT 0, late_add INTEGER DEFAULT 0,
  voided INTEGER DEFAULT 0,
  backfilled INTEGER DEFAULT 0,
  bounce INTEGER DEFAULT 0,
  model_version TEXT,
  context TEXT
);
CREATE INDEX IF NOT EXISTS ix_throws_run ON throws (run_id);
CREATE TABLE IF NOT EXISTS removed_darts (
  id                INTEGER PRIMARY KEY,
  capture_id        TEXT NOT NULL UNIQUE,
  rig_id            TEXT,
  run_id            TEXT,
  player            TEXT,
  round_idx         INTEGER,
  held_idx          INTEGER,
  reason            TEXT,
  dart_origin       TEXT,
  trigger           TEXT,
  voided_capture_id TEXT,
  held_ts           REAL,
  removed_ts        REAL,
  model_version     TEXT,
  proposed_x_mm REAL, proposed_y_mm REAL,
  confidence REAL, miss_mass REAL,
  context           TEXT
);
CREATE INDEX IF NOT EXISTS ix_removed_ts ON removed_darts (removed_ts);
CREATE TABLE IF NOT EXISTS derived (
  throw_id    INTEGER PRIMARY KEY REFERENCES throws(id),
  intent_algo INTEGER NOT NULL,
  intent      TEXT
);
"""


def _tag(tags: object, name: str) -> str | None:
    """The value of the first ``[name, str]`` tag, or None."""
    if type(tags) is not list:
        return None
    for tag in tags:
        if type(tag) is not list or len(tag) != 2:
            continue
        if tag[0] == name and type(tag[1]) is str:
            return tag[1]
    return None


def _rules_of(content: object) -> str | None:
    """``content.rules`` when content is a JSON object. Non-JSON content stores NULL."""
    if type(content) is not str or content == "":
        return None
    try:
        parsed = json.loads(content)
    except (json.JSONDecodeError, ValueError):
        return None
    if type(parsed) is not dict:
        return None
    rules = parsed.get("rules")
    return rules if type(rules) is str else None


def _signed_row(checked: dict[str, object], *, source: str,
                received_ts: float) -> tuple[object, ...]:
    kind = checked["kind"]
    pubkey = checked["pubkey"]
    created = checked["created_at"]
    eid = checked["id"]
    if (type(kind) is not int or type(pubkey) is not str or type(created) is not int
            or type(eid) is not str):
        raise ValueError("checked event")
    tags = checked["tags"]
    gid = _tag(tags, "run") if kind in (1701, 1706) else None
    corrects = _tag(tags, "corrects") if kind == 1706 else None
    # 1701 `e` tags are seat passes. pass_id is the 1703's single pass reference.
    pass_id = _tag(tags, "e") if kind == 1703 else None
    mode = _tag(tags, "m") if kind in (1701, 1706) else None
    return (
        eid, kind, pubkey, created, gid, corrects, pass_id, mode,
        _rules_of(checked["content"]), canonical_json(checked), source, received_ts,
    )


def _loads_event(raw: object) -> dict[str, object]:
    if type(raw) is not str:
        raise ValueError("signed event json")
    parsed = json.loads(raw)
    if type(parsed) is not dict:
        raise ValueError("signed event json")
    out: dict[str, object] = {}
    for key, val in parsed.items():
        if type(key) is not str:
            raise ValueError("signed event json")
        out[key] = val
    return out


def _owner_name(uid: int) -> str:
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return "uid %d" % uid


def describe_write_error(db_path: str, err: Exception) -> str:
    """The SQLite error plus WHICH file is the problem — a.

    SQLite reports every flavour of "cannot write" as one sentence ("attempt to write a readonly
    database"); the player and we both need the file and its owner. Names each of stats.db,
    -wal, -shm and the directory that this process does not own or cannot write.
    """
    me = os.geteuid()
    bad = []
    for p in (db_path, db_path + "-wal", db_path + "-shm", os.path.dirname(db_path) or "."):
        try:
            st = os.stat(p)
        except OSError:
            continue
        name = os.path.basename(p.rstrip("/")) or p
        if st.st_uid != me:
            bad.append("%s is owned by %s" % (name, _owner_name(st.st_uid)))
        elif not os.access(p, os.W_OK):
            bad.append("%s is not writable (mode %o)" % (name, st.st_mode & 0o777))
    return "%s — %s" % (err, "; ".join(bad)) if bad else str(err)


class StatsStore:
    """One rig's game/throw record. `derived` is Phase 2's (recomputable inferred intent) — it is
    created now so the schema never needs a migration."""

    def __init__(self, out_dir: str):
        os.makedirs(out_dir, exist_ok=True)
        self.path = os.path.join(out_dir, "stats.db")
        # FastAPI runs sync endpoints on a threadpool -> writes arrive from many threads
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.Lock()
        # Why stats are NOT being saved right now, or None. Set by the write probe at open and by
        # the server's stats_safe on any failed write; cleared by the next good one. The status
        # line shows it (a day of darts saved nowhere, with no sign on the board).
        self.write_error: str | None = None
        # Bumped by every change to the throws table, so a reader that derives something from
        # the throws (the chalkboard, trainer.stats.chalk) knows when to read them again.
        self.writes = 0
        with self._lock:
            self._open_unlocked()

    def _open_unlocked(self) -> None:
        """Connect and migrate. Caller holds `_lock`. Import uses this to reopen after the
        file at `self.path` has been replaced."""
        conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn = conn
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(_SCHEMA)
        # additive migrations: a rig upgrading in place keeps its data. IF NOT EXISTS in the
        # schema only covers FRESH tables — an existing `throws`/`games` needs the ALTER.
        # OCD Play: Stats OFF games write tracked=0 so resume/recap still work; readers hide them.
        gcols = {r[1] for r in conn.execute("PRAGMA table_info(games)")}
        if "tracked" not in gcols:
            with conn:
                conn.execute(
                    "ALTER TABLE games ADD COLUMN tracked INTEGER NOT NULL DEFAULT 1")
        # Nullable, no default: a row from before event-restore has no source
        # event. Never backfilled. new_game / start_multi list their columns, so a game
        # started on the board leaves this NULL until result_event.sign_or_amend (or a
        # later restore) writes the root 1701 id.
        if "source_event_id" not in gcols:
            with conn:
                conn.execute("ALTER TABLE games ADD COLUMN source_event_id TEXT")
        conn.executescript(_SIGNED_EVENTS)
        conn.executescript(_RESULT_SCOPES)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(throws)")}
        if "bounce" not in cols:
            with conn:
                conn.execute("ALTER TABLE throws ADD COLUMN bounce INTEGER DEFAULT 0")
        if "model_version" not in cols:
            with conn:
                conn.execute("ALTER TABLE throws ADD COLUMN model_version TEXT")
        # 0.11.65: the calibration a dart was read under — the same id its central record carries
        # (pipeline.score.throw_meta). Lets a stats change over time tell a player's group moving
        # from the board's readings moving with a recalibration. NULL =
        # unknown: a row from before this column, a restored or hand-relayed dart, or a dart read
        # under an incomplete calibration. Never backfilled: the calibration in force when an old
        # dart was thrown is not in this file.
        if "calibration_id" not in cols:
            with conn:
                conn.execute("ALTER TABLE throws ADD COLUMN calibration_id TEXT")
        # 0.7.45: the two gate readings, per dart. Both are SHADOW evidence for choosing a cut
        # from field darts rather than from a holdout — `confidence` had been going to central
        # and to label.json but never into the rig's own db, and `miss_mass` went nowhere at
        # all, so the first field session left no trace of how far over the cut a wrong MISS
        # had been.
        for _c, _t in (("confidence", "REAL"), ("miss_mass", "REAL")):
            if _c not in cols:
                with conn:
                    conn.execute("ALTER TABLE throws ADD COLUMN %s %s" % (_c, _t))
        # The board's own detection meter (offline stats). `capture_id` is the id the
        # throw has on central (<session>-rRRRR-tNN): the join a removed dart's `voided_capture_id`
        # names, and the key the meter keeps one row per. NULL = a row from before this column, or
        # one restored from central: such a dart is counted as "unstamped", never guessed — and it
        # is NEVER backfilled (the id embeds a session folder name this file does not store).
        if "capture_id" not in cols:
            with conn:
                conn.execute("ALTER TABLE throws ADD COLUMN capture_id TEXT")
        # How many pulls came after this dart and before the next one: 0 while its visit still stands
        # in the board. NULL = unknown, a row from before this column or one that was never thrown on
        # this board; a rebuilt game then reads one pull wherever the round changes.
        if "pulls" not in cols:
            with conn:
                conn.execute("ALTER TABLE throws ADD COLUMN pulls INTEGER")
        with conn:      # after the ALTER: an index in _SCHEMA would fail on an old file
            conn.execute("CREATE INDEX IF NOT EXISTS ix_throws_capture ON throws (capture_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS ix_throws_ts ON throws (captured_ts)")
        # Boards restored earlier filed games under leaderboard keys (stats/restore.py).
        # Healed here once, idempotently; a store that cannot be written is left as it is.
        try:
            from trainer.stats.restore import relabel_restored
            with conn:
                relabel_restored(conn)
        except sqlite3.Error:
            pass
        self.write_error = self._probe_write_unlocked()

    @property
    def _db(self) -> sqlite3.Connection:
        """The open connection. None only while offline() swaps the file (under `_lock`, which every
        writer holds) or after close(): a read that lands there gets this error instead of an
        AttributeError. Deliberately not a sqlite3.Error — stats_safe must not report a closed
        store as "stats are not being saved"."""
        conn = self._conn
        if conn is None:
            raise RuntimeError("the stats store is closed")
        return conn

    def _probe_write_unlocked(self) -> str | None:
        """Can this process WRITE the db? Opening an existing WAL db only reads, so a store whose
        -wal/-shm belong to another user opens fine and then fails every write.
        BEGIN IMMEDIATE takes the write lock without changing anything."""
        try:
            self._db.execute("BEGIN IMMEDIATE")
            self._db.execute("ROLLBACK")
        except sqlite3.Error as e:
            try:
                self._db.rollback()
            except sqlite3.Error:
                pass
            msg = describe_write_error(self.path, e)
            print("[trainer] stats.db cannot be written (%s) — darts will NOT be saved to the "
                  "board's stats until this is fixed" % msg, flush=True)
            return msg
        return None

    def _close_unlocked(self) -> None:
        """Checkpoint the WAL into the main file, then close. Caller holds `_lock`.
        Checkpoint first so a later delete of `-wal`/`-shm` cannot drop committed darts."""
        conn = self._conn
        self._conn = None
        if conn is None:
            return
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
        conn.close()

    def offline(self, fn):
        """Close this connection so `fn` can replace stats.db, then reopen.

        Other writers block on the lock for the whole swap. `fn`'s exception still reopens,
        so a failed import leaves the store on whatever file the undo step put back.
        """
        with self._lock:
            self._close_unlocked()
            try:
                return fn()
            finally:
                self._open_unlocked()

    # --- game lifecycle -------------------------------------------------------------------------
    def new_game(self, run_id: str, mode: str, config: dict, player: str,
                 rig_id: str | None, started_ts: float, tracked: bool = True) -> None:
        with self._lock, self._db:
            # any still-active run is over now — its throws stay (abandonment is itself a fact)
            self._db.execute("UPDATE games SET status='abandoned', ended_ts=? "
                               "WHERE status='active' AND run_id != ?", (started_ts, run_id))
            self._db.execute(
                "INSERT OR REPLACE INTO games (run_id, mode, config, player, rig_id, started_ts,"
                " status, tracked) VALUES (?,?,?,?,?,?,'active',?)",
                (run_id, mode, json.dumps(config or {}), player, rig_id, started_ts,
                 int(bool(tracked))))

    def start_multi(self, runs, mode: str, config: dict, rig_id: str, started_ts: float) -> None:
        """Open N sibling runs (one per player) for a multiplayer game in ONE transaction, so they
        do not abandon each other. `runs` = [(run_id, player_name), …] or
        [(run_id, player_name, tracked_bool), …] — missing third → tracked True. Abandons any
        OTHER active run (a prior game) but keeps the whole sibling set active."""
        ids = [r[0] for r in runs]
        with self._lock, self._db:
            ph = ",".join("?" * len(ids))
            self._db.execute(
                "UPDATE games SET status='abandoned', ended_ts=? "
                "WHERE status='active' AND run_id NOT IN (%s)" % ph, (started_ts, *ids))
            for run in runs:
                rid, pname = run[0], run[1]
                tr = int(bool(run[2])) if len(run) > 2 else 1
                self._db.execute(
                    "INSERT OR REPLACE INTO games (run_id, mode, config, player, rig_id,"
                    " started_ts, status, tracked) VALUES (?,?,?,?,?,?,'active',?)",
                    (rid, mode, json.dumps(config or {}), pname, rig_id, started_ts, tr))

    def finish_game(self, run_id: str, ended_ts: float, metric: float | None,
                    metric_kind: str, summary: dict) -> None:
        # UPDATE, not INSERT: /correct after game-over legitimately re-finishes the same run
        with self._lock, self._db:
            self._db.execute(
                "UPDATE games SET status='finished', ended_ts=?, metric=?, metric_kind=?,"
                " summary=? WHERE run_id=?",
                (ended_ts, (float(metric) if metric is not None else None), metric_kind,
                 json.dumps(summary or {}), run_id))

    def reopen_game(self, run_id: str) -> None:
        """The dart that ended this game was taken back and the game goes on: every seat's row is a
        running game again, with no result."""
        with self._lock, self._db:
            self._db.execute(
                "UPDATE games SET status='active', ended_ts=NULL, metric=NULL, metric_kind=NULL, summary=NULL"
                " WHERE status='finished' AND (run_id=? OR (run_id>=? AND run_id<?))",
                (run_id, run_id + "-p", run_id + "-q"))
            self.writes += 1

    def abandon_runs(self, run_ids: list[str], ended_ts: float) -> int:
        """Mark one or more active runs abandoned without starting a replacement.

        Used by mid-game "New game" confirm and by Discard on the post-restart resume card.
        Throws stay (nothing-lost). Unknown / already-closed ids are no-ops.
        """
        ids = [r for r in (run_ids or []) if r]
        if not ids:
            return 0
        with self._lock, self._db:
            ph = ",".join("?" * len(ids))
            cur = self._db.execute(
                "UPDATE games SET status='abandoned', ended_ts=? "
                "WHERE status='active' AND run_id IN (%s)" % ph,
                (ended_ts, *ids))
            return int(cur.rowcount or 0)

    def active_games(self) -> list[dict]:
        """Live free-play rows (`status='active'`), oldest first.

        Excludes bull-off throw-only ids (`*-bull`) — those are never the match row.
        """
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM games WHERE status='active' ORDER BY started_ts, rowid"
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                if str(d.get("run_id") or "").endswith("-bull"):
                    continue
                d["config"] = json.loads(d["config"] or "{}")
                d["summary"] = json.loads(d["summary"] or "{}") if d["summary"] else None
                out.append(d)
            return out

    def throws_for_runs(self, run_ids: list[str], *, include_voided: bool = False) -> list[dict]:
        """Non-voided throws across one or more run_ids, chronological by insert order."""
        ids = [r for r in (run_ids or []) if r]
        if not ids:
            return []
        with self._lock:
            ph = ",".join("?" * len(ids))
            q = ("SELECT * FROM throws WHERE run_id IN (%s)" % ph)
            if not include_voided:
                q += " AND voided=0"
            q += " ORDER BY id"
            rows = self._db.execute(q, ids).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["context"] = json.loads(d["context"] or "{}")
                out.append(d)
            return out

    def patch_summary(self, run_id: str, patch: dict) -> None:
        """Shallow-merge into a run's stored summary — the async write path for data that
        arrives AFTER finish_game (central's Elo response). Unknown
        run = no-op: the caller is a background flush and must never raise."""
        with self._lock, self._db:
            row = self._db.execute(
                "SELECT summary FROM games WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                return
            cur = json.loads(row[0] or "{}") if row[0] else {}
            cur.update(patch or {})
            self._db.execute("UPDATE games SET summary=? WHERE run_id=?",
                               (json.dumps(cur), run_id))

    def game_row(self, run_id: str) -> dict | None:
        """One game's config and start time, or None when this board has no such run."""
        with self._lock:
            row = self._db.execute("SELECT config, started_ts FROM games WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            return None
        try:
            config = json.loads(row[0] or "{}")
        except ValueError:
            config = {}
        return {"config": config if isinstance(config, dict) else {}, "started_ts": row[1]}

    def patch_config(self, run_id: str, patch: dict) -> None:
        """Shallow-merge mid-match runtime pins (e.g. random deciding-leg starter) into a run's
        stored config so resume and replay reproduce the exact match. Unknown run = no-op."""
        with self._lock, self._db:
            row = self._db.execute(
                "SELECT config FROM games WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                return
            cur = json.loads(row[0] or "{}") if row[0] else {}
            cur.update(patch or {})
            self._db.execute("UPDATE games SET config=? WHERE run_id=?",
                               (json.dumps(cur), run_id))

    def add_seat(self, rows: list[str], run_id: str, *, player: str, patch: dict, tracked: bool) -> None:
        """A player joined the running game whose per-player `rows` these are: they get the row
        `run_id` beside them, and every row the `patch` with the new seat, in ONE transaction. A game
        with a seat too few in some rows could not be resumed. Unknown rows = no-op."""
        with self._lock, self._db:
            found = [(r, self._db.execute("SELECT mode, config, rig_id, started_ts FROM games WHERE run_id=?",
                                          (r,)).fetchone()) for r in rows]
            known = [(r, row) for r, row in found if row is not None]
            if not known:
                return
            for rid, row in known:
                self._db.execute("UPDATE games SET config=? WHERE run_id=?",
                                 (json.dumps({**json.loads(row[1] or "{}"), **patch}), rid))
            mode, config, rig_id, started_ts = known[0][1]
            self._db.execute(
                "INSERT OR REPLACE INTO games (run_id, mode, config, player, rig_id,"
                " started_ts, status, tracked) VALUES (?,?,?,?,?,?,'active',?)",
                (run_id, mode, json.dumps({**json.loads(config or "{}"), **patch}), player, rig_id,
                 started_ts, int(tracked)))

    # --- throws ---------------------------------------------------------------------------------
    def add_throw(self, run_id: str | None, round_idx: int, dart_in_visit: int, captured_ts: float | None,
                  score: str, sector, ring: str, x_mm, y_mm, proposed_mm,
                  source: str, corrected: bool, late_add: bool, context: dict | None,
                  backfilled: bool = False, bounce: bool = False,
                  model_version: str | None = None, confidence=None, miss_mass=None,
                  capture_id: str | None = None, calibration_id: str | None = None,
                  pulls: int | None = None) -> int | None:
        """One throws row; its rowid. `run_id` / `captured_ts` may be unknown (NULL), as a DartFacts
        allows; `context` None is stored as {}. `pulls`: 0 for a dart this board follows (`add_pull`)."""
        p = proposed_mm or {}
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT INTO throws (run_id, round_idx, dart_in_visit, captured_ts, score, sector,"
                " ring, x_mm, y_mm, proposed_x_mm, proposed_y_mm, source, corrected, late_add,"
                " backfilled, bounce, model_version, confidence, miss_mass, context, capture_id,"
                " calibration_id, pulls)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, round_idx, dart_in_visit, captured_ts, score, sector, ring, x_mm, y_mm,
                 p.get("x"), p.get("y"), source, int(bool(corrected)), int(bool(late_add)),
                 int(bool(backfilled)), int(bool(bounce)), model_version,
                 (float(confidence) if confidence is not None else None),
                 (float(miss_mass) if miss_mass is not None else None),
                 json.dumps(context or {}), (str(capture_id) if capture_id else None),
                 (str(calibration_id) if calibration_id else None), pulls))
            self.writes += 1
            return cur.lastrowid

    def add_dart(self, facts: "DartFacts", *, round_idx: int, corrected: bool,
                 capture_id: str | None = None, calibration_id: str | None = None) -> int | None:
        """One committed dart (trainer.pipeline.score.DartFacts) as a throws row — the pipeline's
        names mapped onto this table's columns: tiv -> dart_in_visit, label -> score/sector/ring,
        confirmed -> x_mm/y_mm, proposed -> proposed_mm. `corrected` is the throw meta's verdict,
        `capture_id` the id the throw's upload carries (the detection meter's key), `calibration_id`
        the calibration the upload is stamped with (None when unknown)."""
        label, confirmed = facts.label, facts.confirmed
        context = facts.context
        if getattr(facts, "thrower_npub", None):
            context = {**(context or {}), "thrower_npub": facts.thrower_npub}
        return self.add_throw(
            run_id=facts.run_id, round_idx=round_idx, dart_in_visit=facts.tiv,
            captured_ts=facts.captured_ts, score=label["score"], sector=label["sector"],
            ring=label["ring"], x_mm=confirmed["x"] if confirmed else None,
            y_mm=confirmed["y"] if confirmed else None,
            proposed_mm=facts.proposed, source=facts.source, corrected=corrected,
            late_add=facts.late_add,
            context=context,
            bounce=facts.bounce,
            model_version=facts.model_version, confidence=facts.confidence,
            miss_mass=facts.miss_mass, capture_id=capture_id, calibration_id=calibration_id, pulls=0)

    # --- removed darts (the detection meter's other half) ---------------------------------------
    _REMOVED_CONTEXT = ("session_id", "mode", "bounce", "no_position", "was_flushed",
                        "committed_before", "prev_capture_id", "calibration_id", "has_frames",
                        "trainer_version", "session_origin")

    def add_removed(self, meta: dict) -> int | None:
        """One removed-dart record (trainer.pipeline.removed.removed_meta: a phantom, a removed
        dart, an undone / cleared / superseded / refused throw) — the same record that is queued for central,
        kept here so the board can count it with or without a central. Not a dart of any game: it
        is in no run's throws. One row per capture_id; a second write of the same record is a no-op
        (returns None)."""
        def _f(v):
            return float(v) if v is not None else None
        pm = meta.get("proposed_mm")
        p = pm if isinstance(pm, dict) else {}
        ctx = {k: meta[k] for k in self._REMOVED_CONTEXT if meta.get(k) is not None}
        if isinstance(meta.get("context"), dict):
            ctx.update(meta["context"])
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO removed_darts (capture_id, rig_id, run_id, player, round_idx,"
                " held_idx, reason, dart_origin, trigger, voided_capture_id, held_ts, removed_ts,"
                " model_version, proposed_x_mm, proposed_y_mm, confidence, miss_mass, context)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(meta["capture_id"]), meta.get("rig_id"), meta.get("run_id"),
                 meta.get("player_id"), meta.get("round"), meta.get("held_idx"),
                 meta.get("reason"), meta.get("dart_origin"), meta.get("trigger"),
                 meta.get("voided_capture_id"), _f(meta.get("held_ts")), _f(meta.get("removed_ts")),
                 meta.get("model_version"), _f(p.get("x")), _f(p.get("y")),
                 _f(meta.get("confidence")), _f(meta.get("miss_mass")), json.dumps(ctx)))
            if not cur.rowcount:
                return None
            self.writes += 1
            return cur.lastrowid

    def removed_darts(self) -> list[dict]:
        """Every removed-dart record, oldest first."""
        with self._lock:
            rows = self._db.execute("SELECT * FROM removed_darts ORDER BY id").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["context"] = json.loads(d["context"] or "{}")
            out.append(d)
        return out

    def throws_with_rig(self) -> list[dict]:
        """Every throws row (voided ones too) with its game's rig_id, in insert order —
        what the detection meter reads (trainer.stats.detection_local). `rig_id` is None for a row
        whose run has no games row (a bull-off's throws)."""
        with self._lock:
            rows = self._db.execute(
                "SELECT t.*, g.rig_id AS rig_id FROM throws t LEFT JOIN games g"
                " ON g.run_id = t.run_id ORDER BY t.id").fetchall()
            rigs = dict(self._db.execute("SELECT run_id, rig_id FROM games").fetchall())
        out = []
        for r in rows:
            d = dict(r)
            d["context"] = json.loads(d["context"] or "{}")
            if d["rig_id"] is None:
                # a bull-off's throws run under <match run>-bull, which has no games row of its own
                base = str(d["run_id"] or "")
                if base.endswith("-bull"):
                    d["rig_id"] = rigs.get(base[:-len("-bull")])
            out.append(d)
        return out

    def _last_live(self, run_id: str):
        return self._db.execute(
            "SELECT id, context FROM throws WHERE run_id=? AND voided=0 "
            "ORDER BY id DESC LIMIT 1", (run_id,)).fetchone()

    def add_pull(self, run_id: str, n: int = 1) -> None:
        """The darts were pulled (`n` = -1: that pull was taken back). Kept on the game's newest dart,
        whichever seat threw it: a game rebuilt from its darts has nothing else that says whether the
        last visit still stands, and the turn is passed at the pull."""
        with self._lock, self._db:
            self._db.execute(
                "UPDATE throws SET pulls=MAX(COALESCE(pulls,0)+?,0) WHERE id=(SELECT MAX(id) FROM throws"
                " WHERE voided=0 AND (run_id=? OR (run_id>=? AND run_id<?)))",
                (n, run_id, run_id + "-p", run_id + "-q"))
            self.writes += 1

    def void_last_throw(self, run_id: str) -> int | None:
        """/undo: the dart never counted — but it HAPPENED, so mark it, never delete it."""
        with self._lock, self._db:
            row = self._last_live(run_id)
            if row is None:
                return None
            self._db.execute("UPDATE throws SET voided=1 WHERE id=?", (row["id"],))
            self.writes += 1
            return row["id"]

    def correct_last_throw(self, run_id: str, x_mm, y_mm, score: str, sector, ring: str,
                           outcome: dict, corrected: bool = True) -> int | None:
        """/correct refines the same capture fact (tap-to-fix before the visit ships). The
        PRE-apply context is untouched — the game state the dart faced didn't change — only the
        landing + its outcome keys do. `corrected` uses the same predicate as the label/meta:
        sub-6mm same-segment nudges stay corrected=0."""
        with self._lock, self._db:
            row = self._last_live(run_id)
            if row is None:
                return None
            ctx = json.loads(row["context"] or "{}")
            ctx.update(outcome or {})
            self._db.execute(
                "UPDATE throws SET x_mm=?, y_mm=?, score=?, sector=?, ring=?, corrected=?,"
                " bounce=0, context=? WHERE id=?",
                (x_mm, y_mm, score, sector, ring, int(bool(corrected)),
                 json.dumps(ctx), row["id"]))
            self.writes += 1
            return row["id"]

    # --- readers (tests now; Phase 3 stats compute later) ----------------------------------------
    def games(self, include_untracked: bool = False) -> list[dict]:
        """Finished/abandoned/active game rows. Default hides Stats OFF (`tracked=0`) so
        averages/recent/player lists stay clean; pass include_untracked=True for admin/debug."""
        with self._lock:
            q = "SELECT * FROM games"
            if not include_untracked:
                q += " WHERE tracked = 1"
            q += " ORDER BY started_ts, rowid"
            rows = self._db.execute(q).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["config"] = json.loads(d["config"] or "{}")
                d["summary"] = json.loads(d["summary"] or "{}") if d["summary"] else None
                out.append(d)
            return out

    def play_time_npubs(self) -> dict[str, dict[str, float]]:
        """Every (name, npub) pair this board recorded at PLAY time, with the earliest time seen:
        {normalised name: {npub: first unix seconds}}. From each dart's `thrower_npub` (the dart's
        name is its context's `thrower`, else its game's player) and each game's `player_npubs`
        (ctx.local_stats_config). A dart without an npub adds nothing: it is not a second npub. Read
        once, at start, by trainer.bindings.recover_from_stats."""
        out: dict[str, dict[str, float]] = {}

        def add(name, npub, ts):
            n = str(name or "").strip().lower()
            if not n or not isinstance(npub, str) or not npub.startswith("npub1"):
                return
            seen = out.setdefault(n, {})
            t = float(ts) if isinstance(ts, (int, float)) else 0.0
            seen[npub] = min(seen.get(npub, t), t)

        with self._lock:
            darts = self._db.execute(
                "SELECT t.context, t.captured_ts, g.player FROM throws t JOIN games g ON g.run_id = t.run_id"
                " WHERE t.context LIKE '%thrower_npub%'").fetchall()
            games = self._db.execute(
                "SELECT player, config, started_ts FROM games WHERE config LIKE '%player_npubs%'").fetchall()
        for ctx_raw, ts, player in darts:
            try:
                ctx = json.loads(ctx_raw or "{}")
            except (ValueError, TypeError):
                continue
            if isinstance(ctx, dict):
                add(ctx.get("thrower") or player, ctx.get("thrower_npub"), ts)
        for _player, cfg_raw, ts in games:
            try:
                cfg = json.loads(cfg_raw or "{}")
            except (ValueError, TypeError):
                continue
            npubs = cfg.get("player_npubs") if isinstance(cfg, dict) else None
            for name, npub in (npubs.items() if isinstance(npubs, dict) else ()):
                add(name, npub, ts)
        return out

    def player_names(self) -> set[str]:
        """Every name this board has a *tracked* game under: the row's player and its
        config's players. Untracked-only names stay out of empty stats profiles.
        Mixed match501 seats with config.stats_off are skipped (OFF is not a stats profile)."""
        with self._lock:
            rows = self._db.execute(
                "SELECT player, config FROM games WHERE tracked = 1").fetchall()
        names = set()
        for player, cfg_raw in rows:
            try:
                cfg = json.loads(cfg_raw or "{}")
            except (ValueError, TypeError, AttributeError):
                cfg = {}
            off = cfg.get("stats_off") if isinstance(cfg, dict) else None
            off_list = [bool(x) for x in off] if isinstance(off, list) else []
            plist = cfg.get("players") if isinstance(cfg, dict) else None
            if isinstance(plist, list) and plist:
                for i, p in enumerate(plist):
                    if not p:
                        continue
                    if i < len(off_list) and off_list[i]:
                        continue
                    names.add(str(p))
            elif player:
                names.add(player)
        return names

    def throws_between(self, t0: float, t1: float) -> list[dict]:
        """Non-voided throws captured in [t0, t1], oldest first (ix_throws_ts): the session line."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM throws WHERE captured_ts >= ? AND captured_ts <= ? AND voided=0"
                " ORDER BY captured_ts, id", (float(t0), float(t1))).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["context"] = json.loads(d["context"] or "{}")
                out.append(d)
            return out

    # Bound variables per `IN (..)` read: under SQLite's oldest default limit (999), so a long
    # history is read in a few statements, never one per game.
    _CHUNK = 900

    @staticmethod
    def _decoded(rows) -> list[dict]:
        out = []
        for r in rows:
            d = dict(r)
            d["context"] = json.loads(d["context"] or "{}")
            out.append(d)
        return out

    def throws_by_run(self, run_ids: "list[str] | None" = None) -> dict[str, list[dict]]:
        """Every throw (voided ones too) of the given runs, grouped by run: each run's list is
        exactly what `throws(run_id)` returns. `run_ids` None = every run that has a games row.
        A run with no throws is absent. One statement per `_CHUNK` runs (recap performance:
        the result had read each earlier game with a query of its own)."""
        out: dict[str, list[dict]] = {}
        with self._lock:
            if run_ids is None:
                batches = [self._db.execute(
                    "SELECT * FROM throws WHERE run_id IN (SELECT run_id FROM games)"
                    " ORDER BY id").fetchall()]
            else:
                ids = list(dict.fromkeys(r for r in run_ids if r))
                batches = []
                for i in range(0, len(ids), self._CHUNK):
                    part = ids[i:i + self._CHUNK]
                    batches.append(self._db.execute(
                        "SELECT * FROM throws WHERE run_id IN (%s) ORDER BY id"
                        % ",".join("?" * len(part)), part).fetchall())
        for rows in batches:
            for d in self._decoded(rows):
                out.setdefault(d["run_id"], []).append(d)
        return out

    def throws_by_id(self, ids: list[int]) -> dict[int, dict]:
        """The throws rows with these ids, as `throws()` returns them, keyed by id."""
        want = list(dict.fromkeys(int(i) for i in ids))
        out: dict[int, dict] = {}
        with self._lock:
            batches = []
            for i in range(0, len(want), self._CHUNK):
                part = want[i:i + self._CHUNK]
                batches.append(self._db.execute(
                    "SELECT * FROM throws WHERE id IN (%s)" % ",".join("?" * len(part)),
                    part).fetchall())
        for rows in batches:
            for d in self._decoded(rows):
                out[d["id"]] = d
        return out

    def proposal_index(self) -> list[tuple]:
        """(id, run_id, captured_ts, thrower, card) of every live throw that carries a proposal or
        was added to a visit afterwards (`late_add`), in insert order: what the result's "right
        first time · your last darts" card picks its darts from, without decoding every dart's
        context. `thrower` is context.thrower, None when absent; `card` the plain values
        trainer.stats.recap.card_kind reads (source, late_add, bounce, has_position,
        has_proposal, dart_origin). A context SQLite cannot read (json.dumps writes NaN, which
        json_valid refuses) is decoded here in Python, as `throws()` would, so no dart drops out
        of the index."""
        with self._lock:
            rows = self._db.execute(
                "SELECT id, run_id, captured_ts,"
                " CASE WHEN json_valid(context) THEN json_extract(context, '$.thrower') END,"
                " CASE WHEN json_valid(context) THEN NULL ELSE context END,"
                " source, COALESCE(late_add, 0), COALESCE(bounce, 0),"
                " x_mm IS NOT NULL AND y_mm IS NOT NULL,"
                " NOT (proposed_x_mm IS NULL AND proposed_y_mm IS NULL),"
                " CASE WHEN json_valid(context) THEN json_extract(context, '$.dart_origin') END"
                " FROM throws WHERE COALESCE(voided, 0) = 0"
                " AND (NOT (proposed_x_mm IS NULL AND proposed_y_mm IS NULL)"
                "      OR COALESCE(late_add, 0) = 1)"
                " ORDER BY id").fetchall()
        out = []
        for rid, run, ts, thr, raw, src, late, bounce, has_pos, has_prop, origin in rows:
            if raw is not None:
                ctx = json.loads(raw or "{}")
                thr = ctx.get("thrower") if isinstance(ctx, dict) else None
                origin = ctx.get("dart_origin") if isinstance(ctx, dict) else None
            out.append((rid, run, ts, thr, {
                "source": src, "late_add": bool(late), "bounce": bool(bounce),
                "has_position": bool(has_pos), "has_proposal": bool(has_prop),
                "dart_origin": origin}))
        return out

    def match_clocks(self, mode: str, keep, limit: int) -> list[list[tuple]]:
        """The (leg, time) of every dart of the newest `limit` matches played on this board whose
        config `keep` accepts, one time-ordered list per match. No name and no score is read."""
        with self._lock:
            runs: list[str] = []
            for run, config in self._db.execute(
                    "SELECT run_id, config FROM games WHERE mode = ? AND status = 'finished'"
                    " AND tracked = 1 AND run_id NOT LIKE 'online-%'"
                    " ORDER BY started_ts DESC, rowid DESC", (mode,)):
                if keep(json.loads(config or "{}")):
                    runs.append(run)
                    if len(runs) == limit:
                        break
            rows = self._db.execute(
                "SELECT run_id, CASE WHEN json_valid(context)"
                " THEN json_extract(context, '$.leg') END, captured_ts FROM throws"
                " WHERE COALESCE(voided, 0) = 0 AND run_id IN (%s) ORDER BY captured_ts, id"
                % ",".join("?" * len(runs)), runs).fetchall() if runs else []
        out: dict[str, list[tuple]] = {}
        for run, leg, ts in rows:
            if ts is not None:
                out.setdefault(run, []).append((leg, float(ts)))
        return list(out.values())

    def throws(self, run_id: str) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM throws WHERE run_id=? ORDER BY id",
                                      (run_id,)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["context"] = json.loads(d["context"] or "{}")
                out.append(d)
            return out

    def close(self) -> None:
        with self._lock:
            self._close_unlocked()

    # --- signed event ledger (the daily backup copies stats.db whole) -------------------
    def add_signed_event(self, evt: object, *, received_ts: float,
                         source: str = "local") -> bool:
        """Store one verified 1701 / 1706 / 1703 / 1716. Idempotent on ``event_id``.

        ``ocd_verify.check_event`` runs first. An event that does not verify is not
        stored, and ``RulesError`` propagates. True when this call inserted the row,
        False when that event id was already there (the first row is left as it was).
        """
        if type(source) is not str:
            raise TypeError("source")
        checked = check_event(evt, kinds=_LEDGER_KINDS)
        row = _signed_row(checked, source=source, received_ts=float(received_ts))
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO signed_events (event_id, kind, pubkey, created_at,"
                " gid, corrects_id, pass_id, mode, rules, event_json, source, received_ts)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                row)
            return cur.rowcount == 1

    def signed_events_for_gid(self, gid: str) -> list[dict[str, object]]:
        """1701 and 1706 events for this base run, oldest ``created_at`` first.

        1703 / 1716 have no ``gid`` and are not returned. A tie on ``created_at`` breaks
        toward the lower event id.
        """
        if type(gid) is not str or gid == "":
            return []
        with self._lock:
            rows = self._db.execute(
                "SELECT event_json FROM signed_events WHERE gid=? AND kind IN (1701, 1706)"
                " ORDER BY created_at, event_id",
                (gid,)).fetchall()
        return [_loads_event(r[0]) for r in rows]

    def run_started_ts(self, gid: str) -> float | None:
        """When this base run started: the earliest start of its rows, or None."""
        if type(gid) is not str or gid == "":
            return None
        with self._lock:
            row = self._db.execute(
                "SELECT MIN(started_ts) FROM games WHERE run_id = ? OR run_id GLOB ?",
                (gid, gid + "-*")).fetchone()
        return float(row[0]) if row and isinstance(row[0], (int, float)) else None

    def run_ended_ts(self, gid: str) -> float | None:
        """Latest ``ended_ts`` of a finished or abandoned row of this base run, or None.

        An active row has not ended. ``-pN`` / ``-lN`` / ``-fin`` siblings count as the
        same run. The send path waits on this, and only while it is set.
        """
        if type(gid) is not str or gid == "":
            return None
        with self._lock:
            rows = self._db.execute(
                "SELECT run_id, ended_ts FROM games"
                " WHERE status IN ('finished', 'abandoned') AND ended_ts IS NOT NULL"
                " AND (run_id = ? OR run_id GLOB ?)",
                (gid, gid + "-*")).fetchall()
        best: float | None = None
        for run_id, ended in rows:
            try:
                if base_run(run_id) != gid:
                    continue
            except RulesError:
                continue
            if type(ended) is bool or not (type(ended) is int or type(ended) is float):
                continue
            value = float(ended)
            if best is None or value > best:
                best = value
        return best

    def root_result(self, rig_pk: str, gid: str) -> dict[str, object] | None:
        """The root 1701 for ``(K, gid)``, or None.

        A 1706 (``corrects_id`` set) is not a root. Two roots — the self-equivocation
        case that signing refuses — resolve to the earlier ``created_at``, then the
        lower event id, so the guard still sees that a root exists.
        """
        if type(rig_pk) is not str or type(gid) is not str or rig_pk == "" or gid == "":
            return None
        with self._lock:
            row = self._db.execute(
                "SELECT event_json FROM signed_events"
                " WHERE kind=1701 AND pubkey=? AND gid=? AND corrects_id IS NULL"
                " ORDER BY created_at, event_id LIMIT 1",
                (rig_pk, gid)).fetchone()
        if row is None:
            return None
        return _loads_event(row[0])

    def has_signed(self, pubkey: str) -> bool:
        """True when this pubkey has a ``signed_events`` row.

        A pubkey that is not 64 hex, or a query that fails, is treated as signed.
        A restore then keeps the board's key (fail closed) rather than replacing
        one that might already have signed.
        """
        if type(pubkey) is not str or len(pubkey) != 64:
            return True
        try:
            int(pubkey, 16)
        except ValueError:
            return True
        try:
            with self._lock:
                row = self._db.execute(
                    "SELECT 1 FROM signed_events WHERE pubkey=? LIMIT 1",
                    (pubkey,)).fetchone()
        except sqlite3.Error:
            return True
        return row is not None

    def has_signed_id(self, event_id: str) -> bool:
        """True when this event id is already in the ledger."""
        if type(event_id) is not str or len(event_id) != 64:
            return False
        with self._lock:
            row = self._db.execute(
                "SELECT 1 FROM signed_events WHERE event_id=? LIMIT 1",
                (event_id,)).fetchone()
        return row is not None

    def pass_has_end(self, pass_id: str) -> bool:
        """True when a kind-1703 for this pass id is already stored."""
        if type(pass_id) is not str or len(pass_id) != 64:
            return False
        with self._lock:
            row = self._db.execute(
                "SELECT 1 FROM signed_events WHERE kind=1703 AND pass_id=? LIMIT 1",
                (pass_id,)).fetchone()
        return row is not None

    def newest_created_at(self, pubkey: str, kinds: tuple[int, ...] | None = None) -> int | None:
        """Newest ``created_at`` this pubkey signed, or None. ``kinds`` limits the rows."""
        if type(pubkey) is not str or len(pubkey) != 64:
            return None
        sql = "SELECT MAX(created_at) FROM signed_events WHERE pubkey=?"
        args: list[object] = [pubkey]
        if kinds is not None:
            if len(kinds) == 0:
                return None
            sql += " AND kind IN (%s)" % ",".join("?" for _ in kinds)
            args.extend(kinds)
        with self._lock:
            row = self._db.execute(sql, args).fetchone()
        if row is None or row[0] is None or type(row[0]) is not int:
            return None
        return row[0]

    def retirement_by(self, pubkey: str) -> dict[str, object] | None:
        """The earliest kind-1716 this pubkey signed, or None."""
        if type(pubkey) is not str or len(pubkey) != 64:
            return None
        with self._lock:
            row = self._db.execute(
                "SELECT event_json FROM signed_events WHERE kind=1716 AND pubkey=?"
                " ORDER BY created_at, event_id LIMIT 1",
                (pubkey,)).fetchone()
        if row is None:
            return None
        return _loads_event(row[0])

    def put_result_scope(self, gid: str, scope: object, last_throw: int = 0) -> bool:
        """Store the scope of this base run. True when this call wrote the row.

        A row already there is left as it was.
        """
        from trainer.result_scope import dumps_scope, scope_body
        body = scope_body(scope)
        if type(gid) is not str or gid == "" or body is None:
            return False
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO result_scopes (gid, scope, last_throw) VALUES (?,?,?)",
                (gid, dumps_scope(body), last_throw))
            return cur.rowcount == 1

    def replace_result_scope(self, gid: str, scope: object, last_throw: int) -> None:
        """Store the scope of a run that was played on past ``scope_last_throw``."""
        from trainer.result_scope import dumps_scope, scope_body
        body = scope_body(scope)
        if body is None:
            return
        with self._lock, self._db:
            self._db.execute(
                "UPDATE result_scopes SET scope=?, last_throw=?, scope_tries=0 WHERE gid=?",
                (dumps_scope(body), last_throw, gid))

    def scope_last_throw(self, gid: str) -> int:
        """The newest dart the stored scope covers."""
        with self._lock:
            row = self._db.execute(
                "SELECT last_throw FROM result_scopes WHERE gid=?", (gid,)).fetchone()
        return int(row[0]) if row is not None else 0

    def result_scope(self, gid: str) -> dict[str, object] | None:
        """The stored scope of this base run, or None."""
        from trainer.result_scope import loads_scope
        if type(gid) is not str or gid == "":
            return None
        with self._lock:
            row = self._db.execute(
                "SELECT scope FROM result_scopes WHERE gid=?", (gid,)).fetchone()
        if row is None:
            return None
        return loads_scope(row[0])

    def mark_scope_unsent(self, gid: str, unsent: bool) -> None:
        with self._lock, self._db:
            self._db.execute("UPDATE result_scopes SET unsent=? WHERE gid=?", (int(unsent), gid))

    def unsent_scopes(self, limit: int = 50) -> list[str]:
        """Runs whose result was sent without its stored scope."""
        with self._lock:
            rows = self._db.execute(
                "SELECT gid FROM result_scopes WHERE unsent=1 ORDER BY rowid LIMIT ?",
                (limit,)).fetchall()
        return [row[0] for row in rows]

    def bump_scope_tries(self, gid: str) -> int:
        """Count one failed scope store for this run. Returns the new count, or 0."""
        if type(gid) is not str or gid == "":
            return 0
        with self._lock, self._db:
            self._db.execute(
                "UPDATE result_scopes SET scope_tries = scope_tries + 1 WHERE gid=?",
                (gid,))
            row = self._db.execute(
                "SELECT scope_tries FROM result_scopes WHERE gid=?", (gid,)).fetchone()
        if row is None or type(row[0]) is not int:
            return 0
        return int(row[0])

    def scope_tries(self, gid: str) -> int:
        if type(gid) is not str or gid == "":
            return 0
        with self._lock:
            row = self._db.execute(
                "SELECT scope_tries FROM result_scopes WHERE gid=?", (gid,)).fetchone()
        if row is None or type(row[0]) is not int:
            return 0
        return int(row[0])

    def delete_result_scope(self, gid: str) -> None:
        """Drop the stored scope of a run that is being removed."""
        if type(gid) is not str or gid == "":
            return
        with self._lock, self._db:
            self._db.execute("DELETE FROM result_scopes WHERE gid=?", (gid,))

    def set_source_event_id(self, gid: str, event_id: str) -> None:
        """Point every game row of this base run at the root 1701 id.

        Matches ``run_id`` itself and any ``-pN`` / ``-lN`` / ``-fin`` suffix
        ``base_run`` strips. A row whose run id is not a string is skipped.
        """
        if type(gid) is not str or type(event_id) is not str or gid == "" or event_id == "":
            return
        with self._lock:
            rows = self._db.execute("SELECT run_id FROM games").fetchall()
            match: list[str] = []
            for row in rows:
                run_id = row[0]
                if type(run_id) is not str:
                    continue
                if run_id == gid:
                    match.append(run_id)
                    continue
                try:
                    if base_run(run_id) == gid:
                        match.append(run_id)
                except RulesError:
                    continue
            if not match:
                return
            with self._db:
                self._db.executemany(
                    "UPDATE games SET source_event_id=? WHERE run_id=?",
                    [(event_id, run_id) for run_id in match])
