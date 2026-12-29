"""The decision loop: one tick of /poll / the DecisionWorker turns the monitor's settle into
a takeout, a dispute, a bounce-out, a held or committed dart — or nothing. Also the
out-of-turn buffer and the batch-review UI hint stash.

decide_once_body takes the Pipeline itself; DecideHost below names the slice it uses."""
from __future__ import annotations

import dataclasses
import time
from dataclasses import dataclass
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Protocol

from typing_extensions import Required, TypedDict   # extra_items (PEP 728): stdlib from 3.15

from trainer import params, perf
import trainer.pipeline.anchor as pipeline_anchor
import trainer.pipeline.idle_ref as idle_ref
import trainer.pipeline.light_ref as light_ref
import trainer.pipeline.pause as pause_mod
import trainer.pipeline.pull_window_shadow as pull_window_shadow
import trainer.pipeline.round_ref as round_ref
import trainer.pipeline.speculate as pipeline_speculate
from trainer.online_match_port import live_match_port, notify_match_port
from trainer.pipeline.dart import Dart
from trainer.pipeline.errors import GAME_REFUSED, PipelineConflict
from trainer.session import PendingTakeout, SessionState, TakeoutRecheck

if TYPE_CHECKING:
    from trainer.context import TrainerContext
    from trainer.monitor_port import MonitorPort


def _deliver_due_turn(st, pub, force: bool = False) -> None:
    """Publish a deferred v14 turn-flip once it comes due.

    Two hazards this exists to survive:

    - **A racing stash must never be destroyed.** Routes reach `commit_held` -> `pub_turn`
      on uvicorn's threadpool WITHOUT the scoring lock, so a stash can appear between our
      read and our clear. `pub_turn` has already updated its dedup (`last_turn`) by then,
      so a swallowed stash is not merely late — that player's flip never publishes at all
      and the strip holds the wrong colour for their whole visit. Clear by IDENTITY: if
      the slot no longer holds the tuple we read, someone newer owns it, so leave it.
    - **A stash must not outlive its game.** `decide_once_body` early-returns while
      `game.is_over`, so a stash created by the winning pull pends until the rematch and
      would repaint the new game's opening turn with the dead game's player. Bind to
      `run_id` rather than to a wall-clock age (a 5s guard let a fast rematch through).
    """
    tp = st.turn_pub_due
    if tp is None:
        return
    due, player, run_id = tp
    if not force and time.time() < due:
        return
    if st.turn_pub_due is tp:      # not replaced by a racing stash
        st.turn_pub_due = None
    if run_id and run_id != (st.run_id or ""):
        return                                       # belonged to a game that is gone
    pub("turn", player=player)


def remember_ui(st, envelope: Mapping[str, Any] | None):
    if not envelope:
        return envelope
    evs = envelope.get("events")
    if evs is not None:
        st.ui_events = list(evs)
        st.ui_events_rev = int(st.rev)
    hints = {}
    for k in ("bounce_candidate", "auto_bounce", "held_idx", "takeout", "event",
              "contact_mm", "score"):
        if k in envelope and envelope[k] is not None:
            hints[k] = envelope[k]
    if hints:
        st.ui_hints = hints
    return envelope


def bounce_blocked_by_takeout(st, now: float) -> bool:
    """v11: within _BOUNCE_TAKEOUT_LOCKOUT_S of a takeout, an impact with little/no content
    change is the pull-hand's tail, not a fallen dart — 6/6 field fakes sat at 2.05–2.13s
    post-takeout (2 with no dart thrown at all) while real first darts start at 3.5s (p5) and
    real bounces at 7.6s+. Blocks BOTH auto-record and the advisory hint at both sites."""
    lt = st.last_takeout_ts
    if lt is None:
        return False
    from trainer import params as _p
    return (now - lt) < _p._BOUNCE_TAKEOUT_LOCKOUT_S


class DecideHost(Protocol):
    """What one decision tick needs — trainer.pipeline.Pipeline in production."""
    st: SessionState
    ctx: "TrainerContext"
    speculate_level: int                  # DT_SPECULATE
    speculation: dict                # the speculation slot {key, frames, proposal, ts}
    speculation_stats: dict
    takeout_stats: dict
    geom_shadow: Any                 # DT_GEOM_SHADOW worker; a no-op when off
    geom_arbiter: Any                # DT_GEOM_ARBITRATE (the field A/B)

    def do_takeout(self, ev, reason: str, numbers: dict, suppress_s: float | None = None,
                   pull_emit=None) -> PollResult: ...
    def takeout_confirm_tick(self) -> PollResult | None: ...
    def reconcile(self): ...
    def dispute_timeout_frames(self): ...
    def maybe_speculate(self) -> None: ...
    def flash_lit(self, at=None) -> bool: ...
    def celebrate_lit(self, at=None) -> bool: ...
    def write_anchor(self, frames, who: str, captured_at=None) -> bool: ...
    def prev_frames(self): ...
    def darts_down_now(self) -> int: ...
    def frozen_visit_cap(self) -> int: ...
    def visit_closed(self) -> bool: ...
    def game_ended(self) -> bool: ...
    def pub(self, ev_type: str, **data) -> None: ...
    def game_view(self) -> dict: ...
    def hold(self, frames, proposed, source: str, confidence: float = 1.0, flight=None,
             uncertain: bool = False, miss_mass=None, no_position: bool = False, arb=None,
             proposal_frames=None) -> PollResult: ...
    def preview(self) -> dict: ...
    # the game view after the dart, WITHOUT `event`: callers wrap it ({"event": True, **res})
    def commit(self, frames, dart, *, flight=None, landed_published: bool = False) -> dict[str, Any]: ...


class PollResult(TypedDict, total=False, extra_items=Any):
    """What one decide tick returns: the /poll envelope, and what remember_ui stashes for
    /status. Every tick says `event`; a tick that recorded, held, flushed or cleared
    something also spreads the full game_view() (rev, held, state, ...) into it — hence
    `extra_items`: the keys below are checked, the spread view's keys are allowed. Every
    other tick carries `rev` + the live dispute flags so a client that lost the destructive
    /poll read re-syncs (SessionState.rev) — except the THROW-with-no-tip tick, which
    has never carried `rev`."""
    event: Required[bool]
    rev: int
    disputed: bool
    anchor_suspect: bool
    motion: Any
    fps: dict
    deferred: bool                   # the gate (or a takeout's save_first / confirm wait) held off
    save_first: bool                 # a takeout waits for the crosshair edit to land
    confirming: bool                 # a takeout waits for its confirming look
    residual_clear: bool             # a residual pull re-baselined
    waiting_turn: bool               # an out-of-turn dart was parked
    pending_early: int
    bounce_candidate: bool
    auto_bounce: bool
    takeout: bool
    events: list
    contact_mm: dict | None


def note_out_of_turn(st, outcome: str, n: int) -> None:
    """Remember what happened to the last out-of-turn dart (display-only, MINOR 32)."""
    st.out_of_turn_last = {"outcome": outcome, "n": int(n), "at": round(time.time(), 3)}


def buffer_out_of_turn(pipe: DecideHost, ev, bounce: bool = False, peak: int = 0, flight=None) -> int:
    """Park a dart that landed while the hub says it is not our throw.

    Localised HERE rather than at flush time on purpose: `propose` diffs the board against
    the previous frames, and by the time the turn comes back the opponent may have pulled,
    the lighting may have moved and — if they threw again — the reference is gone. The
    proposal is only correct while it is fresh.

    It goes through the same scoring stack as a dart in turn (localise_dart: live Step 3, or the
    geometry arbiter, the model, the refiner and the Step 3 shadow), with the early-dart guard on:
    a vague tip is refused before arbitration. Until 0.11.73 it got the
    model's point alone, and lost the arbitration record on the way into the visit.

    Capped at the visit cap: a fourth early dart cannot be played into a 3-dart visit, so
    it is refused loudly instead of silently making a 4-dart visit at flush time.
    Caller holds scoring_lock."""
    st, monitor, elog, visit_cap = pipe.st, pipe.ctx.monitor, pipe.ctx.elog, pipe.frozen_visit_cap
    buf = st.pending_out_of_turn
    if len(buf) >= int(visit_cap()):
        elog("out_of_turn_overflow", n=len(buf), cap=int(visit_cap()))
        note_out_of_turn(st, "overflow", len(buf))
        return len(buf)
    # A bounce keeps `ev` too: the settled board after the impact, which the in-turn auto
    # bounce holds as its frames (the next dart's picture-before), and its peak for the log.
    entry = {"frames": ev if bounce else None, "contact_mm": None, "source": "out-of-turn",
             "confidence": 1.0, "flight": None, "bounce": bool(bounce),
             "peak": int(peak or 0), "ts": time.time(), "leg": leg_key(st.game)}
    if not bounce:
        try:
            d, why, info = localise_dart(pipe, ev, pipe.prev_frames(), oot_guard=True)
        except Exception as e:                       # a failed proposal must not eat the poll
            elog("error", where="out_of_turn_propose", err=str(e))
            return len(buf)
        if why == "no_tip":
            # No tip found — same as the in-turn THROW-with-no-tip path: record nothing.
            # Deliberately NOT buffered as a miss: we would be inventing a dart.
            elog("out_of_turn_no_tip", n=len(buf), source=info.get("source"))
            note_out_of_turn(st, "no_tip", len(buf))
            return len(buf)
        if d is None:                                # "uncertain": the early-dart guard said no
            # The motion that got us here may have been the OPPONENT's — their takeout seen by
            # one camera fires the same way (inc on cam0 only, peaks 98 and
            # 158, confidence 0.05, flushed into the next visit as S8 and S7). A live dart at
            # this confidence is still a dart (motion was ours); a parked one is a guess about a
            # motion we cannot attribute, so it is not kept. Fail closed, log it, keep it apart.
            conf = float(info.get("confidence") or 0.0)
            elog("out_of_turn_uncertain", n=len(buf), confidence=round(conf, 4),
                 no_position=bool(info.get("no_position", False)),
                 min_conf=float(params.OOT_MIN_CONF), source=info.get("source"),
                 **({"start": info.get("start"), "strong_cams": info.get("strong_cams")}
                    if info.get("source") == "step3" else {}))
            note_out_of_turn(st, "uncertain", len(buf))
            return len(buf)
        if d.arb is not None:
            d.arb["out_of_turn"] = True                # label.json says it came through the buffer
        entry.update({"frames": ev, "contact_mm": d.contact_mm, "source": d.source,
                      "confidence": d.confidence, "uncertain": d.uncertain,
                      "miss_mass": d.miss_mass, "no_position": d.no_position, "arb": d.arb,
                      "proposal_frames": d.proposal_frames,
                      "flight": (flight if flight is not None
                                 else monitor.pop_flight() if monitor is not None else None)})
    buf.append(entry)
    note_out_of_turn(st, "parked", len(buf))
    elog("out_of_turn_held", n=len(buf), bounce=bool(bounce),
         confidence=round(float(entry.get("confidence") or 0.0), 4))
    print("[trainer] dart landed out of turn — held (%d waiting for your turn)" % len(buf),
          flush=True)
    return len(buf)


def leg_key(game):
    """Which leg a parked dart was thrown in: legs won so far. None for unlegged games."""
    legs = getattr(game, "legs", None)
    try:
        return int(sum(legs)) if legs is not None else None
    except TypeError:
        return None


def settle_out_of_turn(pipe: DecideHost) -> int:
    """THE turn boundary for parked darts.

    Called from the motion loop AND from the match port's hub poll, because the flush used
    to live only in decide_once_body below its `monitor is None` guard: a board whose
    darts arrive any other way (the "Detect now" door, a scripted rig) parked a dart and
    then reported `pending_early: 1` / `outcome: parked` for the rest of the match. Every
    outcome is decided here, so the buffer can never outlive the reality it describes:

      match gone / game over -> discarded (it must never fall into the next game)
      the leg moved on -> leg_over (thrown in a leg that is finished)
      this board is on turn -> played (into the visit, in throw order)
      otherwise -> still parked.
    Caller holds scoring_lock. Returns how many darts were played in."""
    st, ctx = pipe.st, pipe.ctx
    elog, touch = ctx.elog, ctx.touch
    buf = st.pending_out_of_turn
    if not buf:
        return 0
    mp = live_match_port(ctx)
    g = st.game
    if mp is None or g is None or getattr(g, "is_over", False):
        elog("out_of_turn_discarded", n=len(buf), why="match_gone")
        note_out_of_turn(st, "discarded", len(buf))
        st.pending_out_of_turn = []
        touch()
        return 0
    now_leg = leg_key(g)
    stale = [e for e in buf if e.get("leg") is not None and e.get("leg") != now_leg]
    if stale:
        elog("out_of_turn_discarded", n=len(stale), why="leg_over")
        note_out_of_turn(st, "leg_over", len(stale))
        st.pending_out_of_turn = [e for e in buf if e not in stale]
        touch()
        if not st.pending_out_of_turn:
            return 0
    if not mp.allows_scoring():
        return 0
    n = _flush_out_of_turn(pipe)
    if n:
        touch()
    return n


