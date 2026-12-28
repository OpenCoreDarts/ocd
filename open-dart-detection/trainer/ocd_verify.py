"""ocd-rules-1 replay, canonical JSON, NIP-01 events, kind-31210 passes, kind-1701 and 1706.

Replay is score tokens in, the engine's result out. Pass and result checks are
pure functions of the event and the caller's arguments: no clock, no random, no
I/O. Imports are the game engines and ``game_resume._rebuild_game`` only, plus a
lazy ``coincurve`` import inside the signature check. A random or hidden
cricket board is replayable only when ``targets`` is already pinned; this
module never deals one.

``check_vector`` replays one row of the pass-vector fixture through those same
functions. It imports nothing from pytest and nothing from ``trainer.guest_pass``.
A released-board consent row raises ``VectorSkipped``.

Seat-checked replay is the result check's steps 1–5, plus one extra pull
documented on ``replay_legs`` (the pull after the last visit, as at the board).
Kind 31210 is the pass check. Kind 1701 is the result check.
Kind 1706 amends one 1701, then runs those same content checks.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace
from typing import Protocol, runtime_checkable

from trainer.game_resume import _rebuild_game
from trainer.games.base import Throw, catch_up_display, display_held
from trainer.games.cricket import TARGETS, TARGETS_MODES, VARIANTS

RULES_ID = "ocd-rules-1"
PINNED_MODES = frozenset({"x01", "match501", "cricket"})

_CODES = frozenset({
    "bad_mode", "bad_mp", "bad_legs", "seat_mismatch", "replay_mismatch",
    "not_canonical", "bad_event", "wrong_kind",
    # kind 31210. Board codes from guest_pass.check, plus the pass content rules.
    "bad_tags", "bad_created", "bad_expiry", "empty_name", "expired",
    "length_not_offered", "no_consent", "rig_key_as_player", "wrong_guest",
    "wrong_nonce", "wrong_rig_key", "wrong_venue",
    # kind 1701. Result-check steps, in the order a result is refused.
    "wrong_rig", "npub_mismatch", "name_reserved", "outside_window", "ended",
    "too_late", "metric_mismatch",
    # kind 1703 / 1716. Unknown signer on a 1703 is bad_event: §7 names no code for it.
    "end_before_pass", "bad_replacement",
    # kind 30704.
    "bad_entry", "wrong_curator",
})
# A container counts as one level. 32 is the deepest canonical value; 33 is refused.
_MAX_NESTING = 32
# Inclusive. I-JSON and JavaScript's safe integer are ±(2**53 − 1). 2**53 is not
# distinguishable from 2**53+1 in a JavaScript verifier, so it is not canonical.
_CANON_INT = 2**53 - 1
# Decimal digit cap for is_uint_str. Covers a uint64 and refuses a huge digit run.
_UINT_STR_DIGITS = 20
_EVENT_KEYS = frozenset({"id", "pubkey", "created_at", "kind", "tags", "content", "sig"})
_Schnorr = Callable[[str, bytes, str], bool]
_schnorr_verifier: _Schnorr | None = None

# One optional correction mark, then the token the engine scores.
# S/D/T are 1..20 only: T25, D25, S0, 00 are not darts.
_TOKEN_RE = re.compile(r"^(?:[SDT](?:[1-9]|1[0-9]|20)|25|50|0)!?$")
# A visit seat is a plain decimal: "0" or "1", never "01", "+1", or "-1".
_SEAT_RE = re.compile(r"0|[1-9][0-9]*")


class RulesError(ValueError):
    """A legs blob or an ``mp`` object the rules will not replay."""

    code: str

    def __init__(self, code: str, detail: str = ""):
        if code not in _CODES:
            raise ValueError("unknown rules code %r" % (code,))
        self.code = code
        super().__init__(detail or code)


@dataclass(frozen=True)
class ParsedVisit:
    seat: int
    tokens: tuple[str, ...]


@dataclass(frozen=True)
class ParsedLeg:
    s: int
    visits: tuple[ParsedVisit, ...]


@dataclass(frozen=True)
class Replayed:
    """What the engine produced. Fields a mode does not have are None.

    ``metric`` is the spec's replayed metric for the whole game: x01 darts of a
    won game (else None per seat), None for every match501 seat (a leg's darts are
    not this field), and ``player_metric(seat)`` for cricket.
    ``win`` is the winning seat. ``after_end`` counts darts that arrived after the
    game was already over; they are applied and not refused. Refusing them is
    ``verify_result``'s job.

    ``finish``, ``starts`` and ``outs`` are the x01 checkout still on each seat,
    that seat's start, and ``"double"`` or ``"straight"``. ``leg_rows`` is every
    completed match501 leg in order, ``(seat, darts, finish, out)``, and is None
    for any other mode. ``variant`` and ``targets_mode`` are the cricket game's.
    ``double_in`` is the x01 or match501 game's double-in flag, and None for cricket.
    These are how a replayed metric is read; the fields above are unchanged.

    ``visits`` is every x01 or match501 visit in order, ``(leg, seat, darts, points)``, the leg
    counted from 0, and None for cricket. ``points`` is what the visit took off the score, so a
    bust and the darts before an opening double are 0.

    ``thrown`` is how many darts each seat threw. ``darts`` leaves out those after a checkout in a
    catch-up round.
    """

    over: bool
    win: int | None
    darts: list[int]
    legs: list[int] | None
    remaining: list[int] | None
    points: list[int] | None
    closed: list[bool] | None
    metric: list[float | None]
    after_end: int
    cor: int
    finish: list[int | None] | None = None
    starts: list[int] | None = None
    outs: list[str] | None = None
    leg_rows: tuple[tuple[int, int, int, str], ...] | None = None
    variant: str | None = None
    targets_mode: str | None = None
    double_in: bool | None = None
    visits: tuple[tuple[int, int, int, int], ...] | None = None
    thrown: tuple[int, ...] = ()


@runtime_checkable
class _NoArg(Protocol):
    def __call__(self) -> object: ...


@runtime_checkable
class _ThrowFn(Protocol):
    def __call__(self, t: Throw) -> object: ...


@runtime_checkable
class _IndexFn(Protocol):
    def __call__(self, i: int) -> object: ...


def _copy_str_dict(raw: object, code: str, detail: str) -> dict[str, object]:
    """Copy a JSON object into a dict whose keys are known to be strings.

    ``type(x) is dict`` leaves the key type unknown, and a string lookup on that
    value is not a valid index. The copy is what the allowlist and the engine
    config are built from, so the caller's object is never mutated.
    """
    if type(raw) is not dict:
        raise RulesError(code, detail)
    out: dict[str, object] = {}
    for key, val in raw.items():
        if type(key) is not str:
            raise RulesError(code, detail)
        out[key] = val
    return out


def check_mp(mode: object, mp: object, seats: object) -> None:
    """Strict per-mode allowlist. Types are checked, never coerced.

    ``True`` is not an int and ``1`` is not a bool. Any key outside the list —
    including ``player_npubs``, ``player_ids``, ``stats_off``, and ``teams`` —
    is ``bad_mp``.

    ``teams`` is refused for every mode on purpose. The engine's teams are player
    names thrown A1, B1, A2, B2; the spec writes seat indices. Until the seat
    numbering is pinned, a teams key is not a rule.
    """
    if type(mode) is not str or mode not in PINNED_MODES:
        raise RulesError("bad_mode", "mode %r is not pinned to %s" % (mode, RULES_ID))
    if type(seats) is not int or isinstance(seats, bool) or seats < 1:
        raise RulesError("bad_mp", "seats must be a positive int")
    checked = _copy_str_dict(mp, "bad_mp", "mp must be an object with string keys")
    if mode == "x01":
        _check_x01(checked, seats)
    elif mode == "match501":
        _check_match501(checked, seats)
    else:
        _check_cricket(checked, seats)


def parse_legs(legs: object, seats: object) -> list[ParsedLeg]:
    """``bad_legs`` unless ``legs`` is a non-empty list of ``{"s", "t"}`` visits.

    ``t`` is ``|``-separated visits ``<seat>:<tok>[,<tok>[,<tok>]]`` of 1–3 tokens.
    A token is ``S1..S20``, ``D1..D20``, ``T1..T20``, ``25``, ``50``, or ``0``,
    each with at most one trailing ``!``.
    """
    if type(seats) is not int or isinstance(seats, bool) or seats < 1:
        raise RulesError("bad_legs", "seats must be a positive int")
    if type(legs) is not list or not legs:
        raise RulesError("bad_legs", "legs must be a non-empty list")
    out: list[ParsedLeg] = []
    for leg in legs:
        fields = _copy_str_dict(leg, "bad_legs", "a leg is exactly {s, t}")
        if set(fields) != {"s", "t"}:
            raise RulesError("bad_legs", "a leg is exactly {s, t}")
        s = fields["s"]
        t = fields["t"]
        if type(s) is not int or isinstance(s, bool) or not 0 <= s < seats:
            raise RulesError("bad_legs", "leg starter out of range")
        if type(t) is not str or t == "":
            raise RulesError("bad_legs", "leg t must be a non-empty string")
        parts = t.split("|")
        if any(p == "" for p in parts):
            raise RulesError("bad_legs", "empty visit")
        visits = tuple(_parse_visit(p, seats) for p in parts)
        out.append(ParsedLeg(s, visits))
    return out


def token_throw(tok: str) -> Throw:
    """Map one score token (an optional ``!`` is ignored) onto the engine's ``Throw``.

    Sector for ``25``, ``50``, and ``0`` is None. A token has no board millimetres,
    so x and y are None. ``commit()`` (``pipeline/score.py``) passes sector None for
    a bounce or a dart with no confirmed position (``"MISS", None, "miss"``).
    ``score_parts()`` of a real contact returns the angular wedge even inside the
    bull, but ``board_model.bed_identity`` gives the bull no angular identity
    (sector None), and ``games/intent.parse_label`` uses sector None for ``BULL``
    and ``25``. Cricket marks the bull from the ring (``"bull"`` / ``"25"``), not
    from sector (``games/marks.py``). The wedge ``sector_at(0, 0)`` would invent
    (it is sector 6) is not in the token, and neither is the test sentinel 25.
    """
    if type(tok) is not str or _TOKEN_RE.fullmatch(tok) is None:
        raise RulesError("bad_legs", "bad token %r" % (tok,))
    base = tok[:-1] if tok.endswith("!") else tok
    if base == "25":
        return Throw("25", None, "25")
    if base == "50":
        return Throw("BULL", None, "bull")
    if base == "0":
        return Throw("MISS", None, "miss")
    n = int(base[1:])
    if base[0] == "S":
        return Throw(base, n, "single")
    if base[0] == "D":
        return Throw(base, n, "double")
    return Throw(base, n, "triple")


def count_corrected(legs: object) -> int:
    """How many tokens carry ``!``. That count is the result's ``cor`` field."""
    n = 0
    for leg in parse_legs(legs, _seats_for_count(legs)):
        for visit in leg.visits:
            n += sum(1 for tok in visit.tokens if tok.endswith("!"))
    return n


def replay_legs(mode: object, mp: object, seats: object, legs: object, *,
                final_pull: bool = True) -> Replayed:
    """Replay ``legs`` and require a finished game.

    Steps 1–5 of the result check. Step 4 pulls only when ``display_target`` disagrees
    with ``current_target``. The extra pull then calls
    ``new_visit()`` once more, and only while ``is_over`` is still false. A
    catch-up x01 race never separates those two targets: ``MultiPlayer.new_visit``
    is what sets ``_finish_round`` and counts the answering visit, so step 4
    does not end those games and step 4b does. Step 4b is not called once
    ``is_over`` is already true: a finished legged match leaves ``dart_in_visit``
    > 0 on the checkout, and ``new_visit`` would pass the turn.

    The two blocks copied from ``game_resume.replay_game`` (the decider override
    and the display-target pull) stay here so that function's behaviour is
    unchanged. See ``game_resume.py`` around the decider ``leg_starter`` assign
    and the post-loop ``display_target`` pull.

    A dart applied when ``is_over`` is already true increments ``after_end`` and
    is still handed to the engine. Refusing it is a central policy, not a rule.
    """
    check_mp(mode, mp, seats)
    parsed = parse_legs(legs, seats)
    # check_mp / parse_legs raised unless these are the types below.
    if type(mode) is not str or type(seats) is not int:
        raise RulesError("bad_mp", "unchecked")
    cfg = _copy_str_dict(mp, "bad_mp", "mp must be an object with string keys")
    cfg["players"] = [str(i) for i in range(seats)]
    cfg["leg_starter"] = parsed[0].s
    decider: int | None = None
    if mode == "match501":
        ltw = cfg["legs_to_win"]
        if type(ltw) is int and len(parsed) == 2 * ltw - 1:
            decider = parsed[-1].s
            cfg["decider_starter"] = decider
    game = _rebuild_game(mode, cfg)
    after_end = 0
    first = True
    leg_rows: list[tuple[int, int, int, str]] = []
    visits: list[tuple[int, int, int, int]] = []
    for leg_no, leg in enumerate(parsed):
        if seats > 1:
            _expect_seat(game, leg.s, "leg starter")
        for visit in leg.visits:
            if not first:
                _pull(game)
            first = False
            # Solo X01 has no `cur`. parse_legs already forced the only seat to 0.
            # Multi-seat: the label is checked before any dart of the visit.
            if seats > 1:
                _expect_seat(game, visit.seat, "visit seat")
            # Held here: a match replaces its seats' games when a leg is won.
            sub = None if mode == "cricket" else _seat_game(game, visit.seat)
            before = _x01_count(sub)
            for tok in visit.tokens:
                if _over(game):
                    after_end += 1
                evs = _apply(game, token_throw(tok))
                for ev in evs:
                    row = _match_leg(ev)
                    if row is not None:
                        leg_rows.append(row)
                _apply_decider(game, evs, decider)
            after = _x01_count(sub)
            visits.append((leg_no, visit.seat, after[0] - before[0], before[1] - after[1]))
    # Spec step 4, same condition as game_resume.replay_game's post-loop catch-up.
    # Display-only: MultiPlayer.new_visit would rotate a casual seat.
    if display_held(game):
        catch_up_display(game)
    # The extra pull after the last visit, as at the
    # board. One more new_visit() after step 4, only while is_over is still false.
    if final_pull and not _over(game):
        _pull(game)
    if not _over(game):
        raise RulesError("replay_mismatch", "game is not over")
    thrown = [0] * seats
    for leg in parsed:
        for visit in leg.visits:
            thrown[visit.seat] += len(visit.tokens)
    done = _snapshot(game, mode, seats, after_end, count_corrected(legs), tuple(leg_rows))
    return replace(done, thrown=tuple(thrown), visits=None if mode == "cricket" else tuple(visits))


def _seat_game(game: object, seat: int) -> object:
    """The seat's own x01 game: one of a composite's, or the solo game itself."""
    games = getattr(game, "games", None)
    return games[seat] if type(games) is list else game


def _x01_count(game: object) -> tuple[int, int]:
    """Darts thrown and points left. Cricket has neither here."""
    if game is None:
        return 0, 0
    return _one_int(getattr(game, "darts", None), "darts"), _one_int(getattr(game, "score", None), "score")


def _check_x01(mp: dict[str, object], seats: int) -> None:
    _only(mp, {"start", "double_out", "catch_up", "double_in"})
    if "start" not in mp or "double_out" not in mp:
        raise RulesError("bad_mp", "x01 requires start and double_out")
    if "double_in" in mp and type(mp["double_in"]) is not bool:
        raise RulesError("bad_mp", "double_in must be a bool")
    # A signed game names its start and its out. The engine's 501 / double-out
    # defaults are not part of the token, so a missing key is bad_mp.
    if seats == 1:
        # X01.init reads int(start) and bool(double_out) and ignores catch_up.
        # A one-element list is not a solo start: int(list) throws, and
        # bool([False]) is True, which would coerce a list of outs. catch_up on
        # one seat would be signed and then ignored, so it is refused. It is
        # required once there is another seat: MultiPlayer defaults catch_up
        # True while the setup UI defaults False.
        if "catch_up" in mp:
            raise RulesError("bad_mp", "solo x01 ignores catch_up")
        if type(mp["start"]) is not int:
            raise RulesError("bad_mp", "solo start must be an int")
        if type(mp["double_out"]) is not bool:
            raise RulesError("bad_mp", "solo double_out must be a bool")
        return
    if type(mp.get("catch_up")) is not bool:
        raise RulesError("bad_mp", "multi-seat x01 requires catch_up bool")
    _start_form(mp["start"], seats)
    _out_form(mp["double_out"], seats)


