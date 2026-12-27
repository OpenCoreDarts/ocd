"""Build and sign a kind-1701 result, and a kind-1706 amendment.

``sign_or_amend`` is the only function that writes, and it never raises. The
game flow calls it from ``trainer.sign_run``; nothing else here starts a game.

A pinned result that fails ``verify_result`` is not stored as ``ocd-rules-1``.
It is signed again as ``ocd-unpinned-0`` (still off Global; the darts stay) and
a ``sign_downgraded`` line names the verifier code. If that also fails, nothing
is signed and the line is ``sign_refused``.

An amendment of a result with ``tu`` is not refused on this board's clock. The
verifier accepts that amendment when receipt times are missing, and an NTP step
between the two signatures must not drop an honest correction. Central applies
the receipt window when it has the receipts. A result without ``tu`` is amended
only while ``created_at`` is within 24 hours of the original.
"""
from __future__ import annotations

import json
import re
from typing import Mapping, Protocol, cast

from trainer.games.cricket import TARGETS
from trainer.ocd_verify import (
    PINNED_MODES,
    RULES_ID,
    RulesError,
    base_run,
    canonical_json,
    check_mp,
    check_pass,
    count_corrected,
    replay_legs,
    token_throw,
    verify_amendment,
    verify_result,
)
from trainer.stats.store import StatsStore

_UNPINNED = "ocd-unpinned-0"
_AMEND_S = 86400
_ALLOWED = frozenset({"legs", "cor", "win", "dur", "ended_ts", "outcome"})
_TOKEN = re.compile(r"^(?:[SDT](?:[1-9]|1[0-9]|20)|25|50|0)!?$")


class _Call0(Protocol):
    def __call__(self) -> object: ...


class _Call1(Protocol):
    def __call__(self, arg: object) -> object: ...

# Parameters that are the live attribute of the same name.
_PARAMS: dict[str, tuple[str, ...]] = {
    "count_up": ("rounds",),
    "shanghai": ("rounds",),
    "around_the_clock": ("bull_finish", "variant", "pressure"),
    "around_the_world": ("bull_finish",),
    "hs3": ("visits",),
    "treble20": ("darts", "target"),
    "treble20_until": ("hits", "target"),
    "checkout": ("start", "rounds", "pressure"),
    "checkout_routes": ("rounds", "routes"),
    "golf": ("holes",),
    "gotcha": ("target",),
    "tictactoe": ("grid",),
    "beat_score": ("lives",),
    "bulloff": ("first",),
    "jdc": (),
    "finishing50": (),
    "group_builder": (),
    "pin_sniper": (),
    "opening": (),
}


def log_decision(kind: str, **fields: object) -> None:
    """One decision-log line. Never raises, and never includes a key."""
    try:
        safe = {
            key: value for key, value in fields.items()
            if "nsec" not in key and "secret" not in key and key != "key"
        }
        print("[trainer] %s %s" % (
            kind, json.dumps(safe, sort_keys=True, default=str)), flush=True)
    except Exception:
        return


def build_result(game: object, run_rows: object, throws: object, seats: object, *,
                 rig_id: str, k: str, played_ts: object, ended_ts: object,
                 outcome: object, clock_synced_at_start: object,
                 clock_synced_now: object) -> dict[str, object]:
    """Unsigned 1701 ``content`` and ``tags``.

    ``mp`` is read off the live game. A saved ``games.config`` is not.
    """
    played = _whole(played_ts, "played_ts")
    ended = _whole(ended_ts, "ended_ts")
    if outcome not in ("finished", "abandoned"):
        outcome = "abandoned"
    mode, rules, mp = _rules_and_mp(game)
    n = _seat_count(game)
    legs, win, rules = _legs_win(
        game, _rows(throws), n, mode, mp, rules, outcome)
    if outcome != "finished" or rules != RULES_ID:
        win = None
    pl, passes = _pl(seats, n, k, rig_id)
    if "teams" in mp:
        mp = {**mp, "teams": _teams_by_seat(mp["teams"], pl)}
    content: dict[str, object] = {
        "v": 1,
        "gid": _gid(run_rows),
        "rig": rig_id,
        "mode": mode,
        "rules": rules,
        "mp": mp,
        "outcome": outcome,
        "played_ts": played,
        "ended_ts": ended,
        "dur": max(0, ended - played),
        "pl": pl,
        "legs": legs,
        "win": win,
        "cor": _cor(legs),
        "passes": passes,
    }
    tu = not (
        clock_synced_at_start is True and clock_synced_now is True and ended >= played)
    if tu:
        content["tu"] = True
    tags: list[list[str]] = [["v", "1"], ["run", str(content["gid"])], ["m", mode]]
    for seat in pl:
        if seat.get("anon") is True:
            continue
        tags.append(["p", str(seat["pk"])])
    for seat in pl:
        if seat.get("anon") is True:
            continue
        tags.append(["e", str(seat["pass"])])
    if rules == RULES_ID and mode == "match501" and getattr(game, "ranked", False) is True:
        tags.append(["rk", "1"])
    if tu:
        tags.append(["tu", "1"])
    return {"content": content, "tags": tags}


