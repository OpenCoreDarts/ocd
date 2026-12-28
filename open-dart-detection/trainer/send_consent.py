"""A player's games leave this board only after that player said yes on it.

The board asks once per player: when a name is added, or before the first game under a name nobody
asked about yet. The answer sits on the player's row in players.json with its time and the version
of the question, and it belongs to the Player ID that gave it: a name that later belongs to someone
else is asked again.

No answer counts as no. Then nothing about that player's games is sent: no darts, no pictures, no
scores, no name, no Player ID. The games, stats and the board's own lists work the same.

Not asked:

* a board with no stats server set: nothing leaves it;
* a seat without a name ("Player 1", "player"): there is nobody to ask;
* a player whose phone pass lets this board record their games: they said yes on the phone.

A yes counts from the next game, so a game never leaves the board half. A no counts at once.

The lists everyone can see are a second question: the Global board and the ranking of ranked
matches show a name and scores to people the player never met. The board asks it after a yes to
sending. Until a yes the player's scores are sent marked, the server leaves them off its Global
lists, and there is no ranked match for them. A phone pass answers only the first question.
"""
from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterable, Iterator
from typing import Any
from urllib.parse import urlsplit

from trainer.guest import RESERVED
from trainer.identity import normalize_player
from trainer.roster import last_no

# The version of the question the player answered (stored with the answer).
WORDING = 1
GLOBAL_WORDING = 1    # the same for the question about Global

NAME_MIN = 3          # the players list keeps no shorter name

# Per-seat flags in a game's config: this seat's games stay on the board. Written at the start,
# kept with the game's own row, never sent.
SEATS_KEY = "local_only"
# The same for the Global board: this seat's scores and darts stay off it.
GLOBAL_KEY = "not_on_global"
KEYS = (SEATS_KEY, GLOBAL_KEY)

_SEAT_RE = re.compile(r"(player|p)\s*\d+")
_NPUB_RE = re.compile(r"npub1[02-9ac-hj-np-z]{58}")
_KEY_RE = re.compile(r"\bp_[0-9a-f]{16}\b")          # trainer.identity.central_key: made from a Player ID

# Log fields whose values are the board's own words. A player called "Miss" does not change them.
_OWN_WORDS = frozenset({"ring", "source", "mode", "type", "ev", "event", "reason", "where", "why"})
_NAME_FIELDS = frozenset({"player", "players", "name", "names", "was", "winner", "loser", "skipped",
                          "next", "by", "thrower", "display", "entrants", "teams", "old_names",
                          "admin", "approver"})
HIDDEN_NAME = "a player"
HIDDEN_ID = "a Player ID"


def names_a_person(name: object) -> bool:
    """False for an empty name and for a seat's own label ("Player 1", "player")."""
    n = normalize_player(name) if isinstance(name, str) else ""
    return bool(n) and n not in RESERVED and _SEAT_RE.fullmatch(n) is None


def is_seat(name: object) -> bool:
    """A seat's own label ("Player 1", "player") where a player's name would stand."""
    return isinstance(name, str) and bool(name.strip()) and not names_a_person(name)


def has_server(ctx: Any) -> bool:
    """A stats server is set. Without one nothing is sent and nobody is asked."""
    sub = getattr(ctx, "submitter", None)
    return sub is not None and getattr(sub, "configured", True) is not False


def host(ctx: Any) -> str:
    """The stats server's host name, for the question. "" when it is not known."""
    return host_of(getattr(getattr(getattr(ctx, "submitter", None), "client", None), "base", None))


def for_this_server(ctx: Any, rec: dict) -> bool:
    """A yes is for the server the question named: on another one the player is asked again. A no
    is a no everywhere."""
    return rec.get("ok") is not True or not rec.get("to") or rec["to"] == host(ctx)


def host_of(base: object) -> str:
    try:
        return urlsplit(base).hostname or "" if isinstance(base, str) else ""
    except ValueError:
        return ""


def terms(ctx: Any) -> dict:
    """What the question has to say: {"sending": where the games go, and whether dart photos go with
    them now}. {} on a board without a server, which has nothing to ask."""
    if not has_server(ctx):
        return {}
    from trainer.photo_pref import photos_leave
    return {"sending": {"host": host(ctx), "photos": photos_leave(ctx)}}


