"""Who a signed result may show, per seat.

The signed event names every seat. A score row is posted only for some of them,
so the lists central builds need this map as well. Keys are the seat index in
the event's ``pl`` list. Every seat is named. ``seen`` is on every seat.
``noglobal`` and each ``group:`` hash are the same marks that seat's score row
would carry. ``stats_off`` is that seat's Stats switch for this game.

A seat may be shown only where every one of its darts may be shown. Each stored dart
carries what was allowed when it was thrown, so a switch, a name or a group that
changed before the signature cannot widen a result.
"""
from __future__ import annotations

import json

SCOPE_CAP = "result_scope"
SCOPE_TRIES = 5
MAX_TAGS = 60
RESTRICTIVE = ("stats_off", "noglobal")
_UNREADABLE = ["seen", "noglobal"]


def seat_row_marks(ctx: object, player: object) -> tuple[bool, object, list[str]]:
    """``noglobal``, the play-time npub, and the group hashes of this seat's score row.

    The same sources ``post_board`` uses: the play-time identity, the player's
    answer about Global, the pass mark, and the seat's groups.
    """
    from trainer import send_consent
    from trainer.m13_send import off_global
    upload = getattr(ctx, "upload_identity", None)
    if not callable(upload):
        raise RuntimeError("upload_identity")
    who = upload(player)
    if type(who) is not dict:
        raise RuntimeError("upload_identity")
    raw = who.get("player_npub")
    npub = raw if type(raw) is str else ""
    roster_off = not send_consent.on_global(ctx, player)
    on_pass = False
    ask_pass = getattr(ctx, "played_on_a_pass", None)
    if callable(ask_pass):
        on_pass = ask_pass(player) is True
    marked = off_global(ctx, player, npub=npub, roster_off=roster_off, on_pass=on_pass)
    groups: list[str] = []
    dart = getattr(ctx, "dart_groups", None)
    if callable(dart):
        found = dart(player, raw)
        if type(found) is list:
            for item in found:
                if type(item) is str and item and item not in groups:
                    groups.append(item)
    else:
        seat = getattr(ctx, "seat_groups", None)
        if callable(seat):
            found = seat(player, raw)
            if type(found) is list:
                for item in found:
                    hashed = item.get("hash") if type(item) is dict else None
                    if type(hashed) is str and hashed and hashed not in groups:
                        groups.append(hashed)
    return marked is True, raw, groups


class SeatDarts:
    """What one seat's stored darts allow."""

    def __init__(self) -> None:
        self.thrown = False
        self.off_global = False
        self.groups: list[str] = []     # the groups every dart of the seat names

    def add(self, context: object) -> None:
        ctx = context if type(context) is dict else {}
        if ctx.get("noglobal"):
            self.off_global = True
        named = ctx.get("groups")
        found = [item for item in named if type(item) is str and item] if type(named) is list else []
        self.groups = [item for item in (self.groups if self.thrown else found) if item in found]
        self.thrown = True


def seat_darts(game: object, throws: object, seats: int) -> list[SeatDarts]:
    """The stored darts per seat, seated as the signed event seats them."""
    from trainer.result_event import seat_of
    out = [SeatDarts() for _ in range(seats)]
    for item in throws if type(throws) is list else []:
        if type(item) is not dict or item.get("voided"):
            continue
        row = {str(key): value for key, value in item.items()}
        index = seat_of(game, row, seats)
        if index < seats:
            out[index].add(row.get("context"))
    return out


def _stats_off(config: object, names: list[str], name: str) -> bool:
    """Stats off for this seat. Teams store the flags in wire order; the event uses throw order."""
    from trainer.games.teams import align_stats_off
    from trainer.pipeline.score import seat_stats_off, stats_off_list
    cfg = config if type(config) is dict else {}
    off = stats_off_list(cfg)
    if not any(off):
        return False
    wire = cfg.get("players")
    if cfg.get("teams") and type(wire) is list and names:
        remapped = align_stats_off(wire, names, off)
        off = list(remapped) if remapped is not None else []
    elif (not cfg.get("teams") and type(wire) is list and wire
          and [item for item in wire if type(item) is str] != names):
        by_name: dict[str, bool] = {}
        for index, item in enumerate(wire):
            if type(item) is str:
                by_name[item.strip().lower()] = bool(index < len(off) and off[index])
        off = [by_name.get(item.strip().lower(), True) for item in names]
    return seat_stats_off({**cfg, "stats_off": off}, names, name) is True


