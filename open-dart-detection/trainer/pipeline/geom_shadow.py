"""Geometry shadow (DT_GEOM_SHADOW).

With the flag on, every live auto proposal is followed by ONE job on a low-priority daemon worker:
run the classical huber tip estimator on the same frames, and log the pair as a `geom_shadow` row
beside the live answer. Nothing here can change a score — the decide path calls `submit()` and
returns; the worker only writes to the event log and to the in-memory counters on /status.

Depth-1 queue: a job arriving while one is QUEUED replaces it and counts as `dropped`; a throw that
gets no shadow is a counted non-event, never a stall. Geometry (Hc, Ud, phi) is read from the throw
source when the worker TAKES the job, so a /calibrate + reload() lands on the next throw and can
never mix two calibrations inside one estimate. The source itself is resolved per job too: `geometry_fn`
returns the LIVE throw source's (Hc, Ud, phi) or None — an OTA model swap (context.maybe_swap_model replaces
st.throw_source) or a manual-mode start is followed by the shadow on the very next throw, and a job taken
while no geometry exists is a counted non-event (`no_geometry`), never a process-lifetime disable. Frames
are read, never written: they are the hold's evidence and the next throw's reference.

The elog rows ship to central and clear, which is why the counters live here (same discipline as
/status.speculate).
"""
from __future__ import annotations

import threading
import time
import weakref
from collections import deque
from typing import Any, Callable

import numpy as np

from calibration.board_model import bed_identity

# The estimator is imported LAZILY, at job time, never at module import: trainer.pipeline imports this
# module unconditionally, and a slim board (the two-board CI harness ships model/__init__ + constants
# only; a rig could too) must still start with the flag off. Tests patch this module attribute; None
# means "resolve model.geometry_tip.estimate_tip when the first job runs".
estimate_tip = None

FITTER = "huber"
TIGHT_MM = 5.0
STATS_KEYS = ("enabled", "n", "answered", "same_bed", "diff_bed", "one_none", "dropped", "no_geometry",
              "ms_p50", "ms_max", "worst_dist_mm")


def _resolve_estimator():
    """The module-level patch seam first, else the real estimator — imported here, not at module load, so
    a board without the model package fails one shadow job (an error row) instead of failing to boot."""
    if estimate_tip is not None:
        return estimate_tip
    from model.geometry_tip import estimate_tip as _real
    return _real


def _notify_all(lock) -> None:
    with lock:
        lock.notify_all()


def _worker_loop(owner_ref, lock) -> None:
    """Module-level so the thread references the owner only through `owner_ref`; every strong
    reference taken below is dropped before the next wait."""
    owner = owner_ref()
    if owner is None:
        return
    nice = owner._nice
    del owner
    if nice is not None:
        nice()
    else:
        from trainer.perf import lower_thread_priority
        lower_thread_priority()
    while True:
        with lock:
            while True:
                owner = owner_ref()
                if owner is None:
                    return                            # collected: nothing left to shadow for
                job = owner._take()
                if job is not None:
                    break
                del owner
                lock.wait(timeout=5.0)                # the finalizer notifies; the timeout is a backstop
        owner._do(job)
        del owner, job


def _pt(xy) -> dict | None:
    if xy is None:
        return None
    xy = np.asarray(xy, float).reshape(-1)
    if not np.isfinite(xy).all():
        return None
    return {"x": float(xy[0]), "y": float(xy[1])}


def shadow_row(est, model_mm: dict | None, phi: float, held_idx: int | None, ms: float,
               bed_fn: Callable = bed_identity, blob: str | None = None) -> dict:
    """The row. `est` is a model.geometry_tip.GeomEstimate (tip_mm in the frame the homographies
    are in — rig mm when phi != 0); `model_mm` is the live proposal, already board mm. A two-line
    estimate carries spread_mm == 0.0 — a real number, kept; only n_lines == 3 can make it answered.
    With more than three cameras two of the tight lines may be one line seen from both sides, so there
    only the estimator's own verdict counts."""
    tip = est.tip_mm
    if tip is not None and phi:
        from model.infer import to_board_mm
        tip = to_board_mm(np.asarray(tip, float), phi)
    geom = _pt(tip)
    model = _pt([model_mm["x"], model_mm["y"]]) if isinstance(model_mm, dict) else None
    spread = None if est.spread_mm is None else float(est.spread_mm)
    answered = (bool(est.answered) if len(est.cams) > 3 else
                bool(est.n_lines == 3 and spread is not None and spread < TIGHT_MM))
    dist = same = None
    if geom is not None and model is not None:
        dist = round(float(np.hypot(geom["x"] - model["x"], geom["y"] - model["y"])), 2)
        same = bool(bed_fn(geom["x"], geom["y"]) == bed_fn(model["x"], model["y"]))
    return {"held_idx": None if held_idx is None else int(held_idx), "fitter": FITTER, "n_lines": int(est.n_lines),
            "spread_mm": None if spread is None else round(spread, 2),
            "conf": [round(float(c.conf), 4) for c in est.cams],
            "answered": answered, "geom_mm": geom, "model_mm": model, "dist_mm": dist,
            "same_bed": same, "ms": round(float(ms), 1),
            **({"blob": blob} if blob else {})}       # which diff patches were fitted (DT_GEOM_BLOB, 0.9.159+)


