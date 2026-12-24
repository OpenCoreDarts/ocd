"""The board's own `/stats/rigs`: central's per-rig field record and detection meter, computed
from stats.db alone (offline stats) — the same answer with or without a
central.

The detection RULE is the shared leaf (trainer/stats/detection.py, vendored into central). What
this module owns is the row selection that makes the local rows mirror what central holds:

1. A throw counts for the meter only when it has a `capture_id`. NULL is a row from before the
   board kept removed darts, or one restored from central: it is `unstamped`, on neither side.
   That keeps the regimes apart: no phantom was recorded for those darts, so counting them as
   detected would bias the meter up. Never a guess.
2. Per `capture_id` the LATEST row is the dart (central upserts by capture id): a paired revert
   re-commits under the same id, an undo of an unsent dart hands the id to the rethrow.
3. A throw a removed dart names (`voided_capture_id`) is `voided`: counted once, as that removed
   dart. A voided row nobody names is dropped: an undo of a dart central never had, or a reverted
   dart not yet re-committed or superseded.
4. Removed darts are bucketed by the shared leaf.

The field half (`throws`, `acceptance`, `corrected_*`, `score_accuracy`, ...) is the board's
own summary of the live darts; the conformance test
(trainer/tests/test_detection_conformance.py) holds it to the same arithmetic.
"""
from __future__ import annotations

import math
import statistics
import time
from typing import Any

from trainer.stats import detection as meter
from trainer.stats.correction_streak import summarize as streak_summary

BASIS_LABEL = "same-basis post-0.4.18 (app/basis.py)"       # central's label: the same basis
# trainer 0.4.18 changed what the corrected flag means; central's app/basis.CORRECTED_REGIME_BOUNDARY_TS
CORRECTED_REGIME_BOUNDARY_TS = 1784287300.0
FIELD_KEYS = ("throws", "accepted", "acceptance", "corrected", "corrected_segment", "corrected_bed",
              "corrected_cosmetic", "score_accuracy", "bed_accuracy", "correction_mm_median",
              "correction_mm_mean", "first_ts", "last_ts", "regime_mixed")


