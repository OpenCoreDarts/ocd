"""When the board signs a run.

``sign_run`` is the one entry the game flow calls. It snapshots the live game on
the caller, then signs on one shared ``sign-run`` thread. The camera thread and
the decision thread never replay a match. A board with no key signs nothing and
creates none. Any failure is one decision-log line and never reaches the game.

A finished run is signed when the commit that ends it lands (``sign_finished``,
trigger ``over``). With batch review off that is the winning dart. With batch
review on that is the pull that commits the held winning card. The 60 s quiet
deadline is only the fallback for a held winning card that is never pulled.
End game, New game, and a correction keep their own triggers. A second trigger
of the same finished run signs nothing new. A run signed after a restart takes
its start sample from the games row (``clock_synced_at_start``). A missing value
is not synced. The clock at signing is still sampled then.

The quiet deadline lives on the session. A new game, a resume, or a restart
clears it, so a dead run cannot be signed by a timer that outlived it.
"""
from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

from trainer import board_residents, result_event, rig_key
from trainer.clock import clock_synced
from trainer.ocd_verify import RulesError, base_run
from trainer.perf import lower_thread_priority
from trainer.stats.store import StatsStore

QUIET_S = 60.0

_P_SUFFIX = re.compile(r"-p([0-9]+)(?:-l[0-9]+|-fin)*\Z")
_pool: ThreadPoolExecutor | None = None
_pool_lock = threading.Lock()
_pending: list[Future[None]] = []
_pending_lock = threading.Lock()


class _Row:
    def __init__(self, run_id: str, mode: str, config: dict[str, object], player: str,
                 status: str, started: int | None, ended: int | None,
                 source: str | None) -> None:
        self.run_id = run_id
        self.mode = mode
        self.config = config
        self.player = player
        self.status = status
        self.started = started
        self.ended = ended
        self.source = source


class _Job:
    def __init__(self, store: StatsStore, game: object, gid: str,
                 throws: list[dict[str, object]], seats: list[object],
                 played: int, ended: int, outcome: str, clock_start: bool,
                 clock_now: bool, created: int, rig_id: str, key: object) -> None:
        self.store = store
        self.game = game
        self.gid = gid
        self.throws = throws
        self.seats = seats
        self.played = played
        self.ended = ended
        self.outcome = outcome
        self.clock_start = clock_start
        self.clock_now = clock_now
        self.created = created
        self.rig_id = rig_id
        self.key = key


def clear_quiet(st: object) -> None:
    """Drop a quiet deadline. The next game arms its own."""
    setattr(st, "sign_after", None)
    setattr(st, "sign_after_run", "")


def consume_quiet(st: object) -> None:
    """This run has been handed to the signer. Do not arm it again."""
    run = getattr(st, "run_id", "")
    setattr(st, "sign_after", None)
    setattr(st, "sign_after_run", run if type(run) is str else "")


def quiet_tick(pipe: object) -> None:
    """Arm or fire the 60 s deadline. The caller holds ``scoring_lock``."""
    st = getattr(pipe, "st", None)
    if st is None or _skip_live(st):
        return
    now = time.time()
    run = getattr(st, "run_id", "")
    if type(run) is not str:
        return
    due = getattr(st, "sign_after", None)
    if type(due) is float and getattr(st, "sign_after_run", "") == run and now >= due:
        setattr(st, "sign_after", None)
        game = getattr(st, "game", None)
        held = getattr(st, "held", None)
        ended = getattr(pipe, "game_ended", None)
        if (game is not None and getattr(game, "is_over", False) is not True
                and held and callable(ended) and ended()):
            commit = getattr(pipe, "commit_held", None)
            if callable(commit):
                commit()             # it signs what it finishes; twice would name two ends
            return
        if game is not None and getattr(game, "is_over", False) is True:
            sign_run(getattr(pipe, "ctx", None), st, trigger="quiet")
        return
    ended = getattr(pipe, "game_ended", None)
    if (callable(ended) and ended() and getattr(st, "sign_after", None) is None
            and getattr(st, "sign_after_run", "") != run):
        setattr(st, "sign_after", now + QUIET_S)
        setattr(st, "sign_after_run", run)


