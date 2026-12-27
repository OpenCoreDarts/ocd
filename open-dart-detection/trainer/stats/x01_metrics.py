"""The 501 maths, shared by the post-game recap and the windowed stat packs.

Moved verbatim out of recap.py when recap.py was doing two jobs at
681 lines. Bodies are unchanged; only the leading underscores and the x01_
prefixes were dropped, because these are now a public library rather than one
module's privates. recap.py imports them back under their old names, so its
tests are the proof the move was clean.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict

from trainer.games.base import PER_SEAT, dart_points, player_config

# Party games whose players each play an x01 of their own.
_X01_PARTY = frozenset({"party501"})
# A seat's own row of a pass-the-board game is `<base>-p<digits>`, at the very end.
_SEAT = re.compile(r"-p([0-9]+)\Z")

_CRICKET_NUMBERS = {20, 19, 18, 17, 16, 15}


def stats_mode(mode: str | None) -> str:
    """The mode a game counts under in a player's numbers: Party 501 is that player's x01."""
    return "x01" if mode in _X01_PARTY else (mode or "")


def is_x01(mode: str | None) -> bool:
    """Any game made of x01 legs: solo at any start and out rule (`x01`, `x01_301`, `x01_so` ...),
    the 501 match and Party 501."""
    m = stats_mode(mode)
    return m in ("x01", "match501") or m.startswith("x01_")


def is_seat_row(game: dict) -> bool:
    """One player's own row of a pass-the-board game. Its config names every player at the board,
    but its darts and its average are that one player's."""
    return _SEAT.search(str(game.get("run_id") or "")) is not None


def seat_config(game: dict) -> dict | None:
    """A game row's config with the rules its own player had. A game with rules per player stores
    the whole lists on every seat's row; the seat is the end of the run id, else the player's name.
    None when neither says it: a guessed rule would file the darts under another game."""
    raw = game.get("config")
    cfg = raw if isinstance(raw, dict) else {}
    lists = [cfg[k] for k in PER_SEAT if isinstance(cfg.get(k), (list, tuple))]
    if not lists:
        return cfg
    seat = None
    if m := _SEAT.search(str(game.get("run_id") or "")):
        seat = int(m.group(1))
    else:
        me = str(game.get("player") or "").strip().lower()
        names = [str(p).strip().lower() for p in cfg.get("players") or []]
        if names.count(me) == 1:
            seat = names.index(me)
        elif all(len(v) == 1 for v in lists):
            seat = 0
    if seat is None or any(seat >= len(v) for v in lists):
        return None
    return player_config(cfg, seat)


def dist_mm(px, py, cx, cy) -> float | None:
    if px is None or py is None or cx is None or cy is None:
        return None
    try:
        return math.hypot(float(px) - float(cx), float(py) - float(cy))
    except (TypeError, ValueError):
        return None


def live(throws: list[dict]) -> list[dict]:
    return [t for t in throws if not t.get("voided")]


def scored(t: dict) -> int:
    """What this dart added to the score, its visit not busted."""
    return dart_points(t["score"], t.get("context"))


def busted_visits(live: list[dict]) -> set:
    """round_idx of every visit containing a bust. Visit-level, not dart-level: X01 bust reverts
    the WHOLE visit, but darts thrown before the busting dart were stamped counted=True at commit
    time (they could not know). Only the visit view can zero them retroactively."""
    return {t.get("round_idx") for t in live if (t.get("context") or {}).get("bust")}


def visit_points(live: list[dict]) -> int:
    """Label points with busted visits zeroed — the locked PDC rule: a busted visit contributes
    its darts and ZERO points. Summing raw labels credits points the game reverted."""
    busted = busted_visits(live)
    return sum(0 if t.get("round_idx") in busted else scored(t) for t in live)


def match_avg(throws: list[dict]) -> float | None:
    """PDC: (points / darts) * 3. Bounce MISS counts as a dart; busted visits score zero.
    Voided excluded. NOTE: prefer summary.three_dart_avg when the game wrote one — the game's
    own (start - remaining) accounting is bust-correct by construction; this is the fallback."""
    live_throws = live(throws)
    if not live_throws:
        return None
    return round(visit_points(live_throws) / len(live_throws) * 3, 1)


def first9(throws: list[dict]) -> float | None:
    live_throws = live(throws)[:9]
    if not live_throws:
        return None
    busted = busted_visits(live(throws))          # visit membership judged on the full run
    total = sum(0 if t.get("round_idx") in busted else scored(t) for t in live_throws)
    return round(total / len(live_throws) * 3, 1)


