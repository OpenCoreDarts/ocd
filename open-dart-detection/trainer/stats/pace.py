"""How long a leg of 501 double out takes on THIS board, for the time estimate of a tournament.

Measured from the board's own newest two-player matches: from dart to dart, without the breaks. A
board that has not seen enough of them answers with what is usual. Only minutes leave this module,
never a name."""
from __future__ import annotations

from statistics import median, quantiles

MATCHES = 40            # the newest ones: a group gets faster
MIN_LEGS = 5
BREAK_S = 180.0         # nobody threw for this long: a break, not play
LEG_MIN, LEG_MAX = 1.0, 45.0        # minutes; outside of it something else happened
SLOW = 1.25             # a slow leg is at least this much longer than the usual one

DEFAULT_PACE = {"leg_501_do_avg_min": 8.5, "leg_501_do_slow_min": 11.0,
                "gap_avg_min": 1.5, "gap_max_min": 2.5}


def _standard(config: dict) -> bool:
    """Two players, both 501 straight in, double out. An older match that names no rules was that."""
    return (len(config.get("players") or []) == 2 and config.get("start", 501) == 501
            and config.get("double_out", True) is True and not config.get("double_in"))


def _legs_min(clock: list[tuple]) -> list[float]:
    """Minutes of each leg of one match, from its (leg, time of dart) pairs in time order. Walking up
    between two legs belongs to the later one."""
    legs: dict = {}
    last = None
    for leg, ts in clock:
        step = 0.0 if last is None else ts - last
        legs[leg] = legs.get(leg, 0.0) + (step if step <= BREAK_S else 0.0)
        last = ts
    return [m for s in legs.values() if LEG_MIN <= (m := s / 60) <= LEG_MAX]


def board_pace(store) -> dict:
    clocks = store.match_clocks("match501", _standard, MATCHES) if store is not None else []
    legs = [m for clock in clocks for m in _legs_min(clock)]
    if len(legs) < MIN_LEGS:
        return {**DEFAULT_PACE, "source": "default", "sample_legs": len(legs)}
    usual = median(legs)
    slow = max(quantiles(legs, n=4, method="inclusive")[2], usual * SLOW)
    return {**DEFAULT_PACE, "source": "board", "sample_legs": len(legs),
            "leg_501_do_avg_min": round(usual, 1), "leg_501_do_slow_min": round(slow, 1)}