def sign_result(content: object, tags: object, rig_key: object,
                created_at: object) -> dict[str, object] | None:
    """Sign ``content``. A pinned event that does not verify is re-signed unpinned.

    ``None`` when even the unpinned event does not verify. Does not raise.
    """
    try:
        body = _content_dict(content)
        copied = _tag_lists(tags)
        signed_at = _whole(created_at, "created_at")
        if signed_at < 0:
            raise ValueError("created_at")
        evt = _sign(body, copied, rig_key, signed_at)
        code = _verify_code(evt, body.get("rig"))
        if code is None:
            return evt
        if body.get("rules") != RULES_ID:
            log_decision("sign_refused", code=code)
            return None
        log_decision("sign_downgraded", code=code)
        downgraded = dict(body)
        downgraded["rules"] = _UNPINNED
        # A failed pin is not a ranked result. rk stays only on ocd-rules-1.
        plain = [tag for tag in copied if not tag or tag[0] != "rk"]
        evt = _sign(downgraded, plain, rig_key, signed_at)
        again = _verify_code(evt, downgraded.get("rig"))
        if again is None:
            return evt
        log_decision("sign_refused", code=again)
        return None
    except Exception:
        log_decision("sign_refused", code="error")
        return None


def amend_result(orig_event: object, new_content: object, rig_key: object,
                 created_at: object) -> dict[str, object] | None:
    """A 1706, or ``None`` when the change is not allowed or does not verify.

    Frozen fields must be identical. ``legs``, ``cor``, ``win``, ``dur``,
    ``ended_ts`` and ``outcome`` may change. Without ``tu`` on the original,
    ``created_at`` must fall within 24 hours. With ``tu``, this board does not
    apply that window: the receipt clock belongs to central.
    """
    try:
        orig = _event_dict(orig_event)
        body = _content_dict(new_content)
        orig_body = json.loads(str(orig["content"]))
        if type(orig_body) is not dict:
            raise ValueError("content")
        if not _amend_fields(body, orig_body):
            log_decision("sign_refused", code="bad_event")
            return None
        signed_at = _whole(created_at, "created_at")
        orig_at = orig.get("created_at")
        if type(orig_at) is not int:
            raise ValueError("created_at")
        if orig_body.get("tu") is not True and signed_at > orig_at + _AMEND_S:
            log_decision("sign_invariant", code="outside_window")
            return None
        tags = _tag_lists(orig.get("tags"))
        tags.append(["corrects", str(orig["id"])])
        evt = _sign(body, tags, rig_key, signed_at)
        verify_amendment(evt, orig, rig_id=_str(body.get("rig")))
        return evt
    except RulesError as err:
        log_decision("sign_refused", code=err.code)
        return None
    except Exception:
        log_decision("sign_refused", code="error")
        return None


