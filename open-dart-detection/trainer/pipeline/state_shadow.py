"""State-based acceptance in shadow (DT_ACCEPT_MODE=state_shadow).

The monitor's FSM thread ticks the pure watcher (`trainer.state_watch.tick`) and leaves a latest-only
"still" marker. On a quiet decide tick this module pops it, takes the settled picture and asks what the
watcher would have done: nothing, adopt the change as lighting, or look — and for a look, what the gate
says and whether a THROW has the dart shape on enough cameras. It LOGS that and drives nothing.

**Its own board state.** The motion path reaches the gate ~0.15 s before the watcher's first look, so
it commits a dart first. Diffing against the live reference would show that dart as "nothing new" and
every dart would log as motion-only. So the shadow keeps its own accepted picture, last-looked picture
and dart count, advanced only by its own verdicts (THROW, TAKEOUT, ADOPT). It reads `st`, never writes
it. When the live path closes a visit (its darts go back to 0), changes the empty anchor or starts a
new game, the shadow logs a `state_visit` row comparing the two paths and resyncs to the live
reference, so the two chains never drift apart for longer than one visit.

Rows (decision log): `state_look` for every ADOPT and LOOK (a NONE is not logged — 1 Hz rows would
fill the tmpfs log), `state_visit` per visit. Darts are paired across the paths by time
(`MATCH_S`). The row also carries the pull-time count: `padded`,
`padded_live`, `auto_bounces`, `closed_early`, `cap`. A `state_look` also carries the
guided shape answer (`shape_guided`, `shape_guided_cams`,
`shape_guided_ms`) and which one gated (`shape_mode`, DT_STATE_SHAPE), and a `state_dart` the
throwing cadence (`prev_dart_dt`, `flash_blocked`).

Never raises into the decide loop: a fault is one `error` row.
"""
from __future__ import annotations

import time

from trainer import params
from trainer.gate import TAKEOUT, THROW
from trainer.state_watch import ADOPT, NONE, WatchConfig, assess, pad_count, throw_allowed

# A shadow THROW and a live commit this close in time are the same dart. The live commit is observed
# on the next quiet tick (≤ the worker interval later) and the watcher looks ~0.15 s after the settle,
# so real pairs sit well inside a second; 2.5 s still keeps two darts of one visit apart.
MATCH_S = 2.5


def watch_config() -> WatchConfig:
    return WatchConfig(still_px=params.STATE_STILL_PX, still_s=params.STATE_STILL_S,
                       recheck_s=params.STATE_RECHECK_S, look_px=params.STATE_LOOK_PX,
                       adopt_max=int(params._REF_ADOPT_MAX), min_shape_cams=params.STATE_MIN_SHAPE_CAMS,
                       cut_min_s=params.STATE_CUT_MIN_S)


def lights_quiet(st) -> bool:
    """For the FSM thread: no LED verdict flash, celebration or pending turn flip (guard 2)."""
    from trainer.pipeline import anchor
    now = time.time()
    return not (anchor.flash_lit(st, now) or anchor.celebrate_lit(st, now)
                or st.turn_pub_due is not None)


def shape_per_cam(cur: dict, ref: dict, geom=None) -> dict:
    """{cam: line confidence} of the new content. With the live calibration (`geom` = the arbiter's
    (Hc, Ud, phi)) it is the live geometry's own per-camera line (model.geometry_tip._cam_line: the
    DT_GEOM_BLOB blob — colinear-merged since 0.9.158 — then huber, else the tip-side huber_shaft).
    Without one, the plain largest blob + whole-blob line. the plain check rejected
    12 darts the live geometry read with 3 lines; offline on 44 stored darts it passed 2 cameras on
    77 % vs 96 % for the live line, never the other way round. Imported lazily: a board without the
    model package gets {} — no shape, so no THROW (fail closed)."""
    try:
        from model.infer import blob_pixels
        from calibration.dart_line import fit_dart_line
    except ImportError:
        return {}
    out = {}
    cams = sorted(set(cur) & set(ref))
    if geom is not None:
        try:
            from model.geometry_tip import MIN_LINE_CONF, _cam_line
            Hc, Ud = geom[0], geom[1]
            for c in cams:
                cl, _ = _cam_line(c, cur[c], ref[c], Hc[c], (Ud or {}).get(c), ("huber", "huber_shaft"),
                                  MIN_LINE_CONF, params.GEOM_BLOB, False)
                out[c] = round(float(cl.conf), 3)
            return out
        except (ImportError, KeyError, IndexError, TypeError):
            out = {}
    for c in cams:
        fit = fit_dart_line(blob_pixels(cur[c], ref[c]))
        out[c] = 0.0 if fit is None else round(float(fit[2]), 3)
    return out


