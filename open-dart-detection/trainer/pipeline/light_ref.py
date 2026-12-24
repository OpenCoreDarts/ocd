"""Empty-board light change: adopt the new picture when the playing area stayed empty.

A room lamp switched off on an empty board changes every camera. The settle is an
obstruction and is dropped, but the old empty picture stays, so the next dart and the
pull are misread. When the board judge still reads the playing area empty, the new
picture becomes the empty reference once the board is still.

A lamp switched while darts are in the board is not adopted. A lamp that also changes
the playing area is not adopted. An arm or a body in front of the board is not adopted.
"""
from __future__ import annotations

import time
from typing import Any

from trainer import params
from trainer.pipeline import idle_ref


def note_jump(pipe, r) -> None:
    """Remember an empty-board light change the judge still reads empty. Otherwise store nothing."""
    if not params.LIGHT_REF:
        return
    st = pipe.st
    if pipe.darts_down_now() != 0 or st.held:
        return
    judge = st.board_judge
    if judge is None:
        return
    val = (getattr(r, "numbers", None) or {}).get("bj_empty_change")
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return
    if float(val) >= float(judge.empty_thresh):
        return
    st.light_jump = {
        "t": time.time(),
        "inc": r.inc,
        "ref": st.ref_frames,
        "quiet_since": None,
        "look": None,
        "look_at": None,
    }


def _drop(st, ctx, why: str) -> None:
    st.light_jump = None
    ctx.elog("light_ref_gave_up", why=why)
    return None


def _restart_looks(jump: dict) -> None:
    jump["look"] = None
    jump["look_at"] = None


def tick(pipe) -> bool:
    """One quiet-tick check. Returns True when the new empty picture was adopted."""
    st, ctx = pipe.st, pipe.ctx
    jump: dict[str, Any] | None = getattr(st, "light_jump", None)
    if jump is None:
        return False
    if not params.LIGHT_REF:
        st.light_jump = None
        return False

    if pipe.darts_down_now() != 0:
        _drop(st, ctx, "dart_down")
        return False
    if st.held:
        _drop(st, ctx, "held")
        return False
    if st.ref_frames is not jump.get("ref"):
        _drop(st, ctx, "ref_changed")
        return False
    now = time.time()
    if now - float(jump.get("t") or 0.0) > float(params.LIGHT_REF_MAX_S):
        _drop(st, ctx, "timeout")
        return False

    if not idle_ref._eligible(pipe, allow_occlusion=True):
        jump["quiet_since"] = None
        _restart_looks(jump)
        return False

    if not idle_ref.quiet_now(pipe):
        jump["quiet_since"] = None
        _restart_looks(jump)
        return False
    if jump.get("quiet_since") is None:
        jump["quiet_since"] = now
    if now - float(jump["quiet_since"]) < float(params.LIGHT_REF_QUIET_S):
        return False

    last_look = jump.get("look_at")
    if last_look is not None and now - float(last_look) < float(params.LIGHT_REF_LOOK_S):
        return False

    monitor = ctx.monitor
    if monitor is None:
        return False
    nb = monitor.recent_board()
    if not nb:
        return False

    residual = idle_ref._bc(nb, st.ref_frames)
    if residual is None:
        return False
    if residual < int(params._EMPTY_THRESH):
        # Whatever it was has left: the board matches the picture from before the jump.
        st.light_jump = None
        return False

    judge = st.board_judge
    reading = None
    if judge is not None:
        try:
            reading = judge.empty_change(nb)
        except Exception:  # noqa: BLE001 — a judge that cannot answer must never adopt
            reading = None
    jump["look_at"] = now
    if reading is None or int(reading) >= int(getattr(judge, "empty_thresh", params._EMPTY_THRESH)):
        _restart_looks(jump)
        return False

    prev = jump.get("look")
    if prev is None:
        jump["look"] = nb
        return False
    between = idle_ref._bc(nb, prev)
    if between is None or between >= int(params._EMPTY_THRESH):
        jump["look"] = nb
        return False

    wrote, stored_ok = idle_ref.commit_empty(
        pipe, nb, "light_change", now, retake_where="light_ref_retake")
    if not wrote:
        jump["quiet_since"] = None
        _restart_looks(jump)
        return False

    after_s = round(now - float(jump.get("t") or now), 3)
    inc = jump.get("inc")
    st.occlusion_at = None
    st.light_jump = None
    ctx.elog("light_ref_adopt", inc=inc, residual=int(residual), judge=int(reading),
             after_s=after_s, stored=stored_ok, round_idx=st.round_idx)
    print("[trainer] empty-board light change adopted (inc %s, judge %s)"
          % (inc, int(reading)), flush=True)
    return True