def _npub(ctx: Any, name: str) -> str | None:
    """Whose name this is now: the Player ID it is bound to, else the key file or live pass."""
    for ask in ("bound_npub", "player_npub"):
        fn = getattr(ctx, ask, None)
        got = fn(name) if callable(fn) else None
        if isinstance(got, str) and got:
            return got
    return None


def _said(ctx: Any, name: str) -> tuple[bool, float] | None:
    """The answer given on this board and when, or None when this player was not asked here."""
    roster = getattr(ctx, "roster", None)
    rec = roster.sharing(name) if roster is not None and hasattr(roster, "sharing") else None
    if not isinstance(rec, dict) or type(rec.get("ok")) is not bool:
        return None
    if (rec.get("npub") or None) != _npub(ctx, name) or not for_this_server(ctx, rec):
        return None
    return rec["ok"], _time_of(rec)


def _time_of(rec: dict) -> float:
    ts = rec.get("ts")
    return float(ts) if isinstance(ts, (int, float)) else 0.0


def _phone(ctx: Any, name: str, started_ts: float | None = None) -> float | None:
    """When this player's live phone pass was signed, if it lets this board's key record their
    games; else None. `started_ts` (the running game's start) keeps a pass that ended during it."""
    guest, member = getattr(ctx, "_live_guest", None), getattr(ctx, "_live_member", None)
    if not callable(guest) or not callable(member) or getattr(ctx, "guests", None) is None:
        return None
    entry = guest(name, None, started_ts) or member(name, None, started_ts)
    return _records(ctx, entry) if entry is not None else None


def _records(ctx: Any, entry: Any) -> float | None:
    """When this pass was signed, if it lets this board's key record the player's games. Never later
    than the board took it: a phone's clock can be ahead."""
    from trainer.m13_send import board_pubkey
    from trainer.ocd_verify import RulesError, consent_of
    key = board_pubkey(ctx)
    if key is None:
        return None
    evt = ctx.guests.event(entry.grant_id)
    try:
        if not isinstance(evt, dict) or consent_of(evt.get("content")) != key:
            return None
    except RulesError:
        return None
    made = evt.get("created_at")
    return min(float(made), entry.confirmed_ts) if isinstance(made, (int, float)) else 0.0


def answer(ctx: Any, name: str, started_ts: float | None = None) -> bool | None:
    """Yes, no, or None when nobody asked this player. The board and a phone pass both count, and
    the newer of the two decides."""
    said, phone = _said(ctx, name), _phone(ctx, name, started_ts)
    if said is None:
        return True if phone is not None else None
    if phone is not None and phone > said[1]:
        return True
    return said[0]


def had_said_yes(ctx: Any, name: object, ts: float) -> bool:
    """This player says yes, and had already said it at that time."""
    if not has_server(ctx) or not isinstance(name, str) or not name.strip():
        return True
    said, phone = _said(ctx, name), _phone(ctx, name)
    given = [t for t in (said[1] if said and said[0] else None, phone) if t is not None]
    return may_send(ctx, name) and bool(given) and min(given) <= ts


def may_send(ctx: Any, name: object, started_ts: float | None = None) -> bool:
    """May this player's games leave the board? Anything but a yes is a no, and nobody can say yes for
    a seat without a name ("Player 1"). A dart with no player at all is stays()'s question."""
    if not has_server(ctx) or not isinstance(name, str) or not name.strip():
        return True
    return answer(ctx, name, started_ts) is True


def _names_here(ctx: Any) -> set[str]:
    """Every name this board knows a player by: its lists, hidden rows too, and the names a Player ID
    had here before or that were taken from one."""
    roster, bindings = getattr(ctx, "roster", None), getattr(ctx, "bindings", None)
    rows = roster.every_row() if roster is not None and hasattr(roster, "every_row") else []
    names = {n for r in rows for n in (r.get("name"), r.get("display")) if isinstance(n, str)}
    if bindings is not None:
        names |= set(bindings.npubs())
        names |= {n for r in bindings.retired() for n in (r.get("name"), r.get("display")) if isinstance(n, str)}
    return names


def lives_here(ctx: Any, name: object) -> bool:
    """A player of this board, with a name from before too, and not a name from the server's lists. A
    name too short for the players list is one when it has games here."""
    if not isinstance(name, str):
        return False
    key, stats = normalize_player(name), getattr(ctx, "stats", None)
    known = _names_here(ctx) if len(key) >= NAME_MIN else stats.player_names() if stats is not None else ()
    return key in {normalize_player(n) for n in known}


