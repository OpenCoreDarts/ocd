"""501 throw-intent, RULE layer.

Deterministic from the game state alone, computed at capture time and stored immutably in the
throw's context as `intent_rule`. The plausibility layer (Phase 2, `derived` table) may later
REATTRIBUTE a dart's aim (a T19 aimer), but it never touches this record — and it never touches
`at_double`, which is the standard checkout-% denominator (comparable with Autodarts).

Pure functions, no I/O. A game RULE, so it lives with the games: stats reads it (games never
import stats).
"""
from __future__ import annotations

from trainer.games.finish import checkout_route, visit_suggestion

_RING = {"S": "single", "D": "double", "T": "triple"}


def at_double(remaining: int) -> bool:
    """Standard 'dart at double': the remaining score is finishable with ONE double right now."""
    return remaining == 50 or (2 <= remaining <= 40 and remaining % 2 == 0)


def double_target(remaining: int) -> str | None:
    """The double that finishes `remaining`, as a player writes it ('D16', 'BULL')."""
    if remaining == 50:
        return "BULL"
    if at_double(remaining):
        return "D%d" % (remaining // 2)
    return None


def parse_label(label: str) -> dict:
    """'T20'/'D16'/'S5'/'BULL'/'25' -> {label, sector, ring} (sector None for the bulls)."""
    if label == "BULL":
        return {"label": label, "sector": None, "ring": "bull"}
    if label == "25":
        return {"label": label, "sector": None, "ring": "25"}
    return {"label": label, "sector": int(label[1:]), "ring": _RING[label[0]]}


def intent_rule(remaining: int, darts_left: int, double_out: bool = True,
                style: str = "d20") -> dict | None:
    """What the game state says this dart is aimed at.

    Finish phase (a suggestion exists — a checkout, or a leave for the next visit): the
    first dart, source='route'. Scoring phase (remaining > 170, or straight-out): T20,
    source='default'. remaining < 2 cannot happen mid-game (bust rules guard it) — None,
    defensively."""
    if remaining < 2:
        return None
    if double_out:
        # "route" keeps its ORIGINAL meaning — a dart aimed along a real checkout. A leave for
        # the next visit is a different intent and gets its own value, so rows written before
        # and after the checkout-style build stay comparable instead of silently changing
        # regime (the trap the PRE/POST-0.4.18 `corrected` flag set). Old data is
        # {route, default}; new data is {route, leave, default}.
        if checkout_route(remaining, darts_left, style=style):
            route = visit_suggestion(remaining, darts_left, style=style)
            return {**parse_label(route[0]), "source": "route"}
        leave = visit_suggestion(remaining, darts_left, style=style)
        if leave:
            return {**parse_label(leave[0]), "source": "leave"}
    return {"label": "T20", "sector": 20, "ring": "triple", "source": "default"}