def note_nonmotion_hold(st, via: str) -> None:
    """Stamp a hold the motion path did not make (the out-of-turn flush; a handover hold next).

    A motion hold sits behind its own emit, and the FSM does not trigger again for cooldown_s
    (motion_fsm.tick), which is what keeps that hold's dart_landed LED flash from reading as a
    dart. A hold made here has no emit in front of it: the flash lights about 0.15 s later on an
    idle FSM and settles about 0.55 s later as a small change."""
    st.nonmotion_hold_at = time.time()
    st.nonmotion_hold_via = via


def _release_light_change(pipe: DecideHost, tick: _Tick, inc) -> dict | None:
    """Is this settle a light change no cooldown kept out? None = no.

    Three windows, one size test:
    - within _RELEASE_LIGHT_GUARD_S of a hold the motion path did not make (note_nonmotion_hold):
      its dart_landed flash has no emit, so no cooldown, in front of it (via = that door);
    - a settle the FSM re-armed at a cooldown's edge (DT_COOLDOWN_REARM, via=cooldown_rearm): what
      the cooldown refused may have been the previous dart's flash, over the trigger;
    - a settle whose motion started before the end of a cooldown a pull handed back
      (DT_PULL_RELEASES_COOLDOWN, via=pull_release): the pull verdict's light and the turn flip
      used to fall inside that cooldown.
    In each, a change under the rig's light floor is light. The floor is the after-pull check's
    (multi_dart.drift_floor: _REF_ADOPT_MAX, or a fraction of the rig's median dart once it has
    one), so no new pixel count. Not a timer alone: real darts settle 0.15-0.8 s after a flush
    too (motion starting 0.01-0.26 s after it), and they read above the floor."""
    from trainer import multi_dart
    st = pipe.st
    if tick.source != "settle" or inc is None:
        return None
    hit, via, since = False, None, None
    at = float(st.nonmotion_hold_at or 0.0)
    edge = float(st.pull_light_until or 0.0)
    started = tick.motion_at if tick.motion_at is not None else tick.landed_at
    if at and 0.0 <= time.time() - at <= float(params._RELEASE_LIGHT_GUARD_S):
        hit, via, since = True, (st.nonmotion_hold_via or None), time.time() - at
    elif tick.rearm:
        hit, via = True, "cooldown_rearm"
    elif (edge and started is not None and float(started) < edge
          and time.time() - edge <= float(params._RELEASE_LIGHT_GUARD_S)):
        hit, via = True, "pull_release"
    if not hit:
        return None
    median = _size_track(st).median()
    floor = multi_dart.drift_floor(median)
    if float(inc) >= floor:
        return None
    return {"via": via, "inc": int(inc), "floor": round(floor, 1),
            "since_s": (round(since, 3) if since is not None else None),
            "size_ratio": (round(float(inc) / median, 2) if median else None)}


def flash_shape(inc, inc_cams, peak, median) -> bool:
    """True when a change is the strip lighting one camera: others stay dark, size under a dart,
    peak close to the change. Missing numbers stay a throw."""
    if float(params._FLASH_OTHER_MAX) <= 0.0:
        return False
    if inc is None or inc_cams is None or peak is None:
        return False
    try:
        vals = sorted((int(v) for v in inc_cams.values()), reverse=True)
        inc_f = float(inc)
        peak_f = float(peak)
    except (TypeError, ValueError, AttributeError):
        return False
    if len(vals) < 3:
        return False
    if vals[1] >= float(params._FLASH_OTHER_MAX):
        return False
    cap = float(median) if median else float(params._FLASH_ONE_CAM_MAX)
    if inc_f >= cap:
        return False
    if peak_f > float(params._FLASH_PEAK_RATIO) * inc_f:
        return False
    return True


def _flash_cap(median) -> float:
    return float(median) if median else float(params._FLASH_ONE_CAM_MAX)


def _flash_on_change(pipe: DecideHost, tick: _Tick, r: _Reading, peak: int) -> dict | None:
    """Is this settle the verdict flash while it is still lit? None = no.

    About 0.88 s after a verdict the cooldown's edge re-reads the board with the flash on.
    A strip that lights a spot beside the board on one camera reads over the light floor
    and would be held as a miss with no position. Within _LED_FLASH_S of the verdict a
    settle is light only by flash_shape. Real darts in that window are seen by more than
    one camera, or move with a flight peak. The settle's own time (landed_at) is measured."""
    st = pipe.st
    flash_at = float(st.verdict_flash_at or 0.0)
    if tick.source != "settle" or not flash_at or r.inc is None:
        return None
    at = float(tick.landed_at) if tick.landed_at is not None else time.time()
    since = at - flash_at
    if not 0.0 <= since <= float(params._LED_FLASH_S):
        return None
    median = _size_track(st).median()
    if not flash_shape(r.inc, r.numbers.get("inc_cams"), peak, median):
        return None
    cap = _flash_cap(median)
    return {"inc": int(r.inc), "cap": round(cap, 1), "since_flash_s": round(since, 3),
            "size_ratio": (round(float(r.inc) / median, 2) if median else None)}


def _flash_off_change(pipe: DecideHost, tick: _Tick, r: _Reading, peak: int) -> dict | None:
    """Is this settle the board's own verdict flash going OFF? None = no.

    The flash a verdict starts (st.verdict_flash_at) ends _LED_FLASH_S later and settles as a small
    change on the camera the strip lights (one settle: inc 58 on cam0
    only, landed + 2.07 s, scored a no-position MISS). Within _FLASH_OFF_GUARD_S after that moment
    a settle is light only by its SHAPE too: under the rig's light floor (multi_dart.drift_floor,
    the release guard's) or matching flash_shape, on one camera (every other under
    _PHANTOM_OTHER_MAX) and with a peak under _PHANTOM_PEAK_MAX. Real darts land in this window
    all the time and read larger, on more cameras, with a flight peak. The settle's own time
    (landed_at) is measured, not the decision's."""
    from trainer import multi_dart
    st = pipe.st
    flash_at = float(st.verdict_flash_at or 0.0)
    guard = float(params._FLASH_OFF_GUARD_S)
    if tick.source != "settle" or not flash_at or guard <= 0.0 or r.inc is None:
        return None
    at = float(tick.landed_at) if tick.landed_at is not None else time.time()
    since = at - flash_at
    off = float(params._LED_FLASH_S)
    if not off <= since <= off + guard:
        return None
    if peak >= params._PHANTOM_PEAK_MAX:
        return None
    vals = sorted((int(v) for v in (r.numbers.get("inc_cams") or {}).values()), reverse=True)
    if len(vals) < 2 or vals[1] >= params._PHANTOM_OTHER_MAX:
        return None
    median = _size_track(st).median()
    floor = multi_dart.drift_floor(median)
    if float(r.inc) >= floor and not flash_shape(
            r.inc, r.numbers.get("inc_cams"), peak, median):
        return None
    return {"inc": int(r.inc), "floor": round(floor, 1), "since_flash_s": round(since, 3),
            "size_ratio": (round(float(r.inc) / median, 2) if median else None)}


def _flush_out_of_turn(pipe: DecideHost) -> int:
    """Play the parked darts into the visit now that the turn is ours.

    In throw order, through the ordinary hold path, so each one reaches the hub, the
    tablet and the training record exactly as if it had been thrown a moment later —
    which, as far as the match is concerned, is what happened.
    """
    st, elog, visit_cap, hold = pipe.st, pipe.ctx.elog, pipe.frozen_visit_cap, pipe.hold
    buf, n = st.pending_out_of_turn, 0
    st.pending_out_of_turn = []                      # detach first: hold() re-enters decide
    for e in buf:
        full = len(st.held) >= int(visit_cap())
        if full or pipe.visit_closed():
            elog("out_of_turn_dropped_full", dropped=len(buf) - n,
                 reason="visit_full" if full else "visit_closed")
            print("[trainer] visit already over — %d early dart(s) could not be played"
                  % (len(buf) - n), flush=True)
            break
        if e.get("bounce"):
            # A bounce has no point: hold() would read the missing one (TypeError, after it had
            # appended a half dart). It plays in as the in-turn auto bounce does.
            _hold_auto_bounce(pipe, int(e.get("peak") or 0), {"via": "out_of_turn"},
                              "[trainer] early bounce-out now counts (peak %d)"
                              % int(e.get("peak") or 0), frames=e.get("frames"))
        else:
            res = hold(e["frames"], e["contact_mm"], e["source"],
                       confidence=e["confidence"], flight=e["flight"],
                       uncertain=bool(e.get("uncertain", False)), miss_mass=e.get("miss_mass"),
                       no_position=bool(e.get("no_position", False)),
                       **({"arb": e["arb"]} if e.get("arb") else {}),
                       **({"proposal_frames": e["proposal_frames"]} if e.get("proposal_frames") else {}))
            if not (res or {}).get("event"):
                # Refused (the visit closed on the dart before): not played, and its `pulled`
                # must not land on the dart before it.
                elog("out_of_turn_dropped_full", dropped=len(buf) - n, reason="hold_refused")
                break
        if e.get("pulled") and st.held:
            st.held[-1]["pulled"] = True       # out of the board: never a diff reference
        n += 1
    if n:
        note_out_of_turn(st, "played", n)
        # These holds published dart_landed with no motion emit behind them, so no FSM cooldown
        # covers the LED flash they start (a 107 px settle 0.59 s later was
        # held as a MISS). _release_light_change reads this clock.
        note_nonmotion_hold(st, "out_of_turn")
        elog("out_of_turn_flushed", n=n)
        print("[trainer] %d dart(s) thrown early now count" % n, flush=True)
    return n


@dataclass
class _Tick:
    """This tick's frames and where they came from: a settle (with the emit bundle's flight,
    peak and landed_at), the reconcile net, or the dispute-timeout probe. ev None = quiet."""
    ev: Any
    source: str
    flight: Any = None
    peak: Any = None
    landed_at: Any = None
    motion_at: Any = None            # when the settle's motion began (the emit bundle's)
    rearm: Any = None                # the FSM re-armed at a cooldown's edge (motion_fsm): its record


@dataclass
class _Reading:
    """The gate's reading of a tick's frames. `numbers` is splatted into every decision-log
    row the tick emits (and stashed with a deferred takeout)."""
    inc: Any
    empty_change: Any
    content_before: Any
    content_after: Any
    verdict: str
    numbers: dict
    after_occlusion: bool = False     # the first settle after a discarded obstruction (its leaving)


def _monitor(pipe: DecideHost) -> "MonitorPort":
    """The motion monitor, for the helpers below decide_once_body's guard (it returns first on a
    monitorless board, so none of them ever runs without one). Typed non-None so each helper does
    not re-prove it; the assert names the invariant if a new caller ever breaks it."""
    m = pipe.ctx.monitor
    assert m is not None, "decide helpers run only below decide_once_body's monitor guard"
    return m