def sign_or_amend(store: StatsStore, game: object, run_rows: object, throws: object,
                  seats: object, *, rig_id: str, rig_key: object, played_ts: object,
                  ended_ts: object, outcome: object, clock_synced_at_start: object,
                  clock_synced_now: object, created_at: object,
                  received_ts: object) -> dict[str, object] | None:
    """Sign a root 1701, or a 1706 when that root already exists.

    The same content signs nothing new. A different content amends when it is
    eligible. It never signs a second root. The game row's ``source_event_id``
    is the root's id.
    """
    try:
        return _sign_or_amend(
            store, game, run_rows, throws, seats, rig_id=rig_id, rig_key=rig_key,
            played_ts=played_ts, ended_ts=ended_ts, outcome=outcome,
            clock_synced_at_start=clock_synced_at_start,
            clock_synced_now=clock_synced_now, created_at=created_at,
            received_ts=received_ts)
    except Exception:
        log_decision("sign_refused", code="error")
        return None


def _sign_or_amend(store: StatsStore, game: object, run_rows: object, throws: object,
                   seats: object, *, rig_id: str, rig_key: object, played_ts: object,
                   ended_ts: object, outcome: object, clock_synced_at_start: object,
                   clock_synced_now: object, created_at: object,
                   received_ts: object) -> dict[str, object] | None:
    pubkey = getattr(rig_key, "pubkey", None)
    if type(pubkey) is not str:
        log_decision("sign_refused", code="error")
        return None
    received = _as_float(received_ts)
    if received is None:
        log_decision("sign_refused", code="error")
        return None
    built = build_result(
        game, run_rows, throws, seats, rig_id=rig_id, k=pubkey,
        played_ts=played_ts, ended_ts=ended_ts, outcome=outcome,
        clock_synced_at_start=clock_synced_at_start,
        clock_synced_now=clock_synced_now)
    content = _content_dict(built["content"])
    tags = built["tags"]
    gid = content.get("gid")
    if type(gid) is not str or gid == "":
        log_decision("sign_refused", code="bad_event")
        return None
    root = store.root_result(pubkey, gid)
    if root is None:
        evt = sign_result(content, tags, rig_key, created_at)
        if evt is None:
            return None
        store.add_signed_event(evt, received_ts=received)
        store.set_source_event_id(gid, str(evt["id"]))
        return evt
    root_id = str(root["id"])
    store.set_source_event_id(gid, root_id)
    # The live copy is the latest 1706, or the root when nothing has amended it.
    # A later trigger with that same content (End game after a correction) must
    # not sign another identical 1706. The 24 h window still starts at the root:
    # amend_result is given the root, not the latest 1706.
    current: Mapping[str, object] = root
    chain = store.signed_events_for_gid(gid)
    if chain:
        latest = chain[-1]
        if type(latest) is dict:
            current = latest
    if _same_content(current, content):
        return None
    evt = amend_result(root, content, rig_key, created_at)
    if evt is None:
        log_decision("sign_invariant", code="no_second_root")
        return None
    store.add_signed_event(evt, received_ts=received)
    store.set_source_event_id(gid, root_id)
    return evt


def _rules_and_mp(game: object) -> tuple[str, str, dict[str, object]]:
    mode = _mode(game)
    if mode in PINNED_MODES and not _is_team(game):
        mp = _pinned_mp(game, mode, _seat_count(game))
        if mp is not None:
            try:
                check_mp(mode, mp, _seat_count(game))
            except RulesError:
                mp = None
            else:
                return mode, RULES_ID, mp
    return mode, _UNPINNED, _open_mp(game, mode)


def _pinned_mp(game: object, mode: str, seats: int) -> dict[str, object] | None:
    if mode == "cricket":
        return _cricket_mp(game, pin=True)
    mp = _x01_mp(game, seats, match=mode == "match501")
    return mp


def _open_mp(game: object, mode: str) -> dict[str, object]:
    if mode in ("x01", "match501"):
        mp = _x01_mp(game, _seat_count(game), match=mode == "match501") or {}
    elif mode == "cricket":
        mp = _cricket_mp(game, pin=False) or {}
    else:
        mp = _mode_params(game, mode)
    teams = _team_names(game)
    if teams is not None:
        mp["teams"] = teams
    return mp


