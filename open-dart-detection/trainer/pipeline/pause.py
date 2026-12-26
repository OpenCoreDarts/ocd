"""Pause detection (pause and the related controls all ship).

A control mutes the camera, for example to straighten the number ring, without the board
scoring misthrows. A hand at the board — straightening the ring, wiping it, adjusting a dart — reads
as darts, phantoms or a pull. While paused the decide loop makes no verdict at all (no throw, takeout
or bounce-out), the motion monitor is held quiet, and no anchor is written (anchor.write_anchor):
nothing the board sees counts. Never resumes by itself — the player taps Resume.

Resume runs on the decide loop's ticks, never in the request: it waits until the board has kept still
(PAUSE_RESUME_QUIET_S), reads it once (the monitor's freshest frames), and compares it with the
picture the next dart would be read against (anchor.prev_frames):

  unchanged      under _EMPTY_THRESH: nothing moved that matters — resume as it was.
  rereferenced   no dart standing (the count, parked darts, a visit waiting for its pull), the board
                 in the state the idle refresh trusts (idle_ref._eligible: no dispute, no reference
                 still waiting to read empty, ...), a change under PAUSE_ADOPT_MAX (the after-pull
                 check's own "light, not a dart" ceiling) against BOTH the visit reference and the
                 empty anchor: the moved ring is the new baseline — the visit reference, the empty
                 anchor and the round's stored reference (dart 1 is trained on its picture minus it).
  pulled         darts standing and the board reads EMPTY against the anchor: they were pulled while
                 paused — the manual pull door (takeout.manual_pull), the darts count as they stood.
  visit_kept     darts of the visit standing, a change under PAUSE_ADOPT_MAX: the darts stay on the
                 card; the next dart is read against the board as it is now (st.pause_ref). Its stored
                 picture-before is the dart before the pause, so its context says `after_pause` and
                 training leaves it out. A board with darts in is never written as the empty anchor.
  ask            anything bigger: the board cannot tell a moved ring from a dart. It stays paused and
                 asks to clear the board (no dart standing) or to pull the darts (darts standing). The
                 next Resume is the player's word that it is clear:
  cleared_by_player  (no dart standing) the board is the new baseline; the round's stored reference is
                 not trusted for training (round_ref dirty, opener "pause_resume") — fail closed.
  pulled         (darts standing) the manual pull door (takeout.manual_pull): the visit's darts count
                 as they stand on the card, the next visit opens on this board.

A pause never changes a score or a stored label. `detection_paused` and `detection_resumed` (with the
outcome and how long it was paused) go to the decision log; a Resume that could not read the board
logs `detection_resume_refused`. Online, the pause is this board's own: the opponent's screen waits
on an open visit as it always does."""
from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING

from trainer import params

if TYPE_CHECKING:
    from trainer.pipeline.decide import PollResult

# How long one paused tick holds the motion monitor quiet. Re-armed every tick (the decide loop
# runs every 0.4 s), so a suppress someone else arms with a shorter window cannot open a gap.
_HOLD_S = 2.0


def _bc(a, b) -> int | None:
    from trainer.monitor import board_change
    try:
        return int(board_change(a, b))
    except Exception:  # noqa: BLE001 — unreadable: fail closed, never an exception on a tick
        return None


def dart_key(st) -> tuple:
    """The darts down right now, as a key: a dart held, committed, parked or taken off changes it."""
    return (len(st.held), len(st.visit_frames or ()), int(st.throw_in_visit or 0),
            len(st.pending_out_of_turn or ()))


def current(st) -> dict | None:
    """The live pause, or None. A pause belongs to the game it was made in."""
    rec = getattr(st, "detection_pause", None)          # a stand-in state may not carry it
    if rec is None or rec.get("run_id") != getattr(st, "run_id", None):
        return None
    return rec


def is_paused(st) -> bool:
    return current(st) is not None


def _elog(pipe, kind: str, **kw) -> None:
    try:
        pipe.ctx.elog(kind, **kw)
    except Exception:  # noqa: BLE001 — a log line must never stop a pause or a resume
        pass


def _base(st, rec: dict) -> dict:
    return {"paused_s": round(time.time() - float(rec["since"]), 1), "round_idx": st.round_idx,
            "darts_down": _darts_down(st)}


def _darts_down(st) -> int:
    from trainer.pipeline import visit
    return int(visit.darts_down_now(st))


def end_stale(pipe) -> None:
    """A pause left over from another game (a new game, a resumed one): ended and logged."""
    st = pipe.st
    rec = getattr(st, "detection_pause", None)
    if rec is not None and rec.get("run_id") != st.run_id:
        st.detection_pause = None
        st.pause_ref = None
        _elog(pipe, "detection_resumed", outcome="game_changed",
              paused_s=round(time.time() - float(rec["since"]), 1))