def _current(ctx: Any, name: str) -> str:
    """The name this player has now: after a rename, waiting messages still say the old one."""
    bindings = getattr(ctx, "bindings", None)
    return bindings.canonical(name) if bindings is not None else name


def said_no(ctx: Any, who: object, since: float | None = None) -> bool:
    """This player answered no to sending: by name, by a name from before, or by Player ID. Not the
    opposite of may_send(): a player nobody asked, or who was taken off the list, did not say no.
    `since` (for a Player ID) is the start of a game already played: a no given after it holds for it even
    when a yes followed, and a yes given after it does not cover it, unless their pass already did."""
    if not isinstance(who, str) or not has_server(ctx):
        return False
    if who.startswith("npub1"):
        rec = getattr(ctx, "roster", None) and ctx.roster.sharing_of(who)
        if not rec:
            return False
        if since is not None:
            no = last_no(rec)
            if no is not None and no > since:
                return True
            if rec.get("ok") and _time_of(rec) > since and ("no" not in rec or not _on_a_pass(ctx, who, since)):
                return True
        return rec.get("ok") is False and not _phone_came_later(ctx, who, _time_of(rec))
    if not names_a_person(who):
        return False
    name = _current(ctx, who)
    npub = _npub(ctx, name)
    if since is not None and npub:
        return said_no(ctx, npub, since)
    said = _said(ctx, name)
    return said is not None and not said[0] and not _phone_came_later(ctx, npub, said[1])


def _phone_came_later(ctx: Any, npub: str | None, ts: float) -> bool:
    """This player said yes with a phone pass after that time. A pass that has ended counts too: the
    games played under it still go."""
    return any(given > ts for given, _ in _passes(ctx, npub))


def _on_a_pass(ctx: Any, npub: str, at: float) -> bool:
    """A phone pass that lets this board record their games covered this player at that time. It counts
    from when the board took it: a phone's clock can be behind."""
    return any(entry.confirmed_ts <= at and all(end is None or end > at for end in (entry.ended_ts, entry.exp))
               for _, entry in _passes(ctx, npub))


def _passes(ctx: Any, npub: str | None) -> list[tuple[float, Any]]:
    """This player's phone passes that let this board record their games, ended ones too, each with the
    time it was given. A pass that is set aside was never one for this board."""
    guests = getattr(ctx, "guests", None)
    if guests is None or not hasattr(guests, "passes_of"):
        return []
    signed = ((_records(ctx, entry), entry) for entry in guests.passes_of(npub) if entry.aside is None)
    return [(given, entry) for given, entry in signed if given is not None]


def said_no_global(ctx: Any, who: object) -> bool:
    """The same for the Global board."""
    return (isinstance(who, str) and has_server(ctx) and names_a_person(who)
            and global_answer(ctx, _current(ctx, who)) is False)


def still_sends(ctx: Any, name: str) -> bool:
    """A name nobody can play with now (its Player ID was removed, a guest's pass ended), whose
    waiting games go to the server until its player says no."""
    if not has_server(ctx) or not names_a_person(name):
        return False
    said = answer(ctx, name)
    if said is not None:
        return said
    guests = getattr(ctx, "guests", None)
    entry = guests.last_of(name) if guests is not None and hasattr(guests, "last_of") else None
    if entry is not None and _records(ctx, entry) is not None:
        return True
    # taken off the list, and the answer with it: what waits was queued after a yes
    return normalize_player(name) in {normalize_player(n) for n in _waiting(ctx)}


def _waiting(ctx: Any) -> dict[str, str]:
    """The players of this board whose games wait to be sent: the name they have now, and how to show
    it. A match without a Player ID counts for the player of that name here."""
    ask = getattr(getattr(ctx, "submitter", None), "waiting_names", None)
    out: dict[str, str] = {}
    for typed, npub in (ask() if callable(ask) else ()):
        name = _current(ctx, typed)
        if npub is None or npub == _npub(ctx, name) or (not npub and lives_here(ctx, name)):
            out.setdefault(name, typed if normalize_player(typed) == normalize_player(name) else name)
    return out