def _x01_mp(game: object, seats: int, *, match: bool) -> dict[str, object] | None:
    starts, outs = _starts_outs(game)
    if starts is None or outs is None:
        return None
    mp: dict[str, object] = {"start": starts, "double_out": outs}
    if _game_double_in(game):
        mp["double_in"] = True
    if match:
        legs = getattr(game, "legs_to_win", None)
        if type(legs) is int and not isinstance(legs, bool) and legs >= 1:
            mp["legs_to_win"] = legs
        return mp
    if seats > 1:
        catch = getattr(game, "catch_up", None)
        if type(catch) is bool:
            mp["catch_up"] = catch
    return mp


def _game_double_in(game: object) -> bool:
    games = getattr(game, "games", None)
    if type(games) is list and games:
        return all(getattr(sub, "double_in", False) is True for sub in games)
    return getattr(game, "double_in", False) is True


def _starts_outs(game: object) -> tuple[object, object] | tuple[None, None]:
    games = getattr(game, "games", None)
    if type(games) is list and games:
        starts = [_plain(getattr(sub, "start", None)) for sub in games]
        outs = [_plain(getattr(sub, "double_out", None)) for sub in games]
        if any(type(s) is not int for s in starts) or any(type(o) is not bool for o in outs):
            return None, None
        return _uniform(starts), _uniform(outs)
    start = getattr(game, "start", None)
    out = getattr(game, "double_out", None)
    if type(start) is not int or type(out) is not bool:
        return None, None
    return start, out


def _uniform(values: list[object]) -> object:
    if all(value == values[0] for value in values):
        return values[0]
    return list(values)


def _cricket_mp(game: object, *, pin: bool) -> dict[str, object] | None:
    variant = getattr(game, "variant", None)
    targets_mode = getattr(game, "targets_mode", None)
    targets = getattr(game, "targets", None)
    if type(variant) is not str or type(targets_mode) is not str:
        return None
    mp: dict[str, object] = {"variant": variant, "targets_mode": targets_mode}
    pinned = _plain(targets)
    if targets_mode != "standard":
        if type(pinned) is not list:
            return None
        mp["targets"] = pinned
        return mp
    if type(pinned) is list and pinned != list(TARGETS):
        if pin:
            return None
        mp["targets"] = pinned
    return mp


def _mode_params(game: object, mode: str) -> dict[str, object]:
    mp: dict[str, object] = {}
    if mode == "bermuda":
        _put(mp, "round_sequence", getattr(game, "rounds", None))
        _put(mp, "round_up", getattr(game, "round_up", None))
        _put(mp, "double_face_value", getattr(game, "double_face_value", None))
    elif mode == "bobs_27":
        _put(mp, "pressure", getattr(game, "pressure", None))
        _put(mp, "pressure_target", getattr(game, "pressure_target", None))
    elif mode == "killer":
        _put(mp, "lives", getattr(game, "start_lives", None))
        _put(mp, "numbers", getattr(game, "numbers", None))
    elif mode == "scram":
        _put(mp, "targets", getattr(game, "target_set", None))
    elif mode == "party501":
        starts, outs = _starts_outs(game)
        _put(mp, "start", starts)
        _put(mp, "double_out", outs)
        games = getattr(game, "games", None) or []
        _put(mp, "double_in", _uniform([getattr(sub, "double_in", False) is True for sub in games]))
        _put(mp, "catch_up", getattr(game, "catch_up", None))
        _put(mp, "places", getattr(game, "places", None))
    elif mode == "killer_claim":
        _put(mp, "numbers", getattr(game, "numbers", None))
    else:
        for name in _PARAMS.get(mode, ()):
            _put(mp, name, getattr(game, name, None))
    return mp


def _legs_win(game: object, rows: list[dict[str, object]], seats: int, mode: str,
              mp: dict[str, object], rules: str,
              outcome: object) -> tuple[list[dict[str, object]], object, str]:
    if rules == RULES_ID and outcome == "finished":
        legs = _group(game, rows, seats)
        return _replay_trim(mode, mp, seats, legs, rules)
    if outcome == "finished":
        rows = _drop_clone(game, rows)
    return _group(game, rows, seats), None, rules