def pause(pipe) -> str | None:
    """Pause detection now. None on success (also when already paused), else why not."""
    st, ctx = pipe.st, pipe.ctx
    end_stale(pipe)
    if ctx.monitor is None:
        return "no_detection"           # a board with no motion detection has nothing to pause
    if st.game is None or st.round_dir is None:
        return "no_game"
    if pipe.game_ended():
        return "game_over"
    if current(st) is not None:
        return None
    now = time.time()
    st.detection_pause = {"since": now, "run_id": st.run_id, "state": "paused", "ask": None,
                          "cleared": False, "resume_t": None, "quiet_since": None}
    # Every look the loop had deferred was taken against the board as it was before the hand came:
    # a pull waiting for its confirming look, a pull parked behind an edit, the after-pull recheck,
    # a carried settle, the idle refresh. None of it may run on the board the pause leaves behind.
    # (A pull dropped here is not lost: Resume finds the darts gone and asks for the pull.)
    st.takeout_confirm = None
    st.pending_takeout = None
    st.carried_settle = None
    st.takeout_recheck = None
    st.recheck_dart = None
    st.pull_window_shadow = None
    st.pull_window_second = None
    st.idle_ref = None
    st.light_jump = None
    st.pause_ref = None
    m = ctx.monitor
    if m is not None:
        m.suppress(_HOLD_S)
    _elog(pipe, "detection_paused", darts_down=_darts_down(st), round_idx=st.round_idx,
          held=len(st.held), disputed=bool(st.disputed))
    print("[trainer] detection paused (%d dart(s) of the visit down)" % _darts_down(st), flush=True)
    ctx.touch()
    return None


def request_resume(pipe) -> str | None:
    """The player tapped Resume: the next quiet ticks read the board. None on success."""
    st = pipe.st
    end_stale(pipe)
    rec = current(st)
    if rec is None:
        return "not_paused"
    if rec["state"] != "checking":
        # Asked to clear the board, and tapped Resume again: that tap is the player's word that
        # the board is clear now (the round's stored reference still is not trusted for it).
        rec["cleared"] = rec.get("ask") in ("clear_board", "pull_darts")
        rec["state"] = "checking"
        rec["resume_t"] = time.time()
        rec["quiet_since"] = None
        pipe.ctx.touch()
    return None


def _hold_quiet(pipe) -> None:
    m = pipe.ctx.monitor
    if m is None:
        return
    m.suppress(_HOLD_S)
    m.pop_near_misses()         # a hand at the board is not a missed dart


def tick(pipe) -> "PollResult":
    """One decide tick while paused (Pipeline.decide_once's gate). Never raises."""
    st = pipe.st
    rec = current(st)
    _hold_quiet(pipe)
    if rec is not None and rec["state"] == "checking":
        try:
            _check(pipe, rec)
        except Exception as e:  # noqa: BLE001 — a failed check leaves the board paused, never live
            _elog(pipe, "error", where="pause_resume", err=str(e)[:200])
            _refuse(pipe, rec, "error")
    out: PollResult = {"event": False, "rev": st.rev, "disputed": st.disputed,
                       "anchor_suspect": st.anchor_suspect}
    m = pipe.ctx.monitor
    if m is not None:
        out["motion"] = m.motion
    if current(st) is not None:
        out["paused"] = True
    return out


def _refuse(pipe, rec: dict, why: str, **kw) -> None:
    rec["state"] = "paused"
    rec["ask"] = why
    rec["quiet_since"] = None
    _elog(pipe, "detection_resume_refused", why=why, **_base(pipe.st, rec), **kw)
    pipe.ctx.touch()


def _check(pipe, rec: dict) -> None:
    st, monitor = pipe.st, pipe.ctx.monitor
    now = time.time()
    quiet = (monitor is None or int(monitor.motion or 0) < int(params.RECONCILE_QUIET_PX))
    quiet = quiet and not pipe.flash_lit() and not pipe.celebrate_lit()
    since = rec["quiet_since"] if quiet else None
    if quiet and since is None:
        since = now
    rec["quiet_since"] = since
    if since is None or now - float(since) < float(params.PAUSE_RESUME_QUIET_S):
        if now - float(rec["resume_t"]) >= float(params.PAUSE_RESUME_MAX_S):
            _refuse(pipe, rec, "not_still")
        return
    nb = monitor.recent_board() if monitor is not None else None
    if not nb and pipe.ctx.capture_fn is not None:
        nb = pipe.ctx.capture_fn()
    n = _darts_down(st)
    # Darts in the board that the visit's count does not hold: parked out of turn (the online
    # waiting board), a full visit waiting for its pull. They are standing darts all the same.
    standing = (n > 0 or bool(st.pending_out_of_turn) or bool(st.awaiting_pull)
                or bool(st.pull_owed))
    ref = pipe.prev_frames()
    ask = "pull_darts" if standing else "clear_board"
    drift = _bc(nb, ref) if (nb and ref) else None
    if not nb or drift is None:
        _refuse(pipe, rec, ask, drift=None)        # nothing to read: fail closed
        return
    if drift < params._EMPTY_THRESH:
        _finish(pipe, rec, "unchanged", drift)
        return
    if standing:
        empty = _bc(nb, st.empty_anchor) if st.empty_anchor else None
        if empty is not None and empty < params._EMPTY_THRESH:
            # The darts were pulled while paused, and the board reads empty against the anchor:
            # that is a pull the board can see — the manual pull door, on the first Resume.
            _end_pause(pipe)
            events = pipe.manual_pull(nb)
            _log_resumed(pipe, rec, "pulled", drift, committed=len(events), empty_change=empty)
        elif drift < int(params.PAUSE_ADOPT_MAX):
            st.pause_ref = {"frames": nb, "key": dart_key(st)}
            _finish(pipe, rec, "visit_kept", drift)
        elif not rec.get("cleared"):
            _refuse(pipe, rec, ask, drift=drift)
        else:
            _end_pause(pipe)
            events = pipe.manual_pull(nb)
            _log_resumed(pipe, rec, "pulled", drift, committed=len(events))
        return
    # Nothing standing by the count. The board is taken as the new EMPTY board by itself only in the
    # state the idle refresh trusts (no dispute, no occlusion, no reference still waiting to read
    # empty, ...: idle_ref._eligible), and only when it reads a light-sized change against BOTH the
    # visit reference and the empty anchor. Anything else asks, and the player's word is not trusted
    # for training.
    from trainer.pipeline import idle_ref
    anchor_drift = _bc(nb, st.empty_anchor) if st.empty_anchor else None
    eff = max(drift, anchor_drift) if anchor_drift is not None else None
    if eff is not None and eff < int(params.PAUSE_ADOPT_MAX) and idle_ref._eligible(pipe):
        _adopt(pipe, rec, nb, eff, trusted=True)
    elif not rec.get("cleared"):
        _refuse(pipe, rec, ask, drift=drift, anchor_drift=anchor_drift)
    else:
        _adopt(pipe, rec, nb, drift, trusted=False)