def decide_once_body(pipe: DecideHost, dirty: bool = False) -> PollResult:
    """One tick of the decision loop; Pipeline.decide_once holds st.scoring_lock around it.

    Reads top-down: the turn-flip clock and the parked out-of-turn darts (both deliberately
    above the scoreable-game guard), a takeout deferred behind a crosshair edit, this tick's
    frames — or, with none, the quiet tick — then the gate's verdict and one handler per
    verdict."""
    st, monitor = pipe.st, pipe.ctx.monitor

    # v14 deferred turn-flip delivery: pub_turn
    # stashed the pull-time `turn` so the LED flip lands INSIDE the post-pull suppress
    # window instead of racing the freshly captured reference. This loop is the clock.
    # ABOVE the guard below on purpose: the flip is a UI/LED concern with nothing to do
    # with the monitor or with whether a game is scoreable, and stranding it there would
    # leave the strip on the previous player indefinitely (the guard fires on every tick
    # once a game ends, and on any monitorless build).
    _deliver_due_turn(st, pipe.pub)

    # darts that landed while it was the opponent's window. Above the takeout branch
    # so they are played into the visit BEFORE anything can decide the board was pulled —
    # a takeout that ran first would clear the very darts these describe. Above the guard
    # too: a finished game must discard them even on a monitorless build.
    if st.pending_out_of_turn and st.round_dir is not None:
        settle_out_of_turn(pipe)

    if monitor is None or st.game is None or st.round_dir is None or st.game.is_over:
        return {"event": False, "rev": st.rev, "disputed": st.disputed, "anchor_suspect": st.anchor_suspect}
    if getattr(monitor, "camera_state", "on") != "on":
        # Camera standby: asleep, waking or failed — no frame here may score:
        # nothing counts before the cameras are ready and the reference is fresh.
        return {"event": False, "rev": st.rev, "disputed": st.disputed, "anchor_suspect": st.anchor_suspect,
                "camera_state": getattr(monitor, "camera_state", "on")}

    if pause_mod.is_paused(st):
        # Pause detection (trainer/pipeline/pause.py): a hand is at the board on purpose. No verdict,
        # no reconcile, no probe, no reference look — and Resume reads the board on these ticks.
        return pause_mod.tick(pipe)

    if st.pending_takeout is not None:
        return _run_pending_takeout(pipe, dirty, st.pending_takeout)

    tick = _next_event(pipe)
    if not isinstance(tick, _Tick):
        return tick                     # the pull-confirmation wait answered for this tick
    if tick.ev is None:
        return _quiet_tick(pipe)

    idle_ref.on_activity(st)

    # A settled event outran the deferred turn-flip (only a manual /detect can — real
    # settles are suppressed for the whole window): deliver the stash before processing
    # so the strip never lags the game.
    _deliver_due_turn(st, pipe.pub, force=True)

    from trainer.gate import TAKEOUT, IGNORE, DISPUTED, DEFER
    r = _read_board(pipe, tick)

    if tick.source == "timeout" and r.verdict not in (TAKEOUT, DISPUTED):
        # THE PROBE GUARD. A timeout probe is a PHOTOGRAPH: nothing moved to produce it, and no
        # motion measurement accompanies it. Only verdicts that are statements about the BOARD
        # vs the anchor — TAKEOUT (it is cleared / content moved toward empty) and DISPUTED (it
        # is not) — are things a still image can support. Everything else asserts an EVENT:
        #   THROW  — "a dart landed". A dart cannot land without moving (the same phantom guard
        #            _reconcile() documents). And it is REACHABLE here, because rule 4 only
        #            pre-empts rule 5 while `visit_full` holds: /undo and /review/remove
        #            shrink the visit (and since 0.7.64 also clear st.disputed — but a
        #            re-armed dispute still hits this path). /undo also pops st.visit_frames
        #            — so the next probe can measure a physically unchanged board against a
        #            baseline describing one fewer dart, read inc >> throw_thresh, and
        #            re-create the dart the player just
        #            deleted, from zero motion.
        #   IGNORE — harmless in itself, but its auto-bounce arm reads `monitor.last_peak`,
        #            which is written at settle and NEVER cleared (monitor.py). On a probe tick
        #            that is the stale peak of the burst that raised the dispute an hour ago,
        #            so a committed batch visit (held == 0, throw_in_visit == 3 — the state
        #            after every "✓ Confirm visit") would append a phantom bounce-out a minute,
        #            forever, with AUTO_BOUNCE on by default.
        #   DEFER  — "cannot judge"; for a probe that just means try again next interval.
        # Deliberately NOT gated on visit_full instead: a dispute can legitimately outlive a
        # shrunk visit (the player undid a dart, the darts are still in the board), and there
        # a cleared board is still a perfectly good automatic resolution — TAKEOUT stays
        # reachable and useful. What must never happen is that a probe MANUFACTURES a dart. A
        # real dart thrown into that window is scored by the next real settle, which carries
        # the motion evidence this tick does not have.
        pipe.ctx.elog("dispute_probe_suppressed", **r.numbers, **pipe.ctx.signals(emitted=False))
        return {"event": False, "rev": st.rev, "motion": monitor.motion,
                "disputed": st.disputed, "anchor_suspect": st.anchor_suspect}

    if r.verdict == DEFER:
        pipe.ctx.elog("gate_defer", **r.numbers)
        return {"event": False, "rev": st.rev, "motion": monitor.motion, "deferred": True,
                "disputed": st.disputed, "anchor_suspect": st.anchor_suspect}
    if r.verdict == TAKEOUT:
        return _on_takeout(pipe, tick, r, dirty)
    if r.verdict == DISPUTED:
        return _on_disputed(pipe, tick, r)
    if r.verdict == IGNORE:
        return _on_ignore(pipe, tick, r)
    return _on_throw(pipe, tick, r)


# ---- before the verdict -------------------------------------------------------------------


def _run_pending_takeout(pipe: DecideHost, dirty: bool, pt: PendingTakeout) -> PollResult:
    """A takeout this loop already decided, parked in st.pending_takeout (`pt`) behind a dirty
    crosshair edit. Defer it once more, or execute it now."""
    st, elog = pipe.st, pipe.ctx.elog
    # Wall-clock dirty. Defer only while the client recently sent dirty=1
    # (stamped on /poll and refreshed here). A client that goes silent cannot
    # wedge takeouts past _SAVE_FIRST_MAX_S.
    # dirty=True: client still editing. Cap at params._MAX_SAVE_FIRST_DEFERS poll ticks
    # (compat) OR params._SAVE_FIRST_MAX_S wall-clock (client vanished, worker ticks).
    if dirty:
        st.crosshair_dirty_ts = time.time()
        st.save_first_defers += 1
        if st.save_first_defers <= params._MAX_SAVE_FIRST_DEFERS:
            elog("takeout_deferred", n=st.save_first_defers)
            return {"event": False, "rev": st.rev, "deferred": True, "save_first": True,
                    "disputed": st.disputed, "anchor_suspect": st.anchor_suspect}
        # Cap breached — fall through and execute despite still dirty.
    else:
        dts = st.crosshair_dirty_ts
        if dts is not None and (time.time() - dts) < params._SAVE_FIRST_MAX_S:
            # Worker tick (dirty=False) but client recently said dirty.
            st.save_first_defers += 1
            elog("takeout_deferred", n=st.save_first_defers)
            return {"event": False, "rev": st.rev, "deferred": True, "save_first": True,
                    "disputed": st.disputed, "anchor_suspect": st.anchor_suspect}
    st.pending_takeout = None
    st.save_first_defers = 0
    st.crosshair_dirty_ts = None
    return pipe.do_takeout(pt["ev"], pt["reason"], pt["numbers"], pull_emit=pt.get("landed_at"))


def _next_event(pipe: DecideHost) -> _Tick | PollResult:
    """This tick's frames: the monitor's settle, else the reconcile net, else the dispute
    timeout probe. While a pull waits for its confirming look (st.takeout_confirm) a quiet
    tick belongs to that wait, which answers with its own envelope instead."""
    st, monitor, elog = pipe.st, _monitor(pipe), pipe.ctx.elog
    # Near-misses: motion bursts that got partway to the trigger and died. Drained here because
    # this is the only path that runs continuously during play. They are the ONLY trace a missed
    # dart leaves — every other counter and log line records events that fired, so a throw the
    # gate drops is invisible to the trainer log AND to central's detection stats. Two field
    # misses (both the 2nd dart, both single 20) could not be diagnosed for exactly
    # that reason: a forced detect is timestamped when the human noticed, seconds later.
    for nm in monitor.pop_near_misses():
        elog("near_miss", **nm)
    carried = st.carried_settle
    if carried is not None:
        # The dart that completed a confirm wait (_dart_into_confirm_wait): the pull ran on the
        # last tick, the dart is read now against the new visit's reference. The monitor's own
        # queue waits one tick.
        st.carried_settle = None
        return carried
    tick = _Tick(ev=None, source="settle")
    b = monitor.poll_event_bundle()
    if b is not None and b.get("straddle"):
        # the settle burst straddled the landing and was taken again (monitor._unstraddle)
        elog("burst_straddle", **b["straddle"])
    if b is not None:
        tick = _Tick(ev=b["frames"], source="settle", flight=b.get("flight"),
                     peak=b.get("peak"), landed_at=b.get("landed_at"),
                     motion_at=b.get("motion_at"), rearm=b.get("rearm"))
        if tick.rearm:
            # a burst the throw cooldown refused, read at its edge (DT_COOLDOWN_REARM): logged
            # before the verdict rows it leads to, so each re-arm can be checked against them
            elog("cooldown_rearm", **tick.rearm, landed_at=tick.landed_at)
    if st.takeout_confirm is not None:
        if tick.ev is not None:
            out = _dart_into_confirm_wait(pipe, tick)
            if out is not None:
                return out
            # A real settle supersedes the wait: the arm leaving IS motion, and the
            # fresh evidence re-enters the gate below and decides for itself.
            elog("takeout_confirm_superseded",
                 residual_at=st.takeout_confirm["numbers"].get("empty_change"))
            st.takeout_confirm = None
        else:
            out = pipe.takeout_confirm_tick()
            if out is not None:
                return out
            # Still waiting on the confirming look. Reconcile and dispute probes stay
            # OFF this tick — both would measure the half-pulled board against a
            # pre-pull baseline and manufacture exactly what the wait prevents.
            return {"event": False, "rev": st.rev, "motion": monitor.motion,
                    "confirming": True, "disputed": st.disputed,
                    "anchor_suspect": st.anchor_suspect}
    if tick.ev is None:
        # motion missed a dart? the board still shows it
        tick.ev, tick.source = pipe.reconcile(), "reconcile"
    if tick.ev is None:
        # a dispute that waited too long asks the board
        tick.ev, tick.source = pipe.dispute_timeout_frames(), "timeout"
    return tick


def _dart_into_confirm_wait(pipe: DecideHost, tick: _Tick) -> PollResult | None:
    """A dart thrown into a pull's confirm wait: complete the pull, then score the dart as dart 1
    of the next visit (DT_PULL_DART_IN_WAIT). None = today's supersede.

    The next player's first dart superseded the pull, was read
    against the old full card and disputed, and so were the two after it. The pull runs on the
    wait's last quiet re-read (the board after the pull, before the dart), and this settle is
    carried to the next tick. Only a settle that ADDS a dart (takeout.landed_over); a pull-back,
    a hand or a wait without a quiet re-read keeps the supersede, which judges the settle fresh."""
    from trainer.pipeline.takeout import landed_over
    st = pipe.st
    tc = st.takeout_confirm
    if not params.PULL_DART_IN_WAIT or tc is None or tick.source != "settle":
        return None
    quiet = tc.get("quiet_frames")
    if not quiet:
        return None
    landed = landed_over(st, quiet, tick.ev)
    if landed is None:
        return None
    from trainer.monitor import board_change
    st.takeout_confirm = None
    resid = int(board_change(quiet, pipeline_anchor.empty_reference(st)))
    numbers = dict(tc["numbers"], empty_change=resid,
                   residual_at_verdict=tc["numbers"]["empty_change"],
                   confirm_ms=round((time.time() - tc["t"]) * 1000.0, 1),
                   confirmed=False, executed_by="dart_landed")
    pipe.ctx.elog("takeout_confirm_dart_landed", **landed,
                  residual_at=tc["numbers"].get("empty_change"), landed_at=tick.landed_at)
    print("[trainer] a dart landed during the pull's confirm wait -> pull done, dart 1 next",
          flush=True)
    reason = "takeout" if resid < params._EMPTY_THRESH else tc["reason"]
    out = pipe.do_takeout(quiet, reason, numbers, suppress_s=params._POST_PULL_SUPPRESS_S)
    st.carried_settle = tick
    return out


def _quiet_tick(pipe: DecideHost) -> PollResult:
    # EVERY quiet tick reports the live dispute flag, not just the one tick that raised it.
    # The prompt is not a widget — showDisputedPrompt() writes a string into #msg (render.ts),
    # an element 49 other call sites also write to. Any of them silently erases the prompt while
    # the dispute is still live server-side, and until 0.7.50 nothing ever put it back:
    # `disputed` was emitted on the single tick the verdict fired and omitted thereafter, so
    # poll.ts's `if(d.disputed) showDisputedPrompt(true)` had nothing to re-assert from. That
    # is the screenshot exactly — #msg reading "✓ visit committed — pull the darts"
    # (actions.ts writes it the line AFTER renderView) with no prompt, over a live dispute.
    # Now the next tick restores it within 400ms. Key present-and-FALSE stays a no-op on the
    # client, so this does not resurrect the cleared-on-a-quiet-tick regression poll.ts's
    # "no else-if clearing branch" comment guards against.
    st, monitor = pipe.st, _monitor(pipe)
    pipe.maybe_speculate()      # settle in progress? precompute the model's answer
    # BEFORE the recheck: a reference retaken on this tick is the one the recheck then measures.
    try:
        round_ref.look(pipe)
    except Exception as e:  # noqa: BLE001 — a reference look must never cost a tick
        pipe.ctx.elog("error", where="round_ref_look", err=str(e)[:200])
    _takeout_recheck(pipe)
    pull_window_shadow.read_second(pipe)
    try:
        idle_ref.tick(pipe)
    except Exception as e:  # noqa: BLE001 — an idle refresh must never cost a tick
        pipe.ctx.elog("error", where="idle_ref_tick", err=str(e)[:200])
    try:
        light_ref.tick(pipe)
    except Exception as e:  # noqa: BLE001 — a light-change look must never cost a tick
        pipe.ctx.elog("error", where="light_ref_tick", err=str(e)[:200])
    shadow = getattr(pipe, "state_shadow", None)
    if shadow is not None:
        shadow.on_quiet_tick(pipe)      # DT_ACCEPT_MODE=state_shadow: logs only, never raises
    return {"event": False, "rev": st.rev, "motion": monitor.motion, "fps": monitor.fps(),
            "disputed": st.disputed, "anchor_suspect": st.anchor_suspect}