def wait(timeout: float = 30.0) -> None:
    """Block until signed work submitted so far has finished. Tests use this."""
    with _pending_lock:
        pending = [item for item in _pending if not item.done()]
        _pending.clear()
    for item in pending:
        item.result(timeout)


def sign_run(ctx: object, st: object, *, trigger: str) -> None:
    """Sign the live run, or amend it, for one trigger. Never raises."""
    try:
        _sign_live(ctx, st, trigger)
    except Exception as err:
        _failed(ctx, err)


def sign_finished(ctx: object, st: object) -> None:
    """The commit that ended the game. Never raises.

    A later pull, quiet timer, End, or New of the same run signs nothing new.
    """
    sign_run(ctx, st, trigger="over")


def sign_restart(ctx: object, *, abandoning: bool) -> None:
    """Sign the newest unsigned run a fresh process can rebuild. Never raises."""
    try:
        _sign_stored(ctx, abandoning=abandoning, only=None)
    except Exception as err:
        _failed(ctx, err)


def sign_ids(ctx: object, run_ids: list[str]) -> None:
    """Sign one named family (Discard of a run that is not in memory). Never raises."""
    try:
        _sign_stored(ctx, abandoning=True, only=run_ids)
    except Exception as err:
        _failed(ctx, err)


def _sign_live(ctx: object, st: object, trigger: str) -> None:
    if trigger not in ("pull", "quiet", "end", "new", "correction", "over"):
        return
    if _skip_live(st):
        return
    game = getattr(st, "game", None)
    if game is None:
        return
    over = getattr(game, "is_over", False) is True
    if trigger in ("pull", "quiet", "over") and not over:
        return
    key = _key(ctx)
    stats = _stats(ctx)
    if key is None or stats is None:
        return
    gid = _gid_of(getattr(st, "run_id", ""))
    if gid is None:
        return
    pubkey = getattr(key, "pubkey", None)
    if type(pubkey) is not str:
        return
    root = stats.root_result(pubkey, gid)
    if trigger == "correction" and root is None:
        return
    ids = _family_ids(stats, gid)
    throws = _copy_throws(stats.throws_for_runs(ids))
    if not _live_throws(throws):
        return
    names = _players(game, st)
    _annotate(throws, names)
    seats = _seats_live(ctx, st, names)
    if root is None:
        played, ended, clock_start, clock_now = _live_times(ctx, st, gid, stats)
    else:
        played, ended, clock_start, clock_now = _locked_times(stats, gid, root)
    outcome = "finished" if over else "abandoned"
    created = _created(stats, gid)
    frozen = copy.deepcopy(game)
    _keep_scope(ctx, stats, gid, names, throws, st=st, game=game)
    job = _Job(stats, frozen, gid, throws, seats, played, ended, outcome,
               clock_start, clock_now, created, _rig_id(ctx), key)
    if trigger != "correction":
        consume_quiet(st)
    _submit(ctx, job)


def _sign_stored(ctx: object, *, abandoning: bool, only: list[str] | None) -> None:
    key = _key(ctx)
    stats = _stats(ctx)
    if key is None or stats is None:
        return
    rows = _game_rows(stats)
    if only is not None:
        wanted = _wanted(only)
        family = [row for row in rows if _base(row.run_id) in wanted]
        if not family:
            return
        _sign_family(ctx, stats, key, family, abandoning=True, named=True)
        return
    groups = _newest_first(rows)
    for family in groups:
        if _family_skipped(family):
            continue
        ids = [row.run_id for row in family if not row.run_id.endswith("-bull")]
        throws = stats.throws_for_runs(ids) if ids else []
        if not throws:
            continue
        if any(row.source for row in family):
            return
        _sign_family(ctx, stats, key, family, abandoning=abandoning, named=False)
        return