def _adopt(pipe, rec: dict, nb: dict, drift: int, *, trusted: bool) -> None:
    """No dart of the visit standing: the still board is the new empty baseline."""
    st = pipe.st
    _end_pause(pipe)
    st.ref_frames = nb
    pipe.write_anchor(nb, "pause_resume")
    stored = False
    if st.round_dir is not None and int(st.throw_in_visit or 0) == 0 and not st.record_used:
        from trainer import throw_store
        try:
            throw_store.retake_reference(Path(st.round_dir), nb)
            stored = True
        except throw_store.StageWriteError as e:
            _elog(pipe, "error", where="pause_resume_retake", err=str(e)[:200])
    if not (trusted and stored):
        # Dart 1 of this round is trained on its picture minus the stored reference: one the board
        # could not check (the player's word, or not re-photographed) is left out (fail closed).
        from trainer.pipeline import round_ref
        st.round_ref = {"round_dir": str(st.round_dir), "opener": "pause_resume", "t": time.time(),
                        "last": 0.0, "state": "pending", "judge": None, "frames": None, "healed": None}
        round_ref.resolve_dirty(st, "board_changed" if stored else "not_retaken", pipe.ctx.elog)
    _log_resumed(pipe, rec, "rereferenced" if trusted else "cleared_by_player", drift, stored=stored)


def _end_pause(pipe) -> None:
    st = pipe.st
    st.detection_pause = None
    m = pipe.ctx.monitor
    if m is not None:
        # Anything parked during the pause goes; a short blind window for the hand that just left.
        m.suppress(float(params._POST_PULL_SUPPRESS_S))
        m.pop_near_misses()
        m.reset_peak()


def _finish(pipe, rec: dict, outcome: str, drift: int) -> None:
    _end_pause(pipe)
    _log_resumed(pipe, rec, outcome, drift)


def _log_resumed(pipe, rec: dict, outcome: str, drift, **kw) -> None:
    st = pipe.st
    _elog(pipe, "detection_resumed", outcome=outcome, drift=drift, cleared=bool(rec.get("cleared")),
          **_base(st, rec), **kw)
    print("[trainer] detection resumed after %.0fs: %s (change %s)"
          % (time.time() - float(rec["since"]), outcome, drift), flush=True)
    pipe.ctx.touch()


# ---- the next dart after a resume with darts standing ------------------------------------------


def ref_frames(st):
    """The reference the next dart is read against after a resume with darts standing, while no
    dart has come or gone since (anchor.prev_frames). None otherwise."""
    pr = getattr(st, "pause_ref", None)
    if pr is None or pr.get("key") != dart_key(st):
        return None
    return pr["frames"]


def take_after_pause(st) -> bool:
    """For the dart being recorded now: True when it is the first since a resume that re-referenced
    around standing darts — its stored picture-before predates the pause. Consumed once."""
    if getattr(st, "pause_ref", None) is None:
        return False
    st.pause_ref = None
    return True


# ---- the view -----------------------------------------------------------------------------------


def view(st, game_over: bool = False) -> dict | None:
    """/status's `detection_pause`: None while detection runs (and on a finished game)."""
    rec = current(st)
    if rec is None or game_over:
        return None
    return {"state": rec["state"], "ask": rec.get("ask"),
            "paused_s": int(time.time() - float(rec["since"])), "darts_down": _darts_down(st)}