def _replay_trim(mode: str, mp: dict[str, object], seats: int,
                 legs: list[dict[str, object]],
                 rules: str) -> tuple[list[dict[str, object]], object, str]:
    try:
        played = replay_legs(mode, mp, seats, legs)
    except RulesError:
        # Stay pinned. sign_result's self-check downgrades and logs the code.
        # A replay that succeeds with win None is a tie and must stay pinned.
        return legs, None, rules
    if played.after_end:
        legs = _strip(legs, played.after_end)
        try:
            played = replay_legs(mode, mp, seats, legs)
        except RulesError:
            return legs, None, rules
        if played.after_end:
            return legs, None, rules
    return legs, played.win, rules


def _drop_clone(game: object, rows: list[dict[str, object]]) -> list[dict[str, object]]:
    """Darts up to the one that ends the game. A sim that cannot say keeps every row."""
    fresh = _clone(game)
    if fresh is None:
        return rows
    try:
        return _walk(fresh, rows)
    except Exception:
        return rows


def _walk(fresh: object, rows: list[dict[str, object]]) -> list[dict[str, object]]:
    kept: list[dict[str, object]] = []
    prev: object = None
    started = False
    for row in rows:
        if getattr(fresh, "is_over", False) is True:
            break
        rid = row.get("round_idx")
        if started and rid != prev:
            _call0(fresh, "new_visit")
            if getattr(fresh, "is_over", False) is True:
                break
        tok = _token(row)
        if tok is None:
            prev = rid
            started = True
            continue
        bare = tok[:-1] if tok.endswith("!") else tok
        _call1(fresh, "apply_throw", token_throw(bare))
        kept.append(row)
        prev = rid
        started = True
    return kept


def _call0(game: object, name: str) -> None:
    fn = getattr(game, name, None)
    if not callable(fn):
        raise TypeError(name)
    cast(_Call0, fn)()


def _call1(game: object, name: str, arg: object) -> None:
    fn = getattr(game, name, None)
    if not callable(fn):
        raise TypeError(name)
    cast(_Call1, fn)(arg)


def _clone(game: object) -> object | None:
    try:
        name = type(game).__name__
        if name == "X01":
            from trainer.games.x01 import X01
            start = getattr(game, "start", None)
            out = getattr(game, "double_out", None)
            if type(start) is not int or type(out) is not bool:
                return None
            return X01(start=start, double_out=out)
        if name == "MultiPlayer":
            from trainer.games.multiplayer import MultiPlayer
            base = getattr(game, "base", None)
            players = _str_list(getattr(game, "players", None))
            legs = getattr(game, "legs_to_win", None)
            elo = getattr(game, "elo", None)
            gname = getattr(game, "name", None)
            starter = getattr(game, "leg_starter", None)
            if (players is None or type(base) is not str or type(legs) is not int
                    or type(elo) is not bool or type(gname) is not str
                    or type(starter) is not int):
                return None
            return MultiPlayer(
                base, players, _clone_cfg(game), legs_to_win=legs, elo=elo,
                name=gname, ranked=getattr(game, "ranked", False) is True,
                leg_starter=starter)
        if name == "Cricket":
            from trainer.games.cricket import Cricket
            players = _str_list(getattr(game, "players", None))
            variant = getattr(game, "variant", None)
            mode = getattr(game, "targets_mode", None)
            targets = getattr(game, "targets", None)
            if (players is None or type(variant) is not str or type(mode) is not str
                    or type(targets) is not list):
                return None
            return Cricket(
                players=players, variant=variant, teams=getattr(game, "teams", None),
                targets_mode=mode, targets=list(targets))
        if name == "TeamGame":
            from trainer.games.teams import TeamGame
            teams = getattr(game, "teams", None)
            live = getattr(game, "config", None)
            base = getattr(game, "base", None)
            legs = getattr(game, "legs_to_win", None)
            elo = getattr(game, "elo", None)
            gname = getattr(game, "name", None)
            starter = getattr(game, "leg_starter", None)
            if (type(teams) is not list or type(live) is not dict or type(base) is not str
                    or type(legs) is not int or type(elo) is not bool
                    or type(gname) is not str or type(starter) is not int):
                return None
            cfg: dict[str, object] = {
                key: val for key, val in live.items() if type(key) is str}
            for key in ("player_npubs", "player_ids", "stats_off", "local_only", "not_on_global"):
                cfg.pop(key, None)
            return TeamGame(
                base, teams, cfg, legs_to_win=legs, elo=elo, name=gname,
                leg_starter=starter)
    except Exception:
        return None
    return None


