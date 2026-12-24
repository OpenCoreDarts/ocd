"""Per-target recap statistics.

Every game that names a bed already knows what "on target" means — but the recap does NOT
instantiate the game (it only ever has stored throw dicts), so the predicates are re-applied
here from the dart's CONFIRMED `ring`/`sector` plus the target field the game actually stamped
into `throw_context`. Same shape as `_atw_points` already inlined for Around the World, and the
same reason: `round_idx` is the ROUND, not the target, and keying off it is a bug that has been
shipped once already (a 2-player Around the World read ~5% on-target for a 35-point leg).

Nothing here invents data. `trainer/stats/tests/test_recap_targets.py` cross-checks each
predicate against the real Game object over a matrix of darts, so the two cannot drift.

Dependency direction is the house rule: stats imports games, never the reverse.
"""
from __future__ import annotations

import json
from collections import defaultdict

from trainer.games.base import DARTS_PER_VISIT, points

_SCORING_RINGS = frozenset({"single", "double", "triple"})
_BULL_RINGS = frozenset({"bull", "25"})       # inner (50) + outer (25)
_MULT = {"single": 1, "double": 2, "triple": 3}

# Board order for tie-breaks: 1…20 then Bull. Two numbers that cost the same darts read in the
# order a player walked them, never in dict-insertion order (which is capture order and would
# make the same game render differently after an /undo).
_BOARD_POS: dict[int | str, int] = {n: n for n in range(1, 21)}
_BOARD_POS["Bull"] = 21


def ctx_of(t: dict) -> dict:
    """The throw's context as a dict. StatsStore already decodes it; central-derived rows and
    hand-built fixtures can still hand over the raw JSON string."""
    ctx = t.get("context")
    if isinstance(ctx, str):
        try:
            ctx = json.loads(ctx)
        except ValueError:
            ctx = {}
    return ctx if isinstance(ctx, dict) else {}


def target_key(tgt):
    """Group key for a stamped target: "Bull", an int 1..20, or None (unusable)."""
    if tgt is None:
        return None
    if tgt == "Bull":
        return "Bull"
    try:
        return int(tgt)
    except (TypeError, ValueError):
        return None


# --- per-mode "did this dart hit the target?" ------------------------------------------------

def clock_variant(v) -> str:
    """Normalize exactly as AroundTheClock.__init__ does ("d"/"double"/"doubles" -> doubles)."""
    v = str(v or "any").lower().replace("-", "")
    if v in ("double", "doubles", "d"):
        return "doubles"
    if v in ("triple", "triples", "t"):
        return "triples"
    return "any"


def clock_hit(t: dict, variant: str = "any", ctx: dict | None = None) -> bool:
    """AroundTheClock._is_hit, re-applied. A hit is exactly the dart that ADVANCED the walk, so
    over a whole game hits == numbers cleared."""
    ctx = ctx_of(t) if ctx is None else ctx
    key = target_key(ctx.get("target"))
    ring, sector = t.get("ring"), t.get("sector")
    if key is None:
        return False
    if key == "Bull":
        # doubles/triples finish on the inner bull (50); `any` takes the outer 25 too
        return ring in _BULL_RINGS if variant == "any" else ring == "bull"
    if sector != key:
        return False
    if variant == "doubles":
        return ring == "double"
    if variant == "triples":
        return ring == "triple"
    return ring in _SCORING_RINGS


def world_points(t: dict, ctx: dict | None = None) -> tuple[int, object]:
    """(points, target key) for one Around the World dart — AroundTheWorld._dart_points.

    NB: use context.target, NOT round_idx. round_idx is the ROUND number, which in a 2-player
    game jumps 3,3,3,5,5,5,… (a round per player) and does not equal the target.
    """
    ctx = ctx_of(t) if ctx is None else ctx
    key = target_key(ctx.get("target"))
    ring, sector = t.get("ring"), t.get("sector")
    if key is None:
        return 0, None
    if key == "Bull":
        return (2 if ring == "bull" else (1 if ring == "25" else 0)), "Bull"
    if sector == key and ring in _SCORING_RINGS:
        return _MULT[ring], key
    return 0, key