def _check_match501(mp: dict[str, object], seats: int) -> None:
    # One seat is refused. Match501Mode would build it, but a match has an
    # opponent. There is no upper bound; the engine has none. legs_to_win 1
    # is still a match: the mode always sets elo, so the game is legged.
    if seats < 2:
        raise RulesError("bad_mp", "match501 needs at least two seats")
    _only(mp, {"start", "double_out", "legs_to_win", "double_in"})
    if "start" not in mp or "double_out" not in mp or "legs_to_win" not in mp:
        raise RulesError("bad_mp", "match501 requires start, double_out, legs_to_win")
    if "double_in" in mp and type(mp["double_in"]) is not bool:
        raise RulesError("bad_mp", "double_in must be a bool")
    ltw = mp["legs_to_win"]
    if type(ltw) is not int or ltw < 1:
        raise RulesError("bad_mp", "legs_to_win must be an int >= 1")
    _start_form(mp["start"], seats)
    _out_form(mp["double_out"], seats)


def _check_cricket(mp: dict[str, object], seats: int) -> None:
    # The engine accepts 1 to 4 players (an empty list becomes one default
    # name; five raises). Solo cricket is a real game: with nobody to compare
    # points against, closing all seven wins. Accepted here; the golden vectors
    # start at two seats.
    if seats > 4:
        raise RulesError("bad_mp", "cricket allows at most 4 seats")
    _only(mp, {"variant", "targets_mode", "targets"})
    variant = mp.get("variant")
    targets_mode = mp.get("targets_mode")
    if type(variant) is not str or variant not in VARIANTS:
        raise RulesError("bad_mp", "cricket variant must be score, noscore, or cutthroat")
    if type(targets_mode) is not str or targets_mode not in TARGETS_MODES:
        raise RulesError("bad_mp", "cricket targets_mode must be standard, random, or hidden")
    # No aliases and no coercion (normalize_variant would map False/0/"BULL").
    # Random and hidden without targets call generate_targets, a new board on
    # every replay. Refuse before the engine is built.
    if targets_mode == "standard":
        if "targets" in mp and mp["targets"] != list(TARGETS):
            raise RulesError("bad_mp", "standard targets must be the standard seven")
        return
    if not _targets_normal(mp.get("targets", None)):
        raise RulesError("bad_mp", "random or hidden cricket requires 7 pinned targets")


def _only(mp: dict[str, object], allowed: set[str]) -> None:
    extra = [k for k in mp if k not in allowed]
    if extra:
        raise RulesError("bad_mp", "mp key not allowed: %s" % ", ".join(sorted(extra)))


def _start_form(raw: object, seats: int) -> None:
    # A short list must not reach the engine: a missing index silently becomes 501.
    if type(raw) is int:
        return
    if type(raw) is list and len(raw) == seats and all(type(x) is int for x in raw):
        return
    raise RulesError("bad_mp", "start must be an int or one int per seat")


def _out_form(raw: object, seats: int) -> None:
    if type(raw) is bool:
        return
    if type(raw) is list and len(raw) == seats and all(type(x) is bool for x in raw):
        return
    raise RulesError("bad_mp", "double_out must be a bool or one bool per seat")


def _targets_normal(raw: object) -> bool:
    """Exactly 7 distinct entries in the engine's normal form: ints 1..20 and one ``\"Bull\"``.

    Order is kept (``normalize_targets`` keeps it too). ``\"BULL\"``, ``25``, and
    ``\"20\"`` are not that form and are refused rather than coerced.
    """
    if type(raw) is not list or len(raw) != 7:
        return False
    nums: set[int] = set()
    bulls = 0
    for item in raw:
        if item == "Bull":
            bulls += 1
        elif type(item) is int and 1 <= item <= 20 and item not in nums:
            nums.add(item)
        else:
            return False
    return bulls == 1 and len(nums) == 6


def _parse_visit(piece: str, seats: int) -> ParsedVisit:
    seat_s, colon, rest = piece.partition(":")
    if colon != ":" or _SEAT_RE.fullmatch(seat_s) is None:
        raise RulesError("bad_legs", "bad visit seat")
    seat = int(seat_s)
    if seat >= seats:
        raise RulesError("bad_legs", "visit seat out of range")
    # 1–3 tokens. An empty piece ("0:", "0:T20,", "0:T20,T20") is not a visit.
    toks = rest.split(",")
    if not 1 <= len(toks) <= 3 or any(_TOKEN_RE.fullmatch(tok) is None for tok in toks):
        raise RulesError("bad_legs", "bad visit tokens")
    return ParsedVisit(seat, tuple(toks))


def _seats_for_count(legs: object) -> int:
    """A seat bound wide enough to count ``!`` marks. The grammar still has to parse."""
    if type(legs) is not list:
        return 1
    hi = 1
    for leg in legs:
        if type(leg) is not dict:
            continue
        s = leg.get("s")
        if type(s) is int and not isinstance(s, bool) and s >= hi:
            hi = s + 1
        t = leg.get("t")
        if type(t) is not str:
            continue
        for piece in t.split("|"):
            seat_s = piece.split(":", 1)[0]
            if _SEAT_RE.fullmatch(seat_s) is not None and int(seat_s) >= hi:
                hi = int(seat_s) + 1
    return hi


def _over(game: object) -> bool:
    over = getattr(game, "is_over", None)
    if type(over) is not bool:
        raise RulesError("replay_mismatch", "engine is_over was not a bool")
    return over


def _pull(game: object) -> None:
    fn = getattr(game, "new_visit", None)
    if not isinstance(fn, _NoArg):
        raise RulesError("replay_mismatch", "engine has no new_visit")
    fn()


def _apply(game: object, throw: Throw) -> list[object]:
    fn = getattr(game, "apply_throw", None)
    if not isinstance(fn, _ThrowFn):
        raise RulesError("replay_mismatch", "engine has no apply_throw")
    evs = fn(throw)
    if type(evs) is not list:
        raise RulesError("replay_mismatch", "apply_throw did not return a list")
    return evs


def _expect_seat(game: object, want: int, what: str) -> None:
    cur = getattr(game, "cur", None)
    if type(cur) is not int or cur != want:
        raise RulesError("seat_mismatch", "%s: engine seat %r, legs say %s" % (what, cur, want))


def _apply_decider(game: object, evs: list[object], decider: int | None) -> None:
    # Copied from game_resume.replay_game. Do not drift from that block.
    if (decider is not None
            and any(getattr(e, "type", None) == "decider" for e in evs)
            and hasattr(game, "leg_starter")):
        players = getattr(game, "players", None)
        n_seats = max(len(players) if isinstance(players, list) else 1, 1)
        pick = int(decider) % n_seats
        setattr(game, "leg_starter", pick)
        setattr(game, "cur", pick)


def _match_leg(ev: object) -> tuple[int, int, int, str] | None:
    """One completed match leg, or None when ``ev`` is not one.

    ``leg_complete`` carries ``darts``; the match-winning ``game_over`` carries
    ``leg_darts``. A solo or cricket ``game_over`` has neither and is not a leg.
    A leg event with a missing field is ``replay_mismatch`` rather than dropped.
    """
    et = getattr(ev, "type", None)
    payload = getattr(ev, "payload", None)
    if et not in ("leg_complete", "game_over") or type(payload) is not dict:
        return None
    fields: dict[str, object] = {}
    for key, val in payload.items():
        if type(key) is not str:
            raise RulesError("replay_mismatch", "leg event")
        fields[key] = val
    if et == "game_over" and "leg_darts" not in fields:
        return None
    winner = fields.get("winner")
    darts = fields.get("darts") if et == "leg_complete" else fields.get("leg_darts")
    finish = fields.get("finish")
    out = fields.get("out")
    if type(winner) is not str or _SEAT_RE.fullmatch(winner) is None:
        raise RulesError("replay_mismatch", "leg event")
    if type(darts) is not int or type(finish) is not int or type(out) is not str:
        raise RulesError("replay_mismatch", "leg event")
    if out not in ("double", "straight"):
        raise RulesError("replay_mismatch", "leg event")
    return (int(winner), darts, finish, out)


def _x01_facts(game: object) -> tuple[int | None, int, str]:
    """Checkout still on this x01, its start, and its out. A won game has a finish."""
    finish = getattr(game, "finish", None)
    start = getattr(game, "start", None)
    out = getattr(game, "out", None)
    if type(start) is not int or type(out) is not str or out not in ("double", "straight"):
        raise RulesError("replay_mismatch", "x01 seat")
    if finish is not None and type(finish) is not int:
        raise RulesError("replay_mismatch", "finish")
    got = finish if type(finish) is int else None
    if getattr(game, "won", None) is True and got is None:
        raise RulesError("replay_mismatch", "finish")
    return (got, start, out)


def _snapshot(game: object, mode: str, seats: int, after_end: int, cor: int,
              rows: tuple[tuple[int, int, int, str], ...]) -> Replayed:
    # Only a match banks legs. A leg event from anything else is the engine
    # speaking a language this replay does not record.
    if mode == "match501":
        if not rows:
            raise RulesError("replay_mismatch", "leg event")
        return _snap_match(game, seats, after_end, cor, rows)
    if rows:
        raise RulesError("replay_mismatch", "leg event")
    if mode == "cricket":
        return _snap_cricket(game, seats, after_end, cor)
    if seats == 1:
        return _snap_solo(game, after_end, cor)
    return _snap_multi(game, seats, after_end, cor)


def _double_in_of(game: object) -> bool:
    """The game's double-in flag. Solo x01 carries it; a composite carries it on each seat."""
    flag = getattr(game, "double_in", None)
    if type(flag) is bool:
        return flag
    games = getattr(game, "games", None)
    if type(games) is list and games:
        flag = getattr(games[0], "double_in", None)
        if type(flag) is bool:
            return flag
    raise RulesError("replay_mismatch", "double_in")


def _snap_solo(game: object, after_end: int, cor: int) -> Replayed:
    # A solo checkout signs "win": 0. X01 has no _winner.
    won = getattr(game, "won", None) is True
    darts = _one_int(getattr(game, "darts", None), "darts")
    left = _one_int(getattr(game, "score", None), "score")
    finish, start, out = _x01_facts(game)
    return Replayed(
        over=True, win=0 if won else None, darts=[darts], legs=None, remaining=[left],
        points=None, closed=None, metric=[float(darts)] if won else [None],
        after_end=after_end, cor=cor, finish=[finish], starts=[start], outs=[out],
        double_in=_double_in_of(game))


def _snap_multi(game: object, seats: int, after_end: int, cor: int) -> Replayed:
    subs = _subs(game, seats)
    darts = [_one_int(getattr(g, "darts", None), "darts") for g in subs]
    left = [_one_int(getattr(g, "score", None), "score") for g in subs]
    metric: list[float | None] = []
    finished: list[int] = []
    finish: list[int | None] = []
    starts: list[int] = []
    outs: list[str] = []
    for g, n in zip(subs, darts):
        fin, start, out = _x01_facts(g)
        finish.append(fin)
        starts.append(start)
        outs.append(out)
        if getattr(g, "won", None) is True:
            metric.append(float(n))
            finished.append(n)
        else:
            metric.append(None)
    # The signed `win` for a casual multi-seat x01 race
    # is a draw when two or more seats checked out with the same best metric
    # (the same number of darts). The board's standings still name the lower
    # seat; this result does not.
    win = _winner_name(game, seats)
    if finished:
        best = min(finished)
        if sum(1 for n in finished if n == best) >= 2:
            win = None
    return Replayed(
        over=True, win=win, darts=darts, legs=None, remaining=left,
        points=None, closed=None, metric=metric, after_end=after_end, cor=cor,
        finish=finish, starts=starts, outs=outs, double_in=_double_in_of(game))


def _snap_match(game: object, seats: int, after_end: int, cor: int,
                rows: tuple[tuple[int, int, int, str], ...]) -> Replayed:
    # The winning leg is not banked (_bank_leg runs only when the match goes on).
    # Whole-match darts are the banked finished legs plus the leg still on the board.
    # Earlier legs are ``rows``: the subs were reset, so only the last leg is still there.
    subs = _subs(game, seats)
    banked = _banked_darts(game, seats)
    darts = [banked[j] + _one_int(getattr(subs[j], "darts", None), "darts") for j in range(seats)]
    left = [_one_int(getattr(g, "score", None), "score") for g in subs]
    finish: list[int | None] = []
    starts: list[int] = []
    outs: list[str] = []
    for g in subs:
        fin, start, out = _x01_facts(g)
        finish.append(fin)
        starts.append(start)
        outs.append(out)
    w = getattr(game, "_winner", None)
    return Replayed(
        over=True, win=w if type(w) is int else None, darts=darts,
        legs=_int_list(getattr(game, "legs", None), seats, "legs"), remaining=left,
        points=None, closed=None, metric=[None] * seats, after_end=after_end, cor=cor,
        finish=finish, starts=starts, outs=outs, leg_rows=rows,
        double_in=_double_in_of(game))


def _snap_cricket(game: object, seats: int, after_end: int, cor: int) -> Replayed:
    w = getattr(game, "_winner", None)
    fn = getattr(game, "player_metric", None)
    closed_fn = getattr(game, "all_closed", None)
    if not isinstance(fn, _IndexFn) or not isinstance(closed_fn, _IndexFn):
        raise RulesError("replay_mismatch", "cricket has no per-seat metric")
    metric: list[float | None] = []
    closed: list[bool] = []
    for i in range(seats):
        m = fn(i)
        c = closed_fn(i)
        if type(m) not in (int, float) or type(c) is not bool:
            raise RulesError("replay_mismatch", "cricket metric was not a number")
        metric.append(float(m))
        closed.append(c)
    variant = getattr(game, "variant", None)
    targets = getattr(game, "targets_mode", None)
    if type(variant) is not str or variant not in VARIANTS:
        raise RulesError("replay_mismatch", "variant")
    if type(targets) is not str or targets not in TARGETS_MODES:
        raise RulesError("replay_mismatch", "targets")
    return Replayed(
        over=True, win=w if type(w) is int else None,
        darts=_int_list(getattr(game, "darts", None), seats, "darts"), legs=None, remaining=None,
        points=_int_list(getattr(game, "points", None), seats, "points"), closed=closed,
        metric=metric, after_end=after_end, cor=cor, variant=variant, targets_mode=targets)


def _subs(game: object, seats: int) -> list[object]:
    games = getattr(game, "games", None)
    if type(games) is not list or len(games) != seats:
        raise RulesError("replay_mismatch", "engine seats do not match")
    return games


def _banked_darts(game: object, seats: int) -> list[int]:
    done = getattr(game, "_done", None)
    if done is None:
        return [0] * seats
    if type(done) is not list or len(done) != seats:
        raise RulesError("replay_mismatch", "banked legs do not match seats")
    out: list[int] = []
    for row in done:
        # leg_totals is (points, darts, first-nine points, first-nine darts).
        if type(row) is not list or len(row) < 2 or type(row[1]) is not int:
            raise RulesError("replay_mismatch", "banked darts were not an int")
        out.append(row[1])
    return out


def _winner_name(game: object, seats: int) -> int | None:
    # Casual x01 has no _winner. state()["winner"] is rank 1 of standings, and the
    # players we built are the seat indices "0" .. "n-1".
    fn = getattr(game, "state", None)
    if not isinstance(fn, _NoArg):
        raise RulesError("replay_mismatch", "engine has no state")
    st = fn()
    if type(st) is not dict:
        raise RulesError("replay_mismatch", "state() was not a dict")
    winner = st.get("winner")
    if winner is None:
        return None
    if type(winner) is not str or not winner.isdecimal():
        raise RulesError("replay_mismatch", "winner is not a seat index")
    w = int(winner)
    if not 0 <= w < seats:
        raise RulesError("replay_mismatch", "winner seat out of range")
    return w