def left_but_sending(ctx: Any, listed: Iterable[str]) -> list[str]:
    """The players who are not on the list while games of theirs wait to be sent: no row leads to their
    no any more, so the list offers it by itself."""
    if not has_server(ctx):
        return []
    seen = {normalize_player(n) for n in listed}
    return [shown for name, shown in _waiting(ctx).items()
            if names_a_person(name) and normalize_player(name) not in seen and not said_no(ctx, name)]


def needs_answer(ctx: Any, name: object) -> bool:
    """The board has to ask this player before their next game. A name too short for the players
    list has no place for an answer: it is not asked, and its games stay here."""
    if not has_server(ctx) or not isinstance(name, str) or not names_a_person(name):
        return False
    return len(normalize_player(name)) >= NAME_MIN and answer(ctx, name) is None


def unanswered(ctx: Any, names: Iterable[object]) -> list[str]:
    """The names to ask before a game with them starts, each once, in seat order."""
    out: dict[str, str] = {}
    for n in names:
        if isinstance(n, str) and needs_answer(ctx, n):
            out.setdefault(normalize_player(n), n.strip())
    return list(out.values())


# --- Global and the ranking -----------------------------------------------------------------------

def global_answer(ctx: Any, name: str) -> bool | None:
    """What this player said about Global on this board, or None when they were not asked."""
    said = _said_global(ctx, name)
    return said[0] if said is not None else None


def _said_global(ctx: Any, name: str) -> tuple[bool, float] | None:
    """The same, and when it was said."""
    roster = getattr(ctx, "roster", None)
    rec = roster.global_answer(name) if roster is not None and hasattr(roster, "global_answer") else None
    if not isinstance(rec, dict) or type(rec.get("ok")) is not bool:
        return None
    if "npub" in rec and (rec["npub"] or None) != _npub(ctx, name) or not for_this_server(ctx, rec):
        return None
    return rec["ok"], _time_of(rec)


def on_global(ctx: Any, name: object) -> bool:
    """May this player's name and scores be on the lists everyone sees? Anything but a yes is a no."""
    return isinstance(name, str) and names_a_person(name) and global_answer(ctx, name) is True


def _pass_stays_off(ctx: Any, name: str) -> bool:
    """A player on a phone pass that can not reach Global, whatever they would say: it does not let
    this board record their games, or the server does not take games played on a pass."""
    from trainer.m13_send import _on_pass, delegation_on
    return _on_pass(ctx, name) and (_phone(ctx, name) is None
                                    or not delegation_on(getattr(ctx, "submitter", None)))


def global_state(ctx: Any, name: object) -> str | None:
    """For the screens: "yes", "no", "ask", "pass" (their phone pass can not reach Global), None
    where there is no Global: a board without a server, a seat without a name or a Player ID."""
    if state(ctx, name) is None or not isinstance(name, str) or _npub(ctx, name) is None:
        return None
    if _pass_stays_off(ctx, name):
        return "pass"
    return {True: "yes", False: "no", None: "ask"}[global_answer(ctx, name)]


def may_rank(ctx: Any, name: object) -> bool:
    """A ranked match puts name and rating on a list everyone sees: it needs the same yes. A match
    whose result never leaves the board (no server, a pass that can not reach Global) does not."""
    return global_state(ctx, name) not in ("no", "ask")


def global_unanswered(ctx: Any, names: Iterable[object]) -> list[str]:
    """The names to ask about Global before a game with them starts: only players who said yes to
    sending, each once, in seat order."""
    out: dict[str, str] = {}
    for n in names:
        if (isinstance(n, str) and len(normalize_player(n)) >= NAME_MIN and may_send(ctx, n)
                and global_state(ctx, n) == "ask"):
            out.setdefault(normalize_player(n), n.strip())
    return list(out.values())


def record_global(ctx: Any, name: str, yes: bool, now: float | None = None) -> bool:
    """Store a player's answer about Global. False for a name the board can not keep."""
    now = time.time() if now is None else now
    if not names_a_person(name) or not ctx.roster.set_global(
            name, yes, npub=_npub(ctx, name), wording=GLOBAL_WORDING,
            ts=_since(_said_global(ctx, name), ctx.roster.global_answer(name), yes, GLOBAL_WORDING, now),
            to=host(ctx)):
        return False
    ctx.elog("global_answer", player=normalize_player(name), yes=bool(yes), wording=GLOBAL_WORDING)
    keep = getattr(getattr(ctx, "submitter", None), "keep_off_global", None)
    if not yes:
        _keep_this_game(ctx, _all_names(ctx, name), GLOBAL_KEY)
        if callable(keep):
            keep(normalize_player(name), _npub(ctx, name), _all_names(ctx, name))
    return True


