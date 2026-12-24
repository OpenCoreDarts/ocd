"""How many darts this board has thrown since its last correction, and what that correction was.

Pure: plain rows in, a small payload out. It does not import trainer.stats.detection (that file is
vendored into central). The phantom test below is the same rule as detection.is_phantom, copied
so the leaf stays untouched.

`dart_origin` on the row wins. When it is absent, origin_facts fills it from source, bounce and
whether the dart has a position. A missing origin is never read as `detected`.
"""
from __future__ import annotations

from typing import Any

from trainer.pipeline.origin import origin_facts

# detection.is_phantom, copied: a removed dart the system showed is a phantom, except a bounce
# taken off, an undo, a clear, a superseded row, and a dart the game refused. Those are not
# corrections.
_NOT_A_PHANTOM = frozenset({"bounce", "undone", "cleared", "superseded", "refused"})
_SYSTEM_ORIGINS = frozenset({"detected", "auto_bounce"})

_EMPTY = {"state": "empty", "darts": None, "last_ts": None, "kind": None, "detail": None}


def _ctx(row: dict) -> dict:
    ctx = row.get("context") or {}
    if isinstance(ctx, str):
        import json
        try:
            ctx = json.loads(ctx or "{}")
        except ValueError:
            ctx = {}
    return ctx if isinstance(ctx, dict) else {}


def _origin(row: dict, ctx: dict) -> str | None:
    """The stamped origin, from the row or its context. Empty is the same as absent."""
    for src in (row, ctx):
        if "dart_origin" in src and src.get("dart_origin"):
            return str(src["dart_origin"])
    return None


def _flag(row: dict, ctx: dict, key: str) -> bool | None:
    """True/False when the row recorded the flag, else None so origin_facts may fill it."""
    if key in row and row.get(key) is not None:
        return bool(row[key])
    if key in ctx:
        return bool(ctx[key])
    return None


def _verdict(kind: str | None, detail: str | None, stop: str | None, counts: bool) -> dict[str, Any]:
    return {"kind": kind, "detail": detail, "stop": stop, "counts": counts}


def _clean() -> dict[str, Any]:
    """A dart the player left. It counts in the streak and it is not a correction."""
    return _verdict(None, None, None, True)


def _skip() -> dict[str, Any]:
    """Not a correction and not a dart of the streak (an undo, a clear, some other removal)."""
    return _verdict(None, None, None, False)


def _motion(detail: str) -> dict[str, Any]:
    return _verdict("motion", detail, None, False)


def _placement(detail: str) -> dict[str, Any]:
    return _verdict("wrong_placement", detail, None, False)


def _stop(which: str) -> dict[str, Any]:
    """unknown_kind or unreadable: the sentence stops, and no dart count is shown."""
    return _verdict(None, None, which, False)


def _is_phantom(reason, origin) -> bool:
    return reason not in _NOT_A_PHANTOM and origin in _SYSTEM_ORIGINS


def _has_point(row: dict, x_key: str, y_key: str) -> bool:
    return row.get(x_key) is not None and row.get(y_key) is not None


def classify_removed(row: dict) -> dict[str, Any]:
    """One removed_darts row. First match wins, same order as the design."""
    ctx = _ctx(row)
    reason = row.get("reason")
    origin = _origin(row, ctx)
    if reason in _NOT_A_PHANTOM:
        return _skip()
    if _is_phantom(reason, origin) and ctx.get("occlusion"):
        return _motion("pull_too_soon")
    if _is_phantom(reason, origin):
        return _motion("phantom")
    return _skip()


def classify_throw(row: dict) -> dict[str, Any]:
    """One throws row. First match wins. `corrected` with a proposal is a wrong placement even
    when the row never got a dart_origin; `corrected` without a proposal is an unknown kind."""
    ctx = _ctx(row)
    origin = _origin(row, ctx)
    bounced = _flag(row, ctx, "bounced_by_player")
    overturned = _flag(row, ctx, "auto_bounce_overturned")
    has_position = _has_point(row, "x_mm", "y_mm")
    has_proposal = _has_point(row, "proposed_x_mm", "proposed_y_mm")
    if origin is None:
        facts = origin_facts(row.get("source"), row.get("bounce"), has_position)
        origin = facts["dart_origin"]
        if bounced is None:
            bounced = bool(facts["bounced_by_player"])
        if overturned is None:
            overturned = bool(facts["auto_bounce_overturned"])
    bounced = bool(bounced)
    overturned = bool(overturned)
    corrected = bool(row.get("corrected"))

    if origin == "missed_board_by_player":
        return _clean()
    if origin == "auto_bounce" and not overturned:
        return _clean()
    if overturned:
        return _motion("false_bounce")
    if origin == "bounce_by_player" or bounced:
        return _motion("bounce_not_seen")
    if origin == "added_by_player":
        return _motion("missed_dart")
    if corrected and has_proposal:
        # lazy: detection_local imports this module for the route payload
        from trainer.stats.detection_local import correction_kind
        detail = correction_kind(row)
        if detail not in ("segment", "bed", "cosmetic"):
            return _stop("unknown_kind")
        return _placement(detail)
    if corrected:
        return _stop("unknown_kind")
    if origin == "unknown":
        return _stop("unreadable")
    if origin == "detected":
        return _clean()
    return _stop("unreadable")


