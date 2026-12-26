"""Shadow of a dart the after-pull check saw and did not score (DT_PULL_WINDOW_SHADOW).

A dart that lands in the post-pull suppress window and stops moving before it closes never
starts a detection. The after-pull check then sees a quiet, dart-sized change and remembers
it (`recheck_dart`) without scoring. This module asks what the board WOULD score for that
change, logs one `pull_window_shadow` row, and logs a second row when the next detection
arrives so a replay can tell a recovered dart from a dart the motion path then scored
itself. When that detection held two darts, a third row reads the other one: the detection's
picture minus the picture the check took, which already has the first dart in it. Nothing is
held, committed, or written to stats.

The check already waited for a quiet board and already holds the frames. The shadow runs
once per pull, on those frames, and only when the change looks like a dart on at least two
cameras.
"""
from __future__ import annotations

import math
import time
from typing import Any

from trainer import params

# Same camera rule as a dart thrown into a confirm wait: the strongest camera at the
# dart-sized floor, a second camera at the throw threshold. One camera is light or a
# partial view, not a dart the check can score.
MIN_CAMS = 2


def occlusion_cap(median: float | None) -> float:
    """A change this large is a hand or a body, not a dart."""
    floor = float(params._OCCLUSION_INC)
    if median:
        floor = max(floor, float(median) * float(params._OCCLUSION_SIZE_RATIO))
    return floor


def trigger(inc_cams: dict | None, drift: int | float | None, median: float | None,
            darts_down: int) -> dict | None:
    """The shadow fires on a quiet dart-sized change seen on >= 2 cameras. None = no.

    Empty board: drift under the dart-sized floor. A hand: drift at or over the
    obstruction cap. One camera: the second-strongest change is under the throw
    threshold. A dart already recorded: the visit is no longer empty.
    """
    from trainer import multi_dart
    if darts_down != 0 or drift is None or not inc_cams:
        return None
    floor = multi_dart.drift_floor(median)
    cap = occlusion_cap(median)
    seen = sorted((int(v) for v in inc_cams.values()), reverse=True)
    if len(seen) < MIN_CAMS:
        return None
    if float(drift) < floor or seen[0] < floor:
        return None
    if float(drift) >= cap or seen[0] >= cap:
        return None
    if seen[1] < params._THROW_THRESH:
        return None
    return {"drift": int(drift), "floor": round(floor, 1), "cap": round(cap, 1),
            "inc_cams": {int(c): int(v) for c, v in inc_cams.items()},
            "cams": sum(1 for v in seen if v >= params._THROW_THRESH)}


def pair_outcome(inc, drift, *, ratio_cut: float | None = None) -> dict:
    """How the next detection relates to the remembered change.

    About the same change is that dart, detected late: scoring the shadow dart as well
    would be a double. At least DT_MULTI_DART_RATIO times the change is two darts: the
    first one is the dart the motion path lost.
    """
    cut = float(params._MULTI_DART_RATIO if ratio_cut is None else ratio_cut)
    if inc is None or not drift:
        return {"multi_dart": False, "ratio": None, "would_double": False,
                "reason": "no_change"}
    ratio = round(float(inc) / float(drift), 2)
    multi = float(inc) >= cut * float(drift)
    return {"multi_dart": multi, "ratio": ratio, "would_double": not multi,
            "reason": "multi_dart" if multi else "detected_normally"}


def lost_dart(scored: dict | None, noted: dict | None, second: dict | None) -> str | None:
    """Which of the two darts the detection did not score: "second" when its answer lies nearer the
    noted dart, "noted" when it lies nearer the other one. None when a position is missing."""
    if not (scored and noted and second):
        return None
    off = [math.hypot(scored["x"] - p["x"], scored["y"] - p["y"]) for p in (noted, second)]
    return "second" if off[0] <= off[1] else "noted"


def _median(st) -> float | None:
    sizes = getattr(st, "dart_sizes", None)
    return sizes.median() if sizes is not None else None