def bobs_hit(t: dict, ctx: dict | None = None) -> bool:
    """Bobs27._is_hit: the double of the number; Bull means the DOUBLE bull (outer 25 is not)."""
    ctx = ctx_of(t) if ctx is None else ctx
    key = target_key(ctx.get("target"))
    if key is None:
        return False
    if key == "Bull":
        return t.get("ring") == "bull"
    return t.get("ring") == "double" and t.get("sector") == key


def shanghai_hit(t: dict, ctx: dict | None = None) -> bool:
    """Shanghai: any of S/D/T of the round's number scores."""
    ctx = ctx_of(t) if ctx is None else ctx
    key = target_key(ctx.get("target"))
    if key is None or key == "Bull":
        return False
    return t.get("sector") == key and t.get("ring") in _SCORING_RINGS


def bermuda_hit(t: dict, ctx: dict | None = None) -> bool:
    """Bermuda._dart_value > 0, keyed on `round_target` — the RAW sequence entry (12 / "D" /
    "T" / "Bull25" / "IB"), which is the only target Bermuda stamps. There is no `target` key
    to fall back to, and `round_idx` is not one either."""
    ctx = ctx_of(t) if ctx is None else ctx
    tgt = ctx.get("round_target")
    ring, sector = t.get("ring"), t.get("sector")
    if tgt is None:
        return False
    if tgt == "D":
        return ring == "double"                 # a triple on the right number does NOT count
    if tgt == "T":
        return ring == "triple"
    if tgt == "Bull25":
        return ring in _BULL_RINGS              # round 12: either bull ring, both pay 25
    if tgt == "IB":
        return ring == "bull"                   # round 13: the red centre only
    if tgt == "Bull":
        return ring in _BULL_RINGS              # custom-sequence alias
    key = target_key(tgt)
    if key is None or key == "Bull":
        return False
    return sector == key and ring in _SCORING_RINGS


def routes_hit(t: dict, ctx: dict | None = None) -> bool:
    """Checkout Routes: the highlighted double, nothing else."""
    ctx = ctx_of(t) if ctx is None else ctx
    key = target_key(ctx.get("target"))
    if key is None or key == "Bull":
        return False
    return t.get("ring") == "double" and t.get("sector") == key


def jdc_hit(t: dict, ctx: dict | None = None) -> bool:
    """JDC: gained > 0. The shanghai parts take S/D/T of the number; the doubles part takes that
    double only, and Bull only on the inner bull (+100)."""
    ctx = ctx_of(t) if ctx is None else ctx
    key = target_key(ctx.get("target"))
    ring, sector = t.get("ring"), t.get("sector")
    if key is None:
        return False
    if key == "Bull":
        return ring == "bull"
    if ctx.get("part") == "doubles":
        return ring == "double" and sector == key
    return sector == key and ring in _SCORING_RINGS


def bulloff_hit(t: dict, ctx: dict | None = None) -> bool:
    """Bull-off: the context names no target (it is `{bulloff, round, mode}`) — either bull ring."""
    return t.get("ring") in _BULL_RINGS


# mode -> predicate. Everything here shows Darts + Hit %; the two checkout ladders and the two
# pure-scoring modes have their own tiles below.
HIT_RULES = {
    "bobs_27": bobs_hit,
    "shanghai": shanghai_hit,
    "bermuda": bermuda_hit,
    "checkout_routes": routes_hit,
    "jdc": jdc_hit,
    "bulloff": bulloff_hit,
}


# --- tiles -----------------------------------------------------------------------------------

def pct_tile(label: str, hits: int, n: int, sub_suffix: str = "") -> dict:
    """`45%` over `21/47` — the shape World's On target and Cricket's Hit rate already use."""
    if not n:
        return {"label": label, "value": "—", "sub": None}
    return {"label": label, "value": "%d%%" % round(100.0 * hits / n),
            "sub": "%d/%d%s" % (hits, n, sub_suffix)}


def lines_tile(label: str, lines: list[str]) -> dict:
    """A companion that carries up to three ranked rows instead of one value. `value`/`sub` are
    omitted when `lines` is set; the UI renders each line bold, then the label."""
    if not lines:
        return {"label": label, "value": "—", "sub": None}
    return {"label": label, "lines": lines}


