"""One band for a visit, computed once.

Counting stays "N or more". This is the moment: "180", "140", "100", or None.
Every emitter of a visit-closing event calls `attach_visit_band`.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from trainer.games.base import before_open, points

# A visit total is the face value of the darts (T20 is 60). These modes add that
# up. Marks, hits-on-a-target and lives do not — EVENTS_API.md names each one.
_POINT_VISITS = frozenset({
    "count_up", "hs3", "gotcha", "beat_score", "checkout", "finishing50",
})


def visit_points(mode: str | None) -> bool:
    """True when this mode's visit total is dart points, so a band can mean something."""
    m = str(mode or "")
    if m in ("x01", "match501", "party501") or m.startswith("x01_"):
        return True
    return m in _POINT_VISITS


def visit_band(total: object, darts: object, *, busted: bool = False,
               checkout: bool = False, points: bool = True) -> str | None:
    """The band for one visit, or None.

    Only a complete three-dart visit of dart points gets a band. A checkout is
    its own moment and is checked before a bust; both are None. Exactly 180 is
    "180"; 140–179 is "140"; 100–139 is "100".
    """
    if not points or checkout or busted or darts != 3:
        return None
    if isinstance(total, bool) or not isinstance(total, int):
        return None
    if total == 180:
        return "180"
    if 140 <= total < 180:
        return "140"
    if 100 <= total < 140:
        return "100"
    return None


def _one(score: object) -> int | None:
    if score is None:
        return 0
    try:
        return points(str(score))
    except (KeyError, ValueError, IndexError, TypeError):
        return None


def band_for_scores(scores: Sequence[object], *, busted: bool = False,
                    checkout: bool = False, mode: str | None = None) -> str | None:
    """Sum the labels and band them. A label that is not a dart score is no band."""
    if not visit_points(mode):
        return None
    labels = list(scores)
    total = 0
    for score in labels:
        n = _one(score)
        if n is None:
            return None
        total += n
    return visit_band(total, len(labels), busted=busted, checkout=checkout, points=True)


def is_checkout(ev_type: object, payload: Mapping[str, Any] | None) -> bool:
    """A finish: an x01 leg or game won, or a made checkout attempt.

    A count-up game ending is not one — its last visit can still be a 180.
    """
    body = payload or {}
    if ev_type == "leg_complete":
        return True
    if ev_type == "round_complete" and bool(body.get("made")):
        return True
    if ev_type == "game_over" and (bool(body.get("won")) or body.get("finish") is not None):
        return True
    return False


def event_flags(events: Sequence[Any] | None, *, already_busted: bool = False) -> tuple[bool, bool]:
    """(busted, checkout) from the game events this dart produced."""
    busted = already_busted
    checkout = False
    for ev in events or ():
        ev_type = getattr(ev, "type", None)
        payload = getattr(ev, "payload", None)
        if ev_type == "bust":
            busted = True
        if is_checkout(ev_type, payload if isinstance(payload, dict) else None):
            checkout = True
    return busted, checkout


def _counted(score: object, facts: object) -> object:
    """The label, or MISS for a dart that scored nothing: thrown before the opening double."""
    return "MISS" if before_open(str(score), facts if isinstance(facts, dict) else None) else score


def committed_scores(visit_buf: Sequence[Any] | None, this_score: object, facts: object = None) -> list[object]:
    """What the visit's darts scored so far, this dart last. `visit_buf` is the commit buffer,
    `facts` what this dart faced."""
    out: list[object] = []
    for item in visit_buf or ():
        meta = item.get("meta") if isinstance(item, dict) else None
        if isinstance(meta, dict):
            out.append(_counted(meta.get("score"), meta.get("context")))
    out.append(_counted(this_score, facts))
    return out


def held_scores(pv: Mapping[str, Any]) -> list[object]:
    """What the held darts of a preview score: MISS for the ones before the opening double."""
    held = [h.get("score") for h in (pv.get("held") or []) if isinstance(h, dict)]
    n = pv.get("preview_unopened") or 0
    return ["MISS"] * n + held[n:]


def attach_visit_band(payload: dict, scores: Sequence[object], *, cap: object,
                      busted: bool, checkout: bool, mode: str | None) -> None:
    """Set payload['visit_band'] when this event closes the visit. Otherwise leave it out."""
    labels = list(scores)
    limit = cap if isinstance(cap, int) and not isinstance(cap, bool) and cap > 0 else 3
    if not (busted or checkout or len(labels) >= limit):
        return
    payload["visit_band"] = band_for_scores(
        labels, busted=busted, checkout=checkout, mode=mode)