# The post-takeout recheck's timing: look this long after the takeout (once motion- and LED-quiet),
# give up if no quiet window comes by the deadline, and an adoption re-arms ONE more look this far
# out (so the second look lands REARM + AFTER after the adoption). Values as shipped; named so the
# decide-loop tests can advance a fake clock past them instead of sleeping.
_RECHECK_AFTER_S = 0.7
_RECHECK_GIVE_UP_S = 8.0
_RECHECK_REARM_S = 0.8


def _takeout_recheck(pipe: DecideHost) -> None:
    """The post-takeout reference recheck — observe, adopt or heal; never scores."""
    st, monitor = pipe.st, _monitor(pipe)
    rc = st.takeout_recheck
    if rc is None:
        return
    if time.time() - rc["t"] >= _RECHECK_GIVE_UP_S:
        st.takeout_recheck = None       # never got a quiet window
        return
    if not (time.time() - rc["t"] >= _RECHECK_AFTER_S
            and monitor.motion < params._THROW_THRESH
            and not pipe.flash_lit()
            and not pipe.celebrate_lit()):
        return
    # Observe-only reference recheck: did the board keep
    # changing right after the takeout re-baselined? Then the new
    # reference was captured mid-transition (arm still leaving).
    # MOTION-QUIET gate is load-bearing: without it the metric
    # measures the RETREATING PLAYER — 17/17 false "poisoned"
    # flags in the first field game.
    # LED-QUIET gate is the same idea for light instead of motion: in
    # BATCH review the takeout's own flush publishes the visit's `throw`
    # verdicts, so the strip is mid white flash exactly when this recheck
    # would fire 0.7s later. That would (a) measure the FLASH as reference
    # drift and log a false "poisoned ref", and (b) hand offset_heal a lit
    # frame to write back as the empty anchor. Waiting is free — the
    # recheck's own deadline is 8s and the flash is under 2.
    st.takeout_recheck = None
    try:
        _recheck_reference(pipe, rc)
    except Exception as e:
        pipe.ctx.elog("error", where="takeout_recheck", err=str(e))


def _recheck_reference(pipe: DecideHost, rc: TakeoutRecheck) -> None:
    st, monitor, capture_fn = pipe.st, _monitor(pipe), pipe.ctx.capture_fn
    stats = pipe.takeout_stats
    nb = monitor.recent_board()
    if not nb:
        nb = capture_fn() if capture_fn else None
    if not (nb and st.ref_frames):
        return
    from trainer.monitor import board_change as _bc
    drift = int(_bc(nb, st.ref_frames))
    # Observe-only per-cam CHROMA residual next to the gray drift:
    # the gray count is blind to a colour-only shift (rainbow-lit
    # anchor under another LED phase), so log both at this already
    # low-cadence, motion+LED-quiet site. No thresholds, no actions.
    try:
        from trainer.monitor import chroma_change_per_cam as _ccc
        chroma = {int(k): int(v) for k, v in _ccc(nb, st.ref_frames).items()}
    except Exception:
        chroma = None
    stats["chroma_last"] = chroma
    stats["rechecks"] += 1
    stats["drift_worst"] = max(stats["drift_worst"], drift)
    if drift >= params._EMPTY_THRESH:
        stats["poisoned_refs"] += 1
        print("[trainer] ⚠ takeout recheck: reference "
              "drifted %dpx within a second — captured "
              "mid-transition?" % drift, flush=True)
    judge = st.board_judge
    bj_empty = None
    if judge is not None and judge.enabled:
        try:
            bj_empty = judge.empty_change(nb)
            if pipe.darts_down_now() == 0:
                judge.add_empty(nb, "recheck")    # only if it reads empty to the judge itself
        except Exception:
            bj_empty = None
    pipe.ctx.elog("takeout_recheck",
                  residual_at=rc["residual"], drift=drift,
                  chroma_residual=chroma, bj_empty_change=bj_empty)
    _remember_recheck_dart(pipe, drift)
    pull_window_shadow.maybe_log(pipe, nb, drift)
    _maybe_adopt_reference(pipe, rc, nb, drift)
    _maybe_offset_heal(pipe, rc, nb, drift)


def _size_track(st):
    from trainer import multi_dart
    if st.dart_sizes is None:
        st.dart_sizes = multi_dart.SizeTrack()
    return st.dart_sizes


def _remember_recheck_dart(pipe: DecideHost, drift: int) -> None:
    """A dart-sized change on a motion-quiet board with no dart of the visit recorded: a dart may
    have landed during this check without a detection. The check still never
    scores; it remembers the change so the next detection can be compared with it
    (trainer/multi_dart.py). Above _REF_ADOPT_MAX by construction, so never a change the
    adoption below takes for light."""
    from trainer import multi_dart
    st = pipe.st
    if not params.MULTI_DART_HINT or pipe.darts_down_now() != 0:
        return
    floor = multi_dart.drift_floor(_size_track(st).median())
    if drift < floor:
        return
    st.recheck_dart = {"drift": int(drift), "t": time.time()}
    pipe.ctx.elog("recheck_dart", drift=int(drift), floor=round(floor, 1))


def _multi_dart_read(pipe: DecideHost, tick: _Tick, inc):
    """(numbers for poll_throw, verdict or None) for a THROW's change. A remembered change this
    detection does not exceed was this same dart: forgotten here. One it does exceed stays until
    a dart is recorded for it (_multi_dart_recorded), so a detection with no tip keeps it."""
    from trainer import multi_dart
    st = pipe.st
    if not params.MULTI_DART_HINT or tick.source != "settle":
        return {}, None
    pending = None
    if st.recheck_dart is not None:
        pending = {"drift": st.recheck_dart["drift"],
                   "age_s": time.time() - st.recheck_dart["t"]}
    median = _size_track(st).median()
    md = multi_dart.judge(inc, pending, median)
    if md is None or md["arm"] != "recheck":
        st.recheck_dart = None
    return multi_dart.measures(inc, pending, median), md


def _multi_dart_recorded(pipe: DecideHost, tick: _Tick, md, inc, held_idx=None) -> None:
    """A dart was recorded for this detection. Flagged: stamp the held dart (a per-dart commit
    carries it on its Dart) and log it. Not flagged: one more sample of the rig's own dart size."""
    st = pipe.st
    if not params.MULTI_DART_HINT or tick.source != "settle":
        return
    if md is None:
        _size_track(st).add(inc)
        return
    st.recheck_dart = None
    if held_idx is not None and 0 <= held_idx < len(st.held):
        st.held[held_idx]["multi_dart_suspect"] = md
    pipe.ctx.elog("multi_dart_suspect", **md, n_held=len(st.held),
                  throw_in_visit=pipe.darts_down_now())
    print("[trainer] two darts in one detection? (%s: change %s, remembered %s)"
          % (md["arm"], md["inc"], md["drift"]), flush=True)


def _multi_dart_held(pipe: DecideHost, tick: _Tick, md, inc, out: PollResult) -> None:
    """After a hold: stamp, and put the hint on THIS tick's answer. hold() built its game view
    before the stamp, and the panel renders from the tick that carries the dart."""
    if not out.get("event"):
        return                      # refused (visit full, visit closed): nothing was recorded
    _multi_dart_recorded(pipe, tick, md, inc, out.get("held_idx"))
    if md is not None:
        from trainer.pipeline.events import multi_dart_hint
        out["multi_dart_hint"] = multi_dart_hint(pipe.st.held)


def _maybe_adopt_reference(pipe: DecideHost, rc: TakeoutRecheck, nb: dict, drift: int) -> None:
    # v14: quiet + LED-quiet
    # and the board changed a LITTLE — that is the turn's new lighting
    # (deferred player flip + yellow→green status), not a dart: a dart
    # reads >= ~500 here and motion claims it first. Adopt the
    # photograph as the visit reference so every later settle diffs
    # against the light it happens under (the stale-ref offset was
    # 59-75px all turn — over _THROW_THRESH ⇒ phantom). Re-arm ONCE
    # for the AE tail; a second adoption is fine, a third look is not.
    # Floor at _EMPTY_THRESH, NOT at 0: three cameras never diff to exactly
    # zero, so a `> 0` floor adopts on sensor noise at EVERY clean takeout —
    # replacing a deliberately captured baseline with an arbitrary ring-buffer
    # frame and re-arming a second recheck (and a second offset_heal anchor
    # write) every single visit. Below this the board has not meaningfully
    # changed and the existing reference is the better one. The v14 lighting
    # offset measured 59-75, comfortably inside [30, 150).
    st = pipe.st
    if not (params._EMPTY_THRESH <= drift < params._REF_ADOPT_MAX
            and pipe.darts_down_now() == 0):
        return
    st.ref_frames = nb
    pipe.ctx.elog("ref_adopt", drift=drift, rearmed=bool(rc.get("rearmed")))
    if not rc.get("rearmed"):
        st.takeout_recheck = {"t": time.time() + _RECHECK_REARM_S,
                              "residual": rc.get("residual"),
                              "rearmed": True}


def _maybe_offset_heal(pipe: DecideHost, rc: TakeoutRecheck, nb: dict, drift: int) -> None:
    # Auto-heal: quiet + stable board after a dirty
    # streak → post-takeout frames ARE the empty scene the
    # offset anchor fails to match. Never use verdict frames.
    st, stats = pipe.st, pipe.takeout_stats
    if not (st.offset_heal_pending
            and drift < params._EMPTY_THRESH
            and int(rc.get("residual") or 0) >= params._EMPTY_THRESH):
        return
    resid = int(rc.get("residual") or 0)
    fast = bool(params._OFFSET_FAST_MAX) and resid < params._OFFSET_FAST_MAX and not st.anchor_suspect
    if fast:
        # The small-offset heal after ONE pull (0.11.33): only when the quiet board still reads that
        # same small offset against the anchor — a board that now matches the anchor needs nothing,
        # and anything dart-sized is never written as "empty".
        from trainer.monitor import board_change as _bc
        now = int(_bc(nb, st.empty_anchor)) if st.empty_anchor else None
        if now is None or now < params._EMPTY_THRESH or now >= params._OFFSET_FAST_MAX:
            st.offset_heal_pending = False
            pipe.ctx.elog("offset_heal_skipped", residual=resid, now=now)
            return
    # `nb` is a photograph taken THIS instant, so its capture
    # time is now; the guard refuses it if an LED verdict flash
    # is lit. offset_heal_pending survives a refusal, so the
    # next takeout's recheck tries again.
    if not pipe.write_anchor(nb, "offset_heal", captured_at=time.time()):
        return
    stats["offset_heals"] = int(stats.get("offset_heals") or 0) + 1
    if fast:
        # quiet: the player saw at most one slower pull; a toast for it would be the annoyance itself
        st.offset_heal_pending = False
        st.dirty_takeout_residuals = []
        pipe.ctx.elog("offset_heal", fast=True, residual=resid)
        print("[trainer] empty-anchor offset_heal after one pull (small offset %d)" % resid, flush=True)
        return
    # Tell the player once: the board looked different after every pull (a knocked
    # number ring, a moved light, a bumped board) and has re-learned what empty is.
    # board_notice["id"] is the millisecond timestamp game_view expires it by (NOTICE_TTL_S).
    st.board_notice = {
        "id": int(time.time() * 1000), "kind": "board_relearned",
        "residual": int(rc.get("residual") or 0),
        "text": "The board looked different after each pull (number ring, light or board "
                "moved?) — it has re-learned the empty board."}
    pipe.pub("board_relearned", residual=int(rc.get("residual") or 0))
    print("[trainer] empty-anchor offset_heal "
          "(quiet post-takeout; residual was %s)"
          % rc.get("residual"), flush=True)