def _sign_family(ctx: object, stats: StatsStore, key: object, family: list[_Row], *,
                 abandoning: bool, named: bool) -> None:
    gid = _base(family[0].run_id)
    if gid is None or _ineligible_gid(gid) or any(row.mode == "bulloff" for row in family):
        return
    ids = [row.run_id for row in family if not row.run_id.endswith("-bull")]
    raw = stats.throws_for_runs(ids)
    if not raw:
        return
    throws = _copy_throws(raw)
    if not _live_throws(throws):
        return
    statuses = {row.status for row in family}
    if len(statuses) != 1:
        _skip(ctx, "mismatch")
        return
    status = statuses.pop()
    played = _earliest(family)
    if played is None:
        _skip(ctx, "times")
        return
    from trainer.game_resume import replay_game
    from trainer.pipeline.core import shared_config, stored_clock_start
    cfg_row = _config_row(family, gid)
    try:
        game = replay_game(cfg_row.mode, shared_config(cfg_row.config), list(raw))
    except Exception as err:
        _skip(ctx, "replay", type(err).__name__)
        return
    over = getattr(game, "is_over", False) is True
    outcome = _stored_outcome(status, over, abandoning)
    if outcome is None:
        if status == "finished" or (status == "abandoned" and over) or named:
            _skip(ctx, "mismatch")
        return
    if over and status == "active":
        try:
            _finish_family(stats, family, game)
        except Exception as err:
            _skip(ctx, "mismatch", type(err).__name__)
            return
    names = _players(game, None)
    if names == ["player"] and cfg_row.player:
        names = [cfg_row.player]
    _annotate(throws, names)
    seats = _seats_recorded(ctx, names, cfg_row.config, played)
    ended = _latest_end(family, played)
    frozen = copy.deepcopy(game)
    created = _created(stats, gid)
    clock_start = stored_clock_start(cfg_row.config)
    _keep_scope(ctx, stats, gid, names, throws, st=None, game=game, config=cfg_row.config,
                played=played, clock_start=clock_start)
    job = _Job(stats, frozen, gid, throws, seats, played, ended, outcome,
               clock_start, bool(clock_synced()),
               created, _rig_id(ctx), key)
    _submit(ctx, job)


def _stored_outcome(status: str, over: bool, abandoning: bool) -> str | None:
    if status == "finished" and over:
        return "finished"
    if status == "finished":
        return None
    if over and status == "active":
        return "finished"
    if status == "active" and not over and abandoning:
        return "abandoned"
    if status == "abandoned" and not over and abandoning:
        return "abandoned"
    if status == "abandoned" and over:
        return None
    return None


def _finish_family(stats: StatsStore, family: list[_Row], game: object) -> None:
    ended = time.time()
    subs = getattr(game, "games", None)
    per = getattr(game, "per_player_stats", False) is True
    finish = getattr(stats, "finish_game", None)
    if not callable(finish):
        raise RuntimeError("finish_game")
    pairs = bool(getattr(game, "teams", None))        # their score is no one player's result
    for row in family:
        target = game
        if per and type(subs) is list and not pairs:
            matched = _P_SUFFIX.search(row.run_id)
            if matched is not None:
                index = int(matched.group(1))
                if 0 <= index < len(subs):
                    target = subs[index]
        summary = _state(target)
        finish(row.run_id, ended, None if per and pairs else _metric(target), _kind(target), summary)