def leg_averages(throws: list[dict], start: int) -> dict:
    """One finished X01 leg as a leaderboard row tells it: the three-dart average
    over the whole leg (`avg`), over its first nine darts (`first9`), and over the visits
    that STARTED with more than 170 left (`avg_to_170`) — the scoring phase, before a finish
    is on. The visit that takes the player to 170 or under counts: its darts were thrown for
    points. A busted visit keeps its darts and scores nothing. A key is absent when there is
    nothing to average (no darts; a start at or under 170 has no scoring phase)."""
    darts = live(throws)
    if not darts:
        return {}
    busted = busted_visits(darts)
    out = {"avg": round(visit_points(darts) / len(darts) * 3, 1)}
    f9 = first9(throws)
    if f9 is not None:
        out["first9"] = f9
    left, pts, n, seen = int(start), 0, 0, None
    scoring = False
    for t in darts:
        r = t.get("round_idx")
        if r != seen:                              # a new visit: does it start above 170?
            seen, scoring = r, left > 170
        got = 0 if r in busted else scored(t)
        left -= got
        if scoring:
            pts, n = pts + got, n + 1
    if n:
        out["avg_to_170"] = round(pts / n * 3, 1)
    return out


def checked_out(ctx: dict) -> bool:
    """Did this dart take the checkout out?

    Solo x01 says `won`; match501 says `leg_won` — MultiPlayer._win_leg STRIPS the sub-game's
    game_over event and emits leg_complete instead (games/multiplayer.py), so `won` is never set
    in a match. Reading `won` alone made checkout % structurally 0.0 for every match501 game and
    drew the leg-winning dart as a missed double.
    """
    return bool(ctx.get("won") or ctx.get("leg_won"))


def double_number(dt) -> int | None:
    """The number of a stamped double target: "D16" (as the games write it), " d16 ", or 16 (older
    rows and fixtures) -> 16. None for anything else, the bull ("BULL") included: whether a dart
    at 50 counts as a double attempt is the CALLER's policy (many players set up there), as is
    any fallback from the score left. The one parser for X01, the coach line and the checkout
    ladders."""
    if isinstance(dt, str):
        dt = dt.strip().upper()
        if not dt.startswith("D") or not dt[1:].isdigit():
            return None
        dt = int(dt[1:])
    if isinstance(dt, bool) or not isinstance(dt, int) or not 1 <= dt <= 20:
        return None
    return dt


def checkout_pct(throws: list[dict]) -> tuple[float | None, int, int]:
    live_throws = live(throws)
    at = [t for t in live_throws if (t.get("context") or {}).get("at_double")]
    if not at:
        return None, 0, 0
    checks = sum(1 for t in at if checked_out(t.get("context") or {}))
    return round(100.0 * checks / len(at), 1), checks, len(at)


def legs_of(throws: list[dict]) -> dict[int, list[dict]]:
    """Player's throws grouped by leg. Primary: context.leg (stamped on every match dart,
    games/multiplayer.py throw_context). Fallback for pre-stamp data: ts order, cut AFTER
    each leg-winning dart — best-effort; a lost leg's boundary is invisible in one player's
    stream, so fallback legs can merge (documented spec limitation)."""
    by: dict[int, list[dict]] = defaultdict(list)
    for t in throws:
        leg = (t.get("context") or {}).get("leg")
        if leg is None:
            break
        by[int(leg)].append(t)
    else:
        if by or not throws:
            return dict(by)
    out, cur, n = {}, [], 1
    for t in sorted(throws, key=lambda x: x.get("captured_ts") or 0):
        cur.append(t)
        if checked_out(t.get("context") or {}):
            out[n] = cur
            cur, n = [], n + 1
    if cur:
        out[n] = cur
    return out


def visit_totals(throws: list[dict]) -> list[int]:
    """Bust-aware visit totals: a busted visit contributes NOTHING to the bands (its points
    were reverted). Visit identity = round_idx (global across the match; unique per player
    within one stream)."""
    busted = busted_visits(throws)
    by: dict = defaultdict(int)
    for t in throws:
        if t.get("round_idx") in busted:
            continue
        by[t["round_idx"]] += scored(t)
    return list(by.values())


def high_finish(throws: list[dict]) -> int | None:
    """Bust-aware sum of each finishing visit; equals the checkout value for a clean out."""
    busted = busted_visits(throws)
    best = None
    for t in throws:
        if not checked_out(t.get("context") or {}):
            continue
        ri = t.get("round_idx")
        if ri in busted:
            continue
        visit = sum(scored(x) for x in throws if x.get("round_idx") == ri)
        best = visit if best is None else max(best, visit)
    return best


def cricket_hit(t: dict) -> bool:
    """Did this dart land on one of cricket's seven scoring targets? Bull counts in either
    ring (25 = one mark, inner = two), the six numbers in any scoring bed."""
    ring = t.get("ring")
    if ring in ("bull", "25"):
        return True
    return ring in ("single", "double", "triple") and t.get("sector") in _CRICKET_NUMBERS