def _since(said: tuple[bool, float] | None, rec: dict | None, yes: bool, wording: int, now: float) -> float:
    """When this answer was given. The same yes to the same words again is the first one: the game
    that runs since then does not become one from before it."""
    if yes and said is not None and said[0] and (rec or {}).get("v") == wording:
        return min(said[1], now)
    return now


# --- a start that has to ask ----------------------------------------------------------------------

class NeedsAnswer(Exception):
    """A start on a screen that can ask waits for these players. `body` is the refusal's body."""

    def __init__(self, body: dict) -> None:
        super().__init__(body["detail"])
        self.body = body


def ask_first(ctx: Any, names: Iterable[object]) -> None:
    """Raise NeedsAnswer when one of these players was never asked. `players` are asked about
    sending, `global` about the Global board."""
    names = list(names)
    sending, shown = unanswered(ctx, names), global_unanswered(ctx, names)
    if not sending and not shown:
        return
    detail = ("%s: may this board send your games?" % ", ".join(sending) if sending
              else "%s: may your scores be on the Global board?" % ", ".join(shown))
    raise NeedsAnswer({"detail": detail, "code": "needs_answer", "players": sending, "global": shown,
                       **terms(ctx)})


def state(ctx: Any, name: object) -> str | None:
    """For the screens: "yes", "no", "ask", None when nobody is asked."""
    if not has_server(ctx) or not isinstance(name, str) or not names_a_person(name):
        return None
    return {True: "yes", False: "no", None: "ask"}[answer(ctx, name)]


# --- one game ------------------------------------------------------------------------------------

def stamp(ctx: Any, config: dict | None, players: Iterable[object]) -> dict:
    """The game's config with the seats that stay on this board and the ones that stay off Global,
    as answered at its start."""
    cfg = {k: v for k, v in (config or {}).items() if k not in KEYS}
    if not has_server(ctx):
        return cfg
    seats = list(players)
    for key, stays_out in ((SEATS_KEY, [not may_send(ctx, p) for p in seats]),
                           (GLOBAL_KEY, [not on_global(ctx, p) for p in seats])):
        if any(stays_out):
            cfg[key] = stays_out
    return cfg


def stamp_again(ctx: Any, run_id: str, config: dict | None) -> dict:
    """stamp() for a match that is put on the board with a config of its own: an online match, a
    tournament match after a restart. What was fixed when it first came here holds, a no since then
    too, and a yes since then does not count for it."""
    st, stats = getattr(ctx, "st", None), getattr(ctx, "stats", None)
    cfg = dict(config or {})
    seats = list(cfg.get("players") or _players_of(st))
    out = stamp(ctx, cfg, seats)
    if not has_server(ctx):
        return out
    row = stats.game_row(run_id) if stats is not None else None
    before = [row["config"]] if row else []
    if getattr(st, "run_id", None) in (run_id, run_id + "-bull"):       # the bull-off opens the match
        before.append(getattr(st, "config", None) or {})
    for key, ask in ((SEATS_KEY, _said), (GLOBAL_KEY, _said_global)):
        flags = [_flagged(out, seats, key, p) or any(_flagged(old, seats, key, p) for old in before)
                 or (row is not None and isinstance(p, str) and _came_later(ask(ctx, p), row["started_ts"]))
                 for p in seats]
        if any(flags):
            out[key] = flags
    return out


def _flagged(config: dict, players: list, key: str, name: object) -> bool:
    """This player's seat has the mark `key` in a game's config."""
    raw = config.get(key)
    who = normalize_player(name) if isinstance(name, str) else ""
    return bool(who) and any(on and normalize_player(str(p)) == who for p, on in zip(
        config.get("players") or players, raw if isinstance(raw, list) else []))


def _came_later(said: tuple[bool, float] | None, started_ts: float | None) -> bool:
    """A yes given after the game had started."""
    return said is not None and said[0] and started_ts is not None and said[1] > started_ts


def _all_names(ctx: Any, name: str) -> list[str]:
    """This player's name and the ones they had before on this board."""
    bindings, npub = getattr(ctx, "bindings", None), _npub(ctx, name)
    return sorted({normalize_player(name), *(bindings.names_of(npub) if bindings is not None and npub else ())})