def _read_board(pipe: DecideHost, tick: _Tick) -> _Reading:
    """The gate's four numbers for this tick's frames and its verdict (board judge applied)."""
    from trainer.gate import classify, aggregate, FPS_FLOOR
    from trainer.monitor import board_change_per_cam
    st, monitor = pipe.st, _monitor(pipe)
    ev = tick.ev
    anchor = pipeline_anchor.empty_reference(st)   # pre-0.5.1 session fallback inside
    fps = monitor.fps()
    inc_cams = board_change_per_cam(ev, pipe.prev_frames())
    empty_cams = board_change_per_cam(ev, anchor)
    before_cams = board_change_per_cam(pipe.prev_frames(), anchor)
    after_cams = empty_cams                    # same comparison, different aggregation below
    inc = aggregate(inc_cams, fps, FPS_FLOOR, "max")
    empty_change = aggregate(empty_cams, fps, FPS_FLOOR, "max")
    content_before = aggregate(before_cams, fps, FPS_FLOOR, "sum")
    content_after = aggregate(after_cams, fps, FPS_FLOOR, "sum")
    darts_down = pipe.darts_down_now()
    visit_closed = bool(darts_down) and pipe.visit_closed()
    # A visit a dart already ended counts as full: motion is a dispute or nothing, and only the
    # pull rules can fire (a hand after the checkout read as a third dart)
    visit_full = darts_down >= pipe.frozen_visit_cap() or visit_closed
    gate_kw: dict[str, Any] = dict(throw_in_visit=darts_down, visit_full=visit_full,
                   floor=FPS_FLOOR, empty_thresh=params._EMPTY_THRESH,
                   throw_thresh=params._THROW_THRESH, pull_ratio=params._PULL_RATIO,
                   dispute_min_inc=params._DISPUTE_MIN_INC,
                   dispute_min_content_frac=params._DISPUTE_MIN_CONTENT_FRAC)
    verdict = classify(inc, empty_change, content_before, content_after, fps, **gate_kw)
    # WHERE these frames came from, carried into every decision-log row this tick emits (the
    # `numbers` dict is splatted into all of them, and stashed verbatim into st.pending_takeout
    # so a deferred takeout stays attributed). Without it a timeout probe's `takeout_suppressed`
    # is indistinguishable from a settle-borne one in /v1/stats/detection, and an unresolvable
    # dispute would quietly add a row a minute to a FLEET health metric.
    numbers = dict(inc=inc, empty_change=empty_change, content_before=content_before,
                   content_after=content_after, inc_cams=inc_cams, fps=fps,
                   verdict=verdict, source=tick.source)
    r = _Reading(inc=inc, empty_change=empty_change, content_before=content_before,
                 content_after=content_after, verdict=verdict, numbers=numbers)
    if tick.source == "settle" and st.occlusion_at is not None:
        # the settle after a discarded obstruction is that obstruction leaving: no bounce-out
        r.after_occlusion = (time.time() - st.occlusion_at) < float(params._OCCLUSION_LEAVE_S)
        st.occlusion_at = None
    _board_judge(pipe, tick, r, fps, gate_kw)
    _phantom_one_cam(pipe, tick, r, darts_down)
    _after_game_over(pipe, tick, r)
    return r


def _after_game_over(pipe: DecideHost, tick: _Tick, r: _Reading) -> None:
    """Once the game is over — committed, or ended by a dart still held on the card — nothing the
    board sees is a dart of the game or a dispute: a dart thrown after the last one, a hand, the
    player walking up. Only the pull (TAKEOUT) still means something: it commits the held card and
    the game is finished. A DISPUTED verdict here is read as IGNORE and an open dispute is dropped,
    so no PULL prompt can stand on a finished game (the 60 s dispute probe re-read
    a finished Shanghai for twelve minutes). Shared by every mode through pipe.game_ended()."""
    from trainer.gate import DISPUTED, IGNORE
    if r.verdict != DISPUTED or not pipe.game_ended():
        return
    st = pipe.st
    was_open = st.disputed
    if was_open:
        st.disputed, st.dispute_unanswered = False, False
        st.dispute_reads, st.anchor_suspect = 0, False
    r.numbers.update(today_verdict=r.verdict, verdict=IGNORE, game_over=True)
    r.verdict = IGNORE
    pipe.ctx.elog("after_game_over", dispute_dropped=was_open, **r.numbers)


def phantom_one_cam(inc_cams: dict, peak: int, content_delta, darts_down: int) -> bool:
    """A "throw" that is no dart (0.11.33): darts are already in, the change shows on ONE camera
    only (every other below _PHANTOM_OTHER_MAX), with almost no motion and no new content — a dart
    already in the board sagging or settling, not a new one. One such settle: inc
    103/0/0, peak 109, content -72 filled the visit with a phantom and the real third dart was never
    looked for. Decision logs: 13 settles of this shape on two rigs, 4 removed by
    the player, 3 placed by hand over a phantom, 1 accepted as a dart."""
    if not params._PHANTOM_ONE_CAM or darts_down < 1 or content_delta is None or content_delta > 0:
        return False
    vals = sorted((int(v) for v in (inc_cams or {}).values()), reverse=True)
    if len(vals) < 3 or vals[1] >= params._PHANTOM_OTHER_MAX:
        return False
    return int(peak or 0) < params._PHANTOM_PEAK_MAX


def _phantom_one_cam(pipe: DecideHost, tick: _Tick, r: _Reading, darts_down: int) -> None:
    from trainer.gate import IGNORE, THROW
    if r.verdict != THROW:
        return
    peak = int((tick.peak if tick.peak is not None else _monitor(pipe).last_peak) or 0)
    delta = (r.content_after - r.content_before
             if r.content_before is not None and r.content_after is not None else None)
    if phantom_one_cam(r.numbers.get("inc_cams") or {}, peak, delta, darts_down):
        r.numbers.update(phantom_one_cam=True, today_verdict=r.verdict, verdict=IGNORE)
        r.verdict = IGNORE


def _board_judge(pipe: DecideHost, tick: _Tick, r: _Reading, fps, gate_kw: dict) -> None:
    # Board judge (DT_BOARD_JUDGE): the same four numbers against the NEAREST of many confirmed-empty
    # references, inside the playing area; inc stays as is. Level 1 logs its verdict beside today's, level 2 decides.
    from trainer.gate import classify, aggregate, FPS_FLOOR
    st = pipe.st
    judge = st.board_judge
    if judge is None or not judge.enabled:
        return
    try:
        judge.set_cal(st.calibration_id)
        res = judge.cams(tick.ev, pipe.prev_frames())
        if res is None:
            return
        je_cams, jb_cams = res
        j_empty = aggregate(je_cams, fps, FPS_FLOOR, "max")
        j_before = aggregate(jb_cams, fps, FPS_FLOOR, "sum")
        j_after = aggregate(je_cams, fps, FPS_FLOOR, "sum")
        j_verdict = classify(r.inc, j_empty, j_before, j_after, fps, **gate_kw)
        r.numbers.update(bj_empty_change=j_empty, bj_content_before=j_before,
                         bj_content_after=j_after, bj_verdict=j_verdict)
        if judge.note_verdicts(r.verdict, j_verdict):
            pipe.ctx.elog("board_judge", today=r.verdict, judge=j_verdict, level=judge.level,
                          empty_change=r.empty_change, bj_empty_change=j_empty,
                          content_before=r.content_before, bj_content_before=j_before,
                          content_after=r.content_after, bj_content_after=j_after, inc=r.inc,
                          source=tick.source)
        if judge.level >= 2:
            # The judge casts the VERDICT only. Everything downstream keeps the whole-image numbers: the bounce
            # check (a MISS stuck in the number ring adds nothing inside the playing area, so masked content
            # made every miss a bounce-out), the pull residual and the decision log.
            # The PULL side is the judge's job, so its emptiness also drives the takeout residual / confirm.
            r.numbers.update(today_verdict=r.verdict, verdict=j_verdict, judge="board_judge",
                             today_empty_change=r.empty_change, empty_change=j_empty)
            r.verdict, r.empty_change = j_verdict, j_empty
    except Exception as e:  # noqa: BLE001 — the judge is advisory; it must never cost a verdict
        pipe.ctx.elog("error", where="board_judge", err=str(e))


# ---- one handler per verdict --------------------------------------------------------------


def _on_takeout(pipe: DecideHost, tick: _Tick, r: _Reading, dirty: bool) -> PollResult:
    st, elog = pipe.st, pipe.ctx.elog
    too_soon = _takeout_too_soon(pipe, r)
    if too_soon is not None:
        return too_soon
    ev, empty_change, numbers = tick.ev, r.empty_change, r.numbers
    # the pull's own settle: its throw cooldown is handed back when the pull executes
    pull_emit = tick.landed_at if tick.source == "settle" else None
    reason = ("takeout" if empty_change < params._EMPTY_THRESH
              else "pull (content toward anchor)")
    if empty_change < params._EMPTY_THRESH:
        # The board demonstrably matched the empty judge — the anchor is good.
        # This is what separates "darts were standing at game_new" (pulls confirm
        # the anchor every visit) from "the judge itself is stale" (they never
        # do), so the dirty game_new streak resets here. See session.py.
        st.dirty_new_streak = 0
    judge_empty = None
    if empty_change >= params._EMPTY_THRESH:
        # The board judge reads the playing area empty: no confirm wait. The pull
        # stays what it is — dirty by its whole-image residual, so everything keyed on that number
        # (blind window, round reference, anchor write, offset streak and heal) is unchanged.
        from trainer.pipeline.takeout import judge_reads_empty
        judge_empty = judge_reads_empty(st, elog, resid=empty_change,
                                        reading=r.numbers.get("bj_empty_change"))
    if judge_empty is not None:
        numbers = dict(numbers, judge_empty=True)
        elog("takeout_judge_empty", via="verdict", **numbers)
    elif empty_change >= params._EMPTY_THRESH:
        # Pull-confirmation wait: NOT confirmed-empty at the verdict —
        # the residual may be the player's arm or LED spill. Wait
        # for one confirming look before re-anchoring; clean takeouts below keep
        # the fast path. See pipeline.takeout.takeout_confirm_tick for resolution.
        st.takeout_confirm = {"ev": ev, "reason": reason, "numbers": numbers,
                              "t": time.time(), "last_try": 0.0, "landed_at": pull_emit}
        elog("takeout_confirm_wait", **numbers)
        return {"event": False, "rev": st.rev, "deferred": True,
                "confirming": True, "disputed": st.disputed,
                "anchor_suspect": st.anchor_suspect}
    if dirty or (st.crosshair_dirty_ts is not None
                 and (time.time() - st.crosshair_dirty_ts) < params._SAVE_FIRST_MAX_S):
        # First deferral of THIS takeout — stash it (see SessionState.pending_takeout for why)
        # and give the UI's pending edit its save_first shot. Subsequent ticks, dirty or
        # not, are handled by _run_pending_takeout.
        if dirty:
            st.crosshair_dirty_ts = time.time()
        st.pending_takeout = {"ev": ev, "reason": reason, "numbers": numbers,
                              "landed_at": pull_emit}
        st.save_first_defers = 1
        elog("takeout_deferred", n=1, **numbers)
        return {"event": False, "rev": st.rev, "deferred": True, "save_first": True,
                "disputed": st.disputed, "anchor_suspect": st.anchor_suspect}
    return pipe.do_takeout(ev, reason, numbers, pull_emit=pull_emit)


def takeout_too_soon(held: list, now: float, min_s: float | None = None) -> list[int]:
    """The card slots of darts the MOTION path held less than DT_TAKEOUT_MIN_AFTER_HOLD_S before a
    takeout verdict. Non-empty = the "pull" came faster than anybody reaches the board. The clock is
    the wall time of the HOLD (motion_held_ts) against the verdict, on purpose: the hold is what a pull would commit,
    and a slow localisation (2.2 s of geometry in the incident) only shrinks the gap — so the rule
    errs toward keeping the visit open, never toward committing it."""
    win = float(params._TAKEOUT_MIN_AFTER_HOLD_S if min_s is None else min_s)
    return [i for i, h in enumerate(held or [])
            if h.get("motion_held_ts") is not None and now - float(h["motion_held_ts"]) < win]


def _takeout_too_soon(pipe: DecideHost, r: _Reading) -> PollResult | None:
    """A takeout verdict right after a hold commits nothing (53 ms after the
    hold the board read empty again and committed an arm as the player's whole visit). A dart
    held that recently is not in the board when the board reads CLEARED (back at the empty
    reference) — whatever its position — and a dart with NO position is not in it either when the
    content only moved toward empty: such a dart is taken off the card as a phantom (its record
    kept, reason "phantom", context `occlusion`, never trained on as a dart). Taking it off also
    takes its frames out of the visit's reference, so the next dart diffs against the board as it
    is. A dart with a position on a board that did not read cleared stays held. Either way the
    visit stays open and the turn does not move. Manual pulls (/visit/new) never come here."""
    st = pipe.st
    now = time.time()
    fresh = takeout_too_soon(st.held, now)
    if not fresh:
        return None
    since = round(now - max(float(st.held[i]["motion_held_ts"]) for i in fresh), 3)
    from trainer.gate import cleared_vs_anchor
    cleared = cleared_vs_anchor(r.empty_change, params._EMPTY_THRESH)
    dropped = 0
    for i in reversed(fresh):
        h = st.held[i]
        if not (cleared or h.get("no_position")):
            continue
        from trainer.pipeline.removed import record_removed
        h["occlusion"] = True
        record_removed(pipe.ctx, h, i, "phantom")
        del st.held[i]
        notify_match_port(pipe.ctx, "match_port_remove", "on_remove", i)
        dropped += 1
        pipe.ctx.elog("occlusion", via="takeout_too_soon", held_idx=i, since_hold_s=since,
                      inc=r.inc, content_before=r.content_before, content_after=r.content_after,
                      confidence=round(float(h.get("confidence") or 0.0), 4))
    pipe.ctx.elog("takeout_too_soon", since_hold_s=since, discarded=dropped, cleared=cleared,
                  n_held=len(st.held), **r.numbers)
    print("[trainer] takeout %.3fs after a hold -> not a pull (%d obstruction(s) discarded)"
          % (since, dropped), flush=True)
    if not dropped:
        return {"event": False, "takeout_too_soon": True, "rev": st.rev,
                "disputed": st.disputed, "anchor_suspect": st.anchor_suspect}
    pipe.ctx.touch()
    return {**pipe.preview(), "event": True, "takeout_too_soon": True}