class GeomShadow:
    def __init__(self, level: int, elog: Callable, geometry_fn: Callable,
                 estimate_fn: Callable | None = None, nice_fn: Callable | None = None, blob: str = "largest"):
        self._elog = elog
        self._blob = blob                   # DT_GEOM_BLOB, the same patches the arbiter fits (0.9.158)
        self._geometry_fn = geometry_fn
        self._estimate_fn = estimate_fn
        self._nice = nice_fn
        self._lock = threading.Condition()
        self._pending = None                     # the ONE queued job, or None
        self._busy = False
        self._ms = deque(maxlen=500)
        self._thread: threading.Thread | None = None
        self.stats: dict[str, Any] = {k: (False if k == "enabled" else 0) for k in STATS_KEYS}
        for k in ("ms_p50", "ms_max", "worst_dist_mm"):
            self.stats[k] = None
        self.enabled = False
        if int(level or 0) < 1:
            return
        if geometry_fn is None:
            # A manual/test throw source has no homographies to shadow with. Say so where the
            # player looks instead of raising on every /poll.
            self.stats["disabled_reason"] = "throw source exposes no geometry (geometry_for_shadow)"
            return
        self.enabled = True
        self.stats["enabled"] = True
        # The worker holds its owner WEAKLY: a bound-method target would pin this object, hence the
        # pipeline's elog closure, hence the whole pipeline (sqlite handles, session files) for the
        # thread's lifetime. In the test suite that is one never-collected pipeline per test — CI
        # died at its 1024-fd limit the first time the flag defaulted on (0.9.107). The finalizer
        # wakes the waiter so the thread exits as soon as the owner is collected.
        self._thread = threading.Thread(target=_worker_loop, args=(weakref.ref(self), self._lock),
                                        daemon=True, name="geom-shadow")
        self._thread.start()
        weakref.finalize(self, _notify_all, self._lock)

    # -- decide-path side -------------------------------------------------------------------
    def submit(self, frames: dict, prev_frames: dict | None, model_mm: dict | None, held_idx: int) -> bool:
        """Enqueue and return. Never blocks, never raises into the caller. A throw that cannot be
        shadowed (no reference yet — cold start) is a COUNTED non-event: dropped += 1."""
        if not self.enabled:
            return False
        if prev_frames is None:
            self.stats["dropped"] += 1
            return False
        with self._lock:
            if self._pending is not None:
                self.stats["dropped"] += 1
            self._pending = (frames, prev_frames, model_mm, None if held_idx is None else int(held_idx))
            self._lock.notify()
        return True

    def drain(self, timeout: float = 2.0) -> bool:
        """Test helper: True once nothing is queued or running (or False on timeout)."""
        end = time.time() + timeout
        with self._lock:
            while self._pending is not None or self._busy:
                left = end - time.time()
                if left <= 0:
                    return False
                self._lock.wait(left)
        return True

    # -- worker side ------------------------------------------------------------------------
    def _take(self):
        """Under the lock: the queued job, or None when nothing is pending."""
        if self._pending is None:
            return None
        job, self._pending = self._pending, None
        self._busy = True
        self.stats["n"] += 1                          # counted at TAKE: a raise anywhere below still counts
        return job

    def _do(self, job):
        try:
            self._run_one(job)
        except Exception as e:  # noqa: BLE001 — the decide result is long returned; log and go on
            try:
                self._elog("error", where="geom_shadow", err="%s: %s" % (type(e).__name__, e))
            except Exception:
                pass
        finally:
            with self._lock:
                self._busy = False
                self._lock.notify_all()

    def _run_one(self, job):
        frames, prev_frames, model_mm, held_idx = job
        geom = self._geometry_fn()                            # the LIVE source, snapshot at take time
        if geom is None:
            self.stats["no_geometry"] += 1                    # counted non-event: no source to shadow with yet
            return
        Hc, Ud, phi = geom
        est_fn = self._estimate_fn or _resolve_estimator()
        t0 = time.perf_counter()
        est = est_fn(frames, prev_frames, Hc, Ud, cams=tuple(sorted(Hc)), fitter=FITTER, blob=self._blob)
        ms = (time.perf_counter() - t0) * 1000.0
        row = shadow_row(est, model_mm, phi, held_idx, ms, blob=self._blob)
        self._ms.append(ms)
        self.stats["ms_p50"] = round(float(np.median(self._ms)), 1)
        self.stats["ms_max"] = round(float(max(self._ms)), 1)
        if row["answered"]:
            self.stats["answered"] += 1
            if row["geom_mm"] is not None and row["model_mm"] is not None:
                self.stats["same_bed" if row["same_bed"] else "diff_bed"] += 1
            elif (row["geom_mm"] is None) != (row["model_mm"] is None):
                self.stats["one_none"] += 1
        if row["dist_mm"] is not None:
            w = self.stats["worst_dist_mm"]
            self.stats["worst_dist_mm"] = row["dist_mm"] if w is None else max(w, row["dist_mm"])
        self._elog("geom_shadow", **row)