def _keep_this_game(ctx: Any, names: Iterable[str], key: str) -> None:
    """A no holds to the end of the running game: a yes after it counts from the next game on, like
    every yes. Written with the game's own row too, for a restart and for a late correction."""
    st = getattr(ctx, "st", None)
    cfg = getattr(st, "config", None)
    if not isinstance(cfg, dict):
        return
    seats = list(cfg.get("players") or _players_of(st))
    old = cfg.get(key)
    old = old if isinstance(old, list) and len(old) == len(seats) else [False] * len(seats)
    flags = [bool(on) or (isinstance(p, str) and normalize_player(p) in names) for p, on in zip(seats, old)]
    if flags == old:
        return
    cfg[key] = flags
    waiting = getattr(st, "pending_match", None)       # a bull-off runs: the match after it is this game too
    if isinstance(waiting, dict) and isinstance(waiting.get("config"), dict):
        waiting["config"][key] = flags
    run_id, stats = getattr(st, "run_id", None), getattr(ctx, "stats", None)
    if run_id and stats is not None:
        for rid in [run_id, *("%s-p%d" % (run_id, i) for i in range(len(seats)))]:
            stats.patch_config(rid, {key: flags})


def _players_of(st: Any) -> list:
    cfg = getattr(st, "config", None) or {}
    return list(cfg.get("players") or getattr(getattr(st, "game", None), "players", None)
                or [getattr(st, "player", None)])


def stays(ctx: Any, config: object, players: list, name: object,
          started_ts: float | None = None) -> bool:
    """This player's part of one game stays on the board: they had not said yes when it started, or
    they do not say yes now."""
    cfg = config if isinstance(config, dict) else {}
    if not isinstance(name, str) or not name.strip():
        # a dart nobody is named for could be anyone's: with one seat that stays, it stays too
        raw = cfg.get(SEATS_KEY)
        return any(raw) if isinstance(raw, list) else False
    if _flagged(cfg, players, SEATS_KEY, name) or not may_send(ctx, name, started_ts):
        return True
    return started_ts is not None and _phone(ctx, name, started_ts) is None and _came_later(_said(ctx, name), started_ts)


def stays_here(ctx: Any, st: Any, name: object) -> bool:
    """stays() for the game being played."""
    return stays(ctx, getattr(st, "config", None), _players_of(st), name,
                 getattr(st, "game_started_ts", None))


def off_global_here(ctx: Any, st: Any, name: object) -> bool:
    """This player's part of the game being played stays off the Global board: they had not said yes
    to it when the game started, or do not say yes now."""
    cfg = getattr(st, "config", None)
    if not on_global(ctx, name):
        return True
    return (_flagged(cfg if isinstance(cfg, dict) else {}, _players_of(st), GLOBAL_KEY, name)
            or _came_later(_said_global(ctx, str(name)), getattr(st, "game_started_ts", None)))


def mark_dart(ctx: Any, st: Any, meta: dict) -> dict:
    """A dart as it is sent: with the mark that keeps it off Global, also when its player said no
    after it was thrown."""
    context = meta.get("context")
    if "score" not in meta or not has_server(ctx) or not off_global_here(ctx, st, meta.get("player_id")):
        return meta
    return {**meta, "context": {**(context if isinstance(context, dict) else {}), "noglobal": True}}


def seat_never_sent(ctx: Any, st: Any, name: object) -> bool:
    """Stats OFF for this seat, or a player whose games stay here."""
    from trainer.pipeline.score import seat_stats_off
    if seat_stats_off(getattr(st, "config", None) or {}, _players_of(st), name):
        return True
    return ctx is not None and stays_here(ctx, st, name)


def without_names(ctx: Any, st: Any, payload: dict) -> dict:
    """One player's score row or dart as it is sent: the seats that stay here lose their names, and
    the board's own seat flags go."""
    return rename_seats(payload, seats_of(payload, lambda p: stays_here(ctx, st, p), _players_of(st)))