def _str_list(value: object) -> list[str] | None:
    if type(value) is not list or not value:
        return None
    names = [item for item in value if type(item) is str]
    if len(names) != len(value):
        return None
    return names


def _clone_cfg(game: object) -> dict[str, object]:
    starts, outs = _starts_outs(game)
    cfg: dict[str, object] = {}
    if starts is not None:
        cfg["start"] = starts
    if outs is not None:
        cfg["double_out"] = outs
    catch = getattr(game, "catch_up", None)
    if type(catch) is bool:
        cfg["catch_up"] = catch
    live = getattr(game, "config", None)
    if type(live) is dict and type(live.get("decider_starter")) is int:
        cfg["decider_starter"] = live["decider_starter"]
    picked = getattr(game, "decider_starter", None)
    if type(picked) is int:
        cfg["decider_starter"] = picked
    return cfg


def _group(game: object, rows: list[dict[str, object]],
           seats: int) -> list[dict[str, object]]:
    order: list[int] = []
    legs: dict[int, list[tuple[object, list[tuple[int, str]]]]] = {}
    for row in rows:
        tok = _token(row)
        if tok is None:
            continue
        leg = _leg_no(row)
        if leg not in legs:
            legs[leg] = []
            order.append(leg)
        rid = row.get("round_idx")
        visits = legs[leg]
        if not visits or visits[-1][0] != rid:
            visits.append((rid, []))
        visits[-1][1].append((_seat_of(game, row, seats), tok))
    out: list[dict[str, object]] = []
    for leg in order:
        parts: list[str] = []
        starter: int | None = None
        for _rid, darts in legs[leg]:
            chunk: list[str] = []
            cur: int | None = None
            for seat, tok in darts:
                if cur is None:
                    cur = seat
                    if starter is None:
                        starter = seat
                if seat != cur or len(chunk) == 3:
                    parts.append("%d:%s" % (cur, ",".join(chunk)))
                    chunk = []
                    cur = seat
                chunk.append(tok)
            if chunk and cur is not None:
                parts.append("%d:%s" % (cur, ",".join(chunk)))
        if parts and starter is not None:
            out.append({"s": starter, "t": "|".join(parts)})
    return out


def _strip(legs: list[dict[str, object]], n: int) -> list[dict[str, object]]:
    flat: list[list[tuple[int, list[str]]]] = []
    for leg in legs:
        text = leg.get("t")
        if type(text) is not str:
            continue
        visits: list[tuple[int, list[str]]] = []
        for part in text.split("|"):
            seat_s, _colon, rest = part.partition(":")
            if not seat_s.isdigit() or rest == "":
                continue
            visits.append((int(seat_s), rest.split(",")))
        flat.append(visits)
    left = n
    while left and flat:
        visits = flat[-1]
        while left and visits:
            seat, toks = visits[-1]
            if len(toks) <= left:
                left -= len(toks)
                visits.pop()
            else:
                visits[-1] = (seat, toks[:-left])
                left = 0
        if not visits:
            flat.pop()
    out: list[dict[str, object]] = []
    for visits in flat:
        if not visits:
            continue
        parts = ["%d:%s" % (seat, ",".join(toks)) for seat, toks in visits if toks]
        if parts:
            out.append({"s": visits[0][0], "t": "|".join(parts)})
    return out


def _token(row: Mapping[str, object]) -> str | None:
    score = row.get("score")
    ring = row.get("ring")
    if row.get("bounce") or score == "MISS" or ring == "miss":
        base = "0"
    elif score == "BULL" or ring == "bull" or score == "50":
        base = "50"
    elif score == "25" or ring == "25":
        base = "25"
    elif type(score) is str and _TOKEN.fullmatch(score) is not None and not score.endswith("!"):
        base = score
    else:
        return None
    mark = row.get("corrected") or row.get("late_add") or row.get("source") == "manual"
    tok = base + ("!" if mark else "")
    if _TOKEN.fullmatch(tok) is None:
        return None
    return tok