def _one_int(raw: object, what: str) -> int:
    if type(raw) is not int:
        raise RulesError("replay_mismatch", "%s was not an int" % what)
    return raw


def _int_list(raw: object, n: int, what: str) -> list[int]:
    if type(raw) is not list or len(raw) != n or any(type(x) is not int for x in raw):
        raise RulesError("replay_mismatch", "%s was not an int per seat" % what)
    return [x for x in raw if type(x) is int]


def _lone_surrogate(text: str) -> bool:
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in text)


def _check_canon(obj: object, depth: int) -> None:
    """Refuse anything ``canonical_json`` will not emit. ``depth`` is the parent's level."""
    if obj is None or type(obj) is bool:
        return
    if type(obj) is str:
        if _lone_surrogate(obj):
            raise RulesError("not_canonical", "surrogate")
        return
    if type(obj) is int:
        if obj < -_CANON_INT or obj > _CANON_INT:
            raise RulesError("not_canonical", "int")
        return
    if type(obj) is list:
        if depth + 1 > _MAX_NESTING:
            raise RulesError("not_canonical", "depth")
        for item in obj:
            _check_canon(item, depth + 1)
        return
    if type(obj) is dict:
        if depth + 1 > _MAX_NESTING:
            raise RulesError("not_canonical", "depth")
        for key, val in obj.items():
            if type(key) is not str or not key.isascii():
                raise RulesError("not_canonical", "key")
            _check_canon(val, depth + 1)
        return
    raise RulesError("not_canonical", "type")


def canonical_json(obj: object) -> str:
    """Sorted keys, no whitespace, raw UTF-8. Floats, deep values, and big ints are refused.

    The allowed values are strings (no lone surrogates), JSON ints in
    ``±(2**53 - 1)`` inclusive, bools, None, lists, and dicts whose keys are ASCII.
    Nesting deeper than 32 containers is ``not_canonical``.
    """
    _check_canon(obj, 0)
    try:
        return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError, UnicodeEncodeError):
        raise RulesError("not_canonical", "dumps") from None


def _reject_json_number(_text: str) -> object:
    raise RulesError("not_canonical", "number")