def _keep_scope(ctx: object, stats: StatsStore, gid: str, names: list[str],
                throws: list[dict[str, object]], *, st: object | None, game: object,
                config: dict[str, object] | None = None,
                played: int | None = None, clock_start: bool | None = None) -> None:
    """Store who may be shown, on this thread, before the signing thread starts.

    A later game may already be on the session by the time that thread runs.
    """
    try:
        from trainer.result_scope import PlayView, keep_scope, recorded_ids
        live = st is not None and _gid_of(getattr(st, "run_id", "")) == gid
        if live:
            cfg = getattr(st, "config", None)
            if type(cfg) is not dict:
                cfg = getattr(game, "config", None)
            keep_scope(ctx, stats, gid, names, cfg if type(cfg) is dict else {},
                       game=game, throws=throws)
            return
        cfg = config if type(config) is dict else {}
        if not cfg:
            for row in _game_rows(stats):
                if _base(row.run_id) == gid:
                    cfg = row.config
                    break
        ids = recorded_ids(ctx, cfg)
        started = played if played is not None else _row_started(stats, gid)
        reliable = clock_start is True and bool(clock_synced())
        view = PlayView(ctx, ids, started, reliable, gid)
        keep_scope(ctx, stats, gid, names, cfg, view=view, game=game, throws=throws)
    except Exception:
        return


def _submit(ctx: object, job: _Job) -> None:
    def run() -> None:
        started = time.perf_counter()
        try:
            evt = result_event.sign_or_amend(
                job.store, job.game, [{"run_id": job.gid}], job.throws, job.seats,
                rig_id=job.rig_id, rig_key=job.key, played_ts=job.played,
                ended_ts=job.ended, outcome=job.outcome,
                clock_synced_at_start=job.clock_start, clock_synced_now=job.clock_now,
                created_at=job.created, received_ts=float(job.created))
        except Exception as err:
            _failed(ctx, err)
            return
        if type(evt) is not dict:
            return
        _logged(ctx, evt, int((time.perf_counter() - started) * 1000))

    future = _executor().submit(run)
    with _pending_lock:
        _pending[:] = [item for item in _pending if not item.done()]
        _pending.append(future)


def _executor() -> ThreadPoolExecutor:
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="sign-run",
                initializer=lower_thread_priority)
        return _pool


def _logged(ctx: object, evt: dict[str, object], ms: int) -> None:
    try:
        from trainer.m13_send import queue_run_result
        queue_run_result(ctx, evt)
    except Exception:  # noqa: BLE001 — a result job must not lose the signed event's log line
        pass
    _wake_submitter(ctx)
    content = _content_body(evt.get("content")) or {}
    kind = evt.get("kind")
    gid = content.get("gid")
    outcome = content.get("outcome")
    rules = content.get("rules")
    elog = getattr(ctx, "elog", None)
    if not callable(elog):
        return
    elog(
        "result_signed",
        gid=gid if type(gid) is str else "",
        outcome=outcome if type(outcome) is str else "",
        rules=rules if type(rules) is str else "",
        tu=content.get("tu") is True,
        kind=kind if type(kind) is int and not isinstance(kind, bool) else 0,
        ms=ms,
    )


def _wake_submitter(ctx: object) -> None:
    """The elo job was waiting on this event. Flush now, not at the next 5 s poll."""
    sub = getattr(ctx, "submitter", None)
    wake = getattr(sub, "wake", None)
    if not callable(wake):
        return
    try:
        wake()
    except Exception:
        return


def _failed(ctx: object, err: BaseException) -> None:
    elog = getattr(ctx, "elog", None)
    if not callable(elog):
        return
    try:
        elog("sign_failed", error=type(err).__name__)
    except Exception:
        return


def _skip(ctx: object, reason: str, error: str = "") -> None:
    elog = getattr(ctx, "elog", None)
    if not callable(elog):
        return
    try:
        if error:
            elog("sign_skipped_restart", reason=reason, error=error)
        else:
            elog("sign_skipped_restart", reason=reason)
    except Exception:
        return


def _stats(ctx: object) -> StatsStore | None:
    stats = getattr(ctx, "stats", None)
    if isinstance(stats, StatsStore):
        return stats
    return None


def _key(ctx: object) -> object | None:
    out = getattr(ctx, "out_dir", None)
    if type(out) is not str or out == "":
        return None
    return rig_key.load(out)