def _since_pull(st) -> float | None:
    t0 = getattr(st, "last_takeout_ts", None)
    if t0 is None:
        return None
    return round(time.time() - float(t0), 3)


def _score_frames(pipe, frames, ref) -> dict:
    """The normal scoring path, without holding or committing. Fail closed: a miss
    here is a log field, never a dart."""
    from calibration.board_geometry import score_parts
    from trainer.pipeline.decide import localise_dart
    try:
        dart, why, info = localise_dart(pipe, frames, ref)
    except Exception as e:  # noqa: BLE001 — a shadow score must never cost the recheck
        return {"field": None, "score": None, "sector": None, "ring": None,
                "x_mm": None, "y_mm": None, "confidence": None, "source": None,
                "reason": "score_error", "err": str(e)[:200]}
    source = (info or {}).get("source")
    if dart is None:
        return {"field": None, "score": None, "sector": None, "ring": None,
                "x_mm": None, "y_mm": None, "confidence": None, "source": source,
                "reason": why or "no_tip"}
    conf = None if dart.confidence is None else round(float(dart.confidence), 4)
    if dart.no_position or not dart.contact_mm:
        return {"field": "MISS", "score": "MISS", "sector": None, "ring": "miss",
                "x_mm": None, "y_mm": None, "confidence": conf,
                "source": dart.source or source, "reason": "no_position"}
    x = float(dart.contact_mm["x"])
    y = float(dart.contact_mm["y"])
    score, sector, ring = score_parts(x, y)
    return {"field": score, "score": score, "sector": sector, "ring": ring,
            "x_mm": round(x, 2), "y_mm": round(y, 2), "confidence": conf,
            "source": dart.source or source, "reason": "quiet_dart"}


def _mm(scored: dict) -> dict | None:
    if scored["x_mm"] is None or scored["y_mm"] is None:
        return None
    return {"x": scored["x_mm"], "y": scored["y_mm"]}


def _host(pipe):
    """The real pipeline has `st` and `ctx`. A preview-only stand-in does not."""
    st = getattr(pipe, "st", None)
    ctx = getattr(pipe, "ctx", None)
    if st is None or ctx is None:
        return None, None
    return st, ctx


def maybe_log(pipe, frames, drift: int) -> None:
    """After the after-pull check: if the change is a quiet dart on >= 2 cameras, score
    it against the visit reference and log. Never raises into the decide loop."""
    if not params.PULL_WINDOW_SHADOW:
        return
    st, ctx = _host(pipe)
    if st is None:
        return
    if getattr(st, "pull_window_shadow", None) is not None:
        return
    try:
        from trainer.monitor import board_change_per_cam
        ref = st.ref_frames
        if not (frames and ref):
            return
        inc_cams = board_change_per_cam(frames, ref)
        hit = trigger(inc_cams, drift, _median(st), pipe.darts_down_now())
        if hit is None:
            return
        scored = _score_frames(pipe, frames, ref)
        row = {
            "phase": "recheck",
            "drift": hit["drift"],
            "floor": hit["floor"],
            "inc_cams": hit["inc_cams"],
            "cams": hit["cams"],
            "since_pull_s": _since_pull(st),
            "field": scored["field"],
            "score": scored["score"],
            "sector": scored["sector"],
            "ring": scored["ring"],
            "x_mm": scored["x_mm"],
            "y_mm": scored["y_mm"],
            "confidence": scored["confidence"],
            "source": scored["source"],
            "reason": scored["reason"],
        }
        if scored.get("err"):
            row["err"] = scored["err"]
        st.pull_window_shadow = {"drift": hit["drift"], "t": time.time(),
                                 "field": scored["field"], "score": scored["score"],
                                 "mm": _mm(scored), "frames": frames}
        ctx.elog("pull_window_shadow", **row)
    except Exception as e:  # noqa: BLE001 — the shadow must never cost a tick
        if ctx is not None:
            ctx.elog("error", where="pull_window_shadow", err=str(e)[:200])