def _on_disputed(pipe: DecideHost, tick: _Tick, r: _Reading) -> PollResult:
    st, elog = pipe.st, pipe.ctx.elog
    if tick.source == "settle":
        st.dispute_unanswered = False    # a settle answered: the probe's plain-words offer waits again
    st.disputed = True                   # prompt + wait; re-evaluate on the next settle...
    st.disputed_at = time.monotonic()    # ...or, failing that, params._DISPUTE_MAX_S from now.
    # Stamped HERE and nowhere else: this is the only site that raises `disputed`, so the
    # deadline cannot drift out of step with the flag it bounds. A dispute re-armed by a
    # later settle re-stamps, which is right — that settle WAS the re-evaluation
    # the dispute waits for, so the silence clock starts again from it.
    st.dispute_reads += 1
    if not st.anchor_suspect and st.dispute_reads >= params._ANCHOR_STALE_READS:
        # The wedge signature: the board answers DISPUTED
        # every time and never reads near-empty — an anchor no read can satisfy (a camera
        # nudged under the drift gate). Advisory only; the UI escalates its prompt to the
        # one action that rewrites the anchor (🖐 Pulled — re-sync → /visit/new).
        st.anchor_suspect = True
        elog("dispute_anchor_stale", reads=st.dispute_reads, **r.numbers)
        print("[trainer] dispute wedged after %d reads — anchor suspect (camera moved?)"
              % st.dispute_reads, flush=True)
    elog("takeout_suppressed", **r.numbers)
    print("[trainer] takeout DISPUTED (vs-anchor %s) -> prompt, visit kept" % r.empty_change,
          flush=True)
    # Hand the throw cooldown back, as the IGNORE fallthrough does (DISPUTED
    # was left out). The visit is full, so the next look cannot score a dart — it can only be
    # the pull this prompt is waiting for. On an online bull-off, an LED lit in one
    # camera's corner read DISPUTED 2 s after the dart, the pull fell inside the 1 s cooldown
    # that settle minted and raised no episode at all; the dart was lost. Settle emits only: a
    # timeout probe minted no cooldown (and never reaches here — dispute_probe_suppressed).
    if tick.source == "settle":
        _release_cooldown(pipe, tick, int(tick.peak or 0), r.inc)
    return {"event": False, "rev": st.rev, "motion": _monitor(pipe).motion, "disputed": True,
            "anchor_suspect": st.anchor_suspect}


def _on_ignore(pipe: DecideHost, tick: _Tick, r: _Reading) -> PollResult:
    st, monitor, elog = pipe.st, _monitor(pipe), pipe.ctx.elog
    out = _residual_pull_clear(pipe, tick, r)
    if out is not None:
        return out
    peak, bounce, bounce_auto = _ignore_bounce(pipe, tick, r)
    elog("ignore", motion=monitor.motion, peak=peak, bounce_candidate=bounce,
         bounce_auto=bounce_auto, **r.numbers, **pipe.ctx.signals(emitted=True))
    mp = live_match_port(pipe.ctx)
    opponent_turn = (mp is not None and not mp.allows_scoring())
    if opponent_turn and bounce_auto:
        elog("online_not_my_turn", peak=peak, where="ignore_bounce")
        notify_match_port(pipe.ctx, "match_port_turn_signal", "on_turn_signal", "out_of_turn",
                          port=mp)
        # a bounce-out thrown early is still a thrown dart and still costs you
        # one — park it as a MISS. No proposal: nothing landed, so there is no tip to
        # find; the settled board rides along as the in-turn bounce's frames do.
        n_early = buffer_out_of_turn(pipe, tick.ev, bounce=True, peak=peak)
        pipe.ctx.touch()
        # No release_cooldown: opponent's visit; an extra look cannot score.
        return {"event": False, "rev": st.rev, "motion": monitor.motion,
                "waiting_turn": True, "pending_early": n_early,
                "disputed": st.disputed,
                "anchor_suspect": st.anchor_suspect}
    if bounce_auto and params.AUTO_BOUNCE and len(st.held) < pipe.frozen_visit_cap() and not pipe.visit_closed():
        # ARMED (0.7.17): record the bounce instead of only hinting at the button. A big
        # impact with NO board change is a dart that hit and fell out — the detection was
        # RIGHT and the dart then left.
        # Recording it is what keeps the CARD honest: a bounce belongs on it at 0 points, and
        # a visit silently one dart short makes every average built on it a lie. This lands
        # in BATCH REVIEW — held, not committed — so a wrong one costs one tap to remove
        # before it can reach the data. `late_add` keeps it out of training either way.
        # The visit-cap guard matters: without it a stray impact after the visit is full
        # would append one dart too many (a fourth, or a third in a 2-dart bull-off round).
        return _hold_auto_bounce(pipe, peak, {},
                                 "[trainer] auto bounce-out recorded (peak %d)" % peak,
                                 frames=tick.ev)
    # IGNORE fallthrough — nothing recorded. Only a settle emit minted the
    # cooldown being handed back. source=="reconcile" reaches this block
    # when DT_RECONCILE=1; the settle gate keeps it from releasing inside
    # a live post-THROW window. Timeout never gets here
    # (dispute_probe_suppressed).
    # Opponent-turn plain IGNORE (peak below auto-bounce): do not release.
    # Extra looks cannot score (THROW also returns waiting_turn) and only
    # buy classify cycles on the opponent's wobble.
    if tick.source == "settle" and not opponent_turn:
        _release_cooldown(pipe, tick, peak, r.inc)
    return {"event": False, "rev": st.rev, "motion": monitor.motion,
            "bounce_candidate": bounce, "disputed": st.disputed, "anchor_suspect": st.anchor_suspect}


def _residual_pull_clear(pipe: DecideHost, tick: _Tick, r: _Reading) -> PollResult | None:
    # Residual clear while awaiting_pull: after a dirty rematch the
    # preserved empty_anchor makes a pull read toward-empty → IGNORE (takeout
    # needs darts_down). Re-baseline ref_frames so the next real throw diffs
    # against what the board looks like NOW, not the dart-laden capture.
    # Gated on awaiting_pull, NOT on darts_down==0 alone: a bounce-out as dart 1
    # is also "quiet settle, empty board, no darts down", and ungated this branch
    # pre-empted the auto-bounce advisory below — a real dart's MISS never
    # recorded (caught by test_resume_baseline / test_ux_followups_0764).
    st, monitor = pipe.st, _monitor(pipe)
    ev, empty_change = tick.ev, r.empty_change
    if not (st.awaiting_pull and pipe.darts_down_now() == 0
            and st.empty_anchor is not None and ev is not None
            and empty_change is not None):
        return None
    from trainer.gate import cleared_vs_anchor, toward_anchor
    toward_empty = toward_anchor(r.content_before, r.content_after,
                                 params._PULL_RATIO)
    cleared = cleared_vs_anchor(empty_change, params._EMPTY_THRESH)
    if not (toward_empty or cleared):
        return None
    st.ref_frames = ev
    # A partial pull (toward but not cleared) keeps awaiting_pull: the
    # remaining darts still need to leave before throws are trusted.
    st.awaiting_pull = not cleared
    if cleared:
        st.dirty_new_streak = 0   # judge confirmed against the board
    monitor.reset_peak()
    pipe.ctx.elog("residual_pull_clear", residual=empty_change,
                  toward=bool(toward_empty), cleared=bool(cleared),
                  awaiting_pull=st.awaiting_pull,
                  **r.numbers, **pipe.ctx.signals(emitted=True))
    print("[trainer] residual pull → re-baselined%s"
          % ("" if cleared else " (partial, still awaiting pull)"),
          flush=True)
    # No release_cooldown: awaiting_pull is mid-cleanup; post-pull
    # safety is suppress(), not the throw window.
    return {"event": False, "rev": st.rev, "motion": monitor.motion,
            "residual_clear": True, "disputed": st.disputed,
            "anchor_suspect": st.anchor_suspect, **pipe.game_view()}


def _ignore_bounce(pipe: DecideHost, tick: _Tick, r: _Reading) -> tuple[int, bool, bool]:
    """Was this IGNORE a dart that hit and fell out? -> (peak, hint, auto-record)."""
    st, monitor = pipe.st, _monitor(pipe)
    peak = int((tick.peak if tick.peak is not None else monitor.last_peak) or 0)
    bounce = bool(pipe.ctx.batch_review and peak >= params._BOUNCE_PEAK)
    # Auto-record needs a stronger impact than the hint (residual
    # settle peak 163/166 after a stuck dart → phantom bounce with darts still in).
    bounce_auto = bool(bounce and peak >= params._BOUNCE_PEAK_AUTO)
    # Pull still leaving: large negative content delta is not a bounce
    # (leftover after dirty takeout, Δ=-409).
    _ign_delta = ((r.content_after - r.content_before)
                  if r.content_before is not None and r.content_after is not None
                  else None)
    if (bounce and _ign_delta is not None
            and _ign_delta < params._BOUNCE_CONTENT_DELTA_MIN):
        bounce = False
        bounce_auto = False
    if bounce and r.after_occlusion:
        pipe.ctx.elog("bounce_lockout", via="occlusion_leaving", peak=peak)
        bounce = False
        bounce_auto = False
    if bounce and pipe.celebrate_lit():
        # Rainbow revert, not a dart (start-of-leg).
        bounce = False
        bounce_auto = False
    if bounce and tick.rearm:
        # A re-armed read's peak is the burst the cooldown refused: an arm between throws peaks
        # 188-442 there. With no change on the board it records
        # nothing — a bounce-out inside the cooldown stays as unrecorded as it was before.
        pipe.ctx.elog("bounce_lockout", via="cooldown_rearm", peak=peak)
        bounce = False
        bounce_auto = False
    last_takeout = st.last_takeout_ts           # bounce_blocked_by_takeout is False while it is None
    if bounce and last_takeout is not None and bounce_blocked_by_takeout(st, time.time()):
        pipe.ctx.elog("bounce_lockout", via="ignore", peak=peak,
                      since_takeout=round(time.time() - last_takeout, 2))
        bounce = False
        bounce_auto = False
    # a ignore, peak=166, inc=0, content
    # already high (2568→2571). Gate IGNORE is correct — deflection wobble,
    # nothing landed. The advisory hint cried wolf. Stronger impacts
    # (peak >= _BOUNCE_PEAK_AUTO) still auto-record; THROW-path advisory
    # is untouched (those settles have high inc after maxcam).
    if bounce and not bounce_auto and int(r.inc or 0) == 0:
        bounce = False
    return peak, bounce, bounce_auto


def _release_cooldown(pipe: DecideHost, tick: _Tick, peak: int, inc) -> None:
    monitor, elog = _monitor(pipe), pipe.ctx.elog
    result = monitor.release_cooldown(tick.landed_at)
    if result is True:
        elog("cooldown_released", keep_s=params._IGNORE_COOLDOWN_S,
             peak=peak, inc=inc, landed_at=tick.landed_at)
        return
    # stale_emit is only lagged-worker evidence; do not mislabel no_fsm.
    if result == "no_fsm":
        reason = "no_fsm"
    elif tick.landed_at is None:
        reason = "missing_ref"
    else:
        reason = "stale_emit"
    elog("cooldown_release_skipped", reason=reason,
         peak=peak, inc=inc)