def shape_per_cam_guided(cur: dict, ref: dict, geom=None, *, shape_conf: float | None = None,
                         min_shape_cams: int | None = None) -> dict:
    """{cam: line confidence} the way the live guided reading sees it: `GUIDED_FITTERS`
    (huber, huber_shaft, squat_shaft) on the plain difference; and only where that leaves fewer than
    `min_shape_cams` cameras above `shape_conf`, the same fitters on the shift-tolerant difference
    for the cameras still under it, keeping each camera's better confidence. The second pass is the
    expensive one, and the plain pass alone already passed all 85 control darts, so it runs only
    where it can change the answer.

    Offline on a board's stored bursts this passes 44 of 57 darts the current
    check rejected, and every one of 85 it passed. Same contract as shape_per_cam: no calibration =
    the plain check, no model package = {} (no shape, so no THROW), never raises."""
    if geom is None:
        return shape_per_cam(cur, ref, None)
    floor = params.STATE_SHAPE_CONF if shape_conf is None else float(shape_conf)
    need = params.STATE_MIN_SHAPE_CAMS if min_shape_cams is None else int(min_shape_cams)
    try:
        from model.geometry_tip import GUIDED_FITTERS, MIN_LINE_CONF, _cam_line
    except ImportError:
        return {}
    try:
        Hc, Ud = geom[0], geom[1]
        cams = sorted(set(cur) & set(ref))

        def line(c, tolerant: bool) -> float:
            cl, _ = _cam_line(c, cur[c], ref[c], Hc[c], (Ud or {}).get(c), GUIDED_FITTERS, MIN_LINE_CONF,
                              params.GEOM_BLOB, tolerant)
            return round(float(cl.conf), 3)

        out = {c: line(c, False) for c in cams}
        if sum(1 for v in out.values() if v > floor) < need:
            for c in cams:
                if out[c] <= floor:
                    out[c] = max(out[c], line(c, True))
        return out
    except (KeyError, IndexError, TypeError):
        return shape_per_cam(cur, ref, None)


def match_pairs(a: list, b: list, window: float = MATCH_S) -> int:
    """How many of the time stamps in `a` pair one-to-one with one in `b` within `window` (greedy in
    time order — both lists are a visit's few darts)."""
    used, n = set(), 0
    for t in sorted(a):
        best = None
        for j, u in enumerate(b):
            if j in used or abs(u - t) > window:
                continue
            if best is None or abs(u - t) < abs(b[best] - t):
                best = j
        if best is not None:
            used.add(best)
            n += 1
    return n


def _max(per: dict) -> int:
    return max(per.values()) if per else 0