def pair_next(pipe, inc, *, source: str = "settle") -> None:
    """The next real detection after a shadow dart: log whether it held one dart or two."""
    if not params.PULL_WINDOW_SHADOW:
        return
    st, ctx = _host(pipe)
    if st is None:
        return
    st.pull_window_second = None        # its detection had no position: this one is a later dart
    pending = getattr(st, "pull_window_shadow", None)
    if pending is None:
        return
    try:
        out = pair_outcome(inc, pending.get("drift"))
        ctx.elog("pull_window_shadow", phase="pair", source=source,
                      inc=None if inc is None else int(inc),
                      drift=pending.get("drift"),
                      field=pending.get("field"), score=pending.get("score"),
                      since_shadow_s=round(time.time() - float(pending["t"]), 3),
                      **out)
        if out["multi_dart"]:
            st.pull_window_second = {"base": pending["frames"], "noted": pending["mm"]}
    except Exception as e:  # noqa: BLE001
        if ctx is not None:
            ctx.elog("error", where="pull_window_shadow_pair", err=str(e)[:200])
    st.pull_window_shadow = None


def detection_scored(pipe, frames, served_mm: dict | None) -> None:
    """The detection that held two darts was recorded. Keep its picture and its answer; the other
    dart is read on the next quiet tick, so the recorded one reaches the player without waiting."""
    st, _ = _host(pipe)
    second = getattr(st, "pull_window_second", None)
    if second is not None and "frames" not in second:
        second.update(frames=frames, scored=served_mm)


def read_second(pipe) -> None:
    """Quiet tick: score the dart that came after the noted one and log it. Never held."""
    st, ctx = _host(pipe)
    second = getattr(st, "pull_window_second", None)
    if second is None or "frames" not in second:
        return
    st.pull_window_second = None
    try:
        scored = _score_frames(pipe, second["frames"], second["base"])
        ctx.elog("pull_window_shadow", phase="second",
                 lost=lost_dart(second["scored"], second["noted"], _mm(scored)), **scored)
    except Exception as e:  # noqa: BLE001 — the shadow must never cost a tick
        ctx.elog("error", where="pull_window_shadow_second", err=str(e)[:200])


def pair_close(pipe, *, reason: str) -> None:
    """The visit ended, or the player accounted for the dart, with no later detection."""
    if not params.PULL_WINDOW_SHADOW:
        return
    st, ctx = _host(pipe)
    if st is None:
        return
    st.pull_window_second = None
    pending = getattr(st, "pull_window_shadow", None)
    if pending is None:
        return
    try:
        ctx.elog("pull_window_shadow", phase="pair", source=reason,
                      inc=None, drift=pending.get("drift"),
                      field=pending.get("field"), score=pending.get("score"),
                      since_shadow_s=round(time.time() - float(pending["t"]), 3),
                      multi_dart=False, ratio=None, would_double=False,
                      reason=reason)
    except Exception as e:  # noqa: BLE001
        if ctx is not None:
            ctx.elog("error", where="pull_window_shadow_pair", err=str(e)[:200])
    st.pull_window_shadow = None


def replay_windows(rows: list[dict]) -> list[dict]:
    """Pair each pull with its after-check and the next detection.

    Live logs carry `pull_window_shadow` rows. Older logs do not: a `recheck_dart` is
    the historical stand-in (the check already required a dart-sized quiet change).
    Per-camera increments were not on those recheck rows, so the >= 2 camera rule
    cannot be re-checked offline.
    """
    pulls = ("takeout", "visit_new")
    bounds = pulls + ("game_new", "game_clear", "visit_resume", "review_clear")
    out: list[dict] = []
    i = 0
    n = len(rows)
    while i < n:
        row = rows[i]
        if row.get("type") not in pulls:
            i += 1
            continue
        t0 = float(row["ts"])
        j = i + 1
        window: list[dict] = []
        while j < n and rows[j].get("type") not in bounds:
            window.append(rows[j])
            j += 1
        out.append(_window_record(t0, window))
        i = j
    return out


