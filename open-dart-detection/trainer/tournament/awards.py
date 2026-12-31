"""What is said at the end of a tournament besides the winner: the highest checkout, the biggest visit
and the biggest surprise, the win against somebody who finished furthest above. Read from the journal,
match by match; nothing here is kept, and nothing is written.

A match whose darts can not be replayed any more leaves the first two out: whoever it would have
named is unknown, and somebody else's name would be wrong."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, TypedDict

from trainer.session import context_outcome
from trainer.tournament.replay import ReplayDivergence, UnsupportedMode, replay_match

SURPRISE = 2        # places between the two: less is no surprise


class Match(TypedDict):
    cfg: dict                 # the game's rules, as a resumed match is built from them
    players: list[str]
    events: list[dict]
    winner: str               # entrant ids
    loser: str | None


def _best_visits(m: Match) -> tuple[dict[str, int], dict[str, int]]:
    """({entrant: highest checkout}, {entrant: biggest visit}) of one match."""
    checkouts: dict[str, int] = {}
    visits: dict[tuple[str, int], int] = {}

    def on_throw(row: dict, ctx: dict | None, events: list, visit: int) -> None:
        who = row.get("entrant")
        if who is None or not ctx:
            return
        out = context_outcome(events or [])
        if out.get("bust") or ctx.get("visit_busted"):
            visits[who, visit] = 0
            return
        before = ctx["visit_start"]
        if out.get("leg_won"):
            checkouts[who] = max(checkouts.get(who, 0), before)
        visits[who, visit] = before - (0 if out.get("leg_won") else out["remaining_after"])

    replay_match(m["cfg"], m["players"], m["events"], on_throw=on_throw)
    best: dict[str, int] = {}
    for (who, _visit), n in visits.items():
        best[who] = max(best.get(who, 0), n)
    return checkouts, best


def _top(kind: str, found: Mapping[str, int]) -> list[dict[str, Any]]:
    most = max(found.values(), default=0)
    return [{"kind": kind, "value": most, "entrants": [e for e, n in found.items() if n == most]}] if most else []


def find_awards(matches: Iterable[Match], ranks: Mapping[str, int]) -> list[dict[str, Any]]:
    """`ranks` {entrant: final place}, without whoever left; empty where a surprise says nothing."""
    matches = list(matches)
    checkouts: dict[str, int] = {}
    visits: dict[str, int] = {}
    known = True
    for m in matches:
        try:
            for mine, theirs in zip((checkouts, visits), _best_visits(m)):
                for who, n in theirs.items():
                    mine[who] = max(mine.get(who, 0), n)
        except (ReplayDivergence, UnsupportedMode, ValueError, KeyError, TypeError):
            known = False
            break
    out = _top("checkout", checkouts) + _top("visit", visits) if known else []
    # the widest gap; of two the same, the one against the better player
    pairs = {(m["winner"], loser) for m in matches if (loser := m["loser"]) is not None}
    upsets = [(ranks[w] - ranks[l], -ranks[l], w, l) for w, l in pairs if w in ranks and l in ranks]
    if upsets:
        gap, _place, winner, loser = max(upsets)
        if gap >= SURPRISE:
            out.append({"kind": "surprise", "value": gap, "entrants": [winner], "beaten": loser})
    return out