def parse_ts(v) -> float | None:
    """`from` / `to` as the field summary reads them: epoch seconds or ISO-8601, `Z`
    accepted, a naive time is UTC. None / "" and a non-finite number (nan, inf) = unbounded.
    Raises ValueError on anything else."""
    if v is None or str(v).strip() == "":
        return None
    s = str(v).strip()
    try:
        out = float(s)
        return out if math.isfinite(out) else None
    except ValueError:
        pass
    from datetime import datetime, timezone
    dt = datetime.fromisoformat(s[:-1] + "+00:00" if s.endswith("Z") else s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _in_window(ts, from_ts, to_ts) -> bool:
    """Both bounds inclusive, as central's loaders."""
    if ts is None:
        return False
    return not ((from_ts is not None and ts < from_ts) or (to_ts is not None and ts > to_ts))


def _ts(v) -> float | None:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _removed_ts(r: dict) -> float | None:
    for k in ("removed_ts", "held_ts"):
        t = _ts(r.get(k))
        if t is not None:
            return t
    return None


def _pt(x, y) -> tuple[float, float] | None:
    try:
        return (float(x), float(y)) if x is not None and y is not None else None
    except (TypeError, ValueError):
        return None


def correction_mm(t: dict) -> float | None:
    """Distance from the proposal to the final point; None when either is missing."""
    prop, conf = _pt(t.get("proposed_x_mm"), t.get("proposed_y_mm")), _pt(t.get("x_mm"), t.get("y_mm"))
    if prop is None or conf is None:
        return None
    return math.hypot(conf[0] - prop[0], conf[1] - prop[1])


def correction_kind(t: dict) -> str | None:
    """Central's app/basis.correction_kind for a stats.db row: "segment" (the proposal named
    another score), "bed" (same score, another physical field), "cosmetic", or None (not corrected,
    or no proposal to judge it by: a typed-in dart, and a dart the model saw but could not place —
    central's throw row has no `no_position` either, so /v1/stats/rigs reads it the same way)."""
    if not t.get("corrected"):
        return None
    score = t.get("score")
    prop = _pt(t.get("proposed_x_mm"), t.get("proposed_y_mm"))
    if prop is None or not score:
        return None
    from calibration.board_model import bed_identity, score_at
    if score_at(*prop) != str(score):
        return "segment"
    conf = _pt(t.get("x_mm"), t.get("y_mm"))
    if conf is not None and bed_identity(*prop) != bed_identity(*conf):
        return "bed"
    return "cosmetic"


def field_summary(throws: list[dict]) -> dict:
    """The field summary over stats.db rows: same keys, same arithmetic."""
    n = len(throws)
    n_acc = sum(1 for t in throws if not t.get("corrected"))
    kc = {"segment": 0, "bed": 0, "cosmetic": 0}
    for t in throws:
        k = correction_kind(t)
        if k in kc:
            kc[k] += 1
    dists = sorted(d for t in throws if t.get("corrected") and (d := correction_mm(t)) is not None)
    tss = [ts for t in throws if (ts := _ts(t.get("captured_ts"))) is not None]
    first, last = (min(tss), max(tss)) if tss else (None, None)
    return {
        "throws": n,
        "accepted": n_acc,
        "acceptance": (n_acc / n) if n else None,
        "corrected": n - n_acc,
        "corrected_segment": kc["segment"],
        "corrected_bed": kc["bed"],
        "corrected_cosmetic": kc["cosmetic"],
        "score_accuracy": ((n_acc + kc["cosmetic"] + kc["bed"]) / n) if n else None,
        "bed_accuracy": ((n_acc + kc["cosmetic"]) / n) if n else None,
        "correction_mm_median": float(statistics.median(dists)) if dists else None,
        "correction_mm_mean": (sum(dists) / len(dists)) if dists else None,
        "first_ts": first,
        "last_ts": last,
        "regime_mixed": (first is not None and last is not None
                         and first < CORRECTED_REGIME_BOUNDARY_TS <= last),
    }


def select(throws: list[dict], removed: list[dict], from_ts=None, to_ts=None) -> dict:
    """{rig_id: {"field": [live rows], "buckets": [...], "removed": [...], "voided": n}} — the
    rows each rig's numbers are computed from (rules 1-4 in the module docstring).

    `throws` = StatsStore.throws_with_rig() (every row, voided ones too, in insert order),
    `removed` = StatsStore.removed_darts(). Like central, the set of voided capture ids is NOT
    windowed: a dart removed after `to` still voids its throw inside the window."""
    voided_ids = {r["voided_capture_id"] for r in removed if r.get("voided_capture_id")}
    latest: dict[str, dict] = {}
    plain: list[dict] = []
    for t in throws:                         # insert order: a later row of a capture id replaces
        cid = t.get("capture_id")
        if cid:
            latest[cid] = t
        else:
            plain.append(t)
    rigs: dict = {}

    def rig(rid):
        return rigs.setdefault(rid, {"field": [], "buckets": [], "removed": [], "voided": 0})

    for t in plain:                          # rule 1: no capture id = unstamped, never guessed
        if t.get("voided") or not _in_window(_ts(t.get("captured_ts")), from_ts, to_ts):
            continue
        g = rig(t.get("rig_id"))
        g["field"].append(t)
        g["buckets"].append(("unstamped",))
    for cid, t in latest.items():
        if not _in_window(_ts(t.get("captured_ts")), from_ts, to_ts):
            continue
        if cid in voided_ids:                # rule 3: counted once, as the removed dart
            rig(t.get("rig_id"))["voided"] += 1
            continue
        if t.get("voided"):                  # ...and a voided row nobody names is no dart at all
            continue
        ctx = t.get("context") or {}
        g = rig(t.get("rig_id"))
        g["field"].append(t)
        g["buckets"].append(meter.throw_bucket(
            ctx.get("dart_origin"), bool(t.get("corrected")),
            bool(ctx.get("bounced_by_player")), bool(ctx.get("auto_bounce_overturned"))))
    for r in removed:
        if _in_window(_removed_ts(r), from_ts, to_ts):
            rig(r.get("rig_id"))["removed"].append(meter.removed_bucket(r.get("reason"), r.get("dart_origin")))
    return rigs


def build_rig_stats(store, from_ts=None, to_ts=None, own_rig: str | None = None) -> dict:
    """The body of the board's GET /stats/rigs: central's /v1/stats/rigs shape, from stats.db.

    `own_rig` is this board's rig id: a dart whose run has no games row (it cannot say which board
    threw it) is this board's own — stats.db is this board's file."""
    throws = store.throws_with_rig()
    removed = store.removed_darts()
    if own_rig:
        for row in throws:
            if row.get("rig_id") is None:
                row["rig_id"] = own_rig
        for row in removed:
            if row.get("rig_id") is None:
                row["rig_id"] = own_rig
    out: list[dict[str, Any]] = []          # one JSON row per rig: field_summary's keys + the meter
    for rid, g in select(throws, removed, from_ts, to_ts).items():
        g["field"].sort(key=lambda t: t["id"])
        out.append({"rig_id": rid, **field_summary(g["field"]),
                    "detection": meter.summarize(g["buckets"], g["removed"], g["voided"])})
    out.sort(key=lambda r: r["throws"], reverse=True)
    # The streak is this board's whole record, not the from/to window and not another card's
    # rows that a carried-over stats.db still holds. `now` is unused by the walk; the page
    # turns last_ts into today / yesterday / N days ago.
    if own_rig:
        own_throws = [t for t in throws if t.get("rig_id") == own_rig]
        own_removed = [r for r in removed if r.get("rig_id") == own_rig]
    else:
        own_throws, own_removed = throws, removed
    streak = streak_summary(own_throws, own_removed, time.time())
    # `own_rig_id` is the board's addition: which row is THIS board (a stats.db carried over from
    # another card holds that board's row as well).
    return {"rigs": out, "basis": BASIS_LABEL, "source": "local", "own_rig_id": own_rig,
            "correction_streak": streak}