def _window_record(t0: float, window: list[dict]) -> dict:
    live = [r for r in window if r.get("type") == "pull_window_shadow"
            and r.get("phase") == "recheck"]
    pair = [r for r in window if r.get("type") == "pull_window_shadow"
            and r.get("phase") == "pair"]
    second = [r for r in window if r.get("type") == "pull_window_shadow"
              and r.get("phase") == "second"]
    remembered = [r for r in window if r.get("type") == "recheck_dart"]
    rechecks = [r for r in window if r.get("type") == "takeout_recheck"]
    throws = [r for r in window if r.get("type") == "poll_throw"]
    suspects = [r for r in window if r.get("type") == "multi_dart_suspect"
                and int(r.get("throw_in_visit") or 0) == 1]
    if live:
        fire = True
        drift = live[0].get("drift")
        field = live[0].get("field")
        source = "live"
        cams_known = True
    elif remembered:
        fire = True
        drift = remembered[0].get("drift")
        field = None
        source = "recheck_dart"
        cams_known = False
    else:
        fire = False
        drift = rechecks[0].get("drift") if rechecks else None
        field = None
        source = None
        cams_known = False
    first = throws[0] if throws else None
    inc = None if first is None else first.get("inc")
    ratio = None
    if first is not None and first.get("recheck_ratio") is not None:
        ratio = float(first["recheck_ratio"])
    elif fire and drift and inc is not None:
        ratio = round(float(inc) / float(drift), 2)
    paired = pair_outcome(inc, drift) if fire and first is not None else None
    if pair:
        multi = bool(pair[0].get("multi_dart"))
        would_double = bool(pair[0].get("would_double"))
        pair_reason = pair[0].get("reason")
    elif paired is not None:
        multi = bool(paired["multi_dart"])
        would_double = bool(paired["would_double"])
        pair_reason = paired["reason"]
    else:
        multi = bool(suspects)
        would_double = False
        pair_reason = "no_later_detection" if fire else None
    lost = bool(suspects)
    outcome = "none"
    if fire and (multi or suspects):
        outcome = "recovered"
    elif fire and would_double:
        outcome = "double"
    elif lost and not fire:
        outcome = "missed"
    elif fire:
        outcome = "unconfirmed"
    return {
        "t": t0,
        "fire": fire,
        "source": source,
        "cams_known": cams_known,
        "drift": drift,
        "field": field,
        "inc": inc,
        "ratio": ratio,
        "multi_dart": multi,
        "would_double": would_double,
        "lost": lost,
        "outcome": outcome,
        "pair_reason": pair_reason,
        "second_read": bool(second),
        "lost_dart": second[0].get("lost") if second else None,
        "n_throws": len(throws),
        "mds": bool(suspects),
    }


def replay_counts(records: list[dict]) -> dict[str, Any]:
    fires = [r for r in records if r["fire"]]
    return {
        "pulls": len(records),
        "shadow_fires": len(fires),
        "recovered": sum(1 for r in records if r["outcome"] == "recovered"),
        "double": sum(1 for r in records if r["outcome"] == "double"),
        "missed": sum(1 for r in records if r["outcome"] == "missed"),
        "unconfirmed": sum(1 for r in records if r["outcome"] == "unconfirmed"),
        "lost": sum(1 for r in records if r["lost"]),
        "second_read": sum(1 for r in records if r["second_read"]),
        "lost_second": sum(1 for r in records if r["lost_dart"] == "second"),
        "lost_noted": sum(1 for r in records if r["lost_dart"] == "noted"),
        "cams_known": all(r["cams_known"] for r in fires) if fires else False,
        "fields": sum(1 for r in fires if r.get("field")),
    }