def _rig_id(ctx: object) -> str:
    got = getattr(ctx, "rig_id", None)
    return got if type(got) is str else ""


def _gid_of(run_id: object) -> str | None:
    if type(run_id) is not str or run_id == "":
        return None
    try:
        return base_run(run_id)
    except RulesError:
        return None


def _base(run_id: str) -> str | None:
    try:
        return base_run(run_id)
    except RulesError:
        return None


def _skip_live(st: object) -> bool:
    run = getattr(st, "run_id", "")
    if type(run) is not str or run == "" or _ineligible_gid(run):
        return True
    game = getattr(st, "game", None)
    if game is None:
        return True
    if getattr(game, "is_opening_phase", False) is True:
        return True
    return getattr(game, "name", None) == "bulloff"


def _ineligible_gid(gid: str) -> bool:
    return gid.startswith("online-") or gid.endswith("-bull")


def _family_skipped(family: list[_Row]) -> bool:
    gid = _base(family[0].run_id)
    if gid is None or _ineligible_gid(gid):
        return True
    return any(row.mode in ("bulloff", "opening") for row in family)


def _live_times(ctx: object, st: object, gid: str,
                stats: StatsStore) -> tuple[int, int, bool, bool]:
    played = _as_epoch(getattr(st, "game_started_ts", None))
    if played is None:
        played = _row_started(stats, gid)
    if played is None:
        raise ValueError("played_ts")
    ended = int(time.time())
    if ended < played:
        ended = played
    from trainer.pipeline.core import _clock_covers
    run = getattr(st, "run_id", "")
    stamped = getattr(st, "clock_synced_run", "")
    covers = (type(run) is str and type(stamped) is str
              and _clock_covers(stamped, run))
    clock_start = bool(getattr(st, "clock_synced_at_start", False)) if covers else False
    return played, ended, clock_start, bool(clock_synced())


def _locked_times(stats: StatsStore, gid: str,
                  root: dict[str, object]) -> tuple[int, int, bool, bool]:
    current = root if type(root) is dict else None
    chain = stats.signed_events_for_gid(gid)
    if chain:
        latest = chain[-1]
        if type(latest) is dict:
            current = latest
    body = _content_body(current.get("content")) if type(current) is dict else None
    if body is None:
        raise ValueError("played_ts")
    played = body.get("played_ts")
    ended = body.get("ended_ts")
    if type(played) is not int or isinstance(played, bool):
        raise ValueError("played_ts")
    if type(ended) is not int or isinstance(ended, bool) or ended < played:
        ended = played
    if body.get("tu") is True:
        return played, ended, False, False
    return played, ended, True, True


def _created(stats: StatsStore, gid: str) -> int:
    created = int(time.time())
    chain = stats.signed_events_for_gid(gid)
    if not chain:
        return created
    latest = chain[-1]
    if type(latest) is not dict:
        return created
    prior = latest.get("created_at")
    if type(prior) is int and not isinstance(prior, bool) and created <= prior:
        return prior + 1
    return created


def _row_started(stats: StatsStore, gid: str) -> int | None:
    found: int | None = None
    for row in _game_rows(stats):
        if _base(row.run_id) != gid or row.started is None:
            continue
        found = row.started if found is None else min(found, row.started)
    return found


def _players(game: object, st: object | None) -> list[str]:
    raw = getattr(game, "players", None)
    names: list[str] = []
    if type(raw) is list:
        for item in raw:
            if type(item) is not str:
                names = []
                break
            names.append(item)
    if names:
        return names
    if st is not None:
        player = getattr(st, "player", None)
        if type(player) is str and player:
            return [player]
    return ["player"]