def _seat_of(game: object, row: Mapping[str, object], seats: int) -> int:
    ctx = row.get("context")
    if type(ctx) is not dict:
        return 0
    thrower = ctx.get("thrower")
    players = getattr(game, "players", None)
    if type(thrower) is str and type(players) is list and thrower in players:
        return int(players.index(thrower))
    if type(thrower) is int and not isinstance(thrower, bool) and 0 <= thrower < seats:
        return thrower
    return 0


def _leg_no(row: Mapping[str, object]) -> int:
    ctx = row.get("context")
    if type(ctx) is dict:
        leg = ctx.get("leg")
        if type(leg) is int and not isinstance(leg, bool) and leg >= 1:
            return leg
    return 1


def _row_id(row: dict[str, object]) -> int:
    got = row.get("id")
    if type(got) is int and not isinstance(got, bool):
        return got
    return 0


def _rows(throws: object) -> list[dict[str, object]]:
    if type(throws) is not list:
        return []
    out: list[dict[str, object]] = []
    for row in throws:
        got = _as_dict(row)
        if got is None or got.get("voided"):
            continue
        out.append(got)
    out.sort(key=_row_id)
    return out


def _cor(legs: list[dict[str, object]]) -> int:
    if not legs:
        return 0
    return count_corrected(legs)


def _pl(seats: object, n: int, k: str,
        rig_id: str) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    raw = seats if type(seats) is list else []
    pl: list[dict[str, object]] = []
    passes: list[dict[str, object]] = []
    for i in range(n):
        evt = _as_pass(raw[i]) if i < len(raw) else None
        seat = _consent(evt, i, k, rig_id)
        if seat is None:
            pl.append({"seat": i, "anon": True})
            continue
        pl.append(seat[0])
        passes.append(seat[1])
    if not pl:
        pl.append({"seat": 0, "anon": True})
    return pl, passes


def _as_pass(raw: object) -> dict[str, object] | None:
    got = _as_dict(raw)
    if got is None:
        return None
    if got.get("kind") == 31210:
        return got
    evt = _as_dict(got.get("event"))
    if evt is not None and evt.get("kind") == 31210:
        return evt
    return None


def _consent(evt: dict[str, object] | None, seat: int, k: str,
             rig_id: str) -> tuple[dict[str, object], dict[str, object]] | None:
    if evt is None or len(k) != 64:
        return None
    try:
        check_pass(evt, path="embedded", rig_pk=k, rig_id=rig_id)
    except RulesError:
        return None
    name = _raw_name(evt)
    pk = evt.get("pubkey")
    pid = evt.get("id")
    if name is None or type(pk) is not str or type(pid) is not str:
        return None
    return {"seat": seat, "pk": pk, "name": name, "pass": pid}, evt


def _raw_name(evt: Mapping[str, object]) -> str | None:
    tags = evt.get("tags")
    if type(tags) is not list:
        return None
    for tag in tags:
        if type(tag) is list and len(tag) >= 2 and tag[0] == "name" and type(tag[1]) is str:
            return tag[1]
    return None


def _gid(run_rows: object) -> str:
    rows = [run_rows] if type(run_rows) is dict else run_rows
    if type(rows) is not list or not rows or type(rows[0]) is not dict:
        return ""
    run_id = rows[0].get("run_id")
    if type(run_id) is not str:
        return ""
    try:
        return base_run(run_id)
    except RulesError:
        return ""


def _mode(game: object) -> str:
    name = getattr(game, "name", None)
    if type(name) is str and name:
        return name
    return "x01"


def _seat_count(game: object) -> int:
    players = getattr(game, "players", None)
    if type(players) is list and players:
        return len(players)
    return 1


def _is_team(game: object) -> bool:
    return _team_names(game) is not None


