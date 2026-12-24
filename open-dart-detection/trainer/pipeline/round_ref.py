"""The round's stored reference (`round-NNNN/reference`, uploaded as `<session>-rNNNN-ref`) must
show an EMPTY board: it is the picture dart 1 of the round is diffed against in training
(a throw minus its previous frame).

A round used to store whatever frames opened it. 12 of 7,790 rounds
checked by eye stored darts: a pull executed at the confirm ceiling while darts were still in the
board ("pull (content toward anchor)"), a manual Pull pressed with darts in, darts standing through
a new game. The in-memory reference was sometimes re-photographed later (ref_adopt /
ref_recapture), the stored one never.

Now every round opener says whether its frames read empty. One that does not leaves the round's
reference PENDING: a motion- and LED-quiet look on the decide loop's quiet ticks (no capture, the
monitor's freshest frames; never in the throw path) takes the reference again once the board reads
empty against an independent judge, before dart 1, and writes THAT as the stored reference (the
first one is kept beside it as `reference.first`, never uploaded). No empty reading before dart 1 —
or within DT_REF_RETAKE_MAX_S — and the round is DIRTY: dart 1's throw context carries
`ref_dirty=<opener>` (ceiling_pull / manual_pull / game_new / resume / review_clear), the decision
log says why, and training leaves that dart out. Nothing is guessed.

The judge is never the opener's own frames: a manual Pull and a first game write the empty anchor
from the very frames that opened the round, so a look against that anchor reads empty trivially.
Those openers are judged against the anchor from BEFORE the round opened; with none, the round is
dirty at once (fail closed toward "unknown", DEVELOPMENT RULE)."""
from __future__ import annotations

import time
from pathlib import Path

from trainer import params

def _thresh() -> int:
    return int(params._EMPTY_THRESH)


def _bc(a, b):
    """board_change, or None when the two cannot be compared (a camera missing, a picture that is
    not an image): no reading, never an exception on an opener's path."""
    from trainer.monitor import board_change
    try:
        return int(board_change(a, b))
    except Exception:  # noqa: BLE001 — fail closed: an unreadable reference is not an empty one
        return None


def on_open(st, frames, opener: str, *, verified: bool, judge, elog, tiv: int = 0) -> dict:
    """Record the round just opened (st.round_dir) with the frames stored as its reference.

    verified: the opener itself read these frames as empty (a confirmed takeout, a verified
              clean game start) — nothing to do.
    judge:    the empty anchor to read emptiness against, taken BEFORE the opener wrote any anchor
              (None: there is none, the reference cannot be judged).
    tiv:      darts of the visit already in the board (a resume mid-visit): the reference is
              meant to show them, it is not dirty."""
    now = time.time()
    rec = {"round_dir": str(st.round_dir), "opener": opener, "t": now, "last": 0.0,
           "state": "clean", "judge": judge, "frames": frames, "healed": None}
    reading = None
    if not (verified or tiv > 0):
        reading = _bc(frames, judge) if (judge is not None and frames) else None
        if reading is None or reading >= _thresh():
            rec["state"] = "pending"
    st.round_ref = rec
    if rec["state"] == "pending":
        try:
            elog("round_ref_unverified", opener=opener, round_idx=st.round_idx, reading=reading,
                 judge=judge is not None)
        except Exception:  # noqa: BLE001 — a log line must never stop a round from opening
            pass
        if not frames:
            resolve_dirty(st, "no_frames", elog)
        elif judge is None:
            resolve_dirty(st, "no_judge", elog)
        elif reading is None:
            resolve_dirty(st, "unreadable", elog)
    return rec


def resolve_dirty(st, why: str, elog) -> None:
    rec = st.round_ref
    if not rec or rec["state"] != "pending":
        return
    rec["state"] = "dirty"
    rec["why"] = why
    rec["judge"] = rec["frames"] = rec["healed"] = None          # nothing more to compare: free the pictures
    elog("round_ref_dirty", opener=rec["opener"], why=why, round_idx=st.round_idx,
         after_s=round(time.time() - rec["t"], 2))