class StateShadow:
    def __init__(self, config: WatchConfig | None = None, *, shape_fn=shape_per_cam,
                 guided_shape_fn=shape_per_cam_guided, shape_mode: str | None = None,
                 shape_conf: float | None = None, clock=time.time):
        self.cfg = config or watch_config()
        self.shape_fn = shape_fn
        self.guided_shape_fn = guided_shape_fn
        # which of the two shape answers gates (DT_STATE_SHAPE); both are logged on every look
        self.shape_mode = params.STATE_SHAPE if shape_mode is None else shape_mode
        self.shape_conf = params.STATE_SHAPE_CONF if shape_conf is None else float(shape_conf)
        self.clock = clock
        self.state_ref = None          # the shadow's last accepted picture
        self.looked = None             # the picture last looked at since the state advanced
        self.darts = 0                 # the shadow's darts in its own visit (its visit cap)
        self._live_darts = 0
        self._anchor = None
        self._run_id = None
        self._lits: list = []          # the monitor's recent lights-on records (watch_diag)
        self._diag0: dict = {}         # the monitor's counters at the visit's start
        self._diag: dict = {}
        self._new_visit()

    def _new_visit(self) -> None:
        self.state_ts: list = []       # when the shadow called a THROW, this visit
        self.live_ts: list = []        # when the live path's dart count went up, this visit
        self.counts = {"looks": 0, "adopts": 0, "no_shape": 0, "takeouts": 0, "none": 0, "cuts": 0}
        self.look_ms: list = []        # EVERY look's cost, NONE included (the Pi's CPU price of the shadow)
        # Pull-time padding, measured in shadow: the visit's cap, whether the
        # game closed it early, and the live path's auto-bounces — read on every tick while darts
        # are down, because at the pull's tick the held visit is already gone.
        self.cap: int | None = None
        self.closed_early = False
        self.auto_bounces = 0

    # ---- the live path, observed ------------------------------------------------------------

    def _observe(self, pipe, now: float, elog) -> None:
        st = pipe.st
        live = int(pipe.darts_down_now() or 0)
        boundary = None
        if self.state_ref is None:
            boundary = "start"
        elif st.run_id != self._run_id:
            boundary = "game"
        elif live == 0 and self._live_darts > 0:
            # before the anchor check: a pull writes a fresh empty anchor on the same tick, so
            # anchor-first logged 98 % of pulls as "anchor" and padded nothing
            # (250 of 254 visits)
            boundary = "takeout"
        elif st.empty_anchor is not self._anchor:
            boundary = "anchor"
        if live > self._live_darts:
            # the throwing cadence: a dart that lands within the previous
            # verdict's flash guard + still_s gives the watcher no quiet moment to look in. live_ts is
            # this visit's live darts (reset per visit, cut back on an undo), so its last entry is
            # the previous dart of the same visit.
            prev_dt = round(now - self.live_ts[-1], 3) if self.live_ts else None
            blocked = prev_dt is not None and prev_dt < float(params._ANCHOR_FLASH_GUARD_S) + float(self.cfg.still_s)
            self.live_ts.extend([now] * (live - self._live_darts))
            # per live dart: had the board reached the watcher's stillness when the lights lit?
            lit = next((r for r in reversed(self._lits) if 0.0 <= now - r["at"] <= 1.5), None)
            elog("state_dart", dart=live, live_at=round(now, 3),
                 lit_dt=None if lit is None else round(now - lit["at"], 3),
                 still_for=None if lit is None else lit["still_for"],
                 min_change=None if lit is None else lit["min_change"],
                 still_px=self.cfg.still_px, cut_min_s=self.cfg.cut_min_s,
                 prev_dart_dt=prev_dt, flash_blocked=blocked)
        elif 0 < live < self._live_darts:
            del self.live_ts[live:]                    # an undo / a removed dart: it was not a dart
        if live > 0:
            self._read_visit(pipe)
        self._live_darts = live
        if boundary is None:
            return
        if boundary != "start" and (self.live_ts or self.state_ts or any(self.counts.values())):
            both = match_pairs(self.state_ts, self.live_ts)
            ms = sorted(self.look_ms)
            pads = self._pads(boundary)
            elog("state_visit", reason=boundary, live_darts=len(self.live_ts), **pads,
                 state_darts=len(self.state_ts), both=both,
                 motion_only=len(self.live_ts) - both, state_only=len(self.state_ts) - both,
                 look_ms_p50=ms[len(ms) // 2] if ms else None, look_ms_max=ms[-1] if ms else None,
                 look_ms_sum=round(sum(ms), 1),
                 **{k: int(self._diag.get(k, 0)) - int(self._diag0.get(k, 0)) for k in self._diag},
                 **self.counts)
        self._run_id, self._anchor = st.run_id, st.empty_anchor
        self.state_ref, self.looked, self.darts = pipe.prev_frames(), None, 0
        self._diag0 = dict(self._diag)
        self._new_visit()

    def _read_visit(self, pipe) -> None:
        """The visit's facts the pull-time count needs, while the visit is still held."""
        st = pipe.st
        try:
            self.cap = int(pipe.frozen_visit_cap())
        except Exception:  # noqa: BLE001 — a host without a cap: no padding row, never a fault
            self.cap = None
        held = list(getattr(st, "held", None) or [])
        self.auto_bounces = sum(1 for h in held if isinstance(h, dict) and h.get("source") == "auto-bounce")
        closed = False
        try:
            if held and getattr(st, "game", None) is not None and hasattr(pipe, "preview"):
                pv = pipe.preview()          # once per tick: visit_closed() would build it again
                closed = bool(pv.get("preview_visit_closed") or pv.get("preview_busted"))
            else:
                closed = bool(pipe.visit_closed())
        except Exception:  # noqa: BLE001
            pass
        # Not latched: a checkout read on dart 1 and then corrected or undone opens the visit
        # again. This runs only while darts are down, so the last value is the visit's at the pull.
        self.closed_early = closed

    def _pads(self, boundary: str) -> dict:
        """The padded bounce-outs this visit would get at the pull: from the shadow's own
        darts (`padded`), and from the live path's darts that were not auto-bounces
        (`padded_live`), beside the live path's own `auto_bounces`. Only at a takeout: a new game
        or a new anchor is no pull. None where the visit's cap is not known."""
        if boundary != "takeout" or self.cap is None:
            return {"padded": None, "padded_live": None, "auto_bounces": self.auto_bounces,
                    "closed_early": self.closed_early}
        live_real = len(self.live_ts) - self.auto_bounces
        return {"padded": pad_count(len(self.state_ts), self.cap, self.closed_early),
                "padded_live": pad_count(live_real, self.cap, self.closed_early),
                "auto_bounces": self.auto_bounces, "closed_early": self.closed_early,
                "cap": self.cap}

    # ---- one look -----------------------------------------------------------------------------

    def on_quiet_tick(self, pipe) -> None:
        elog = pipe.ctx.elog
        try:
            self._tick(pipe, elog)
        except Exception as e:  # noqa: BLE001 — the shadow must never cost the decide loop a tick
            elog("error", where="state_shadow", err=repr(e)[:200])

    def _tick(self, pipe, elog) -> None:
        monitor = pipe.ctx.monitor
        now = self.clock()
        diag = getattr(monitor, "watch_diag", None)
        if diag is not None:
            self._diag, lits = diag()
            self._lits = (self._lits + list(lits))[-8:]
        self._observe(pipe, now, elog)
        still = monitor.pop_still()
        if still is None or not self.state_ref:
            return
        t0 = time.time()
        recheck = bool(still.get("recheck"))
        if still.get("cut"):
            self.counts["cuts"] += 1
        from trainer.monitor import board_change_per_cam
        # a recheck diffs ONE frame per camera first (3 decodes, no median); only a change goes on
        # to the full median. every NONE look cost ~112 ms on the Pi 5.
        frames = monitor.still_frames(still, single=recheck)
        if not frames:
            return
        state_cams = board_change_per_cam(frames, self.state_ref)
        diff_state = _max(state_cams)
        diff_looked = None if self.looked is None else _max(board_change_per_cam(frames, self.looked))
        if recheck and assess(diff_state, diff_looked, 1, self.cfg) != NONE:
            frames = monitor.still_frames(still)
            if not frames:
                return
            state_cams = board_change_per_cam(frames, self.state_ref)
            diff_state = _max(state_cams)
            diff_looked = None if self.looked is None else _max(board_change_per_cam(frames, self.looked))
        # the two NONE answers first, from the cheap diffs alone: the shape fit is for real changes
        if assess(diff_state, diff_looked, 1, self.cfg) == NONE:
            self.counts["none"] += 1
            self.look_ms.append(round((time.time() - t0) * 1000.0, 1))
            return
        geom = self._geometry(pipe)
        conf = self.shape_fn(frames, self.state_ref, geom=geom)
        n_shape = sum(1 for v in conf.values() if v > self.shape_conf)
        # the guided answer on EVERY look, adopts included, whichever gates: the audit counts what
        # it would have recovered and what lighting it would have sent to the gate
        tg = time.time()
        conf_g = self.guided_shape_fn(frames, self.state_ref, geom=geom, shape_conf=self.shape_conf,
                                      min_shape_cams=self.cfg.min_shape_cams)
        guided_ms = round((time.time() - tg) * 1000.0, 1)
        n_guided = sum(1 for v in conf_g.values() if v > self.shape_conf)
        n_gate = n_guided if self.shape_mode == "guided" else n_shape
        action = assess(diff_state, diff_looked, n_gate, self.cfg)
        row = dict(waited=still.get("waited"), cut=bool(still.get("cut")), recheck=recheck, diff_state=diff_state, diff_looked=diff_looked,
                   state_cams=state_cams, shape=conf, shape_cams=n_shape, shape_guided=conf_g,
                   shape_guided_cams=n_guided, shape_guided_ms=guided_ms, shape_mode=self.shape_mode,
                   state_darts=self.darts, live_darts=self._live_darts)
        if action == ADOPT:
            self.look_ms.append(round((time.time() - t0) * 1000.0, 1))
            self.counts["adopts"] += 1
            self.state_ref, self.looked = frames, None
            elog("state_look", action="adopt", look_ms=round((time.time() - t0) * 1000.0, 1), **row)
            return
        self.counts["looks"] += 1
        verdict, numbers = self._gate(pipe, frames, self.state_ref)
        ms = round((time.time() - t0) * 1000.0, 1)
        self.look_ms.append(ms)                       # the gate included (0.11.59 timed it out)
        final, reason = throw_allowed(verdict, n_gate, self.cfg)
        self.looked = frames
        if reason is not None:
            self.counts["no_shape"] += 1
        if final == THROW:
            self.darts += 1
            self.state_ts.append(float(still.get("at") or now))   # when the board was seen, not popped
            self.state_ref, self.looked = frames, None
        elif final == TAKEOUT:
            self.counts["takeouts"] += 1
            self.darts = 0
            self.state_ref, self.looked = frames, None
        elog("state_look", action="look", verdict=verdict, final=final, reason=reason,
             look_ms=ms, **numbers, **row)

    @staticmethod
    def _geometry(pipe):
        """The live arbiter's calibration (Hc, Ud, phi), or None (no calibration / no arbiter)."""
        try:
            return pipe.geom_arbiter._geometry_fn()
        except Exception:  # noqa: BLE001 — no geometry: the plain shape check
            return None

    def _gate(self, pipe, frames, ref: dict):
        """gate.classify on the shadow's own state: the same four numbers and kwargs as the live
        decide._read_board, with the shadow's accepted picture (`ref`, never None: the caller
        returns before a look when there is none) and dart count in place of the live ones. The
        empty anchor is the live one (read only)."""
        from trainer.gate import FPS_FLOOR, aggregate, classify
        from trainer.monitor import board_change_per_cam
        st = pipe.st
        anchor = st.empty_anchor if st.empty_anchor else st.ref_frames
        fps = pipe.ctx.monitor.fps()
        inc_cams = board_change_per_cam(frames, ref)
        empty_cams = board_change_per_cam(frames, anchor) if anchor else {}
        before_cams = board_change_per_cam(ref, anchor) if anchor else {}
        inc = aggregate(inc_cams, fps, FPS_FLOOR, "max")
        empty_change = aggregate(empty_cams, fps, FPS_FLOOR, "max") if anchor else None
        content_before = aggregate(before_cams, fps, FPS_FLOOR, "sum") if anchor else None
        content_after = aggregate(empty_cams, fps, FPS_FLOOR, "sum") if anchor else None
        cap = pipe.frozen_visit_cap()
        verdict = classify(inc, empty_change, content_before, content_after, fps,
                           throw_in_visit=self.darts, visit_full=self.darts >= cap,
                           floor=FPS_FLOOR, empty_thresh=params._EMPTY_THRESH,
                           throw_thresh=params._THROW_THRESH, pull_ratio=params._PULL_RATIO,
                           dispute_min_inc=params._DISPUTE_MIN_INC,
                           dispute_min_content_frac=params._DISPUTE_MIN_CONTENT_FRAC)
        return verdict, dict(inc=inc, empty_change=empty_change, content_before=content_before,
                             content_after=content_after)