def _num(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        out = float(v)
    except (TypeError, ValueError):
        return None
    if out != out or out in (float("inf"), float("-inf")):
        return None
    return out


def _payload(state: str, darts: int | None, last_ts: float | None,
             kind: str | None, detail: str | None) -> dict[str, Any]:
    return {"state": state, "darts": darts, "last_ts": last_ts, "kind": kind, "detail": detail}


def summarize(throws: list[dict], removed: list[dict], now: float) -> dict[str, Any]:
    """The streak over rows this board already loaded.

    `now` is the board's clock (epoch seconds). The payload carries `last_ts`; the page turns
    that into today / yesterday / N days ago, so the words stay out of this module. Which row
    is the event does not depend on `now`.

    Newest phantom-class removal, and the newest throw that is a named correction, an unknown
    kind, or unreadable. The later of those two is the event. Darts in the streak are live
    throws strictly after that time, and only when every one of them is readable and clean.
    """
    del now
    if not throws and not removed:
        return dict(_EMPTY)

    live = [t for t in throws if not t.get("voided")]
    ordered = sorted(live, key=lambda t: (_num(t.get("captured_ts")) if _num(t.get("captured_ts"))
                                           is not None else float("-inf"), t.get("id") or 0),
                     reverse=True)
    stop: tuple[dict, dict] | None = None
    for t in ordered:
        verdict = classify_throw(t)
        if verdict["kind"] or verdict["stop"]:
            stop = (t, verdict)
            break

    phantom: tuple[dict, dict] | None = None
    for r in removed:
        verdict = classify_removed(r)
        if verdict["detail"] in ("phantom", "pull_too_soon"):
            if phantom is None or _newer_removal(r, phantom[0]):
                phantom = (r, verdict)

    event_row, event, event_ts = _later(stop, phantom)
    if event is None and event_row is None and event_ts is None and (stop or phantom):
        # a correction with no clock: showing a count would be calling the gap clean
        return _payload("unreadable", None, None, None, None)
    if event is None:
        n = sum(1 for t in live if classify_throw(t)["counts"])
        return _payload("none", n, None, None, None)

    if event["stop"] == "unknown_kind":
        return _payload("unknown_kind", None, event_ts, None, None)
    if event["stop"] == "unreadable" or event_ts is None:
        return _payload("unreadable", None, None, None, None)

    n = 0
    for t in live:
        ts = _num(t.get("captured_ts"))
        if ts is None or ts <= event_ts:
            continue
        verdict = classify_throw(t)
        if verdict["stop"]:
            if verdict["stop"] == "unknown_kind":
                return _payload("unknown_kind", None, _num(t.get("captured_ts")), None, None)
            return _payload("unreadable", None, None, None, None)
        if verdict["counts"]:
            n += 1
    return _payload("clean_run", n, event_ts, event["kind"], event["detail"])


def _newer_removal(a: dict, b: dict) -> bool:
    """True when removal `a` is later than `b` (removed_ts, then id)."""
    ta, tb = _num(a.get("removed_ts")), _num(b.get("removed_ts"))
    if ta is None:
        return False
    if tb is None or ta > tb:
        return True
    if ta < tb:
        return False
    return (a.get("id") or 0) > (b.get("id") or 0)


def _later(stop: tuple[dict, dict] | None, phantom: tuple[dict, dict] | None):
    """The later of the stopping throw and the newest phantom. A missing clock does not win."""
    ph_ts = _num(phantom[0].get("removed_ts")) if phantom else None
    th_ts = _num(stop[0].get("captured_ts")) if stop else None
    if phantom and ph_ts is not None and (th_ts is None or ph_ts > th_ts):
        return phantom[0], phantom[1], ph_ts
    if stop and th_ts is not None:
        return stop[0], stop[1], th_ts
    if stop or phantom:
        return None, None, None
    return None, None, None
