"""Was this a game worth keeping? The fact behind the result screen's "Keep this one: save your
Player ID" card.

A game is strong for a player when, in THIS game, they:
  - threw a 180 (an x01 game: 501, 301, 170, any out rule, the 501 match). One visit of exactly
    180 by the board's own 180 rule (`big_scores.visit_marks`: a busted visit, a voided dart or a
    "visit" of more than three darts counts as nothing);
  - checked out 100 or more (the same x01 games; the finishing visit, bust-aware);
  - or set a personal best: the game's own number (the result's "This game") beats every earlier
    finished game of the same mode and the same variant on this board — and there are at least
    PB_MIN_GAMES of those, so a player's first games are not "bests" with nothing to beat. Not
    for a run several players share (Cricket, the 501 match): its one number is not this
    player's, so the recap hands in no earlier games for it.

Board side only: `recap._block_for` imports this inside the function (the hub image does
not carry it). Pure apart from what the caller hands in.
"""
from __future__ import annotations

from trainer.stats.x01_metrics import high_finish, live

# Earlier finished games of the same mode and variant before a result can be a personal best.
PB_MIN_GAMES = 3
# A checkout this high is a strong game.
BIG_CHECKOUT = 100


def _is_x01(mode: str | None) -> bool:
    m = str(mode or "")
    return m in ("x01", "match501") or m.startswith("x01_")


def _fmt(v) -> str:
    f = float(v)
    return str(int(f)) if f == int(f) else ("%.1f" % f)


def strong_game(player: str, game: dict, throws: list[dict], hero: dict,
                earlier: list[float]) -> dict | None:
    """{"kinds": [...], "text": "..."} for a strong game, else None.

    `throws`: this player's darts of this game. `hero`: the result's "This game" figure
    (value, label, lower_better). `earlier`: the game numbers of this player's earlier finished
    games of the same mode and variant on this board (the career the result compares with)."""
    from trainer.stats.big_scores import visit_marks

    mode = game.get("mode") or ""
    kinds: list[str] = []
    parts: list[str] = []
    if _is_x01(mode):
        owner = str(game.get("player") or "").strip().lower()   # big_scores' own name rule
        n180 = sum(1 for who, total, _ts in visit_marks(throws, owner) if who == player and total == 180)
        if n180:
            kinds.append("180")
            parts.append("180" if n180 == 1 else "%d× 180" % n180)
        fin = high_finish(live(throws))
        if fin is not None and fin >= BIG_CHECKOUT:
            kinds.append("checkout")
            parts.append("%d checkout" % fin)
    value = hero.get("value")
    if (game.get("status") == "finished" and len(earlier) >= PB_MIN_GAMES and isinstance(value, (int, float))
            and not isinstance(value, bool)):
        lower = bool(hero.get("lower_better"))
        best = min(earlier) if lower else max(earlier)
        if (value < best) if lower else (value > best):
            kinds.append("best")
            label = str(hero.get("label") or "score")
            parts.append("personal best (%s %s, before %s)" % (label, _fmt(value), _fmt(best)))
    if not kinds:
        return None
    text = " · ".join(parts)
    return {"kinds": kinds, "text": text[:1].upper() + text[1:]}