def _annotate(throws: list[dict[str, object]], players: list[str]) -> None:
    for row in throws:
        raw = row.get("context")
        ctx: dict[str, object] = {}
        if type(raw) is dict:
            for key, item in raw.items():
                if type(key) is str:
                    ctx[key] = item
        row["context"] = ctx
        if "thrower" in ctx:
            continue
        rid = row.get("run_id")
        if type(rid) is not str:
            continue
        matched = _P_SUFFIX.search(rid)
        if matched is None:
            continue
        index = int(matched.group(1))
        if 0 <= index < len(players):
            ctx["thrower"] = players[index]


def _seats_live(ctx: object, st: object, names: list[str]) -> list[object]:
    """Who signs for each seat. A player whose games stay on this board is a seat without a name."""
    from trainer.send_consent import stays_here
    seats: list[object] = []
    for name in names:
        if stays_here(ctx, st, name):
            seats.append(None)
            continue
        evt = _live_pass(ctx, name)
        if evt is None:
            evt = _resident_from_identity(ctx, name)
        seats.append(evt)
    return seats


def _live_pass(ctx: object, name: str) -> dict[str, object] | None:
    upload = getattr(ctx, "upload_identity", None)
    if not callable(upload):
        return None
    try:
        ident = upload(name)
    except Exception:
        return None
    if type(ident) is not dict:
        return None
    return _object_dict(ident.get("player_pass"))


def _resident_from_identity(ctx: object, name: str) -> dict[str, object] | None:
    play = getattr(ctx, "play_identity", None)
    if not callable(play):
        return None
    try:
        rec = play(name)
    except Exception:
        return None
    if type(rec) is not dict:
        return None
    return _resident_event(ctx, rec.get("npub"))


def _seats_recorded(ctx: object, names: list[str],
                    config: dict[str, object], started: float | None = None) -> list[object]:
    from trainer.send_consent import stays
    raw = _recorded_ids(ctx, config)
    seats: list[object] = []
    for name in names:
        if stays(ctx, config, names, name, started):
            seats.append(None)
            continue
        rec = _record_for(raw, name)
        seats.append(_pass_for_record(ctx, rec) if rec is not None else None)
    return seats


def _recorded_ids(ctx: object, config: dict[str, object]) -> dict[str, object]:
    reader = getattr(ctx, "play_ids_from_config", None)
    if not callable(reader):
        return {}
    try:
        got = reader(config)
    except Exception:
        return {}
    return _object_dict(got) or {}


def _record_for(ids: dict[str, object], name: str) -> dict[str, object] | None:
    direct = _object_dict(ids.get(name))
    if direct is not None:
        return direct
    folded = name.strip().lower()
    for key, value in ids.items():
        if key.lower() == folded:
            return _object_dict(value)
    return None


def _pass_for_record(ctx: object, rec: dict[str, object]) -> dict[str, object] | None:
    grant = rec.get("grant_id")
    guests = getattr(ctx, "guests", None)
    if type(grant) is str and grant and guests is not None:
        event = getattr(guests, "event", None)
        if callable(event):
            try:
                got = event(grant)
            except Exception:
                got = None
            parsed = _object_dict(got)
            if parsed is not None:
                return parsed
    return _resident_event(ctx, rec.get("npub"))


def _resident_event(ctx: object, npub: object) -> dict[str, object] | None:
    if type(npub) is not str or not npub.startswith("npub1"):
        return None
    out = getattr(ctx, "out_dir", None)
    if type(out) is not str or out == "":
        return None
    path = os.path.join(out, "residents", board_residents.resident_name(npub))
    try:
        with open(path, encoding="utf-8") as handle:
            stored = _object_dict(json.loads(handle.read()))
    except (OSError, ValueError):
        return None
    if stored is None:
        return None
    return _object_dict(stored.get("event"))


def _family_ids(stats: StatsStore, gid: str) -> list[str]:
    ids = [row.run_id for row in _game_rows(stats)
           if _base(row.run_id) == gid and not row.run_id.endswith("-bull")]
    return ids or [gid]