def seats_of(payload: dict, stays_away: Callable[[str], bool], players: Iterable[object] = ()) -> dict[str, str]:
    """{name: "Player 2"} for the players of this row or dart whose name must not go with it, in the
    order they throw. `players` are the game's, for a row that does not list its own."""
    from trainer.games.teams import throw_order
    context, cfg = payload.get("context"), payload.get("game_config")
    teams = context.get("teams") if isinstance(context, dict) else None
    try:
        names = throw_order(teams) if teams else (cfg.get("players") if isinstance(cfg, dict) else None)
    except (IndexError, KeyError, TypeError):
        names = [p for side in (teams if isinstance(teams, (list, tuple)) else ())
                 if isinstance(side, (list, tuple)) for p in side]
    return {normalize_player(p): "Player %d" % (i + 1) for i, p in enumerate(names or players)
            if isinstance(p, str) and names_a_person(p) and stays_away(p)}


def rename_seats(payload: dict, seats: dict[str, str]) -> dict:
    """A copy of a score row or a dart whose game settings, details and line-up call these players
    by their seat."""
    out = dict(payload)
    cfg = out.get("game_config")
    if isinstance(cfg, dict):
        out["game_config"] = {k: v for k, v in cfg.items() if k not in KEYS}
    for key in ("game_config", "details") if seats else ():
        if key in out:
            out[key] = _swap(out[key], seats)
    if seats and isinstance(out.get("context"), dict):
        out["context"] = {k: _swap(v, seats, k) for k, v in out["context"].items()}
    return out


def _swap(value: Any, seats: dict[str, str], field: str = "") -> Any:
    if isinstance(value, str):
        return value if field in _OWN_WORDS else seats.get(normalize_player(value), value)
    if isinstance(value, list):
        return [_swap(v, seats, field) for v in value]
    if isinstance(value, dict):
        return {(seats.get(normalize_player(k), k) if isinstance(k, str) else k):
                _swap(v, seats, str(k)) for k, v in value.items()}
    return value


# --- the log and a report ------------------------------------------------------------------------

def _named(value: Any, field: str = "") -> Iterator[str]:
    if isinstance(value, str):
        if field in _NAME_FIELDS:
            yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _named(v, str(k) if not isinstance(v, dict) else "")
    elif isinstance(value, list):
        for v in value:
            yield from _named(v, field)