def _stays(ctx: object, name: str, config: object, names: list[str]) -> bool:
    """This seat has no name in the event: the player's games stay on this board."""
    from trainer.send_consent import stays
    board = ctx._ctx if isinstance(ctx, PlayView) else ctx
    return stays(board, config, names, name, getattr(getattr(ctx, "st", None), "game_started_ts", None))


def _seat_tags(ctx: object, name: str, config: object, names: list[str],
               darts: SeatDarts | None, stored: bool) -> list[str]:
    if _stays(ctx, name, config, names):
        return ["seen", "stats_off", "noglobal"]
    marked, _raw, groups = seat_row_marks(ctx, name)
    if darts is not None and darts.off_global:
        marked = True
    if stored:
        marked = marked or darts is None or not darts.thrown
        groups = darts.groups if darts is not None else []
    elif darts is not None and darts.thrown:
        groups = [hashed for hashed in groups if hashed in darts.groups]
    tags = ["seen"]
    if _stats_off(config, names, name):
        tags.append("stats_off")
    if marked:
        tags.append("noglobal")
    for hashed in groups:
        tag = "group:%s" % hashed
        if tag not in tags:
            tags.append(tag)
    if len(tags) > MAX_TAGS:
        tags = tags[:MAX_TAGS]
    return tags


def run_scope(ctx: object, names: object, config: object, darts: list[SeatDarts] | None = None,
              *, stored: bool = False) -> dict[str, object] | None:
    """The scope of one run, or None when the whole computation cannot be done.

    One seat that cannot be read is ``seen`` and ``noglobal``. The seat order is
    the order of ``names``, which is the signed event's seat order. A group counts only
    when every dart of the seat names it. A ``stored`` run is no longer the board's live
    game: its groups come from its darts alone, and a seat without a dart is off Global.
    """
    if type(names) is not list or not names:
        return None
    ordered: list[str] = []
    for item in names:
        ordered.append(item if type(item) is str else "")
    seats: dict[str, list[str]] = {}
    try:
        for index, name in enumerate(ordered):
            key = str(index)
            if name == "":
                seats[key] = list(_UNREADABLE)
                continue
            try:
                seats[key] = _seat_tags(ctx, name, config, ordered,
                                        darts[index] if darts is not None else None, stored)
            except Exception:
                seats[key] = list(_UNREADABLE)
    except Exception:
        return None
    return {"seats": seats}


class PlayView:
    """Play-time identity and clock of one stored run, without the live session."""

    def __init__(self, ctx: object, ids: dict[str, object], started: object,
                 reliable: bool, run_id: str) -> None:
        self._ctx = ctx
        self._ids = ids
        self.out_dir = getattr(ctx, "out_dir", None)
        self.roster = getattr(ctx, "roster", None)
        self.guests = getattr(ctx, "guests", None)
        self.submitter = getattr(ctx, "submitter", None)
        self.identity = getattr(ctx, "identity", None)
        self.rig_id = getattr(ctx, "rig_id", None)
        stamp = started if type(started) is int or type(started) is float else None
        self.st = _Stamp(run_id, stamp, reliable)

    def play_identity(self, name: object) -> dict[str, object] | None:
        norm = _norm(self._ctx, name)
        rec = self._ids.get(norm)
        if type(rec) is not dict:
            folded = norm.lower()
            for key, value in self._ids.items():
                if type(key) is str and key.lower() == folded and type(value) is dict:
                    rec = value
                    break
        if type(rec) is not dict:
            return None
        out: dict[str, object] = {}
        for key, item in rec.items():
            if type(key) is str:
                out[key] = item
        return out

    def upload_identity(self, name: object) -> dict[str, object]:
        rec = self.play_identity(name)
        if not rec:
            return {"player_npub": ""}
        npub = rec.get("npub")
        out: dict[str, object] = {
            "player_npub": npub if type(npub) is str else "",
            "player": rec.get("name") or name,
        }
        if rec.get("name_ts") is not None:
            out["name_ts"] = rec["name_ts"]
        grant = rec.get("grant_id")
        guests = self.guests
        event = getattr(guests, "event", None) if guests is not None else None
        if type(grant) is str and grant and callable(event):
            try:
                evt = event(grant)
            except Exception:
                evt = None
            if type(evt) is dict:
                out["player_pass"] = evt
        return out

    def played_on_a_pass(self, name: object) -> bool:
        rec = self.play_identity(name)
        return bool(rec and rec.get("grant_id"))


class _Stamp:
    def __init__(self, run_id: str, started: float | None, reliable: bool) -> None:
        self.run_id = run_id
        self.clock_synced_run = run_id if reliable else ""
        self.clock_synced_at_start = reliable
        self.game_started_ts = started if started is not None else 0.0
        self.play_ids = None