def _team_names(game: object) -> list[object] | None:
    got = _plain(getattr(game, "teams", None))
    if type(got) is not list or not got or not all(type(side) is list and side for side in got):
        return None
    # `type(x) is list` is list[Unknown] to the checker. The runtime value is unchanged.
    return cast(list[object], got)


def _teams_by_seat(teams: object, pl: list[dict[str, object]]) -> list[list[str]]:
    """The two sides as the result says them: a seat that did not sign has no name here either."""
    from trainer.games.teams import throw_order
    sides = [[str(name) for name in side] for side in teams if type(side) is list] if type(teams) is list else []
    try:
        order = throw_order(sides)
    except IndexError:
        order = [name for side in sides for name in side]
    signed = {order[i] for i, seat in enumerate(pl[:len(order)]) if seat.get("anon") is not True}
    return [[name if name in signed else "Player %d" % (order.index(name) + 1) for name in side]
            for side in sides]


def _put(mp: dict[str, object], key: str, value: object) -> None:
    got = _plain(value)
    if got is not None:
        mp[key] = got


def _plain(value: object) -> object | None:
    if type(value) is bool or type(value) is int or type(value) is str:
        return value
    if type(value) is list:
        out: list[object] = []
        for item in value:
            got = _plain(item)
            if got is None:
                return None
            out.append(got)
        return out
    return None


def _whole(value: object, name: str) -> int:
    if type(value) is bool or type(value) is not int and type(value) is not float:
        raise ValueError(name)
    if type(value) is int:
        return value
    if type(value) is float and value.is_integer() and abs(value) <= 2**53 - 1:
        return int(value)
    raise ValueError(name)


def _sign(content: dict[str, object], tags: list[list[str]], rig_key: object,
          created_at: int) -> dict[str, object]:
    sign = getattr(rig_key, "sign", None)
    if not callable(sign):
        raise ValueError("rig_key")
    evt = sign(1701 if "corrects" not in [tag[0] for tag in tags] else 1706,
               tags, canonical_json(content), created_at)
    if type(evt) is not dict:
        raise ValueError("event")
    return evt


def _verify_code(evt: dict[str, object], rig: object) -> str | None:
    try:
        verify_result(evt, rig_id=_str(rig))
    except RulesError as err:
        return err.code
    return None


def _as_dict(value: object) -> dict[str, object] | None:
    if type(value) is not dict:
        return None
    # `type(x) is dict` is dict[Unknown, Unknown] to the checker.
    return cast(dict[str, object], value)


def _as_float(value: object) -> float | None:
    if type(value) is float:
        return value
    if type(value) is int and not isinstance(value, bool):
        return float(value)
    return None


def _content_dict(content: object) -> dict[str, object]:
    got = _as_dict(content)
    if got is None:
        raise ValueError("content")
    return got


def _event_dict(evt: object) -> dict[str, object]:
    got = _as_dict(evt)
    if got is None:
        raise ValueError("event")
    return got


def _tag_lists(tags: object) -> list[list[str]]:
    if type(tags) is not list:
        raise ValueError("tags")
    out: list[list[str]] = []
    for tag in tags:
        if type(tag) is not list:
            raise ValueError("tags")
        one: list[str] = []
        for item in tag:
            if type(item) is not str:
                raise ValueError("tags")
            one.append(item)
        out.append(one)
    return out


def _amend_fields(body: dict[str, object], orig: dict[str, object]) -> bool:
    if ("tu" in body) != ("tu" in orig) or body.get("tu") != orig.get("tu"):
        return False
    keys = set(body) | set(orig)
    for key in keys:
        if key in _ALLOWED or key == "tu":
            continue
        if body.get(key) != orig.get(key):
            return False
    return True


def _same_content(root: Mapping[str, object], content: dict[str, object]) -> bool:
    raw = root.get("content")
    if type(raw) is not str:
        return False
    try:
        loaded = json.loads(raw)
    except ValueError:
        return False
    if type(loaded) is not dict:
        return False
    return canonical_json(loaded) == canonical_json(content)


def _str(value: object) -> str | None:
    if type(value) is str:
        return value
    return None
