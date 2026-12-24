"""Speculative inference (DT_SPECULATE): run the model during the settle so the decide tick can
reuse (level 2) or shadow-check (level 1) its answer."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Protocol

from trainer.pipeline.anchor import prev_frames
from trainer.session import SessionState

if TYPE_CHECKING:
    from trainer.context import TrainerContext


class SpeculateHost(Protocol):
    """What maybe_speculate needs — trainer.pipeline.core.Pipeline in production."""
    st: SessionState
    ctx: "TrainerContext"
    speculate_level: int             # DT_SPECULATE
    speculation: dict                # the slot {key, frames, proposal, ts}
    speculation_stats: dict


def spec_frames_diff(a: dict, b: dict) -> int:
    from trainer.monitor import board_change
    return board_change(a, b)


def maybe_speculate(p: SpeculateHost):
    st, monitor, elog = p.st, p.ctx.monitor, p.ctx.elog
    speculate_level, speculation, speculation_stats = p.speculate_level, p.speculation, p.speculation_stats
    if speculate_level < 1 or monitor is None or st.game is None or st.game.is_over:
        return
    step3 = getattr(p, "step3", None)
    if step3 is not None and getattr(step3, "is_live", False):
        return
    try:
        sf = monitor.spec_frames()
        if not sf:
            return
        frames, key = sf
        if speculation["key"] == key:
            return
        t0 = time.time()
        proposal = st.throw_source.propose(frames, prev_frames(st))
        speculation.update(key=key, frames=frames, proposal=proposal, ts=time.time())
        speculation_stats["runs"] += 1
        elog("spec_run", ms=round((time.time() - t0) * 1000.0, 1))
    except Exception as e:
        elog("error", where="speculate", err=str(e))