def _strings(value: Any) -> Iterator[str]:
    """Every text in `value`, the keys too, as it is written there."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)
    elif value is not None:
        yield str(value)


def _spellings(name: str) -> set[str]:
    """The ways a name can stand in a text: as typed, in capitals or small letters, and escaped in a
    text that is JSON itself."""
    plain = {name, name.lower(), name.upper(), name.casefold(), normalize_player(name)}
    return plain | {json.dumps(p, ensure_ascii=a)[1:-1] for p in plain for a in (True, False)}


def hide_people(ctx: Any, value: Any) -> Any:
    """`value` (log lines, a report's context) without the names and Player IDs of anyone whose
    games stay here. The lines themselves still go: they say how the board works."""
    if not has_server(ctx):
        return value
    text = "\n".join(_strings(value)).casefold()
    names = {n.strip() for n in _named(value)} | _names_here(ctx)
    st = getattr(ctx, "st", None)
    if st is not None:
        names |= {p for p in _players_of(st) if isinstance(p, str)}
    found: set[str] = set()
    for n in names:
        ways = _spellings(n) if n else set()
        if any(w.casefold() in text for w in ways) and names_a_person(n) and not may_send(ctx, n):
            found |= ways
    hidden = sorted(found, key=len, reverse=True)
    bindings = getattr(ctx, "bindings", None)

    def hide_id(m: re.Match) -> str:
        who = bindings.name_of(m.group(0)) if bindings is not None else None
        return m.group(0) if who and may_send(ctx, who) else HIDDEN_ID

    may_go: set[str] = set()
    if bindings is not None and _KEY_RE.search(text):
        from trainer.identity import central_key
        may_go = {central_key(npub) for name, npub in bindings.npubs().items()
                  if not bindings.is_alias(name) and may_send(ctx, name)}

    pat = (re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join(re.escape(n) for n in hidden), re.IGNORECASE)
           if hidden else None)

    def clean(v: Any, field: str = "") -> Any:
        if isinstance(v, str):
            if field in _OWN_WORDS and "/" not in v:       # a path can end in a player's file
                return v
            v = _KEY_RE.sub(lambda m: m.group(0) if m.group(0) in may_go else HIDDEN_ID, _NPUB_RE.sub(hide_id, v))
            return pat.sub(HIDDEN_NAME, v) if pat is not None else v
        if isinstance(v, dict):
            return {(HIDDEN_NAME if isinstance(k, str) and k in hidden else k):
                    clean(x, str(k)) for k, x in v.items()}
        if isinstance(v, list):
            return [clean(x, field) for x in v]
        return v

    return clean(value)


def clean_report(ctx: Any, report: dict) -> dict:
    """A report as it may be sent now. The words are the sender's own and go as they are; what the
    board added names no player whose games stay here."""
    added = {k: report[k] for k in ("player", "context") if k in report}
    return {**report, **hide_people(ctx, added)}


# --- the player's key ----------------------------------------------------------------------------

def shares_key(ctx: Any, npub: str) -> bool:
    """The player who holds this Player ID said yes on this board: the board may sign for it, and
    prove the key to the stats server."""
    roster = getattr(ctx, "roster", None)
    rec = roster.sharing_of(npub) if roster is not None and hasattr(roster, "sharing_of") else None
    return bool(rec and rec.get("ok") is True and for_this_server(ctx, rec))


def refused_key(ctx: Any, npub: str) -> bool:
    """The player who holds this Player ID said no, or keeps their key on this board and was never
    asked: a result signed before still names them. A phone's pass is its player's own yes."""
    from trainer import identity
    roster, bindings = getattr(ctx, "roster", None), getattr(ctx, "bindings", None)
    rec = roster.sharing_of(npub) if roster is not None and hasattr(roster, "sharing_of") else None
    if rec and type(rec.get("ok")) is bool and for_this_server(ctx, rec):
        return said_no(ctx, npub)
    name = bindings.name_of(npub) if bindings is not None else None
    held = identity.load(ctx.out_dir, name) if name else None
    return held is not None and held.npub == npub and not may_send(ctx, name)


def claim(ctx: Any, name: str) -> None:
    """Tell the stats server which Player ID this name is, only for a player who said yes."""
    post = getattr(getattr(ctx, "submitter", None), "post_identity_claim", None)
    if callable(post) and may_send(ctx, name):
        post(normalize_player(name))


def attach(ctx: Any) -> None:
    """The sender asks here before it queues anything about a player, whoever calls it."""
    sub = getattr(ctx, "submitter", None)
    if sub is None or not has_server(ctx):
        return
    roster = getattr(ctx, "roster", None)
    if roster is not None and hasattr(roster, "name_server"):
        roster.name_server(host(ctx))
    sub.may_send = lambda name: may_send(ctx, name, getattr(getattr(ctx, "st", None),
                                                            "game_started_ts", None))
    sub.without_names = lambda row: without_names(ctx, getattr(ctx, "st", None), row)
    sub.shares_key = lambda npub: shares_key(ctx, npub)
    sub.refused_key = lambda npub: refused_key(ctx, npub)
    sub.on_global = lambda name: on_global(ctx, name)
    sub.had_said_yes = lambda name, ts: had_said_yes(ctx, name, ts)
    sub.said_no = lambda who, since=None: said_no(ctx, who, since)
    sub.said_no_global = lambda who: said_no_global(ctx, who)
    sub.clean_report = lambda report: clean_report(ctx, report)


# --- the answer ----------------------------------------------------------------------------------

def record(ctx: Any, name: str, yes: bool, now: float | None = None) -> bool:
    """Store a player's answer and act on it. False for a name the board cannot keep."""
    now = time.time() if now is None else now
    npub = _npub(ctx, name)
    ts = _since(_said(ctx, name), ctx.roster.sharing(name), yes, WORDING, now) if names_a_person(name) else now
    if not names_a_person(name) or not ctx.roster.set_sharing(name, yes, npub=npub, wording=WORDING, ts=ts,
                                                              to=host(ctx)):
        return False
    ctx.elog("sharing_answer", player=normalize_player(name), yes=bool(yes), wording=WORDING)
    from trainer import pass_end
    sub = ctx.submitter
    if yes:
        claim(ctx, name)
        prove = getattr(sub, "prove_identities", None)
        if callable(prove):
            prove()
        pass_end.renew_residents(ctx, now)
    else:
        _keep_this_game(ctx, _all_names(ctx, name), SEATS_KEY)
        hold = getattr(sub, "hold_player", None)
        if callable(hold):
            hold(normalize_player(name), npub, _all_names(ctx, name))
        pass_end.end_resident(ctx, npub, now)
    return True