def top_lines(by_key: dict, n: int = 3) -> list[str]:
    """`["17 · 11", "5 · 8", "Bull · 7"]` — highest first, ties in board order 1…20, Bull.

    No unit on the line: the tile label is the unit (darts for Clock, points for World).

    Zero entries are dropped: a "best numbers" list that names a number you scored nothing on
    is noise, and a short or bad Around the World game would otherwise render `3 · 0`
    (a player asked for the drop). Clock is unaffected — a number nobody threw at has no darts
    row at all, so it was never in the dict.
    """
    items = sorted(((k, v) for k, v in by_key.items() if v),
                   key=lambda kv: (-kv[1], _BOARD_POS.get(kv[0], 99)))
    return ["%s · %d" % (k, v) for k, v in items[:n]]


def darts_tile(live: list[dict]) -> dict:
    """The `Darts` companion. Every mode below the scoring games opens with it, and it was
    hand-built eight times before this existed."""
    return {"label": "Darts", "value": len(live), "sub": None}


# --- per-target aggregates -------------------------------------------------------------------

def darts_per_target(live: list[dict]) -> dict:
    """How many darts each number ate. The clearing dart is included — it is the dart that
    finally did it, and leaving it out would make a first-dart clear cost zero darts."""
    out: dict = defaultdict(int)
    for t in live:
        key = target_key(ctx_of(t).get("target"))
        if key is None:
            continue
        out[key] += 1
    return dict(out)


def points_per_target(live: list[dict]) -> tuple[dict, int, int]:
    """(points per number, on-target darts, total points) for Around the World."""
    out: dict = defaultdict(int)
    on_target = total = 0
    for t in live:
        p, key = world_points(t)
        total += p
        if p > 0:
            on_target += 1
        if key is not None:
            out[key] += p
    return dict(out), on_target, total


def checkout_made_attempts(live: list[dict], summary: dict | None) -> tuple[int, int]:
    """(finishes, attempts) for the checkout ladders — NOT dart-on-bed: a setup treble is not a
    miss, so the denominator is attempts, not darts.

    Attempts: the game stamps `darts_left` from its OWN per-attempt counter, so `darts_left == 3`
    marks the first dart of an attempt exactly. Counting distinct `round_idx` instead undercounts
    whenever a checkout lands on dart 1 or 2 — the game hands the rest of that visit to the NEXT
    number, and both attempts then share one round_idx. round_idx is kept only as the fallback
    for rows written before the context carried darts_left.
    """
    made = (summary or {}).get("checkouts")
    if made is None:
        made = sum(1 for t in live if ctx_of(t).get("checkout_made"))
    try:
        made = int(made)
    except (TypeError, ValueError):
        made = 0
    firsts = sum(1 for t in live if ctx_of(t).get("darts_left") == DARTS_PER_VISIT)
    attempts = firsts if firsts else len({t.get("round_idx") for t in live})
    return made, attempts


def visit_totals_by_round(live: list[dict]) -> dict:
    """Points per visit, visit identity = round_idx (what the pull increments)."""
    out: dict = defaultdict(int)
    for t in live:
        out[t.get("round_idx")] += points(t.get("score") or "MISS")
    return dict(out)


def visit_avg(live: list[dict]) -> tuple[float | None, int]:
    """(mean visit total, number of visits with at least one dart). HS3's hero is the BEST
    visit, so the companion is the mean — the two answer different questions."""
    by = visit_totals_by_round(live)
    if not by:
        return None, 0
    return round(sum(by.values()) / len(by), 1), len(by)


def three_dart_avg(live: list[dict], summary: dict | None) -> float | None:
    """Count-Up's own average when the game wrote one, else points / darts * 3 (the same
    throw-derived fallback x01 uses)."""
    v = (summary or {}).get("three_dart_avg")
    if v is not None:
        try:
            return round(float(v), 1)
        except (TypeError, ValueError):
            pass
    if not live:
        return None
    return round(sum(points(t.get("score") or "MISS") for t in live) / len(live) * 3, 1)