def _game_rows(stats: StatsStore) -> list[_Row]:
    reader = getattr(stats, "games", None)
    if not callable(reader):
        return []
    try:
        raw = reader(include_untracked=True)
    except TypeError:
        raw = reader()
    except Exception:
        return []
    if type(raw) is not list:
        return []
    out: list[_Row] = []
    for item in raw:
        parsed = _object_dict(item)
        if parsed is None:
            continue
        rid = parsed.get("run_id")
        if type(rid) is not str or rid == "":
            continue
        mode = parsed.get("mode")
        status = parsed.get("status")
        player = parsed.get("player")
        source = parsed.get("source_event_id")
        out.append(_Row(
            rid,
            mode if type(mode) is str else "",
            _object_dict(parsed.get("config")) or {},
            player if type(player) is str else "",
            status if type(status) is str else "",
            _as_epoch(parsed.get("started_ts")),
            _as_epoch(parsed.get("ended_ts")),
            source if type(source) is str and source else None,
        ))
    return out


def _newest_first(rows: list[_Row]) -> list[list[_Row]]:
    groups: dict[str, list[_Row]] = {}
    order: list[str] = []
    for row in rows:
        gid = _base(row.run_id)
        if gid is None:
            continue
        if gid not in groups:
            groups[gid] = []
            order.append(gid)
        groups[gid].append(row)
    families = [groups[gid] for gid in order]
    families.sort(key=_family_started, reverse=True)
    return families


def _family_started(family: list[_Row]) -> int:
    stamps = [row.started for row in family if row.started is not None]
    return max(stamps) if stamps else 0


def _wanted(run_ids: list[str]) -> set[str]:
    out: set[str] = set()
    for rid in run_ids:
        if type(rid) is not str or rid == "":
            continue
        gid = _base(rid)
        if gid is not None:
            out.add(gid)
    return out


def _config_row(family: list[_Row], gid: str) -> _Row:
    for row in family:
        if row.run_id == gid:
            return row
    return family[0]


def _earliest(family: list[_Row]) -> int | None:
    stamps = [row.started for row in family if row.started is not None]
    return min(stamps) if stamps else None


def _latest_end(family: list[_Row], played: int) -> int:
    stamps = [row.ended for row in family if row.ended is not None and row.ended >= played]
    if stamps:
        return max(stamps)
    now = int(time.time())
    return now if now >= played else played


def _copy_throws(rows: object) -> list[dict[str, object]]:
    if type(rows) is not list:
        return []
    out: list[dict[str, object]] = []
    for item in rows:
        parsed = _object_dict(item)
        if parsed is None:
            continue
        ctx = _object_dict(parsed.get("context"))
        if ctx is not None:
            parsed["context"] = ctx
        out.append(parsed)
    return out


def _live_throws(throws: list[dict[str, object]]) -> bool:
    return any(not row.get("voided") for row in throws)


def _metric(game: object) -> float:
    got = getattr(game, "metric", None)
    if type(got) is bool:
        return 0.0
    if type(got) is int or type(got) is float:
        return float(got)
    return 0.0


def _kind(game: object) -> str:
    got = getattr(game, "metric_kind", None)
    if type(got) is str and got:
        return got
    return "higher_better"


def _state(game: object) -> dict[str, object]:
    fn = getattr(game, "state", None)
    if not callable(fn):
        return {}
    return _object_dict(fn()) or {}


def _as_epoch(value: object) -> int | None:
    if type(value) is bool:
        return None
    if type(value) is int:
        return value
    if type(value) is float:
        return int(value)
    return None


def _content_body(value: object) -> dict[str, object] | None:
    """The result content. Signed events store it as a canonical JSON string."""
    raw = value
    if type(raw) is str:
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    return _object_dict(raw)


def _object_dict(value: object) -> dict[str, object] | None:
    if type(value) is not dict:
        return None
    out: dict[str, object] = {}
    for key, item in value.items():
        if type(key) is not str:
            return None
        out[key] = item
    return out