def _hold_auto_bounce(pipe: DecideHost, peak: int, log_extra: dict, msg: str,
                      frames=None) -> PollResult:
    """Record a bounce-out onto the held visit (IGNORE and THROW paths): a sector-less MISS,
    held for review, late_add so it never trains.

    `frames`: the settled board this tick read (the bounce has fallen out, the darts before it
    are in). The bounce used to be held without frames and commit_held stored the board
    at COMMIT time — after the pull, an empty board — so the next dart's stored picture-before
    was missing every earlier dart. With them the next dart also diffs,
    live, against the board after the impact, which a bounce can nudge."""
    st = pipe.st
    st.held.append({"frames": frames, "proposed": None, "confirmed": None,
                    "source": "auto-bounce", "late_add": True, "bounce": True,
                    "confidence": 1.0, "flight": None, "capture_source": "auto"})
    # Deliberately does NOT clear takeout_snapshot: a post-takeout bounce can
    # re-arm darts_down and defer another takeout behind dirty=1 (resume must
    # still be able to undo the original pull). /visit/resume appends any
    # post-snapshot held darts so this bounce is not lost on revert.
    pipe.ctx.touch()
    pipe.ctx.elog("auto_bounce", peak=peak, thresh=params._BOUNCE_PEAK, **log_extra,
                  n_held=len(st.held))
    # Bypasses hold() — must publish its own dart_landed.
    # preview() walks the held visit and stashes this bounce's pre-apply facts.
    from trainer.pipeline.events import last_bus_throw_facts, throw_run_id
    from trainer.visit_band import attach_visit_band, held_scores
    pv = None
    try:
        pv = pipe.preview()
    except Exception:
        pv = None
    _band: dict = {}
    if isinstance(pv, dict):
        attach_visit_band(
            _band, held_scores(pv), cap=pipe.frozen_visit_cap(),
            busted=bool(pv.get("preview_busted")), checkout=bool(pv.get("preview_success")),
            mode=getattr(st, "mode", None))
    pipe.pub("dart_landed", score="MISS", sector=None, ring="miss",
             outcome="bounce", held_idx=len(st.held) - 1,
             throw_in_visit=len(st.held), confidence=1.0,
             run_id=throw_run_id(st), **last_bus_throw_facts(pipe), **_band)
    if len(st.held) == pipe.frozen_visit_cap():
        pipe.pub("visit_full", n=len(st.held))
    # Bypasses hold(), so also its send to an online match: the board had a dart the hub did not,
    # and correcting it got "no open throw of yours".
    notify_match_port(pipe.ctx, "match_port_hold", "on_hold_dart",
                      {"score": "MISS", "sector": None, "ring": "miss", "bounce": True}, None)
    # Bypasses hold(), which is what tells the caller. Do not call hold() — that
    # clears takeout_snapshot. review_ops is not imported here: it imports score,
    # and score imports this module.
    caller = getattr(pipe.ctx, "caller", None)
    if caller is not None:
        try:
            pv = pipe.preview()
            caller.on_visit(pv, [h.get("score") for h in (pv.get("held") or [])])
        except Exception:
            pass
    print(msg, flush=True)
    return {"event": True, "bounce_candidate": True, "auto_bounce": True,
            **pipe.game_view()}


def _on_throw(pipe: DecideHost, tick: _Tick, r: _Reading) -> PollResult:
    # verdict == THROW. Mid-visit bounces almost always land here after maxcam (high
    # `inc`); content delta + peak is the "hit and left" signal. Auto-record onto the
    # card (0.7.66, player: throw 3-sets then review) — same shape as IGNORE
    # auto-bounce: held, not committed, late_add, one-tap undo. DT_AUTO_BOUNCE=0 falls
    # back to a bounce_candidate hint on a normal model hold.
    st, monitor, elog = pipe.st, _monitor(pipe), pipe.ctx.elog
    batch_review, ev, inc = pipe.ctx.batch_review, tick.ev, r.inc
    peak = int((tick.peak if tick.peak is not None else monitor.last_peak) or 0)
    from trainer.gate import bounce_advisory
    content_delta = ((r.content_after - r.content_before)
                     if r.content_before is not None and r.content_after is not None
                     else None)
    throw_bounce = bool(
        batch_review
        and not pipe.celebrate_lit()
        and bounce_advisory(peak=peak, content_before=r.content_before,
                            content_after=r.content_after,
                            peak_thresh=params._BOUNCE_PEAK,
                            content_delta_max=params._BOUNCE_CONTENT_DELTA,
                            content_delta_min=params._BOUNCE_CONTENT_DELTA_MIN)
    )
    md_numbers, md = _multi_dart_read(pipe, tick, inc)
    elog("poll_throw", **r.numbers, peak=peak, content_delta=content_delta,
         bounce_candidate=throw_bounce, **pipe.ctx.signals(emitted=True), **md_numbers)
    pull_window_shadow.pair_next(pipe, inc, source=tick.source)
    mp = live_match_port(pipe.ctx)
    if mp is not None and not mp.allows_scoring():
        # Opponent's visit — we may not score into it (their correction window).
        # But the dart is IN the board, so dropping it here loses it and
        # leaves every later proposal diffing against a board short one dart.
        # localise it now and park it; the flush at the top of decide_once_body plays it
        # into the visit, in order, the moment the turn comes back.
        elog("online_not_my_turn", peak=peak, where="throw")
        notify_match_port(pipe.ctx, "match_port_turn_signal", "on_turn_signal", "out_of_turn",
                          port=mp)
        n_early = buffer_out_of_turn(pipe, ev, flight=tick.flight)
        pipe.ctx.touch()
        return {"event": False, "rev": st.rev, "motion": monitor.motion,
                "waiting_turn": True, "pending_early": n_early,
                "disputed": st.disputed,
                "anchor_suspect": st.anchor_suspect}
    light = _release_light_change(pipe, tick, inc)
    if light is not None:
        # Above both doors (the auto bounce-out and the model): 3 of the 5 field cases went
        # through the bounce door. Records nothing; the reference stays the last dart's board, so
        # the flash going off later reads ~0 against it. The settle's cooldown is handed back as
        # the IGNORE fallthrough does, so a real dart right after is not swallowed by it.
        elog("release_light_change", **light, peak=peak, inc_cams=r.numbers.get("inc_cams"))
        print("[trainer] light change after a %s hold (inc %d < %s) -> not a dart"
              % (light["via"], light["inc"], light["floor"]), flush=True)
        _release_cooldown(pipe, tick, peak, inc)
        return {"event": False, "rev": st.rev, "motion": monitor.motion,
                "disputed": st.disputed, "anchor_suspect": st.anchor_suspect}
    flash_on = _flash_on_change(pipe, tick, r, peak)
    if flash_on is not None:
        # Above both doors too: records nothing, keeps the last dart's board as the reference,
        # hands the cooldown back. The strip lighting a spot beside the board is not a dart.
        elog("flash_on_change", **flash_on, peak=peak, inc_cams=r.numbers.get("inc_cams"))
        print("[trainer] the LED flash while it is lit (inc %d < %s, %.2f s after the verdict) -> not a dart"
              % (flash_on["inc"], flash_on["cap"], flash_on["since_flash_s"]), flush=True)
        _release_cooldown(pipe, tick, peak, inc)
        return {"event": False, "rev": st.rev, "motion": monitor.motion,
                "disputed": st.disputed, "anchor_suspect": st.anchor_suspect}
    flash_off = _flash_off_change(pipe, tick, r, peak)
    if flash_off is not None:
        # Above both doors too, and for the same reason as the release guard: records nothing,
        # keeps the last dart's board as the reference, hands the cooldown back.
        elog("flash_off_change", **flash_off, peak=peak, inc_cams=r.numbers.get("inc_cams"))
        print("[trainer] the LED flash going off (inc %d < %s, %.2f s after the verdict) -> not a dart"
              % (flash_off["inc"], flash_off["floor"], flash_off["since_flash_s"]), flush=True)
        _release_cooldown(pipe, tick, peak, inc)
        return {"event": False, "rev": st.rev, "motion": monitor.motion,
                "disputed": st.disputed, "anchor_suspect": st.anchor_suspect}
    if throw_bounce and r.after_occlusion:
        elog("bounce_lockout", via="occlusion_leaving", peak=peak, content_delta=content_delta)
        throw_bounce = False
    if throw_bounce and tick.rearm:
        # as in _ignore_bounce: the peak is the refused burst's, not this settle's impact
        elog("bounce_lockout", via="cooldown_rearm", peak=peak, content_delta=content_delta)
        throw_bounce = False
    last_takeout = st.last_takeout_ts           # bounce_blocked_by_takeout is False while it is None
    if throw_bounce and last_takeout is not None and bounce_blocked_by_takeout(st, time.time()):
        elog("bounce_lockout", via="throw_content", peak=peak,
             content_delta=content_delta,
             since_takeout=round(time.time() - last_takeout, 2))
        throw_bounce = False
    if throw_bounce and params.AUTO_BOUNCE and len(st.held) < pipe.frozen_visit_cap() and not pipe.visit_closed():
        # The board did not gain a dart: the bounce keeps the settled board as it is NOW,
        # so the next throw diffs against it. content_delta is on the elog
        # for threshold learning from later manual corrections.
        return _hold_auto_bounce(
            pipe, peak, {"content_delta": content_delta, "via": "throw_content"},
            "[trainer] auto bounce-out recorded (throw content Δ=%s peak %d)"
            % (content_delta, peak), frames=tick.ev)
    d, why, _info = localise_dart(pipe, ev, pipe.prev_frames(), tick=tick)
    if d is None:
        # THROW with no tip — records nothing, but must KEEP the cooldown.
        # Detect now is the escape hatch.
        return {"event": False, "motion": monitor.motion, "disputed": st.disputed, "anchor_suspect": st.anchor_suspect}
    floor = occlusion_floor(_size_track(st).median())
    if is_occlusion(inc, d.no_position, floor):
        return _on_occlusion(pipe, tick, r, d, floor)
    fl = tick.flight if tick.flight is not None else monitor.pop_flight()
    npos, served = d.no_position, d.contact_mm
    tag = "step3" if d.source == "step3" else ""
    if batch_review:
        print("[trainer] throw (inc %d) -> hold (batch%s%s%s)" % (
            inc, (", " + tag) if tag else "", ", no position" if npos else "",
            ", bounce?" if throw_bounce else ""), flush=True)
        out = pipe.hold(ev, served, d.source, flight=fl, **d.hold_kwargs())
        if out.get("event") and out.get("held_idx") is not None:
            # the motion path's own clock for the too-early-pull guard (_takeout_too_soon): a dart
            # put on the card by Detect now or by hand was placed by a person, not by motion
            st.held[out["held_idx"]]["motion_held_ts"] = time.time()
        _multi_dart_held(pipe, tick, md, inc, out)
        if out.get("event"):
            pull_window_shadow.detection_scored(pipe, ev, None if npos else served)
        if throw_bounce:  # AUTO_BOUNCE off: hint only
            out["bounce_candidate"] = True
            out["auto_bounce"] = False
        return out
    print("[trainer] throw (inc %d) -> commit%s" % (inc, (" (%s)" % tag) if tag else ""), flush=True)
    try:
        res = pipe.commit(ev, Dart(confirmed=None if npos else served, proposed=served,
                                   source=d.source, confidence=d.confidence, no_position=npos,
                                   miss_mass=d.miss_mass, arb=d.arb,
                                   proposal_frames=d.proposal_frames, multi_dart=md,
                                   after_pause=pause_mod.take_after_pause(pipe.st)),
                          flight=fl)
    except PipelineConflict as exc:
        if exc.detail != GAME_REFUSED:
            raise
        return {"event": False, "motion": monitor.motion, "disputed": st.disputed,
                "anchor_suspect": st.anchor_suspect}
    _multi_dart_recorded(pipe, tick, md, inc)
    pull_window_shadow.detection_scored(pipe, ev, None if npos else served)
    return {"event": True, "contact_mm": None if npos else served, **res}


def occlusion_floor(median: float | None) -> float:
    """From what change a detection with no position is an obstruction, not a dart: the larger of
    DT_OCCLUSION_INC and DT_OCCLUSION_SIZE_RATIO x the rig's median dart (params, measured there)."""
    floor = float(params._OCCLUSION_INC)
    if median:
        floor = max(floor, float(median) * float(params._OCCLUSION_SIZE_RATIO))
    return floor


def is_occlusion(inc, no_position: bool, floor: float) -> bool:
    """An arm, a body or a hand in front of the board: a change far larger than
    any dart AND no position. Both are needed — a big change WITH a position is scored as a dart
    (the largest real dart on three rigs read 2596 and had one), and a dart with no position is an
    ordinary MISS. Pure, so the incident's numbers are a table row."""
    return bool(no_position) and inc is not None and float(inc) >= float(floor)


def _on_occlusion(pipe: DecideHost, tick: _Tick, r: _Reading, d, floor: float) -> PollResult:
    """Discard an obstruction: nothing is held, committed, counted as the rig's dart size or stamped
    for training (data quality: fail closed toward excluded), and the settled frames do NOT become
    the reference — the next detection still diffs against the board from before it. So when the
    arm leaves, the board reads as it did (IGNORE, never a pull), and a dart that landed while the
    arm was there is the change left behind and is detected then. The cooldown is handed back for
    exactly that look. If the change does not go away (something left hanging in front of the
    board), later darts diff against the board from before it: one with a position scores as
    usual, one without and that big is discarded again — each time logged."""
    st, monitor = pipe.st, _monitor(pipe)
    pipe.ctx.elog("occlusion", via="throw", inc=r.inc, floor=round(floor, 1),
                  content_before=r.content_before, content_after=r.content_after,
                  inc_cams=r.numbers.get("inc_cams"), confidence=round(float(d.confidence or 0.0), 4),
                  darts_down=pipe.darts_down_now())
    print("[trainer] obstruction, not a dart (inc %s, no position) -> discarded" % r.inc, flush=True)
    st.occlusion_at = time.time()
    light_ref.note_jump(pipe, r)
    if tick.source == "settle":
        _release_cooldown(pipe, tick, int(tick.peak or 0), r.inc)
    return {"event": False, "occlusion": True, "rev": st.rev, "motion": monitor.motion,
            "disputed": st.disputed, "anchor_suspect": st.anchor_suspect}