def _norm(ctx: object, name: object) -> str:
    ident = getattr(ctx, "identity", None)
    normal = getattr(ident, "normalize_player", None) if ident is not None else None
    if callable(normal):
        try:
            got = normal(name)
        except Exception:
            got = None
        if type(got) is str:
            return got
    return str(name or "").strip().lower()


def recorded_ids(ctx: object, config: object) -> dict[str, object]:
    reader = getattr(ctx, "play_ids_from_config", None)
    if not callable(reader):
        return {}
    try:
        got = reader(config if type(config) is dict else {})
    except Exception:
        return {}
    if type(got) is not dict:
        return {}
    out: dict[str, object] = {}
    for key, value in got.items():
        if type(key) is str and type(value) is dict:
            out[key] = value
    return out


def _last_throw(throws: object) -> int:
    ids = [row.get("id") for row in throws if type(row) is dict] if type(throws) is list else []
    return max((item for item in ids if type(item) is int), default=0)


def _tighter(held: dict[str, object], now: dict[str, object]) -> dict[str, object]:
    """``held`` plus every restriction ``now`` adds. No restriction is taken away."""
    old, new = held.get("seats"), now.get("seats")
    if type(old) is not dict or type(new) is not dict:
        return held
    seats = {}
    for key, tags in old.items():
        asked = _tags(new.get(key))
        kept = [tag for tag in _tags(tags) if tag in asked or not tag.startswith("group:")]
        seats[key] = kept + [tag for tag in RESTRICTIVE if tag in asked and tag not in kept]
    return {"seats": seats}


def _tags(value: object) -> list[str]:
    return [tag for tag in value if type(tag) is str] if type(value) is list else []


def keep_scope(ctx: object, stats: object, gid: str, names: object, config: object,
               *, view: object | None = None, game: object = None, throws: object = None) -> None:
    """Store the scope of ``gid``. Never raises.

    A stored scope stays as it is: a switch turned off after the game is for later games.
    A game that was reopened and played on has newer darts, and only then can it be restricted
    further.
    """
    try:
        if type(gid) is not str or gid == "" or type(names) is not list:
            return
        held = getattr(stats, "result_scope", None)
        put = getattr(stats, "put_result_scope", None)
        covered = getattr(stats, "scope_last_throw", None)
        replace = getattr(stats, "replace_result_scope", None)
        if not callable(held) or not callable(put) or not callable(covered) or not callable(replace):
            return
        before = held(gid)
        last = _last_throw(throws)
        if type(before) is dict and last <= covered(gid):
            return
        darts = seat_darts(game, throws, len(names)) if throws is not None else None
        scope = run_scope(view if view is not None else ctx, names, config, darts,
                          stored=view is not None)
        if scope is None:
            return
        if type(before) is dict:
            replace(gid, _tighter(before, scope), last)
        else:
            put(gid, scope, last)
    except Exception:
        return


def stored_scope(stats: object, run_id: object) -> dict[str, object] | None:
    from trainer.m13_send import base_gid
    gid = base_gid(run_id)
    if gid is None or stats is None:
        return None
    ask = getattr(stats, "result_scope", None)
    if not callable(ask):
        return None
    try:
        got = ask(gid)
    except Exception:
        return None
    return got if type(got) is dict else None


def scope_body(scope: object) -> dict[str, object] | None:
    """The field as central accepts it, or None when the stored value is not that shape."""
    if type(scope) is not dict:
        return None
    seats = scope.get("seats")
    if type(seats) is not dict or not seats:
        return None
    out: dict[str, list[str]] = {}
    for key, tags in seats.items():
        if type(key) is not str or type(tags) is not list:
            return None
        clean: list[str] = []
        for tag in tags:
            if type(tag) is not str:
                return None
            clean.append(tag)
        out[key] = clean
    return {"seats": out}


def attach_scope(body: dict[str, object], stats: object, run_id: object) -> dict[str, object]:
    """Add ``result_scope`` when this run stored one. The body is otherwise unchanged."""
    scope = scope_body(stored_scope(stats, run_id))
    if scope is None:
        return body
    return {**body, "result_scope": scope}


def scope_answer(resp: object) -> str | None:
    if type(resp) is not dict:
        return None
    got = resp.get("scope")
    return got if type(got) is str else None


def dumps_scope(scope: dict[str, object]) -> str:
    return json.dumps(scope, separators=(",", ":"), sort_keys=True)


def loads_scope(raw: object) -> dict[str, object] | None:
    if type(raw) is not str or raw == "":
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    return scope_body(parsed)