def on_anchor_write(st, frames, who: str) -> None:
    """anchor.write_anchor's hook. Only the offset heal re-learns the EMPTY board from a quiet
    post-pull look (decide._maybe_offset_heal); every other later write (a seat or recapture write,
    a game start's) proves stillness at most, so a pending round keeps its judge."""
    rec = getattr(st, "round_ref", None)
    if who == "offset_heal" and rec and rec["state"] == "pending":
        rec["healed"] = frames


def _current(st) -> dict | None:
    rec = getattr(st, "round_ref", None)
    if not rec or str(st.round_dir) != rec["round_dir"]:
        return None
    return rec


def _reading(st, rec, nb):
    """Emptiness of `nb` against the round's judge: the anchor an offset heal re-learned after the
    round opened, else the anchor from before the round opened. Never the board judge's bank: game
    starts and resumes feed it their own (possibly dart-laden) frames."""
    judge = rec["healed"] if rec["healed"] is not None else rec["judge"]
    if judge is None:
        return None
    return _bc(nb, judge)


def look(pipe) -> None:
    """One quiet-tick look for a PENDING round reference. Reads the monitor's freshest frames (no
    capture), at most every DT_REF_RETAKE_EVERY_S, never while the board moves or the LEDs flash."""
    st, ctx = pipe.st, pipe.ctx
    rec = _current(st)
    if rec is None or rec["state"] != "pending":
        return
    now = time.time()
    if pipe.darts_down_now() != 0 or st.held:
        resolve_dirty(st, "dart_before_empty", ctx.elog)
        return
    if now - rec["t"] >= params._REF_RETAKE_MAX_S:
        resolve_dirty(st, "timeout", ctx.elog)
        return
    if now - rec["t"] < params._REF_RETAKE_AFTER_S or now - rec["last"] < params._REF_RETAKE_EVERY_S:
        return
    monitor = ctx.monitor
    if monitor is None or monitor.motion >= params._THROW_THRESH or pipe.flash_lit() or pipe.celebrate_lit():
        return
    rec["last"] = now
    nb = monitor.recent_board()
    if not nb:
        return
    reading = _reading(st, rec, nb)
    if reading is None:
        no_judge = rec["healed"] is None and rec["judge"] is None
        resolve_dirty(st, "no_judge" if no_judge else "unreadable", ctx.elog)
        return
    if reading >= _thresh():
        return
    from trainer import throw_store
    try:
        throw_store.retake_reference(Path(rec["round_dir"]), nb)
    except throw_store.StageWriteError as e:
        ctx.elog("error", where="round_ref_retake", err=str(e)[:200])
        resolve_dirty(st, "write_failed", ctx.elog)
        return
    rec["state"] = "retaken"
    rec["judge"] = rec["frames"] = rec["healed"] = None
    # LIVE: the visit reference becomes the same empty board, so dart 1 is detected and localised
    # against the board it lands on (until now the pulled darts stayed in it all visit). The same
    # move ref_adopt makes on a smaller gate; this one is stricter — quiet, LED-quiet, no dart down,
    # and the board reads EMPTY against the judge.
    st.ref_frames = nb
    ctx.elog("round_ref_retaken", opener=rec["opener"], reading=int(reading), round_idx=st.round_idx,
             after_s=round(now - rec["t"], 2))


def commit_stamp(st, elog) -> dict:
    """Context for the dart whose picture-before is the round's reference. A reference still
    pending at that dart had no empty reading before it: dirty."""
    rec = _current(st)
    if rec is None:
        return {}
    if rec["state"] == "pending":
        resolve_dirty(st, "dart_before_empty", elog)
    if rec["state"] != "dirty":
        # the board checked this reference (clean at the opener, or taken again on an empty board):
        # the data side never infers a dirty reference over it
        return {"ref_checked": rec["state"]}
    return {"ref_dirty": rec["opener"], "ref_dirty_why": rec.get("why")}