def _reject_duplicate_keys(pairs: list[tuple[object, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, val in pairs:
        if type(key) is not str or key in out:
            raise RulesError("not_canonical", "duplicate key")
        out[key] = val
    return out


def _string_key_dict(raw: object, code: str) -> dict[str, object]:
    if type(raw) is not dict:
        raise RulesError(code, "object")
    out: dict[str, object] = {}
    for key, val in raw.items():
        if type(key) is not str:
            raise RulesError(code, "key")
        out[key] = val
    return out


def check_canonical(text: str) -> dict[str, object]:
    """Parse ``text`` and require it to be the canonical form of that object.

    ``NaN`` / ``Infinity``, floats, and duplicate keys are refused at parse time.
    Anything else that is not ``canonical_json`` of the parsed object, byte for
    byte, is ``not_canonical``. Never raises anything but ``RulesError``.
    """
    if type(text) is not str:
        raise RulesError("not_canonical", "text")
    try:
        parsed = json.loads(
            text,
            parse_constant=_reject_json_number,
            parse_float=_reject_json_number,
            object_pairs_hook=_reject_duplicate_keys,
        )
    except RulesError:
        raise
    except Exception:
        raise RulesError("not_canonical", "parse") from None
    try:
        obj = _string_key_dict(parsed, "not_canonical")
        dumped = canonical_json(obj)
    except RulesError:
        raise
    except Exception:
        raise RulesError("not_canonical", "dump") from None
    if dumped != text:
        raise RulesError("not_canonical", "bytes")
    return obj


def event_id(evt: Mapping[str, object]) -> str:
    """Lower-hex SHA-256 of NIP-01 ``[0, pubkey, created_at, kind, tags, content]``.

    No whitespace, tags in the event's own order, non-ASCII left as characters.
    Fields are not coerced: a bool stays a bool and a string stays a string.
    """
    payload = [0, evt["pubkey"], evt["created_at"], evt["kind"], evt["tags"], evt["content"]]
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def is_hex(value: object, n: int) -> bool:
    """True when ``value`` is ``n`` lower-case hex characters. No spaces, no newline."""
    if type(value) is not str or type(n) is not int or n < 1 or len(value) != n:
        return False
    return re.fullmatch(r"[0-9a-f]+", value) is not None


def is_hex64(value: object) -> bool:
    """64 lower-case hex characters: a pubkey or an event id."""
    return is_hex(value, 64)


def is_uint_str(value: object) -> bool:
    """A decimal integer string: ``0`` or digits with no leading zero, at most 20 digits.

    No sign, space, or underscore. Expiration tags (SIGNER_CONTRACT §4.1) are this shape.
    """
    if type(value) is not str or not 1 <= len(value) <= _UINT_STR_DIGITS:
        return False
    return re.fullmatch(r"0|[1-9][0-9]*", value) is not None


def _tags_ok(tags: object) -> bool:
    if type(tags) is not list:
        return False
    for tag in tags:
        if type(tag) is not list:
            return False
        for item in tag:
            if type(item) is not str or _lone_surrogate(item):
                return False
    return True


def _event_fields(evt: object) -> dict[str, object]:
    """The seven NIP-01 fields, or ``bad_event``.

    Exactly those keys: an extra field is not in the signed array. SIGNER_CONTRACT
    §2 names ``id``, ``pubkey``, ``created_at``, ``kind``, ``tags``, ``content``,
    and ``sig``, and does not say an unknown key is ignored.
    """
    if type(evt) is not dict:
        raise RulesError("bad_event", "not an object")
    out: dict[str, object] = {}
    for key, val in evt.items():
        if type(key) is not str:
            raise RulesError("bad_event", "field name")
        out[key] = val
    if set(out) != _EVENT_KEYS:
        raise RulesError("bad_event", "fields")
    if not is_hex64(out["id"]) or not is_hex64(out["pubkey"]) or not is_hex(out["sig"], 128):
        raise RulesError("bad_event", "hex")
    created = out["created_at"]
    kind = out["kind"]
    if type(created) is not int or created < 0:
        raise RulesError("bad_event", "created_at")
    if type(kind) is not int or kind < 0:
        raise RulesError("bad_event", "kind")
    if not _tags_ok(out["tags"]):
        raise RulesError("bad_event", "tags")
    content = out["content"]
    if type(content) is not str or _lone_surrogate(content):
        raise RulesError("bad_event", "content")
    return out


def set_schnorr_verifier(fn: _Schnorr | None) -> None:
    """Install ``fn(pubkey_hex, msg32, sig_hex) -> bool``, or clear it with ``None``.

    A hook wins over ``coincurve``. With neither, the signature check refuses.
    """
    global _schnorr_verifier
    _schnorr_verifier = fn


def verify_schnorr(pubkey_hex: str, msg32: bytes, sig_hex: str) -> bool:
    """BIP-340. The hook wins when set; otherwise lazy ``PublicKeyXOnly.verify(sig, msg)``.

    ``ImportError`` and every other failure return ``False``. Same call as
    ``trainer.identity.verify_event``.
    """
    fn = _schnorr_verifier
    if fn is not None:
        try:
            return bool(fn(pubkey_hex, msg32, sig_hex))
        except Exception:
            return False
    try:
        from coincurve import PublicKeyXOnly
        key = PublicKeyXOnly(bytes.fromhex(pubkey_hex))
        return bool(key.verify(bytes.fromhex(sig_hex), msg32))
    except Exception:
        return False


def check_event(evt: object, *, kinds: Collection[int] | None = None) -> dict[str, object]:
    """NIP-01 shape, then id, then signature, then ``kinds``.

    Shape is the seven fields above: lower-case hex, ``created_at`` and ``kind``
    each ``type is int`` and ``>= 0``, ``tags`` a list of lists of strings,
    ``content`` a string. The id must equal ``event_id``. The signature is over
    that 32-byte id. ``kinds``, when given, is applied only after a valid
    signature, so a bad signature of the wrong kind is ``bad_event``.
    """
    try:
        checked = _event_fields(evt)
    except RulesError:
        raise
    except Exception:
        raise RulesError("bad_event", "shape") from None
    try:
        eid = event_id(checked)
    except Exception:
        raise RulesError("bad_event", "id") from None
    claimed = checked["id"]
    if type(claimed) is not str or eid != claimed:
        raise RulesError("bad_event", "id")
    try:
        msg = bytes.fromhex(claimed)
    except Exception:
        raise RulesError("bad_event", "id") from None
    pubkey = checked["pubkey"]
    sig = checked["sig"]
    if type(pubkey) is not str or type(sig) is not str or not verify_schnorr(pubkey, msg, sig):
        raise RulesError("bad_event", "sig")
    if kinds is not None:
        kind = checked["kind"]
        if type(kind) is not int or kind not in kinds:
            raise RulesError("wrong_kind")
    return checked


# --- kind 31210 ---------------------------------------------------------------------------------
# Lifetimes match trainer/guest_pass.py. This module does not import it: central vendors
# this file alone. LAN check order matches guest_pass.check, with the pass content rules in
# place of "content must be empty".

_KIND_PASS = 31210
_MAX_GUEST_S = 24 * 3600 + 300   # guest_pass.MAX_GUEST_S
_CLOCK_SKEW_S = 300              # guest_pass.CLOCK_SKEW_S
_RESIDENT_MAX_S = 400 * 86400    # board self-issued pass, relative to created_at
DELEGATION_GRACE_S = 14 * 86400  # How late a timed or ended pass may still arrive.
_CONSENT_PREFIX = "ocd-consent:v1:"
_CONSENT_RE = re.compile(r"ocd-consent:v1:[0-9a-f]{64}")
_PASS_KINDS = frozenset({"guest", "home", "board_resident"})
_PATHS = frozenset({"lan", "board_resident", "embedded"})


@dataclass(frozen=True)
class PassView:
    """A kind-31210 pass that checked out. ``signer`` is ``evt.pubkey`` — the seat, never ``guest``."""

    pass_id: str
    signer: str
    grant_id: str
    guest: str
    venue: str
    name: str
    created_at: int
    expires_at: int | None
    permanent: bool
    consent: str | None
    pass_kind: str


@dataclass(frozen=True)
class _PassTags:
    grant_id: str
    guest: str
    venue: str
    name: str
    nonce: str
    expires_at: int | None
    permanent: bool


def _digits(prefix: str, parts: list[str]) -> str:
    msg = prefix + ":".join(parts)
    n = int.from_bytes(hashlib.sha256(msg.encode("utf-8")).digest()[:4], "big") % 10000
    return "%04d" % n


def _digit_part(value: object, *, lower: bool) -> str:
    if type(value) is not str:
        raise RulesError("bad_event", "digits")
    return value.lower() if lower else value


def check_digits_v1(guest_pk: object, nonce: object, rig_id: object, grant_id: object) -> str:
    """Four digits, byte-identical to ``guest_pass.check_digits`` (hex fields lower-cased, rig id not)."""
    return _digits("ocd-pass-check-v1:", [
        _digit_part(guest_pk, lower=True),
        _digit_part(nonce, lower=True),
        _digit_part(rig_id, lower=False),
        _digit_part(grant_id, lower=True),
    ])


def check_digits_v2(guest_pk: object, nonce: object, rig_id: object, grant_id: object,
                    rig_pk: object) -> str:
    """``ocd-pass-check-v2:`` with the same normalisation as v1, and the rig key lower-cased too."""
    return _digits("ocd-pass-check-v2:", [
        _digit_part(guest_pk, lower=True),
        _digit_part(nonce, lower=True),
        _digit_part(rig_id, lower=False),
        _digit_part(grant_id, lower=True),
        _digit_part(rig_pk, lower=True),
    ])


def consent_of(content: object, rig_pk: str | None = None) -> str | None:
    """The strict 3-part rule. ``""`` is play-only (None). Exact ``ocd-consent:v1:`` + 64 lower hex
    is that key. Anything else, including a trailing newline or an upper-case key, is ``bad_event``.

    ``rig_pk``, when passed, must already be 64 lower hex. It is not compared to the content:
    own-key versus another key is the caller's check (``wrong_rig_key`` / ``no_consent``).
    """
    if rig_pk is not None and not is_hex64(rig_pk):
        raise RulesError("bad_event", "rig_pk")
    if type(content) is not str:
        raise RulesError("bad_event", "content")
    if content == "":
        return None
    if _CONSENT_RE.fullmatch(content) is None:
        raise RulesError("bad_event", "content")
    return content[len(_CONSENT_PREFIX):]


def _clock(now: object) -> int | float:
    if type(now) is bool or not (type(now) is int or type(now) is float):
        raise RulesError("bad_event", "now")
    if type(now) is float and (now != now or now in (float("inf"), float("-inf"))):
        raise RulesError("bad_event", "now")
    if type(now) is int or type(now) is float:
        return now
    raise RulesError("bad_event", "now")


def _need_str(value: object, detail: str) -> str:
    if type(value) is not str:
        raise RulesError("bad_event", detail)
    return value


def _pairs(tags: object) -> list[list[str]]:
    """Eight tags, each exactly two strings. The board's first tag check."""
    if type(tags) is not list or len(tags) != 8:
        raise RulesError("bad_tags")
    out: list[list[str]] = []
    for tag in tags:
        if type(tag) is not list or len(tag) != 2:
            raise RulesError("bad_tags")
        key, val = tag[0], tag[1]
        if type(key) is not str or type(val) is not str:
            raise RulesError("bad_tags")
        out.append([key, val])
    return out


def _parse_tags(tags: object, *, allow_permanent: bool, length_gate: bool) -> _PassTags:
    """Tag shape, in ``guest_pass._pass_from_tags`` order up through the name.

    ``length_gate`` is the LAN guest route: a ``length`` tag is ``length_not_offered``
    before the rest of the shape is judged, which is the order the board uses.
    """
    pairs = _pairs(tags)
    if length_gate and pairs[3][0] == "length" and not allow_permanent:
        raise RulesError("length_not_offered")
    permanent = pairs[3][0] == "length"
    third = "length" if permanent else "expiration"
    names = [p[0] for p in pairs]
    if names != ["d", "guest", "venue", third, "scope", "scope", "name", "nonce"] \
            or pairs[4] != ["scope", "play"] or pairs[5] != ["scope", "stats:write"]:
        raise RulesError("bad_tags")
    if permanent:
        if pairs[3] != ["length", "permanent"]:
            raise RulesError("bad_tags")
        exp: int | None = None
    else:
        if not is_uint_str(pairs[3][1]):
            raise RulesError("bad_tags")
        exp = int(pairs[3][1])
    if not pairs[6][1].strip():
        raise RulesError("empty_name")
    return _PassTags(
        grant_id=pairs[0][1], guest=pairs[1][1], venue=pairs[2][1],
        name=pairs[6][1].strip(), nonce=pairs[7][1], expires_at=exp, permanent=permanent,
    )


def _lan_consent(content: str, pubkey: str, rig_pk: str) -> str | None:
    """Pass content, after the board-key invariant. The caller already refused ``pubkey == K``,
    including when content is empty, so empty content here is play-only.
    ``pubkey`` is unused here because that refusal already happened.
    """
    if content == "":
        return None
    own = _CONSENT_PREFIX + rig_pk
    if content == own:
        return rig_pk
    if _CONSENT_RE.fullmatch(content) is not None:
        raise RulesError("wrong_rig_key")
    raise RulesError("bad_event", "content")


def _lan_times(created: int, exp: int | None, now: object) -> None:
    """``guest_pass._pass_from_tags`` clock checks, same order, same codes."""
    clock = _clock(now)
    if exp is None:
        if created > clock + _CLOCK_SKEW_S:
            raise RulesError("bad_created")
        return
    if not created < exp <= created + _MAX_GUEST_S:
        raise RulesError("bad_expiry")
    if created > clock + _CLOCK_SKEW_S or exp > clock + _MAX_GUEST_S:
        raise RulesError("bad_expiry")
    if exp <= clock:
        raise RulesError("expired")


def _view(checked: dict[str, object], parsed: _PassTags, consent: str | None, pass_kind: str) -> PassView:
    pubkey = checked["pubkey"]
    created = checked["created_at"]
    eid = checked["id"]
    if type(pubkey) is not str or type(created) is not int or type(eid) is not str:
        raise RulesError("bad_event", "shape")
    if pass_kind not in _PASS_KINDS:
        raise RulesError("bad_event", "pass_kind")
    return PassView(
        pass_id=eid, signer=pubkey, grant_id=parsed.grant_id, guest=parsed.guest,
        venue=parsed.venue, name=parsed.name, created_at=created, expires_at=parsed.expires_at,
        permanent=parsed.permanent, consent=consent, pass_kind=pass_kind,
    )


def _resident_bounds(created: int, parsed: _PassTags) -> None:
    exp = parsed.expires_at
    if parsed.permanent or type(exp) is not int or not created < exp <= created + _RESIDENT_MAX_S:
        raise RulesError("bad_expiry")


def _embedded_bounds(created: int, parsed: _PassTags, rig_pk: str) -> str:
    """Embedded-pass tag-3 bounds relative to ``created_at`` only. No ``now``.

    A ``guest`` tag equal to ``K`` on a Home pass is ``wrong_guest``: that tag is the
    board-resident pass, and Home is a phone pass. A resident expiration uses the 400-day
    bound; a phone guest expiration uses 86700.
    """
    if parsed.permanent:
        if parsed.guest == rig_pk:
            raise RulesError("wrong_guest")
        return "home"
    exp = parsed.expires_at
    if parsed.guest == rig_pk:
        if type(exp) is not int or not created < exp <= created + _RESIDENT_MAX_S:
            raise RulesError("bad_expiry")
        return "board_resident"
    if type(exp) is not int or not created < exp <= created + _MAX_GUEST_S:
        raise RulesError("bad_expiry")
    return "guest"


def check_pass(evt: object, *, path: str, rig_pk: str, rig_id: str, now: object = None,
               guest_pk: str | None = None, nonce: str | None = None,
               allow_permanent: bool = False) -> PassView:
    """The pass, or ``RulesError(code)``.

    ``path="lan"`` is the updated ``guest_pass.check``: signature, kind, then the
    board-key invariant, then the content decision, then today's tag and clock order. A ``guest``
    tag equal to ``rig_pk`` is ``wrong_guest`` here even when it equals ``guest_pk`` — a
    resident pass is not a LAN pass, and the guest check still runs before expiry.
    On every path the ``pubkey == K`` check is its own statement, after
    the signature and before tags or content.

    ``path="board_resident"`` is the board-resident check. ``path="embedded"`` is the
    pass carried in a ``1701``: no challenge and no clock.
    """
    if path not in _PATHS or not is_hex64(rig_pk) or type(rig_id) is not str or type(allow_permanent) is not bool:
        raise RulesError("bad_event", "args")
    try:
        checked = check_event(evt, kinds={_KIND_PASS})
    except RulesError:
        raise
    except Exception:
        raise RulesError("bad_event", "event") from None
    pubkey = checked["pubkey"]
    content = checked["content"]
    created = checked["created_at"]
    if type(pubkey) is not str or type(content) is not str or type(created) is not int:
        raise RulesError("bad_event", "shape")
    if path == "lan":
        # Board-key invariant: K must never sign a player pass. Before content, so an
        # empty pass signed by K is rig_key_as_player, not play-only. The content
        # rules list empty content first; the invariant wins.
        if pubkey == rig_pk:
            raise RulesError("rig_key_as_player")
        consent = _lan_consent(content, pubkey, rig_pk)
        parsed = _parse_tags(checked["tags"], allow_permanent=allow_permanent, length_gate=True)
        if parsed.venue != rig_id:
            raise RulesError("wrong_venue")
        # Resident key, or not this challenge's guest key. Both are wrong_guest, and both
        # are before the nonce and the clock, so a wrong guest is wrong_guest rather than bad_expiry.
        challenge_guest = _need_str(guest_pk, "guest_pk")
        if parsed.guest == rig_pk or parsed.guest != challenge_guest:
            raise RulesError("wrong_guest")
        if parsed.nonce != _need_str(nonce, "nonce"):
            raise RulesError("wrong_nonce")
        _lan_times(created, parsed.expires_at, now)
        kind = "home" if parsed.permanent else "guest"
        return _view(checked, parsed, consent, kind)
    if path == "board_resident":
        # Board-key invariant, before tags and content. Its own check: the lan and
        # embedded copies are not this one.
        if pubkey == rig_pk:
            raise RulesError("rig_key_as_player")
        parsed = _parse_tags(checked["tags"], allow_permanent=True, length_gate=False)
        k = consent_of(content)
        if k != rig_pk:
            raise RulesError("wrong_rig_key" if k is not None else "bad_event")
        if parsed.guest != rig_pk:
            raise RulesError("wrong_guest")
        if parsed.venue != rig_id:
            raise RulesError("wrong_venue")
        _resident_bounds(created, parsed)
        return _view(checked, parsed, rig_pk, "board_resident")
    # embedded: the pass carried in a 1701. Board-key invariant before tags and content, then content,
    # venue, and the tag-3 bounds. Its own check, not the resident one.
    if pubkey == rig_pk:
        raise RulesError("rig_key_as_player")
    parsed = _parse_tags(checked["tags"], allow_permanent=True, length_gate=False)
    k = consent_of(content)
    if k != rig_pk:
        raise RulesError("no_consent")
    if parsed.venue != rig_id:
        raise RulesError("wrong_venue")
    kind = _embedded_bounds(created, parsed, rig_pk)
    return _view(checked, parsed, rig_pk, kind)


def _build_tags(grant_id: str, guest_pk: str, rig_id: str, exp: int | None, name: str,
                nonce: str) -> list[list[str]]:
    length = ["length", "permanent"] if exp is None else ["expiration", str(exp)]
    return [["d", grant_id], ["guest", guest_pk], ["venue", rig_id], length,
            ["scope", "play"], ["scope", "stats:write"], ["name", name], ["nonce", nonce]]


def _as_dict(value: object, detail: str) -> dict[str, object]:
    if type(value) is not dict:
        raise RulesError("bad_event", detail)
    out: dict[str, object] = {}
    for key, val in value.items():
        if type(key) is not str:
            raise RulesError("bad_event", detail)
        out[key] = val
    return out


def _py_int(value: object, detail: str) -> int:
    """``int`` for a real int or a decimal digit string. Bool is not an int."""
    if type(value) is int:
        return value
    if type(value) is str and is_uint_str(value):
        return int(value)
    raise RulesError("bad_event", detail)


def rebuild_answer(challenge: object, answer: object) -> dict[str, object]:
    """The Answer-QR event, same fields as ``guest_pass.rebuild`` for the same inputs.

    ``"c": 1`` (type ``int``, not ``bool``) together with a non-empty string ``rig_pk`` sets
    ``content`` to ``ocd-consent:v1:`` + that key. Otherwise ``content`` is ``""``, which is
    what ``guest_pass.rebuild`` hardcodes. The id is computed, never taken from the answer.
    """
    ch = _as_dict(challenge, "challenge")
    ans = _as_dict(answer, "answer")
    try:
        household = bool(ch.get("household"))
        exp = None if household else _py_int(ans["exp"], "exp")
        created = _py_int(ans["created_at"], "created_at")
        pubkey = _need_str(ans["pubkey"], "pubkey").lower()
        sig = _need_str(ans["sig"], "sig").lower()
        name = _need_str(ans["name"], "name")
        grant_id = _need_str(ch["grant_id"], "grant_id")
        guest_pk = _need_str(ch["guest_pk"], "guest_pk")
        rig_id = _need_str(ch["rig_id"], "rig_id")
        nonce = _need_str(ch["nonce"], "nonce")
    except RulesError:
        raise
    except Exception:
        raise RulesError("bad_event", "answer") from None
    c = ans.get("c")
    rig_pk = ch.get("rig_pk")
    if type(c) is int and c == 1 and type(rig_pk) is str and rig_pk != "":
        content = _CONSENT_PREFIX + rig_pk
    else:
        content = ""
    evt: dict[str, object] = {
        "kind": _KIND_PASS,
        "created_at": created,
        "content": content,
        "tags": _build_tags(grant_id, guest_pk, rig_id, exp, name, nonce),
        "pubkey": pubkey,
        "sig": sig,
    }
    evt["id"] = event_id(evt)
    return evt


# --- kind 1701 ---------------------------------------------------------------------------------
# The rig_keys and token binding are central's. This module only checks
# content.rig against a rig_id the caller already resolved. Kind 1706 reuses _result_content.

_KIND_RESULT = 1701
_KIND_AMEND = 1706
_AMEND_WINDOW_S = 86400  # created_at, or receipt times when orig.tu is true.
_UNPINNED = "ocd-unpinned-0"
_RESULT_KEYS = frozenset({
    "v", "gid", "rig", "mode", "rules", "mp", "outcome", "played_ts", "ended_ts",
    "dur", "pl", "legs", "win", "cor", "passes",
})
# A 1706 may change only legs, cor, win, dur, ended_ts, and outcome. Each name is
# its own check: dropping one lets that row through. Tags are the exact list, not
# a second pass over these keys.
_FROZEN_RESULT = ("v", "gid", "rig", "mode", "rules", "mp", "played_ts", "pl", "passes")
# The rows of a game are named after it: its id, then `-p<seat>`, `-l<leg>` or `-fin`, also stacked.
# `[0-9]` because Python's `\d` matches the digits of other scripts too.
_ROW_SUFFIX = re.compile(r"-(?:p[0-9]+|l[0-9]+|fin)")
MAX_RUN_ID = 128
_SEAT_SUFFIX = re.compile(r"-p(0|[1-9][0-9]*)\Z")
_SEAT_FIN_SUFFIX = re.compile(r"-p(0|[1-9][0-9]*)-fin\Z")
_LEG_SUFFIX = re.compile(r"-l([1-9][0-9]*)\Z")
_LEG_FIN_SUFFIX = re.compile(r"-l([1-9][0-9]*)-fin\Z")


@dataclass(frozen=True)
class _ResultTags:
    run: str
    mode: str
    pks: tuple[str, ...]
    eids: tuple[str, ...]
    ranked: bool
    tu: bool


@dataclass(frozen=True)
class _Consent:
    """One consenting pl seat. ``name`` is the pl string, compared to the raw name tag."""

    seat: int
    pk: str
    pass_id: str
    name: str


@dataclass(frozen=True)
class SeatView:
    """One pl seat. ``name`` is the pass's raw name tag; an anon seat has no pk, pass, or name."""

    seat: int
    pk: str | None
    pass_id: str | None
    name: str | None
    anon: bool


@dataclass(frozen=True)
class ResultView:
    """A kind-1701 that checked out, or the amended body of a kind-1706.

    ``pubkey`` is K. ``event_id`` is the event that was checked (the 1706, for an
    amendment). ``replayed`` is None when the rules were not replayed (abandoned,
    or not ``ocd-rules-1``).
    """

    event_id: str
    pubkey: str
    gid: str
    mode: str
    rules: str
    outcome: str
    played_ts: int
    ended_ts: int
    time_unknown: bool
    ranked: bool
    seats: tuple[SeatView, ...]
    replayed: Replayed | None


def _tag_pairs(tags: object) -> list[tuple[str, str]]:
    if type(tags) is not list:
        raise RulesError("bad_tags")
    out: list[tuple[str, str]] = []
    for tag in tags:
        if type(tag) is not list or len(tag) != 2:
            raise RulesError("bad_tags")
        name, val = tag[0], tag[1]
        if type(name) is not str or type(val) is not str:
            raise RulesError("bad_tags")
        out.append((name, val))
    return out


def _result_tags(tags: object) -> _ResultTags:
    """Result tag grammar. Counts of ``p`` and ``e`` match; seat order is the next step."""
    pairs = _tag_pairs(tags)
    if len(pairs) < 3 or pairs[0] != ("v", "1") or pairs[1][0] != "run" or pairs[2][0] != "m":
        raise RulesError("bad_tags")
    i = 3
    pks: list[str] = []
    while i < len(pairs) and pairs[i][0] == "p":
        if not is_hex64(pairs[i][1]):
            raise RulesError("bad_tags")
        pks.append(pairs[i][1])
        i += 1
    eids: list[str] = []
    while i < len(pairs) and pairs[i][0] == "e":
        if not is_hex64(pairs[i][1]):
            raise RulesError("bad_tags")
        eids.append(pairs[i][1])
        i += 1
    if len(pks) != len(eids):
        raise RulesError("bad_tags")
    ranked = False
    tu = False
    if i < len(pairs) and pairs[i][0] == "rk":
        if pairs[i] != ("rk", "1"):
            raise RulesError("bad_tags")
        ranked = True
        i += 1
    if i < len(pairs) and pairs[i][0] == "tu":
        if pairs[i] != ("tu", "1"):
            raise RulesError("bad_tags")
        tu = True
        i += 1
    if i < len(pairs) and pairs[i][0] == "ev":
        i += 1  # reserved: accept the tag, verify nothing about its value
    if i != len(pairs):
        raise RulesError("bad_tags")
    return _ResultTags(pairs[1][1], pairs[2][1], tuple(pks), tuple(eids), ranked, tu)


def _agree(body: dict[str, object], tags: _ResultTags) -> None:
    """``v``, ``gid``, ``mode``, and ``tu`` against the tags. Before the key-set check,
    so a missing ``v`` is ``bad_tags``. ``bool`` is the spec's tu test: ``1`` agrees
    with the tag and then fails the type check as ``bad_event``.
    """
    v = body.get("v")
    if type(v) is not int or v != 1:
        raise RulesError("bad_tags")
    gid = body.get("gid")
    mode = body.get("mode")
    if type(gid) is not str or gid != tags.run:
        raise RulesError("bad_tags")
    if type(mode) is not str or mode != tags.mode:
        raise RulesError("bad_tags")
    if bool(body.get("tu", False)) != tags.tu:
        raise RulesError("bad_tags")


def _result_keys(body: dict[str, object]) -> None:
    keys = set(body)
    if "tu" in keys:
        if body["tu"] is not True or keys != _RESULT_KEYS | {"tu"}:
            raise RulesError("bad_event", "keys")
        return
    if keys != _RESULT_KEYS:
        raise RulesError("bad_event", "keys")


def _take_str(body: dict[str, object], key: str) -> str:
    val = body[key]
    if type(val) is not str:
        raise RulesError("bad_event", key)
    return val


def _take_int(body: dict[str, object], key: str) -> int:
    val = body[key]
    if type(val) is not int:
        raise RulesError("bad_event", key)
    return val


def _str_int_map(raw: object, detail: str) -> dict[str, int] | None:
    """String keys to ints. ``None`` is no map. A ``None`` value is omitted.

    ``effective_end`` returns ``None`` for an open pass, and ``verify_result``
    takes that map as ``ends``. Omitting the key is the open pass. A bool is
    not an int. Any other non-int value is ``bad_event``.
    """
    if raw is None:
        return None
    if type(raw) is not dict:
        raise RulesError("bad_event", detail)
    out: dict[str, int] = {}
    for key, val in raw.items():
        if type(key) is not str or (val is not None and type(val) is not int):
            raise RulesError("bad_event", detail)
        if type(val) is int:
            out[key] = val
    return out


def _str_str_map(raw: object, detail: str) -> dict[str, str] | None:
    if raw is None:
        return None
    if type(raw) is not dict:
        raise RulesError("bad_event", detail)
    out: dict[str, str] = {}
    for key, val in raw.items():
        if type(key) is not str or type(val) is not str:
            raise RulesError("bad_event", detail)
        out[key] = val
    return out


def _read_pl(raw: object) -> list[_Consent | None]:
    """pl in seat order. None is an anon seat. One pass object per consenting seat
    is required later, not one per unique pass id (the spec says unique; a seat that
    repeats an id still carries its own copy, in pl order).
    """
    if type(raw) is not list or len(raw) == 0:
        raise RulesError("bad_event", "pl")
    out: list[_Consent | None] = []
    for i, item in enumerate(raw):
        if type(item) is not dict:
            raise RulesError("bad_event", "pl")
        obj = _string_key_dict(item, "bad_event")
        seat = obj.get("seat")
        if type(seat) is not int or seat != i:
            raise RulesError("bad_event", "seat")
        keys = set(obj)
        if keys == {"seat", "anon"}:
            if obj.get("anon") is not True:
                raise RulesError("bad_event", "anon")
            out.append(None)
            continue
        if keys != {"seat", "pk", "name", "pass"}:
            raise RulesError("bad_event", "pl")
        pk, name, pid = obj.get("pk"), obj.get("name"), obj.get("pass")
        if type(pk) is not str or not is_hex64(pk):
            raise RulesError("bad_event", "pl")
        if type(name) is not str or type(pid) is not str or not is_hex64(pid):
            raise RulesError("bad_event", "pl")
        out.append(_Consent(i, pk, pid, name))
    return out


def _raw_name(evt: dict[str, object]) -> str:
    """The name tag as signed. ``PassView.name`` is that tag stripped; the result check compares raw."""
    tags = evt.get("tags")
    if type(tags) is not list:
        raise RulesError("bad_event", "name")
    for tag in tags:
        if type(tag) is list and len(tag) >= 2 and tag[0] == "name" and type(tag[1]) is str:
            return tag[1]
    raise RulesError("bad_event", "name")


def _looks_like_key(name: str) -> bool:
    """``app/player_keys.looks_like_key``, re-implemented. This file is vendored alone.

    ``strip().lower()`` and then a ``p_``, ``k:``, or ``n:`` prefix.
    """
    return name.strip().lower().startswith(("p_", "k:", "n:"))


def _as_event(raw: object) -> dict[str, object]:
    if type(raw) is not dict:
        raise RulesError("bad_event", "passes")
    return _string_key_dict(raw, "bad_event")


def replay_1701(content: Mapping[str, object]) -> Replayed:
    """Result replay, steps 1–4b. Comparing ``win`` and refusing ``after_end``
    belong to ``verify_result``, not here.
    """
    try:
        mode = content["mode"]
        mp = content["mp"]
        pl = content["pl"]
        legs = content["legs"]
    except Exception:
        raise RulesError("bad_event", "content") from None
    if type(pl) is not list:
        raise RulesError("bad_event", "pl")
    return replay_legs(mode, mp, len(pl), legs)


def base_run(run_id: object) -> str:
    """Strip a stacked ``-pN`` / ``-lN`` / ``-fin`` suffix. See ``_ROW_SUFFIX``.

    From the end, one suffix at a time: a pattern that looks for the stack from the front reads a
    long id again from every suffix in it.
    """
    if type(run_id) is not str:
        raise RulesError("bad_event", "run_id")
    end = len(run_id)
    while (at := run_id.rfind("-", 0, end)) >= 0 and _ROW_SUFFIX.fullmatch(run_id, at, end):
        end = at
    return run_id[:end]


def _posted_key(start: int, out: str, double_in: bool = False) -> str | None:
    """``trainer/boards.board_key`` without importing it (this file is vendored alone).

    501 double-out is the bare ``x01`` board. Any other start keeps the number,
    and straight-out adds ``_so`` (501 straight is ``x01_501_so``, not ``x01_so``).
    Double-in never shares that board: 501 double-in double-out is ``x01_di``,
    and every other double-in key adds ``_di``.
    """
    if out == "double" and start == 501:
        key = "x01"
    elif out == "double":
        key = "x01_%d" % start
    elif out == "straight":
        key = "x01_%d_so" % start
    else:
        return None
    if double_in:
        return "x01_di" if key == "x01" else key + "_di"
    return key


def _run_shape(suffix: str) -> tuple[str, int | None] | None:
    """The run id's suffix, or None when it is not a row the board posts.

    ``-l0`` is not a leg. A stacked shape such as ``-p0-l1`` is not one either,
    even though ``base_run`` strips it.
    """
    if suffix == "":
        return ("bare", None)
    if suffix == "-fin":
        return ("fin", None)
    m = _SEAT_SUFFIX.fullmatch(suffix)
    if m is not None:
        return ("seat", int(m.group(1)))
    m = _SEAT_FIN_SUFFIX.fullmatch(suffix)
    if m is not None:
        return ("seat_fin", int(m.group(1)))
    m = _LEG_SUFFIX.fullmatch(suffix)
    if m is not None:
        return ("leg", int(m.group(1)))
    m = _LEG_FIN_SUFFIX.fullmatch(suffix)
    if m is not None:
        return ("leg_fin", int(m.group(1)))
    return None


def _x01_darts(rep: Replayed, board_key: str, seat: int) -> float | None:
    """Casual x01 darts, and only when this seat won on this board key."""
    if rep.starts is None or rep.outs is None or rep.metric is None:
        return None
    if seat >= len(rep.starts) or seat >= len(rep.outs) or seat >= len(rep.metric):
        return None
    if rep.metric[seat] is None:
        return None
    if _posted_key(rep.starts[seat], rep.outs[seat], rep.double_in is True) != board_key:
        return None
    return rep.metric[seat]


def _x01_finish_at(rep: Replayed, board_key: str, seat: int) -> float | None:
    # Highest Finish is the straight-in double-out board. A double-in checkout stays off it.
    if board_key != "x01_finish" or rep.finish is None or rep.outs is None:
        return None
    if rep.double_in is True:
        return None
    if seat >= len(rep.finish) or seat >= len(rep.outs):
        return None
    fin = rep.finish[seat]
    if rep.outs[seat] != "double" or fin is None or fin <= 0:
        return None
    return float(fin)


def _x01_metric(view: ResultView, rep: Replayed, board_key: str, kind: str,
                idx: int | None) -> float | None:
    # Solo posts the bare gid and ``-fin``. Multi posts ``-pN`` and ``-pN-fin``.
    # A match does not post a game-level x01 row; that is ``_match_metric``.
    n = len(view.seats)
    if kind == "bare" and n == 1:
        return _x01_darts(rep, board_key, 0)
    if kind == "fin" and n == 1:
        return _x01_finish_at(rep, board_key, 0)
    if kind == "seat" and n >= 2 and idx is not None and 0 <= idx < n:
        return _x01_darts(rep, board_key, idx)
    if kind == "seat_fin" and n >= 2 and idx is not None and 0 <= idx < n:
        return _x01_finish_at(rep, board_key, idx)
    return None


def _match_metric(rep: Replayed, board_key: str, kind: str, idx: int | None) -> float | None:
    if rep.leg_rows is None or rep.starts is None or idx is None:
        return None
    if kind not in ("leg", "leg_fin") or idx < 1 or idx > len(rep.leg_rows):
        return None
    seat, darts, finish, out = rep.leg_rows[idx - 1]
    if kind == "leg_fin":
        if rep.double_in is True:
            return None
        if board_key != "x01_finish" or out != "double" or finish <= 0:
            return None
        return float(finish)
    if seat < 0 or seat >= len(rep.starts):
        return None
    if _posted_key(rep.starts[seat], out, rep.double_in is True) != board_key:
        return None
    return float(darts)


def _cricket_metric(view: ResultView, rep: Replayed, board_key: str, kind: str,
                    idx: int | None) -> float | None:
    # score.py posts ``<gid>-pN`` on the ``cricket`` board, standard targets only.
    # noscore needs the seat closed; cutthroat needs a winner of a game with an opponent.
    if board_key != "cricket" or kind != "seat" or idx is None:
        return None
    if rep.targets_mode != "standard" or rep.variant not in ("score", "noscore", "cutthroat"):
        return None
    n = len(view.seats)
    if not 0 <= idx < n or idx >= len(rep.metric) or rep.metric[idx] is None:
        return None
    if rep.variant == "noscore":
        if rep.closed is None or idx >= len(rep.closed) or rep.closed[idx] is not True:
            return None
    elif rep.variant == "cutthroat" and (n < 2 or rep.win != idx):
        return None
    return rep.metric[idx]


def replayed_metric(view: object, board_key: object, run_id: object) -> float | None:
    """The metric the board would post for this row, or None when the row is not one.

    None is not a raise. ``check_metric`` turns None, and a claimed value that
    disagrees, into ``metric_mismatch``.
    """
    try:
        return _replayed_metric(view, board_key, run_id)
    except Exception:
        return None


def _replayed_metric(view: object, board_key: object, run_id: object) -> float | None:
    if type(view) is not ResultView or type(board_key) is not str or type(run_id) is not str:
        return None
    rep = view.replayed
    if rep is None or view.rules != RULES_ID or view.outcome != "finished":
        return None
    if base_run(run_id) != view.gid or not run_id.startswith(view.gid):
        return None
    shape = _run_shape(run_id[len(view.gid):])
    if shape is None:
        return None
    kind, idx = shape
    if view.mode == "cricket":
        return _cricket_metric(view, rep, board_key, kind, idx)
    if view.mode == "match501":
        return _match_metric(rep, board_key, kind, idx)
    if view.mode == "x01":
        return _x01_metric(view, rep, board_key, kind, idx)
    return None


def check_metric(view: object, board_key: object, run_id: object, claimed: object) -> None:
    """``metric_mismatch`` when the row is not replayed, or the claim is off by more than 1e-6.

    A bool is not a metric. NaN and infinity are not a metric.
    """
    got = replayed_metric(view, board_key, run_id)
    if type(claimed) is not int and type(claimed) is not float:
        raise RulesError("metric_mismatch")
    number = float(claimed)
    if got is None or not math.isfinite(number) or abs(number - got) > 1e-6:
        raise RulesError("metric_mismatch")


def _windows(played: int, ended: int, created_at: int, receive_ts: int | None,
             consenting: list[_Consent], views: list[PassView],
             ends: dict[str, int] | None) -> None:
    """Result window check, skipped entirely when ``tu`` is true.

    Each bound is its own refusal, so a row can break exactly one: played before
    the pass, played after expiry, played at an effective end (``ended``), played
    after ``ended_ts``, ``ended_ts`` after ``created_at`` + 300, ``created_at``
    after ``receive_ts`` + 300. ``ends`` is pass id to effective end.
    """
    for seat, view in zip(consenting, views):
        if played < view.created_at - _CLOCK_SKEW_S:
            raise RulesError("outside_window")
        if view.expires_at is not None and played > view.expires_at:
            raise RulesError("outside_window")
        if ends is not None and seat.pass_id in ends and played >= ends[seat.pass_id]:
            raise RulesError("ended")
    if played > ended:
        raise RulesError("outside_window")
    if ended > created_at + _CLOCK_SKEW_S:
        raise RulesError("outside_window")
    if receive_ts is not None and created_at > receive_ts + _CLOCK_SKEW_S:
        raise RulesError("outside_window")


def _grace(receive_ts: int | None, grace_s: int, consenting: list[_Consent],
           views: list[PassView], ends: dict[str, int] | None) -> None:
    """Result lateness check. Runs when ``tu`` is true: the window check is skipped, this is lateness.

    A pass with neither an expiry nor an end is not grace-bounded. Expiry is
    checked before the end when a pass has both.
    """
    if receive_ts is None:
        return
    for seat, view in zip(consenting, views):
        if view.expires_at is not None and receive_ts > view.expires_at + grace_s:
            raise RulesError("too_late")
        if ends is not None and seat.pass_id in ends and receive_ts > ends[seat.pass_id] + grace_s:
            raise RulesError("too_late")


def _opt_receive(value: object, detail: str) -> int | None:
    """A receipt time. ``None`` means the caller has none. ``bool`` is not an int."""
    if value is None:
        return None
    if type(value) is int:
        return value
    raise RulesError("bad_event", detail)


def _result_args(rig_id: object, receive_ts: object, ends: object, known_passes: object,
                 grace_s: object,
                 ) -> tuple[str | None, int | None, dict[str, int] | None, dict[str, str] | None, int]:
    """Caller arguments. A wrong type is ``bad_event``, before the event is read."""
    rid: str | None
    if rig_id is None:
        rid = None
    elif type(rig_id) is str:
        rid = rig_id
    else:
        raise RulesError("bad_event", "rig_id")
    recv = _opt_receive(receive_ts, "receive_ts")
    if type(grace_s) is not int:
        raise RulesError("bad_event", "grace_s")
    if grace_s < 0:
        raise RulesError("bad_event", "grace_s")
    return rid, recv, _str_int_map(ends, "ends"), _str_str_map(known_passes, "known_passes"), grace_s


def _result_content(checked: dict[str, object], rig_id: str | None, recv: int | None,
                    end_map: dict[str, int] | None, known: dict[str, str] | None,
                    grace_s: int) -> ResultView:
    """Result checks from tags and canonical body through replay, on an event ``check_event`` accepted.

    Kind 1701 passes its own tags. Kind 1706 passes those tags with the trailing
    ``corrects`` already removed, so this function stays the one copy of the checks.
    """
    tags = _result_tags(checked["tags"])
    content = checked["content"]
    if type(content) is not str:
        raise RulesError("bad_event", "content")
    body = check_canonical(content)
    _agree(body, tags)
    _result_keys(body)
    gid = _take_str(body, "gid")
    # An id that ends like the id of one of the game's rows would name two things.
    if not 1 <= len(gid) <= MAX_RUN_ID or base_run(gid) != gid:
        raise RulesError("bad_event", "gid")
    mode = _take_str(body, "mode")
    rules = _take_str(body, "rules")
    # Unknown rules, and ocd-rules-1 on a mode that has no frozen vectors, are
    # bad_mp. check_mp would say bad_mode for an unknown mode; that is the wrong code.
    if rules not in (RULES_ID, _UNPINNED):
        raise RulesError("bad_mp", "rules")
    if rules == RULES_ID and mode not in PINNED_MODES:
        raise RulesError("bad_mp", "mode")
    outcome = _take_str(body, "outcome")
    if outcome not in ("finished", "abandoned"):
        raise RulesError("bad_event", "outcome")
    played = _take_int(body, "played_ts")
    ended = _take_int(body, "ended_ts")
    dur = _take_int(body, "dur")
    if dur != max(0, ended - played):
        raise RulesError("bad_event", "dur")
    cor = _take_int(body, "cor")
    if cor < 0:
        raise RulesError("bad_event", "cor")
    raw_win = body["win"]
    win: int | None
    if raw_win is None:
        win = None
    elif type(raw_win) is int:
        win = raw_win
    else:
        raise RulesError("bad_event", "win")
    rig = _take_str(body, "rig")
    if rig_id is not None and rig != rig_id:
        raise RulesError("wrong_rig")
    pl = _read_pl(body["pl"])
    consenting: list[_Consent] = []
    for seat in pl:
        if seat is not None:
            consenting.append(seat)
    passes = body["passes"]
    if type(passes) is not list or len(passes) != len(consenting):
        raise RulesError("bad_event", "passes")
    pubkey = checked["pubkey"]
    if type(pubkey) is not str:
        raise RulesError("bad_event", "pubkey")
    views: list[PassView] = []
    raw_names: list[str] = []
    for seat, raw in zip(consenting, passes):
        embedded = _as_event(raw)
        # Byte string first, so a pass check_pass accepts is still comparable.
        text = canonical_json(embedded)
        view = check_pass(embedded, path="embedded", rig_pk=pubkey, rig_id=rig)
        if view.pass_id != seat.pass_id:
            raise RulesError("bad_event", "passes")
        if view.signer != seat.pk:
            raise RulesError("npub_mismatch")
        raw_name = _raw_name(embedded)
        # Raw tag, not PassView.name (that one is stripped). "Jöhn " is not "Jöhn".
        if seat.name != raw_name:
            raise RulesError("npub_mismatch")
        if _looks_like_key(raw_name):
            raise RulesError("name_reserved")
        if known is not None and seat.pass_id in known and known[seat.pass_id] != text:
            raise RulesError("npub_mismatch")
        views.append(view)
        raw_names.append(raw_name)
    if list(tags.pks) != [s.pk for s in consenting] or list(tags.eids) != [s.pass_id for s in consenting]:
        raise RulesError("bad_tags")
    n = len(pl)
    if outcome == "finished" and win is not None and not 0 <= win < n:
        raise RulesError("bad_event", "win")
    legs = body["legs"]
    if type(legs) is not list:
        raise RulesError("bad_event", "legs")
    if outcome == "finished" and len(legs) == 0:
        raise RulesError("bad_legs", "empty")
    if len(legs) == 0:
        # parse_legs refuses an empty list. Abandoned with no darts is the one empty legs.
        if cor != 0:
            raise RulesError("bad_legs", "cor")
    else:
        parse_legs(legs, n)
        if cor != count_corrected(legs):
            raise RulesError("bad_legs", "cor")
    mp = body["mp"]
    if rules == RULES_ID:
        check_mp(mode, mp, n)
    elif type(mp) is not dict:
        raise RulesError("bad_event", "mp")
    created_at = checked["created_at"]
    if type(created_at) is not int:
        raise RulesError("bad_event", "created_at")
    time_unknown = body.get("tu") is True
    if not time_unknown:
        _windows(played, ended, created_at, recv, consenting, views, end_map)
    _grace(recv, grace_s, consenting, views, end_map)
    replayed: Replayed | None = None
    if rules == RULES_ID and outcome == "finished":
        replayed = replay_1701(body)
        # The spec compares win only when it is not None. That would let a decided
        # game be signed with no winner. Fail closed: win
        # equals the replayed winner, and null only when the replay has none.
        if win != replayed.win:
            raise RulesError("replay_mismatch", "win")
        if replayed.after_end > 0:
            raise RulesError("replay_mismatch", "after_end")
    elif outcome == "abandoned" and win is not None:
        raise RulesError("replay_mismatch", "win")
    seats: list[SeatView] = []
    seen = 0
    for seat in pl:
        if seat is None:
            seats.append(SeatView(len(seats), None, None, None, True))
            continue
        seats.append(SeatView(seat.seat, seat.pk, seat.pass_id, raw_names[seen], False))
        seen += 1
    eid = checked["id"]
    if type(eid) is not str:
        raise RulesError("bad_event", "id")
    return ResultView(
        event_id=eid, pubkey=pubkey, gid=gid, mode=mode, rules=rules, outcome=outcome,
        played_ts=played, ended_ts=ended, time_unknown=time_unknown, ranked=tags.ranked,
        seats=tuple(seats), replayed=replayed,
    )


def _verify_result(evt: object, rig_id: object, receive_ts: object, ends: object,
                   known_passes: object, grace_s: object) -> ResultView:
    rid, recv, end_map, known, grace = _result_args(
        rig_id, receive_ts, ends, known_passes, grace_s)
    checked = check_event(evt, kinds={_KIND_RESULT})
    return _result_content(checked, rid, recv, end_map, known, grace)


def verify_result(evt: object, *, rig_id: str | None = None, receive_ts: int | None = None,
                  ends: Mapping[str, int | None] | None = None,
                  known_passes: Mapping[str, str] | None = None,
                  grace_s: int = DELEGATION_GRACE_S) -> ResultView:
    """Kind 1701 result checks, in order. The first failure wins.

    ``rig_id`` set means step 3's ``content.rig`` comparison only. ``ends`` is
    pass id to effective end, already computed by the caller. A
    ``None`` value is an open pass (``effective_end`` returns ``None``). ``tu``
    skips step 5 and does not skip step 6. No clock: every time is an argument.
    """
    try:
        return _verify_result(evt, rig_id, receive_ts, ends, known_passes, grace_s)
    except RulesError:
        raise
    except Exception:
        raise RulesError("bad_event", "result") from None


__all__ = ["RULES_ID", "PINNED_MODES", "RulesError", "ParsedVisit", "ParsedLeg", "Replayed",
           "check_mp", "parse_legs", "token_throw", "count_corrected", "replay_legs",
           "canonical_json", "check_canonical", "event_id", "check_event",
           "verify_schnorr", "set_schnorr_verifier", "is_hex64", "is_hex", "is_uint_str",
           "PassView", "check_digits_v1", "check_digits_v2", "consent_of", "check_pass",
           "rebuild_answer", "DELEGATION_GRACE_S", "SeatView", "ResultView",
           "verify_result", "replay_1701", "base_run", "replayed_metric", "check_metric"]


# --- kind 1703 and 1716 ------------------------------------------------------------------------
# Clock-free: every time is an argument. Refusal order is the numbered order below; the first
# rule that fails is the code. §7 names no code for an unknown 1703 signer, a pass id that is
# not this pass, or a non-empty content, so those are bad_event.
# check_pass_end:
#   1. check_event(kinds={1703})                 bad_event, then wrong_kind
#   2. content == ""                             else bad_event
#   3. tags ["e", 64 lower hex], ["venue", str], optional ["purge", "1"]
#                                                else bad_tags. The purge tag is accepted and ignored.
#   4. check_event(pass, kinds={31210})          the pass's own bad_event / wrong_kind
#   5. e tag == event_id(pass)                   else bad_event
#   6. venue == the pass's first ["venue", str]  else wrong_venue (no such tag: wrong_venue)
#   7. signer == pass.pubkey → player; else the K in a consent content → board;
#      else bad_event. A play-only pass (content "") has no K, so only its player can end it.
#      The player match is decided before consent_of, so a player can end a pass whose
#      content is not a consent string.
#   8. created_at < pass.created_at              end_before_pass. Equal is allowed.
# check_retirement:
#   1. check_event(kinds={1716})                 bad_event, then wrong_kind
#   2. content == ""                             else bad_event
#   3. tags exactly ["p", str], ["venue", str]   else bad_tags
#   4. p is 64 lower hex and is not the signer   else bad_replacement
#   5. old_k given: signer == old_k              else wrong_rig (the wrong key).
#      An old_k that is not 64 lower hex is bad_event.
#   6. rig_id given: venue == rig_id             else wrong_venue. A non-str rig_id is bad_event.
#   7. max_result_ts given: created_at >= it     else bad_replacement.
#      created_at is max(now, the newest created_at of this K's own 1701/1706).
#      A retirement older than that newest result is the invalid one. Equality stands:
#      outbox survival accepts a result with created_at <= the retirement. A non-unix
#      max_result_ts (bool, float, negative) is bad_event.
# effective_end ignores an end that check_pass_end refuses. Callers are expected to pass
# only valid ends; ignoring is the choice so one bad end cannot raise or erase the others.
# key_live decides only what the events say. Central's rig_keys history and revocations
# (dropped_how == "revoked") are a central history and are not visible here.

_KIND_END = 1703
_KIND_RETIRE = 1716


@dataclass(frozen=True)
class EndView:
    """A kind-1703 end that checked out. ``by`` is ``"player"`` or ``"board"``."""

    end_id: str
    pass_id: str
    by: str
    created_at: int


@dataclass(frozen=True)
class RetireView:
    """A kind-1716 retirement that checked out. ``signer`` is the old K; ``new_k`` replaces it."""

    retire_id: str
    new_k: str
    signer: str
    venue: str
    created_at: int


def _unix(value: object, detail: str) -> int:
    """A non-negative ``int``. ``bool`` is not an int."""
    if type(value) is not int or value < 0:
        raise RulesError("bad_event", detail)
    return value


def _opt_unix(value: object, detail: str) -> int | None:
    if value is None:
        return None
    return _unix(value, detail)


def _opt_hex64(value: object, detail: str) -> str | None:
    if value is None:
        return None
    if type(value) is not str or not is_hex64(value):
        raise RulesError("bad_event", detail)
    return value


def _opt_text(value: object, detail: str) -> str | None:
    if value is None:
        return None
    if type(value) is not str:
        raise RulesError("bad_event", detail)
    return value


def _items(value: object, detail: str) -> list[object]:
    if type(value) is list or type(value) is tuple:
        return list(value)
    raise RulesError("bad_event", detail)


def _seen_map(value: object) -> dict[str, int] | None:
    """``end id → received unix seconds``. ``None`` means every player end is offline."""
    if value is None:
        return None
    if type(value) is not dict:
        raise RulesError("bad_event", "first_seen")
    out: dict[str, int] = {}
    for key, val in value.items():
        if type(key) is not str or not is_hex64(key):
            raise RulesError("bad_event", "first_seen")
        out[key] = _unix(val, "first_seen")
    return out


def _str_field(evt: dict[str, object], key: str) -> str:
    val = evt[key]
    if type(val) is not str:
        raise RulesError("bad_event", key)
    return val


def _int_field(evt: dict[str, object], key: str) -> int:
    val = evt[key]
    if type(val) is not int:
        raise RulesError("bad_event", key)
    return val


def _first_tag(tags: object, name: str) -> str | None:
    """The value of the first ``[name, str]`` tag, or None when the pass has none."""
    if type(tags) is not list:
        return None
    for tag in tags:
        if type(tag) is not list or len(tag) != 2:
            continue
        key, val = tag[0], tag[1]
        if key == name and type(val) is str:
            return val
    return None


def _expiration(tags: object) -> int | None:
    """The first ``["expiration", uint]`` tag, or None. A permanent pass has no such tag."""
    if type(tags) is not list:
        return None
    for tag in tags:
        if type(tag) is not list or len(tag) != 2 or tag[0] != "expiration":
            continue
        if is_uint_str(tag[1]):
            raw = tag[1]
            if type(raw) is str:
                return int(raw)
    return None


def _end_tags(tags: object) -> tuple[str, str]:
    if type(tags) is not list or not (len(tags) == 2 or len(tags) == 3):
        raise RulesError("bad_tags")
    e_tag, venue_tag = tags[0], tags[1]
    if type(e_tag) is not list or len(e_tag) != 2 or e_tag[0] != "e" or not is_hex64(e_tag[1]):
        raise RulesError("bad_tags")
    if type(venue_tag) is not list or len(venue_tag) != 2 or venue_tag[0] != "venue":
        raise RulesError("bad_tags")
    venue = venue_tag[1]
    if type(venue) is not str:
        raise RulesError("bad_tags")
    if len(tags) == 3 and tags[2] != ["purge", "1"]:
        raise RulesError("bad_tags")
    e_val = e_tag[1]
    if type(e_val) is not str:
        raise RulesError("bad_tags")
    return e_val, venue


def _retire_tags(tags: object) -> tuple[object, str]:
    """Tag shape only. Whether ``p`` is a key is the next check (``bad_replacement``)."""
    if type(tags) is not list or len(tags) != 2:
        raise RulesError("bad_tags")
    p_tag, venue_tag = tags[0], tags[1]
    if type(p_tag) is not list or len(p_tag) != 2 or p_tag[0] != "p":
        raise RulesError("bad_tags")
    if type(venue_tag) is not list or len(venue_tag) != 2 or venue_tag[0] != "venue":
        raise RulesError("bad_tags")
    venue = venue_tag[1]
    if type(venue) is not str:
        raise RulesError("bad_tags")
    return p_tag[1], venue


def _pass_end(end_evt: object, pass_evt: object) -> EndView:
    checked = check_event(end_evt, kinds={_KIND_END})
    if _str_field(checked, "content") != "":
        raise RulesError("bad_event", "content")
    pass_id, venue = _end_tags(checked["tags"])
    passed = check_event(pass_evt, kinds={_KIND_PASS})
    if pass_id != _str_field(passed, "id") or pass_id != event_id(passed):
        raise RulesError("bad_event", "pass")
    pass_venue = _first_tag(passed["tags"], "venue")
    if pass_venue is None or venue != pass_venue:
        raise RulesError("wrong_venue")
    signer = _str_field(checked, "pubkey")
    if signer == _str_field(passed, "pubkey"):
        by = "player"
    else:
        named = consent_of(_str_field(passed, "content"))
        if named is None or signer != named:
            raise RulesError("bad_event", "signer")
        by = "board"
    created = _int_field(checked, "created_at")
    if created < _int_field(passed, "created_at"):
        raise RulesError("end_before_pass")
    return EndView(end_id=_str_field(checked, "id"), pass_id=pass_id, by=by, created_at=created)


def check_pass_end(end_evt: object, pass_evt: object) -> EndView:
    """The end of this pass, or ``RulesError`` in the order on this section.

    ``["purge", "1"]`` may sit after the venue tag. The check accepts it and does not read it.
    """
    try:
        return _pass_end(end_evt, pass_evt)
    except RulesError:
        raise
    except Exception:
        raise RulesError("bad_event", "end") from None


def _one_effective(view: EndView, seen: dict[str, int] | None, max_result_ts: int | None) -> int:
    """Player: ``max(created_at, first_seen[end_id])`` when that key is present, else ``created_at``.

    Board: ``max(created_at, max_result_ts)`` when that argument is present, else ``created_at``.
    A player end does not read ``max_result_ts``. A board end does not read ``first_seen``.
    """
    if view.by == "player":
        if seen is not None and view.end_id in seen:
            return max(view.created_at, seen[view.end_id])
        return view.created_at
    if view.by == "board":
        if max_result_ts is not None:
            return max(view.created_at, max_result_ts)
        return view.created_at
    raise RulesError("bad_event", "by")


def effective_end(pass_evt: object, ends: object, *, first_seen: object = None,
                  max_result_ts: object = None) -> int | None:
    """The pass's effective end, or None when it is still open.

    The earliest of: each valid end's effective time, and the pass's ``expiration``
    tag when it has one. An end ``check_pass_end`` refuses is ignored. ``first_seen`` is a
    dict of end id to the unix time that end was first seen (central's ``received_ts``);
    a missing key is the offline rule for that end. ``max_result_ts`` is the newest
    ``created_at`` of this K's own ``1701`` / ``1706`` carrying the pass, one number for
    every board end. A valid input does not raise. A bad argument raises ``bad_event``.
    """
    try:
        items = _items(ends, "ends")
        seen = _seen_map(first_seen)
        floor = _opt_unix(max_result_ts, "max_result_ts")
        passed = check_event(pass_evt, kinds={_KIND_PASS})
        times: list[int] = []
        exp = _expiration(passed["tags"])
        if exp is not None:
            times.append(exp)
        for item in items:
            try:
                view = check_pass_end(item, pass_evt)
            except RulesError:
                continue
            times.append(_one_effective(view, seen, floor))
        if not times:
            return None
        return min(times)
    except RulesError:
        raise
    except Exception:
        raise RulesError("bad_event", "effective") from None


def _retirement(evt: object, old_k: object, rig_id: object, max_result_ts: object) -> RetireView:
    checked = check_event(evt, kinds={_KIND_RETIRE})
    if _str_field(checked, "content") != "":
        raise RulesError("bad_event", "content")
    raw_k, venue = _retire_tags(checked["tags"])
    signer = _str_field(checked, "pubkey")
    if type(raw_k) is not str or not is_hex64(raw_k) or raw_k == signer:
        raise RulesError("bad_replacement")
    new_k = raw_k
    want = _opt_hex64(old_k, "old_k")
    if want is not None and signer != want:
        raise RulesError("wrong_rig")
    want_rig = _opt_text(rig_id, "rig_id")
    if want_rig is not None and venue != want_rig:
        raise RulesError("wrong_venue")
    created = _int_field(checked, "created_at")
    floor = _opt_unix(max_result_ts, "max_result_ts")
    if floor is not None and created < floor:
        raise RulesError("bad_replacement", "result")
    return RetireView(
        retire_id=_str_field(checked, "id"), new_k=new_k, signer=signer,
        venue=venue, created_at=created,
    )


def check_retirement(evt: object, *, old_k: object = None, rig_id: object = None,
                     max_result_ts: object = None) -> RetireView:
    """The retirement, or ``RulesError`` in the order on this section.

    ``old_k``, ``rig_id``, and ``max_result_ts`` are optional. Omitted, that check is skipped,
    which is what ``key_live`` does: it can only see the event.
    """
    try:
        return _retirement(evt, old_k, rig_id, max_result_ts)
    except RulesError:
        raise
    except Exception:
        raise RulesError("bad_event", "retirement") from None


def key_live(k: object, created_at: object, retirements: object) -> bool:
    """Whether a result signed by ``k`` at ``created_at`` is still acceptable (R2 outbox survival).

    True when ``k`` has no valid kind-1716 retirement, or ``created_at`` is at or before the
    earliest such retirement. A retirement is valid when ``check_retirement`` accepts the
    event alone (no ``old_k``, ``rig_id``, or ``max_result_ts``) and its signer is ``k``.
    Anything ``check_retirement`` refuses is ignored, so a retirement that names itself does
    not kill the key. Two valid retirements of the same key use the earlier ``created_at``:
    the first drop is the one results are accepted up to. A revoked key is not represented
    in the events; this function cannot see it. A bad argument raises ``bad_event``.
    """
    try:
        if type(k) is not str or not is_hex64(k):
            raise RulesError("bad_event", "k")
        when = _unix(created_at, "created_at")
        dropped: int | None = None
        for item in _items(retirements, "retirements"):
            try:
                view = check_retirement(item)
            except RulesError:
                continue
            if view.signer != k:
                continue
            if dropped is None or view.created_at < dropped:
                dropped = view.created_at
        if dropped is None:
            return True
        return when <= dropped
    except RulesError:
        raise
    except Exception:
        raise RulesError("bad_event", "key") from None


__all__ += [
    "EndView", "RetireView", "check_pass_end", "effective_end", "check_retirement", "key_live",
]


# --- kind 1706 ---------------------------------------------------------------------------------
# Refusal order: caller arguments, check_event (bad_event, then wrong_kind), the tag
# list (bad_tags), verify_result(orig) unchanged, same author (bad_event — §8 names
# no code), the 24h window (outside_window), canonical body (not_canonical) then each
# frozen field (bad_event), then _result_content in the 1701 order. A non-canonical
# body is not_canonical even when a frozen field also changed. Option A's settled-Elo
# flag is central's and is not decided here.

def _corrects_expect(orig: object) -> list[object] | None:
    """Orig's tags plus ``["corrects", event_id(orig)]``.

    ``None`` when orig is not an event yet, so ``verify_result`` can report that
    instead of ``bad_tags``.
    """
    if type(orig) is not dict:
        return None
    tags = orig.get("tags")
    if type(tags) is not list:
        return None
    try:
        oid = event_id(_string_key_dict(orig, "bad_event"))
    except Exception:
        return None
    if type(oid) is not str or not is_hex64(oid):
        return None
    return list(tags) + [["corrects", oid]]


def _amend_window(orig_body: dict[str, object], orig_created: int, created: int,
                  recv: int | None, orig_recv: int | None) -> None:
    """24h. ``orig.tu`` false uses ``created_at``. ``orig.tu`` true uses receipt times.

    The bound is inclusive. A true ``tu`` with either receipt missing is accepted
    (offline / M3-lite). A false ``tu`` does not also check receipts.
    """
    if orig_body.get("tu") is True:
        if recv is not None and orig_recv is not None and recv > orig_recv + _AMEND_WINDOW_S:
            raise RulesError("outside_window")
        return
    if created > orig_created + _AMEND_WINDOW_S:
        raise RulesError("outside_window")


def _frozen_result(body: dict[str, object], orig_body: dict[str, object]) -> None:
    """Unchanged fields, one key at a time. ``tu`` is presence and value."""
    for key in _FROZEN_RESULT:
        if body.get(key) != orig_body.get(key):
            raise RulesError("bad_event", key)
    if ("tu" in body) != ("tu" in orig_body) or body.get("tu") != orig_body.get("tu"):
        raise RulesError("bad_event", "tu")


def _verify_amendment(evt: object, orig: object, rig_id: object, receive_ts: object,
                      orig_receive_ts: object, ends: object, known_passes: object,
                      grace_s: object, orig_verified: bool) -> ResultView:
    rid, recv, end_map, known, grace = _result_args(
        rig_id, receive_ts, ends, known_passes, grace_s)
    orig_recv = _opt_receive(orig_receive_ts, "orig_receive_ts")
    checked = check_event(evt, kinds={_KIND_AMEND})
    expect = _corrects_expect(orig)
    if expect is not None and checked["tags"] != expect:
        raise RulesError("bad_tags")
    if not orig_verified:
        verify_result(
            orig, rig_id=rid, receive_ts=orig_recv, ends=end_map,
            known_passes=known, grace_s=grace,
        )
    if type(orig) is not dict:
        raise RulesError("bad_event", "orig")
    if checked["pubkey"] != orig.get("pubkey"):
        raise RulesError("bad_event", "author")
    orig_content = orig.get("content")
    if type(orig_content) is not str:
        raise RulesError("bad_event", "content")
    orig_body = check_canonical(orig_content)
    orig_created = orig.get("created_at")
    created = checked["created_at"]
    if type(orig_created) is not int or type(created) is not int:
        raise RulesError("bad_event", "created_at")
    _amend_window(orig_body, orig_created, created, recv, orig_recv)
    content = checked["content"]
    if type(content) is not str:
        raise RulesError("bad_event", "content")
    _frozen_result(check_canonical(content), orig_body)
    raw_tags = checked["tags"]
    if type(raw_tags) is not list or len(raw_tags) < 1:
        raise RulesError("bad_tags")
    trimmed = dict(checked)
    trimmed["tags"] = raw_tags[:-1]
    return _result_content(trimmed, rid, recv, end_map, known, grace)


def verify_amendment(evt: object, orig: object, *, rig_id: str | None = None,
                     receive_ts: int | None = None, orig_receive_ts: int | None = None,
                     ends: Mapping[str, int | None] | None = None,
                     known_passes: Mapping[str, str] | None = None,
                     grace_s: int = DELEGATION_GRACE_S, orig_verified: bool = False) -> ResultView:
    """Kind 1706. The original must be a root 1701 that ``verify_result`` accepts.

    ``orig_receive_ts`` is the original's receipt, not ``receive_ts``. No clock:
    every time is an argument. The ``ResultView`` is the amended body.

    ``orig_verified`` says that ``verify_result`` has just accepted this very original with these
    arguments, so its darts are not replayed again. An amendment can be small and its original
    long: without it, reading many amendments costs their number times the original.
    """
    try:
        return _verify_amendment(
            evt, orig, rig_id, receive_ts, orig_receive_ts, ends, known_passes, grace_s, orig_verified)
    except RulesError:
        raise
    except Exception:
        raise RulesError("bad_event", "amendment") from None


def _receipt_book(raw: object) -> dict[str, int] | None:
    """Event id to the unix time it was received. ``None`` means no receipts.

    A missing id is no receipt for that event (the offline rule). A bool is not
    an int. A bad shape is ``bad_event`` before any amendment is read.
    """
    if raw is None:
        return None
    if type(raw) is not dict:
        raise RulesError("bad_event", "receipts")
    out: dict[str, int] = {}
    for key, val in raw.items():
        if type(key) is not str or type(val) is not int:
            raise RulesError("bad_event", "receipts")
        out[key] = val
    return out


def latest_version(root: object, amendments: object, *,
                   receipts: Mapping[str, int] | None = None) -> object:
    """The root, or the latest valid amendment of it. The same object that was passed in.

    Valid means ``verify_amendment`` accepts it. With ``receipts`` omitted, that
    call gets no rig, no receipt times, and no ends — the same arguments as
    before, so a ``tu`` amendment is accepted offline. ``receipts`` maps an event
    id to the unix time it was received and is passed through as ``receive_ts``
    for that amendment and ``orig_receive_ts`` for the root, the same window
    ``verify_amendment`` already applies. A missing id is no receipt for that
    side. Invalid amendments are ignored. The greatest ``created_at`` wins.
    A tie keeps the lexicographically lower event id. An invalid root makes every
    amendment fail that check, and the root is what comes back.
    """
    try:
        if type(root) is not dict:
            raise RulesError("bad_event", "root")
        book = _receipt_book(receipts)
        best_at = _unix(root.get("created_at"), "created_at")
        raw_id = root.get("id")
        if type(raw_id) is not str or not is_hex64(raw_id):
            raise RulesError("bad_event", "id")
        best: object = root
        best_id = raw_id
        items = _items(amendments, "amendments")
        root_recv = None if book is None else book.get(raw_id)
        if items:
            try:
                verify_result(root, receive_ts=root_recv)
            except RulesError:
                return root
        for item in items:
            try:
                aid = item.get("id") if type(item) is dict else None
                got = book.get(aid) if book is not None and type(aid) is str else None
                verify_amendment(item, root, receive_ts=got, orig_receive_ts=root_recv, orig_verified=True)
            except RulesError:
                continue
            if type(item) is not dict:
                continue
            at = item.get("created_at")
            iid = item.get("id")
            if type(at) is not int or type(iid) is not str or not is_hex64(iid):
                continue
            if at > best_at or (at == best_at and iid < best_id):
                best = item
                best_at = at
                best_id = iid
        return best
    except RulesError:
        raise
    except Exception:
        raise RulesError("bad_event", "version") from None


def _run_tag(tags: object) -> str | None:
    """The first ``run`` tag's value. Equivocation does not parse the content."""
    if type(tags) is not list:
        return None
    for tag in tags:
        if type(tag) is not list or len(tag) < 2:
            continue
        if tag[0] == "run" and type(tag[1]) is str:
            return tag[1]
    return None


def find_equivocations(events: object) -> set[tuple[str, str]]:
    """``(K, gid)`` pairs with two or more distinct root kind-1701 events.

    A root is a kind-1701 that ``check_event`` accepts. A kind-1706 is linked to
    its root by ``corrects`` and is not a root. ``gid`` is the first ``run`` tag.
    The same event id counts once, so a duplicated object is not an equivocation.
    An event ``check_event`` refuses is ignored. The caller excludes both events
    and flags K. A non-list argument is ``bad_event``.
    """
    try:
        groups: dict[tuple[str, str], set[str]] = {}
        for item in _items(events, "events"):
            try:
                checked = check_event(item)
            except RulesError:
                continue
            if checked.get("kind") != _KIND_RESULT:
                continue
            pubkey = checked.get("pubkey")
            eid = checked.get("id")
            if type(pubkey) is not str or type(eid) is not str:
                continue
            gid = _run_tag(checked.get("tags"))
            if gid is None:
                continue
            groups.setdefault((pubkey, gid), set()).add(eid)
        return {key for key, ids in groups.items() if len(ids) >= 2}
    except RulesError:
        raise
    except Exception:
        raise RulesError("bad_event", "equivocation") from None


__all__ += ["verify_amendment", "latest_version", "find_equivocations"]


# --- kind 30704 --------------------------------------------------------------------------------
# A curator's signed list of boards. Refusal order of check_board_list:
#   1. check_event(kinds={30704})                 bad_event, then wrong_kind
#   2. content == ""                              else bad_event
#   3. curator given: signer == curator           else wrong_curator
#   4. tags ["d", "tb/<list>"], ["v", "1"], then ["board", K, since, until or "", tainted_from or ""]
#                                                 else bad_tags
#   5. at most 5,000 entries, in order of K and then since; until not before since; the times of one
#      K do not touch                             else bad_entry

_KIND_BOARD_LIST = 30704
LIST_NAME = re.compile(r"[a-z0-9-]{1,32}")
_MAX_LIST_BOARDS = 5_000


@dataclass(frozen=True)
class BoardEntry:
    """One stretch of time in which the curator stands behind the board with key ``board``."""

    board: str
    since: int
    until: int | None = None
    tainted_from: int | None = None


@dataclass(frozen=True)
class BoardList:
    """A kind-30704 list that checked out."""

    event_id: str
    curator: str
    name: str
    created_at: int
    entries: tuple[BoardEntry, ...]


def _list_time(raw: object) -> int:
    if type(raw) is not str or not is_uint_str(raw) or int(raw) > _CANON_INT:
        raise RulesError("bad_tags", "time")
    return int(raw)


def _board_entry(tag: object) -> BoardEntry:
    if type(tag) is not list or len(tag) != 5 or tag[0] != "board":
        raise RulesError("bad_tags", "board")
    board = tag[1]
    if type(board) is not str or not is_hex64(board):
        raise RulesError("bad_tags", "board")
    return BoardEntry(
        board=board, since=_list_time(tag[2]),
        until=None if tag[3] == "" else _list_time(tag[3]),
        tainted_from=None if tag[4] == "" else _list_time(tag[4]),
    )


def _board_list_tags(tags: object) -> tuple[str, tuple[BoardEntry, ...]]:
    if type(tags) is not list or len(tags) < 2 or tags[1] != ["v", "1"]:
        raise RulesError("bad_tags")
    first = tags[0]
    if type(first) is not list or len(first) != 2 or first[0] != "d" or type(first[1]) is not str:
        raise RulesError("bad_tags", "d")
    prefix, _, name = first[1].partition("/")
    if prefix != "tb" or LIST_NAME.fullmatch(name) is None:
        raise RulesError("bad_tags", "d")
    entries = tuple(_board_entry(tag) for tag in tags[2:])
    if len(entries) > _MAX_LIST_BOARDS:
        raise RulesError("bad_entry", "too many")
    before: BoardEntry | None = None
    for entry in entries:
        if entry.until is not None and entry.until < entry.since:
            raise RulesError("bad_entry", "until")
        if before is not None:
            if (entry.board, entry.since) <= (before.board, before.since):
                raise RulesError("bad_entry", "order")
            if entry.board == before.board and (before.until is None or entry.since <= before.until):
                raise RulesError("bad_entry", "overlap")
        before = entry
    return name, entries


def check_board_list(evt: object, *, curator: str | None = None) -> BoardList:
    """The list, or ``RulesError`` in the order on this section. ``curator`` is the key the reader expects."""
    try:
        checked = check_event(evt, kinds={_KIND_BOARD_LIST})
        if _str_field(checked, "content") != "":
            raise RulesError("bad_event", "content")
        signer = _str_field(checked, "pubkey")
        if curator is not None and signer != curator:
            raise RulesError("wrong_curator")
        name, entries = _board_list_tags(checked["tags"])
        return BoardList(
            event_id=_str_field(checked, "id"), curator=signer, name=name,
            created_at=_int_field(checked, "created_at"), entries=entries,
        )
    except RulesError:
        raise
    except Exception:
        raise RulesError("bad_event", "board list") from None


def build_board_list(name: str, entries: Collection[BoardEntry]) -> dict[str, object]:
    """The unsigned list: ``kind``, ``tags`` and ``content``. Entries may come in any order.

    A list ``check_board_list`` would refuse is refused here with the same code.
    """
    def when(value: int | None) -> str:
        return "" if value is None else str(value)

    tags: list[list[str]] = [["d", "tb/" + name], ["v", "1"]]
    for e in sorted(entries, key=lambda e: (e.board, e.since)):
        tags.append(["board", e.board, str(e.since), when(e.until), when(e.tainted_from)])
    _board_list_tags(tags)
    return {"kind": _KIND_BOARD_LIST, "tags": tags, "content": ""}


__all__ += ["BoardEntry", "BoardList", "check_board_list", "build_board_list"]


# --- pass_vectors.json -------------------------------------------------------
# One row in, one verdict out, so a third-party indexer can loop the file.
# Named letters are the named rows the fixture already carries (A embedded,
# D solo, E ok, …): the same objects the board tests treat as verbatim copies
# of the appendix. A row that names one of them needs ``document``, the parsed
# file. ``path`` ``released`` is the shipped board's guest_pass.check, which
# is not vendored here.

VECTOR_SECTIONS: tuple[str, ...] = (
    "consent_passes",
    "check_digits_v2",
    "results_1701",
    "metrics",
    "ends_1703",
    "retirements_1716",
    "amendments_1706",
    "equivocations",
)

_APPENDIX_ROW: dict[str, tuple[str, str]] = {
    "A": ("consent_passes", "A embedded"),
    "B": ("consent_passes", "B home"),
    "C": ("consent_passes", "C board resident"),
    "D": ("results_1701", "D solo"),
    "E": ("amendments_1706", "E ok"),
    "F": ("ends_1703", "F player end"),
    "G": ("retirements_1716", "G retirement"),
    "H": ("results_1701", "H ranked"),
    "I": ("results_1701", "I time unknown"),
}

_RESULT_EXPECT = frozenset({
    "ok", "gid", "mode", "rules", "outcome", "ranked", "time_unknown",
    "played_ts", "ended_ts", "seats", "replayed", "win",
})
_REPLAYED_EXPECT = frozenset({
    "win", "darts", "after_end", "metric", "finish", "legs", "closed",
})
_SEAT_EXPECT = frozenset({"seat", "anon", "pk", "pass_id", "name"})
_AMEND_EXPECT = frozenset({
    "ok", "gid", "outcome", "played_ts", "ended_ts", "ranked", "time_unknown", "win",
})


class VectorSkipped(Exception):
    """This row's expect is defined by board-only code.

    Today that is a ``consent_passes`` row whose ``path`` is ``released``.
    The message is the row's ``name``.
    """

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


def _v_obj(value: object, name: str) -> dict[str, object]:
    if type(value) is not dict:
        raise AssertionError(name)
    out: dict[str, object] = {}
    for key, val in value.items():
        if type(key) is not str:
            raise AssertionError(name)
        out[key] = val
    return out


def _v_str(row: Mapping[str, object], key: str, name: str) -> str:
    val = row.get(key)
    if type(val) is not str:
        raise AssertionError(name)
    return val


def _v_opt_str(row: Mapping[str, object], key: str, name: str) -> str | None:
    if key not in row:
        return None
    return _v_str(row, key, name)


def _v_int(row: Mapping[str, object], key: str, name: str) -> int:
    val = row.get(key)
    if type(val) is not int:
        raise AssertionError(name)
    return val


def _v_int_map(raw: object, name: str) -> dict[str, int] | None:
    if raw is None:
        return None
    src = _v_obj(raw, name)
    out: dict[str, int] = {}
    for key, val in src.items():
        if type(val) is not int:
            raise AssertionError(name)
        out[key] = val
    return out


def _v_str_map(raw: object, name: str) -> dict[str, str] | None:
    if raw is None:
        return None
    src = _v_obj(raw, name)
    out: dict[str, str] = {}
    for key, val in src.items():
        if type(val) is not str:
            raise AssertionError(name)
        out[key] = val
    return out


def _v_find(document: Mapping[str, object] | None, section: str, want: str, name: str) -> dict[str, object]:
    """The one row in ``document[section]`` whose ``name`` is ``want``."""
    if document is None or section not in document:
        raise AssertionError(name)
    raw = document[section]
    if type(raw) is not list:
        raise AssertionError(name)
    found: dict[str, object] | None = None
    for item in raw:
        row = _v_obj(item, name)
        if row.get("name") != want:
            continue
        if found is not None:
            raise AssertionError(name)
        found = row
    if found is None:
        raise AssertionError(name)
    return found


def _v_appendix(document: Mapping[str, object] | None, letter: str, name: str) -> dict[str, object]:
    at = _APPENDIX_ROW.get(letter)
    if at is None:
        raise AssertionError(name)
    row = _v_find(document, at[0], at[1], name)
    return _v_obj(row.get("event"), name)


def _v_row_event(row: Mapping[str, object], document: Mapping[str, object] | None, name: str) -> dict[str, object]:
    """The row's own event, or retirement ``G`` when the row only names it."""
    if "event" in row:
        return _v_obj(row.get("event"), name)
    ref = row.get("event_ref", row.get("retirement"))
    if ref != "G":
        raise AssertionError(name)
    return _v_appendix(document, "G", name)


def _v_pass_event(row: Mapping[str, object], document: Mapping[str, object] | None, name: str) -> dict[str, object]:
    if "pass_event" in row:
        return _v_obj(row.get("pass_event"), name)
    return _v_appendix(document, _v_str(row, "pass", name), name)


def _run_result(row: Mapping[str, object], name: str) -> tuple[str, ResultView | None]:
    evt = _v_obj(row.get("event"), name)
    try:
        view = verify_result(
            evt, rig_id=_v_str(row, "rig_id", name), receive_ts=_v_int(row, "receive_ts", name),
            ends=_v_int_map(row.get("ends"), name), known_passes=_v_str_map(row.get("known_passes"), name),
        )
    except RulesError as err:
        return err.code, None
    return "ok", view


def _match_seats(view: ResultView, seats: object, name: str) -> None:
    if type(seats) is not list or len(seats) != len(view.seats):
        raise AssertionError(name)
    for got, raw in zip(view.seats, seats):
        want = _v_obj(raw, name)
        if type(got) is not SeatView or set(want) != _SEAT_EXPECT:
            raise AssertionError(name)
        if got.seat != want["seat"] or got.anon is not want["anon"]:
            raise AssertionError(name)
        if got.pk != want["pk"] or got.pass_id != want["pass_id"] or got.name != want["name"]:
            raise AssertionError(name)


def _match_replayed(view: ResultView, expect: Mapping[str, object], name: str) -> None:
    rep = expect.get("replayed")
    if rep is None:
        if view.replayed is not None or expect.get("win") is not None:
            raise AssertionError(name)
        return
    want = _v_obj(rep, name)
    got = view.replayed
    if set(want) != _REPLAYED_EXPECT or got is None:
        raise AssertionError(name)
    if got.win != expect.get("win") or got.win != want["win"]:
        raise AssertionError(name)
    if got.darts != want["darts"] or got.after_end != want["after_end"] or got.metric != want["metric"]:
        raise AssertionError(name)
    if got.finish != want["finish"] or got.legs != want["legs"] or got.closed != want["closed"]:
        raise AssertionError(name)


def _match_result(view: ResultView, expect: Mapping[str, object], name: str) -> None:
    if set(expect) != _RESULT_EXPECT or expect.get("ok") is not True:
        raise AssertionError(name)
    if view.gid != expect["gid"] or view.mode != expect["mode"] or view.rules != expect["rules"]:
        raise AssertionError(name)
    if view.outcome != expect["outcome"]:
        raise AssertionError(name)
    if view.ranked is not expect["ranked"] or view.time_unknown is not expect["time_unknown"]:
        raise AssertionError(name)
    if view.played_ts != expect["played_ts"] or view.ended_ts != expect["ended_ts"]:
        raise AssertionError(name)
    _match_seats(view, expect["seats"], name)
    _match_replayed(view, expect, name)


def _match_amend(view: ResultView, expect: Mapping[str, object], name: str) -> None:
    if set(expect) != _AMEND_EXPECT or expect.get("ok") is not True:
        raise AssertionError(name)
    if view.gid != expect["gid"] or view.outcome != expect["outcome"]:
        raise AssertionError(name)
    if view.played_ts != expect["played_ts"] or view.ended_ts != expect["ended_ts"]:
        raise AssertionError(name)
    if view.ranked is not expect["ranked"] or view.time_unknown is not expect["time_unknown"]:
        raise AssertionError(name)
    rep = view.replayed
    if rep is None or rep.win != expect["win"]:
        raise AssertionError(name)


def _v_orig_receive(row: Mapping[str, object], name: str) -> int | None:
    """``orig_receive_ts`` is present on every amendment row and may be null."""
    if "orig_receive_ts" not in row:
        raise AssertionError(name)
    val = row["orig_receive_ts"]
    if val is None:
        return None
    if type(val) is not int:
        raise AssertionError(name)
    return val


def _check_consent(row: dict[str, object], name: str, _document: Mapping[str, object] | None) -> None:
    # The released board grades this row. check_pass would refuse an unknown path
    # as bad_event, and that happens to be the row's expect — so the skip is first.
    if _v_str(row, "path", name) == "released":
        raise VectorSkipped(name)
    evt = _v_obj(row.get("event"), name)
    if "answer" in row:
        evt = rebuild_answer(row.get("challenge"), row.get("answer"))
    expect = _v_str(row, "expect", name)
    try:
        view = check_pass(
            evt, path=_v_str(row, "path", name), rig_pk=_v_str(row, "rig_pk", name),
            rig_id=_v_str(row, "rig_id", name), now=row.get("now"),
            guest_pk=_v_opt_str(row, "guest_pk", name), nonce=_v_opt_str(row, "nonce", name),
            allow_permanent=row.get("allow_permanent") is True,
        )
    except RulesError as err:
        if expect != err.code:
            raise AssertionError(name) from None
        return
    if expect != "ok" or view.pass_kind != _v_str(row, "pass_kind", name):
        raise AssertionError(name)


def _check_digits(row: dict[str, object], name: str, _document: Mapping[str, object] | None) -> None:
    guest, nonce = _v_str(row, "guest_pk", name), _v_str(row, "nonce", name)
    rig, grant, k = _v_str(row, "rig_id", name), _v_str(row, "grant_id", name), _v_str(row, "rig_pk", name)
    if check_digits_v1(guest, nonce, rig, grant) != _v_str(row, "v1", name):
        raise AssertionError(name)
    if check_digits_v2(guest, nonce, rig, grant, k) != _v_str(row, "v2", name):
        raise AssertionError(name)


def _check_result(row: dict[str, object], name: str, _document: Mapping[str, object] | None) -> None:
    code, view = _run_result(row, name)
    expect = row.get("expect")
    if type(expect) is str:
        if view is not None or code != expect:
            raise AssertionError(name)
        return
    if type(expect) is not dict or code != "ok" or view is None:
        raise AssertionError(name)
    _match_result(view, _v_obj(expect, name), name)


def _check_metric(row: dict[str, object], name: str, document: Mapping[str, object] | None) -> None:
    result = _v_find(document, "results_1701", _v_str(row, "result", name), name)
    code, view = _run_result(result, name)
    if code != "ok" or view is None:
        raise AssertionError(name)
    board, run = _v_str(row, "board_key", name), _v_str(row, "run_id", name)
    claimed = row.get("claimed")
    if type(claimed) is not float:
        raise AssertionError(name)
    expect = _v_str(row, "expect", name)
    got = replayed_metric(view, board, run)
    if expect == "ok":
        try:
            check_metric(view, board, run, claimed)
        except RulesError:
            raise AssertionError(name) from None
        if type(got) is not float or abs(got - claimed) > 1e-6:
            raise AssertionError(name)
        return
    if expect != "metric_mismatch":
        raise AssertionError(name)
    try:
        check_metric(view, board, run, claimed)
    except RulesError as err:
        if err.code != "metric_mismatch":
            raise AssertionError(name) from None
    else:
        raise AssertionError(name)
    if type(got) is float and abs(got - claimed) <= 1e-6:
        raise AssertionError(name)


def _check_end(row: dict[str, object], name: str, document: Mapping[str, object] | None) -> None:
    evt = _v_row_event(row, document, name)
    pas = _v_pass_event(row, document, name)
    expect = _v_str(row, "expect", name)
    try:
        view = check_pass_end(evt, pas)
    except RulesError as err:
        if expect != err.code:
            raise AssertionError(name) from None
        return
    if expect != "ok" or type(view) is not EndView:
        raise AssertionError(name)
    eid, pid, created = evt.get("id"), pas.get("id"), evt.get("created_at")
    if type(eid) is not str or type(pid) is not str or type(created) is not int:
        raise AssertionError(name)
    if view.by != _v_str(row, "by", name) or view.end_id != eid or view.pass_id != pid:
        raise AssertionError(name)
    if view.created_at != created:
        raise AssertionError(name)
    seen: dict[str, int] | None = None
    if "first_seen" in row:
        seen = {eid: _v_int(row, "first_seen", name)}
    floor = _v_int(row, "max_result_ts", name) if "max_result_ts" in row else None
    got = effective_end(pas, [evt], first_seen=seen, max_result_ts=floor)
    if got != _v_int(row, "effective", name):
        raise AssertionError(name)


def _check_retirement(row: dict[str, object], name: str, document: Mapping[str, object] | None) -> None:
    evt = _v_row_event(row, document, name)
    expect = row.get("expect")
    if type(expect) is bool:
        try:
            live = key_live(_v_str(row, "k", name), _v_int(row, "created_at", name), [evt])
        except RulesError:
            raise AssertionError(name) from None
        if live is not expect:
            raise AssertionError(name)
        return
    if type(expect) is not str:
        raise AssertionError(name)
    old_k: object = row["old_k"] if "old_k" in row else None
    rig_id: object = row["rig_id"] if "rig_id" in row else None
    max_ts: object = row["max_result_ts"] if "max_result_ts" in row else None
    try:
        view = check_retirement(evt, old_k=old_k, rig_id=rig_id, max_result_ts=max_ts)
    except RulesError as err:
        if expect != err.code:
            raise AssertionError(name) from None
        return
    if expect != "ok" or type(view) is not RetireView:
        raise AssertionError(name)
    if view.retire_id != evt.get("id") or view.signer != evt.get("pubkey"):
        raise AssertionError(name)
    if view.new_k != _first_tag(evt.get("tags"), "p") or view.venue != _first_tag(evt.get("tags"), "venue"):
        raise AssertionError(name)
    if view.created_at != evt.get("created_at"):
        raise AssertionError(name)


def _check_amendment(row: dict[str, object], name: str, document: Mapping[str, object] | None) -> None:
    evt = _v_obj(row.get("event"), name)
    orig = _v_appendix(document, _v_str(row, "orig", name), name)
    try:
        view = verify_amendment(
            evt, orig, rig_id=_v_str(row, "rig_id", name), receive_ts=_v_int(row, "receive_ts", name),
            orig_receive_ts=_v_orig_receive(row, name),
        )
    except RulesError as err:
        expect = row.get("expect")
        if type(expect) is not str or expect != err.code:
            raise AssertionError(name) from None
        return
    expect = row.get("expect")
    if type(expect) is not dict:
        raise AssertionError(name)
    _match_amend(view, _v_obj(expect, name), name)


def _v_events(row: Mapping[str, object], document: Mapping[str, object] | None, name: str) -> list[dict[str, object]]:
    raw = row.get("events")
    if type(raw) is not list or len(raw) == 0:
        raise AssertionError(name)
    out: list[dict[str, object]] = []
    for item in raw:
        if type(item) is str:
            out.append(_v_appendix(document, item, name))
        else:
            out.append(_v_obj(item, name))
    return out


def _v_run_pair(evt: Mapping[str, object], name: str) -> tuple[str, str]:
    pubkey = evt.get("pubkey")
    if type(pubkey) is not str:
        raise AssertionError(name)
    tags = evt.get("tags")
    if type(tags) is not list:
        raise AssertionError(name)
    for tag in tags:
        if type(tag) is list and len(tag) == 2 and tag[0] == "run" and type(tag[1]) is str:
            return pubkey, tag[1]
    raise AssertionError(name)


def _check_equivocation(row: dict[str, object], name: str, document: Mapping[str, object] | None) -> None:
    events = _v_events(row, document, name)
    got = find_equivocations(events)
    expect = _v_str(row, "expect", name)
    if expect == "flagged":
        if len(events) < 2 or got != {_v_run_pair(events[0], name)}:
            raise AssertionError(name)
        return
    if expect != "clear" or got != set():
        raise AssertionError(name)


_VECTORS: dict[str, Callable[[dict[str, object], str, Mapping[str, object] | None], None]] = {
    "consent_passes": _check_consent,
    "check_digits_v2": _check_digits,
    "results_1701": _check_result,
    "metrics": _check_metric,
    "ends_1703": _check_end,
    "retirements_1716": _check_retirement,
    "amendments_1706": _check_amendment,
    "equivocations": _check_equivocation,
}


def check_vector(section: str, row: dict[str, object], *,
                 document: Mapping[str, object] | None = None) -> None:
    """Replay one ``pass_vectors.json`` row. ``AssertionError`` carries the row's ``name``.

    ``document`` is the parsed file. A row that names another row (a metric's
    ``result``, an end's ``pass`` letter, an amendment's ``orig``, an equivocation
    event letter, a retirement that only cites ``G``) is resolved from it. Rows
    that carry their own event do not need it.

    ``VectorSkipped`` is the released-board consent row: its expect is what
    ``trainer.guest_pass.check`` returns, and this module does not import that.

    An answer row is rebuilt from ``challenge`` and ``answer`` before ``check_pass``,
    which is how that row is defined. ``v1`` and ``v2`` are ``check_digits_v1`` and
    ``check_digits_v2``. A result or amendment ``expect`` object is the view; a
    string ``expect`` is the refusal code.
    """
    if type(section) is not str or type(row) is not dict:
        raise AssertionError("vector")
    name = row.get("name")
    if type(name) is not str or name == "":
        raise AssertionError("vector")
    handler = _VECTORS.get(section)
    if handler is None:
        raise AssertionError(name)
    handler(row, name, document)


__all__ += ["VECTOR_SECTIONS", "VectorSkipped", "check_vector"]
