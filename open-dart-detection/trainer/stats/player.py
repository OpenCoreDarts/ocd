"""One player's windowed stats for one mode.

Offline-first by construction: everything comes from the rig's own stats.db.
Distinct from /profile, which is central-backed and therefore
empty with the network unplugged — those stay a bonus strip, never the view.
"""
from __future__ import annotations

from trainer.stats.packs import pack_for
from trainer.stats.window import POOLED_DOUBLES, POOLED_X01, available, collect, select, unit_kind
from trainer.stats.recap import norm_player

MAX_WINDOW = 500

# Must stay in step with trainer/ui/src/lib/labels.ts.
MODE_LABELS = {
    "x01": "X01", "match501": "501 H2H", "cricket": "Cricket",
    "count_up": "Count-Up", "around_the_clock": "Around the Clock",
    "around_the_world": "Around the World", "bobs_27": "Bob's 27",
    "shanghai": "Shanghai", "hs3": "High Score 3", "treble20": "Treble 20",
    "treble20_until": "Treble 20 · until",
    "group_builder": "Group Builder", "jdc": "JDC Challenge",
    "checkout": "Checkout 121",
    "finishing50": "Finishing 50", "checkout_routes": "Checkout Routes",
    "bermuda": "Bermuda Triangle", "bulloff": "Bull-off",
    "killer_claim": "Killer · weak-hand claim",
    "party501": "Party 501",
    "gotcha": "Gotcha", "killer": "Killer", "tictactoe": "Tic-Tac-Toe",
    "golf": "Golf",
    "pin_sniper": "Closest to the Pin",
    "beat_score": "Beat the Score", "scram": "Scram",
}

SUPPRESSED_WHEN_POOLED = [
    {"stat": "First 9", "why": "depends on the start score — a 301 leg is finishing by dart six"},
    {"stat": "Darts / leg", "why": "depends on the start score"},
    {"stat": "Best leg", "why": "depends on the start score"},
]


def _entered(name: str) -> str:
    """Show the name as given. Lookup keys stay lowercase (`norm_player`); display does not."""
    n = (name or "").strip()
    return n or "Player"


def label_for(key: str) -> str:
    if key == POOLED_X01:
        return "All X01"
    if key == POOLED_DOUBLES:
        return "All Doubles"
    mode, _, variant = key.partition(":")
    if mode in ("x01", "match501") and variant:
        start, *tags = variant.split("_")            # "501_do", "301_so_di"
        rule = ("double-in, " if "di" in tags else "") + ("double-out" if "do" in tags else "straight-out")
        return "%s%s · %s" % (start, "" if mode == "x01" else " H2H", rule)
    if mode == "treble20" and variant:
        parts = variant.split("_")
        t = int(parts[0][1:]) if parts[0].startswith("t") and parts[0][1:].isdigit() else 20
        d = next((int(p[:-1]) for p in parts if p.endswith("d") and p[:-1].isdigit()), None)
        return ("Treble %d · %d darts" % (t, d)) if d is not None else ("Treble %d" % t)
    if mode == "treble20_until" and variant:
        parts = variant.split("_")
        if parts[0].startswith("t") and parts[0][1:].isdigit():
            t = int(parts[0][1:])
            g = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 3
            return "Treble %d · until %d" % (t, g)
        return "Treble 20 · until %s" % variant
    if mode == "group_builder" and variant:
        parts = variant.split("_")
        r = next((int(p[:-1]) for p in parts if p.endswith("r") and p[:-1].isdigit()), None)
        t = int(parts[0]) if parts[0].isdigit() else None
        if t is not None and r is not None:
            return "Group Builder · %d · %d rounds" % (t, r)
        if t is not None:
            return "Group Builder · %d" % t
        if r is not None:
            return "Group Builder · %d rounds" % r
    if mode == "checkout_routes" and variant == "custom":
        return "Checkout Routes · custom"
    base = MODE_LABELS.get(mode, mode)
    return "%s · %s" % (base, variant) if variant else base


def build_player_stats(store, player: str, key: str | None, n: int, *, since: float | None = None,
                       prev_since: float | None = None) -> dict:
    """`since` / `prev_since` (epoch seconds) cut the page by time range instead of by count: the
    units since `since` against those in [`prev_since`, `since`)."""
    who = norm_player(player)
    units = collect(store, who)
    avail = available(units)
    entries = [dict(e, label=label_for(e["key"])) for e in avail]

    if not entries:
        return {"player": who, "display": _entered(player), "mode": None,
                "variant": None, "label": None,
                "window": {"unit": "games", "n": n, "current": 0, "previous": 0,
                           "career": 0, "trend_ok": False, "period": since is not None,
                           "excluded_incomplete": 0},
                "modes": [], "suppressed": [], "sections": []}

    if not key or not any(e["key"] == key for e in avail):
        # The most played entry — never All Doubles, which pools darts of other modes: the page
        # opens on a game the player plays, as it did before All Doubles existed.
        key = next((e["key"] for e in avail if e["key"] != POOLED_DOUBLES), avail[0]["key"])

    n = max(1, min(int(n), MAX_WINDOW))
    sl = select(units, key, n, since=since, prev_since=prev_since)
    mode, _, variant = key.partition(":")
    pooled = key == POOLED_X01
    if key == POOLED_DOUBLES:
        variant = ""                      # a pooled key, like All X01: no variant of its own

    pack = pack_for(mode)
    metric_kind = None
    for g in store.games():
        if (g.get("mode") or "") == mode and g.get("metric_kind"):
            metric_kind = g["metric_kind"]
            break

    sections = pack(sl, {"pooled": pooled, "mode": mode, "variant": variant,
                         "metric_kind": metric_kind})
    return {
        "player": who,
        "display": _entered(player),
        "mode": mode,
        "variant": None if pooled else (variant or None),
        "label": label_for(key),
        "window": {
            "unit": unit_kind(mode), "n": n,
            "current": len(sl.current), "previous": len(sl.previous),
            "career": len(sl.career), "trend_ok": sl.trend_ok, "period": sl.period,
            "excluded_incomplete": sl.excluded_incomplete,
        },
        "modes": entries,
        "suppressed": SUPPRESSED_WHEN_POOLED if pooled else [],
        "sections": sections,
    }
