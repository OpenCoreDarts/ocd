"""The five block kinds a stat pack composes from, and the helpers every pack shares.

Its own module so the packs (count_up, cricket, x01) and the registry in __init__ import it
rather than each other: the registry used to define these and import the packs at the bottom
of the same file, which made import order load-bearing.
"""
from __future__ import annotations

BLOCK_KINDS = frozenset({"tiles", "table", "histogram", "board", "note"})


# --- block builders ------------------------------------------------------------------------

def trend_of(cur, prev, better: str = "higher") -> dict | None:
    """`dir` is BETTER/WORSE, never bigger/smaller — darts-per-leg falling is "up"."""
    if cur is None or prev is None:
        return None
    delta = round(float(cur) - float(prev), 2)
    if delta == 0:
        direction = "flat"
    elif (delta > 0) == (better == "higher"):
        direction = "up"
    else:
        direction = "down"
    return {"delta": delta, "magnitude": round(abs(delta), 2),
            "dir": direction, "better": better}


def tile(label, value, fmt="num1", trend=None, career=None, sub=None) -> dict:
    return {"label": label, "value": value, "fmt": fmt,
            "trend": trend, "career": career, "sub": sub}


def tiles(*items) -> dict:
    return {"kind": "tiles", "items": [i for i in items if i is not None]}


def table(cols, rows) -> dict:
    return {"kind": "table", "cols": list(cols), "rows": list(rows)}


def histogram(bins, caption=None) -> dict:
    return {"kind": "histogram", "bins": list(bins), "caption": caption}


def board(pts, overlay=None, aim=None) -> dict:
    """`aim` (optional) is the scoring treble read from the darts (stats/scoring_aim.py): the
    UI names it and, when it is unclear, prints its `needs` line instead of an offset."""
    out = {"kind": "board", "points": list(pts), "overlay": overlay}
    if aim is not None:
        out["aim"] = aim
    return out


def note(text, more=None) -> dict:
    """A line of small print. `more`: the longer explanation behind it, shown on a tap ("How it is
    counted"), so a card read from the oche stays two lines (Targets footnote)."""
    out = {"kind": "note", "text": text}
    if more:
        out["more"] = more
    return out


def section(key, label, *blocks) -> dict:
    return {"key": key, "label": label, "blocks": [b for b in blocks if b is not None]}


# --- shared helpers ------------------------------------------------------------------------

def all_throws(units) -> list:
    out = []
    for u in units:
        out.extend(u.throws)
    return out


def mean_or_none(vals):
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals), 1) if vals else None


def windowed(sl, fn, better="higher"):
    """(value, trend, career) for a per-unit-list metric — the shape every tile wants."""
    cur = fn(sl.current)
    prev = fn(sl.previous) if sl.trend_ok else None
    career = fn(sl.career)
    return cur, trend_of(cur, prev, better), career


def scatter(units) -> list[dict]:
    pts = []
    for t in all_throws(units):
        if t.get("x_mm") is None or t.get("y_mm") is None:
            continue
        pts.append({"x": round(float(t["x_mm"]), 1), "y": round(float(t["y_mm"]), 1),
                    "ring": t.get("ring") or "miss"})
    return pts