@dataclass
class LocalisedDart:
    """Where one dart is, as every scoring door reads it: the motion THROW,
    "Detect now", and the early-dart park all go through localise_dart, so they cannot drift."""
    contact_mm: dict | None        # the served point; None when there is no position
    source: str                    # "step3", or the proposal's source
    confidence: float
    no_position: bool
    uncertain: bool
    miss_mass: float | None
    arb: dict | None               # the live arbitration dict (async fills land in it)
    proposal_frames: str | None

    def hold_kwargs(self) -> dict:
        """The hold() keywords for this dart (frames, point and source are positional)."""
        return {"confidence": self.confidence, "uncertain": self.uncertain,
                "miss_mass": self.miss_mass, "no_position": self.no_position,
                **({"arb": self.arb} if self.arb else {}),
                **({"proposal_frames": self.proposal_frames} if self.proposal_frames else {})}


# A live Step 3 start that rests on two cameras: "geom" / "tips_agree" are two agreeing camera
# lines or tip ends; "coarse" only with two sure per-camera tips.
_OOT_MULTIVIEW_STARTS = ("geom", "tips_agree")


def _oot_step3_reject(arb, served, npos, conf3) -> str | None:
    """Why an EARLY dart scored by live Step 3 is not parked, or None. A parked dart may be the
    opponent's takeout seen by one camera, and conf3 is the refiner's
    probability — almost always above OOT_MIN_CONF — so the guard is the camera count."""
    stamp = (arb or {}).get("step3") or {}
    if stamp.get("state") == "no_start":
        return "no_tip"
    if npos or served is None or float(conf3) < float(params.OOT_MIN_CONF):
        return "uncertain"
    start = stamp.get("start")
    if start in _OOT_MULTIVIEW_STARTS:
        return None
    if start == "coarse" and int(stamp.get("strong_cams") or 0) >= 2:
        return None
    return "uncertain"


def localise_dart(pipe, frames, pf, *, tick=None, oot_guard: bool = False):
    """One dart's position through the whole scoring stack -> (LocalisedDart | None, why, source).

    `why` is None on success, else "no_tip" (nothing to place) or "uncertain" (refused by the
    early-dart guard); `source` is the proposal's source either way (Detect now's no-tip reply
    names it). Order: live Step 3 when DT_STEP3=live; else the geometry arbiter started before the
    model and racing it, the model's proposal, then arbitrate() (refiner, Step 3 shadow).

    `tick`: the motion THROW's tick — its proposal may come from the settle-time speculation, and
    the geometry shadow is fed from here. `oot_guard`: the dart is EARLY (opponent's turn); refuse
    a vague one BEFORE arbitration, so geometry cannot turn a passing arm into a dart and nothing
    downstream (refiner, shadows) runs on motion we cannot attribute."""
    st = pipe.st
    live3 = score_live_step3(pipe, frames, pf)
    if live3 is not None:
        served, arb, npos, conf3 = live3
        if oot_guard:
            why = _oot_step3_reject(arb, served, npos, conf3)
            if why is not None:
                stamp = (arb or {}).get("step3") or {}
                return None, why, {"source": "step3", "confidence": float(conf3),
                                   "start": stamp.get("start"),
                                   "strong_cams": stamp.get("strong_cams")}
        return (LocalisedDart(served, "step3", float(conf3), bool(npos), False, None, arb or None, None),
                None, {"source": "step3"})
    if tick is not None:
        p, pf, arb_job = _propose(pipe, tick)
    else:
        geo = getattr(pipe, "geom_arbiter", None)
        arb_job = geo.start(frames, pf, cal_key=st.calibration_id) if geo is not None else None
        with perf.stage("propose"):      # ONNX inference (Detect now / an early dart)
            p = st.throw_source.propose(frames, pf)
    npos = bool(getattr(p, "no_position", False))
    if tick is not None:
        # Geometry shadow (DT_GEOM_SHADOW): one enqueue, no branch, nothing here waits. Runs for every
        # auto proposal INCLUDING a tip-less one (held_idx None: no hold follows, so len(st.held) would
        # name the NEXT dart's slot); the worker logs geom_shadow beside the live answer.
        rescue = _nopos_rescue(p) if npos else False
        _arb_used = (arb_job is not None and arb_job.thread is not None
                     and (rescue if npos else p.contact_mm is not None))
        if pipe.geom_shadow is not None and not _arb_used:  # an arbitrated throw logs geom_arb instead
            pipe.geom_shadow.submit(frames, pf, p.contact_mm,
                                    (len(st.held) if pipe.ctx.batch_review else -1)
                                    if p.contact_mm is not None else None)
    if p.contact_mm is None and not npos:      # nothing proposed at all; "real, but not placed" goes on
        return None, "no_tip", {"source": p.source}
    conf = float(p.confidence if p.confidence is not None else 1.0)
    if oot_guard and (npos or conf < float(params.OOT_MIN_CONF)):
        return None, "uncertain", {"source": p.source, "confidence": conf, "no_position": npos}
    served, arb, npos = arbitrate(pipe, p, arb_job, frames=frames, prev_frames=pf)
    raw = p.raw or {}
    return (LocalisedDart(served, p.source, p.confidence, npos, bool(getattr(p, "uncertain", False)),
                          raw.get("miss_mass"), arb or None, raw.get("proposal_frames")),
            None, {"source": p.source})


def score_live_step3(pipe, frames, prev_frames):
    """Run Stage 3 synchronously when DT_STEP3=live (zero TipNet v1; lazy classical geometry
    only on ~7% where PerCam rejects both coarse peaks). Returns (served_mm, arb, no_position,
    confidence) or None to fall back cleanly to legacy propose + arbitrate."""
    step3 = getattr(pipe, "step3", None)
    if step3 is None or not getattr(step3, "is_live", False) or frames is None or prev_frames is None:
        return None
    geo = getattr(pipe, "geom_arbiter", None)
    cal_key = getattr(pipe.st, "calibration_id", None)
    start_geom = (lambda: geo.start(frames, prev_frames, cal_key=cal_key)) if geo is not None else None
    with perf.stage("step3_live"):
        try:
            return step3.score_live(frames, prev_frames, geo, cal_key=cal_key, start_geom_fn=start_geom)
        except Exception as e:  # noqa: BLE001 — fail-safe: fall back to legacy path
            pipe.ctx.elog("error", where="step3_live", err=str(e)[:200])
            return None


def arbitrate(pipe, p, arb_job, frames=None, prev_frames=None):
    """(served_mm, arb, no_position) for one proposal — the motion path and Detect now share it.

    The served point is geometry's where it answered in time, else TipNet's. It is what the board
    PROPOSES (stored as model_contact_mm), so a later tap still measures against what the player saw.
    Geometry first also for a no-position proposal ("the model cannot tell"): it is asked, and only
    GEOMETRY may give such a dart its position."""
    npos = bool(getattr(p, "no_position", False))
    rescue = _nopos_rescue(p) if npos else False
    served, arb = p.contact_mm, None
    if arb_job is not None and (not npos or rescue):
        with perf.stage("arbitrate"):
            served, arb = pipe.geom_arbiter.finish(arb_job, p.contact_mm, head=(p.raw or {}).get("head"))
            if arb is not None and "miss_gated" in (p.raw or {}):
                # so the arm verdict can tell "head vs dot" from "head vs the miss gate": the head's
                # snapped point is taken from the dot BEFORE the gate, the served dot is after it
                arb["miss_gated"] = bool(p.raw["miss_gated"])
        if rescue:
            # Anything else finish() serves (TipNet's dot in a holdback game, a timeout, an unanswered
            # estimate) is exactly the vague point the no-position rule refuses to claim: the dart
            # stays a sector-less MISS.
            took = bool(arb) and arb.get("estimator") == "geom"
            if arb is not None:
                arb["nopos_rescue"] = "geom" if took else "none"
            pipe.ctx.elog("nopos_rescue", took=took, confidence=round(float(p.confidence or 0.0), 4),
                          miss_mass=(p.raw or {}).get("miss_mass"),
                          reason=(arb or {}).get("reason"), served=served if took else None)
            if took:
                npos = False
            else:
                served = p.contact_mm
    refiner = getattr(pipe, "wire_refine", None)
    if refiner is not None and refiner.enabled and arb is not None and not npos and frames is not None:
        # The second look (trainer/pipeline/wire_refine.py): in serve mode the point may move into
        # the field the refiner names; in shadow mode it is only stamped.
        with perf.stage("wire_refine"):
            try:
                est, tips = pipe.geom_arbiter.refiner_context(arb_job)
                served = refiner.apply(frames, prev_frames, served, p, arb, est=est, tips=tips)
            except Exception as e:  # noqa: BLE001 — a second look must never cost the dart: stage 1 is served
                arb["refiner"] = {"mode": refiner.mode, "state": "error", "err": "%s: %s" % (type(e).__name__, e)}
                pipe.ctx.elog("error", where="wire_refine", err=str(e)[:200])
    step3 = getattr(pipe, "step3", None)
    if step3 is not None and step3.enabled and arb is not None and frames is not None:
        try:   # the path without the old model, scored on its own thread (trainer/pipeline/step3_shadow.py)
            step3.submit(frames, prev_frames, arb, served, pipe.geom_arbiter, arb_job, no_position=npos)
        except Exception as e:  # noqa: BLE001 — a shadow must never cost the dart
            pipe.ctx.elog("error", where="step3_submit", err=str(e)[:200])
    return served, arb, npos


def _nopos_rescue(p) -> bool:
    """Geometry first: a no-position proposal ("the model cannot tell") is still put to the geometry
    arbiter (params.NOPOS_GEOMETRY) — the model's confidence must not decide whether geometry is asked."""
    return bool(params.NOPOS_GEOMETRY)


def _propose(pipe: DecideHost, tick: _Tick):
    """The model's proposal for this THROW -> (proposal, the reference it diffed against,
    the geometry-arbitration job or None). Uses the speculative answer when armed and it
    matches; geometry starts BEFORE propose and races it."""
    st, ev, speculation = pipe.st, tick.ev, pipe.speculation
    speculate_level, speculation_stats, geom_arb = pipe.speculate_level, pipe.speculation_stats, pipe.geom_arbiter
    _speculation_hit = (speculate_level >= 1 and speculation["proposal"] is not None
                 and tick.landed_at is not None
                 and speculation["key"] == tick.landed_at
                 and time.time() - speculation["ts"] < 3.0)
    _speculation_fd = pipeline_speculate.spec_frames_diff(speculation["frames"], ev) if _speculation_hit else None
    arb_job = None
    # _speculation_fd is None exactly when there is no hit: said out loud, so the type follows
    if speculate_level >= 2 and _speculation_fd is not None and _speculation_fd < params._THROW_THRESH:
        # precomputed during the settle — on frames from BEFORE the dart came to rest. Stamped on a
        # COPY (the speculative Proposal is reused state) so the label can say so.
        p = dataclasses.replace(speculation["proposal"],
                                raw={**(speculation["proposal"].raw or {}), "proposal_frames": "pre_settle"})
        pf = pipe.prev_frames()        # the reference this decide hands to the shadow
        if geom_arb is not None:
            arb_job = geom_arb.start(ev, pf, cal_key=st.calibration_id)
        speculation_stats["used"] += 1
        pipe.ctx.elog("spec_used", frames_diff=int(_speculation_fd))
    else:
        pf = pipe.prev_frames()        # called ONCE: propose and the shadow see the same reference
        if geom_arb is not None:
            arb_job = geom_arb.start(ev, pf, cal_key=st.calibration_id)
        with perf.stage("propose"):      # ONNX inference (auto /poll path)
            p = st.throw_source.propose(ev, pf)
        if speculate_level == 1 and _speculation_fd is not None:
            # SHADOW: would the speculation have agreed? The promote/kill row.
            sp, rp = speculation["proposal"].contact_mm, p.contact_mm
            if sp is None or rp is None:
                agree_mm = None
            else:
                agree_mm = round(((sp["x"] - rp["x"]) ** 2
                                  + (sp["y"] - rp["y"]) ** 2) ** 0.5, 2)
            speculation_stats["shadow_n"] += 1
            if (sp is None) != (rp is None):
                speculation_stats["one_none"] += 1
            if agree_mm is not None:
                w = speculation_stats["agree_worst_mm"]
                speculation_stats["agree_worst_mm"] = agree_mm if w is None else max(w, agree_mm)
            if _speculation_fd >= params._THROW_THRESH:
                speculation_stats["frame_mismatch"] += 1
            pipe.ctx.elog("spec_shadow", frames_diff=int(_speculation_fd),
                          agree_mm=agree_mm,
                          both_none=(sp is None and rp is None),
                          one_none=((sp is None) != (rp is None)))
    speculation["key"] = None                   # consumed either way
    return p, pf, arb_job
