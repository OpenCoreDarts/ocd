"""Per-mode stat packs and the five block kinds they compose from.

The UI renders `tiles | table | histogram | board | note` and knows nothing
about any mode — the same contract as Game.scoreboard(). Adding a mode is a
pack here plus a registry line; it never touches the frontend.

Dependency direction is one-way: stats imports games, never the reverse.
trainer/games/* stays pure (dicts in, dicts out, no I/O), which is what makes
it unit-testable — and a pack takes STORED THROW DICTS, not Throw objects.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from trainer.stats.packs.blocks import (  # noqa: F401  (BLOCK_KINDS: the UI contract, read by tests)
    BLOCK_KINDS, all_throws, board, mean_or_none, note, scatter, section, tile, tiles, windowed,
)
from trainer.stats.packs.checkout import checkout_pack
from trainer.stats.packs.clock import clock_pack
from trainer.stats.packs.count_up import count_up_pack
from trainer.stats.packs.cricket import cricket_pack
from trainer.stats.packs.doubles import doubles_pack
from trainer.stats.packs.group_builder import group_builder_pack
from trainer.stats.packs.targets import targets_section
from trainer.stats.packs.treble import treble_pack
from trainer.stats.packs.x01 import x01_pack


# --- GENERIC -------------------------------------------------------------------------------

def generic_pack(sl, ctx) -> list[dict]:
    """Correct for every mode without knowing what any of them is: each game
    already writes `metric` and `metric_kind`, and Unit carries the metric across.

    A mode whose rows have no metric yet shows "—" rather than a made-up number.
    """
    better = "lower" if ctx.get("metric_kind") == "lower_better" else "higher"

    def _metrics(units):
        return [u.metric for u in units if u.metric is not None]

    def _mean(units):
        return mean_or_none(_metrics(units))

    mean_v, mean_t, mean_c = windowed(sl, _mean, better)
    vals = _metrics(sl.current)
    best_v = (min(vals) if better == "lower" else max(vals)) if vals else None
    darts = len(all_throws(sl.current))
    return [
        section("summary", "Summary",
                tiles(
                    tile("Average", mean_v, "num1", mean_t, mean_c),
                    tile("Best", best_v, "num1"),
                    tile("Played", len(sl.current), "int"),
                    tile("Darts", darts, "int"),
                ),
                note("%d %s in this window · %d all time"
                     % (len(sl.current), sl.unit, len(sl.career)))),
        section("accuracy", "Accuracy", board(scatter(sl.current))),
    ]


def targets_pack(sl, ctx) -> list[dict]:
    """The target drills: the generic summary, then every target with its hit rate, its miss
    distance and its trend (stats/packs/targets.py), then the darts on the board."""
    secs = generic_pack(sl, ctx)
    targets = targets_section(sl, ctx.get("mode") or "", ctx.get("variant") or None)
    return secs if targets is None else secs[:1] + [targets] + secs[1:]


# --- registry ------------------------------------------------------------------------------

# A pack: the window's slices (window.Slices) and the page's context in, sections out.
PackFn = Callable[[Any, dict], list[dict]]

PACKS: dict[str, PackFn] = {
    "x01": x01_pack,
    "match501": x01_pack,
    "cricket": cricket_pack,
    "count_up": count_up_pack,
    # Everything else gets GENERIC until its own pack lands (follow-up spec).
    "around_the_clock": clock_pack,
    "around_the_world": targets_pack,
    "bobs_27": targets_pack,
    "shanghai": generic_pack,
    "hs3": generic_pack,
    "treble20": treble_pack,
    "treble20_until": treble_pack,
    "group_builder": group_builder_pack,
    "jdc": targets_pack,
    "checkout": checkout_pack,
    "finishing50": checkout_pack,
    "checkout_routes": targets_pack,
    "bermuda": generic_pack,
    "bulloff": generic_pack,
    "killer_claim": generic_pack,
    "party501": generic_pack,
    "gotcha": generic_pack,
    "killer": generic_pack,
    "tictactoe": generic_pack,
    "golf": generic_pack,
    "pin_sniper": generic_pack,
    "beat_score": generic_pack,
    "scram": generic_pack,
    # Not a game: All Doubles, the pooled key `doubles:*` (window.POOLED_DOUBLES).
    "doubles": doubles_pack,
}


def pack_for(mode: str) -> PackFn:
    return PACKS.get(mode, generic_pack)
