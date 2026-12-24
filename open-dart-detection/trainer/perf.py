"""Opt-in per-stage timing for the hot paths. `DT_PERF=1` to enable; dormant otherwise.

WHY: a measurement closed "field fps is low" as **not a bug** — 29.9/30.0 idle,
~21.6 under motion, ~15 at a throw, and full recovery between darts (flat across every
gap-since-previous-throw bucket). The open question is attribution, below.

What it did NOT answer is attribution: of the ~8fps that motion costs, how much is the morphology
and how much is the **composite warp**? That warp (fix B, 0.3.92) shipped AFTER the 29.9 bench
baseline was measured and today it only feeds a *logged* signal — it does not drive detection. If
it turns out to eat a third of the frame budget for telemetry, that is a cheap win waiting to be
taken. On a passive-cooled Pi 5 running three cameras plus ONNX, performant code still matters
even when nothing is broken.

DESIGN NOTES
- `ON` is read ONCE at import. Flipping the env var mid-process does nothing — an admin
  edits `/etc/ocd-core/config.env` and restarts, which is the intended (and only) workflow.
- OFF costs one module-global bool check per stage entry (~360/s across three cameras ≈ 0.02% of
  one core). The measurement must never be the thing that changes what it measures.
- Samples live in bounded deques: a reader thread runs for hours at 30fps.
- Lock-guarded because the three camera reader threads record concurrently.
"""
from __future__ import annotations

import os
import threading
from collections import defaultdict, deque
from contextlib import contextmanager
from time import perf_counter

from trainer.params import env_flag


def lower_thread_priority() -> None:
    """Drop THIS thread to the lowest CPU priority (Linux per-thread nice 19), so background
    encode / upload / telemetry never steals cycles from the detection path. Best-effort: a
    platform without per-thread nice just keeps the default."""
    try:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 19)
    except Exception:
        pass

ON: bool = env_flag("DT_PERF")
MAX_SAMPLES: int = 2000          # per stage; ~66s of one 30fps camera stage

_lock = threading.Lock()
_samples: dict = defaultdict(lambda: deque(maxlen=MAX_SAMPLES))

# --- CLIENT-SIDE, behind the same switch -------------------------------------------------------
# Server stages answer "where do the milliseconds go on the Pi". They cannot see the tablet, which
# is where the jank actually lives (the SM-T510 measurements in trainer/ui/index.html). Two client
# sources feed the same report:
#   drags — the rAF meter that already ran on every crosshair drag but was only ever read by a
#           human squinting at the gear pane, and never attributed to WHICH pan driver was active.
#   obs   — PerformanceObserver: longtask (main-thread blocks >50ms, WITH attribution) and INP
#           (tap->pixel latency). pan.ts says it plainly: if janks are ~0 and it still FEELS laggy,
#           rendering is innocent and the hunt moves to input latency. This is that hunt.
# Both keys are whitelisted: _samples is a defaultdict and these values arrive from a browser, so
# an unbounded key would be a memory leak driven by client input.
PAN_MODES = ("tap", "crosshair", "glide")
# "span" is OURS: a named block timed by lib/perf.ts timed(). The browser's longtask
# attribution only names the container frame, so every real long task reports "unknown".
OBS_KINDS = ("longtask", "inp", "layout-shift", "span")
MAX_DRAGS = 200
MAX_OBS = 500

MAX_TRACES = 12
MARK_NAMES = {1: "applyPan", 2: "xhairTick", 3: "bumpZoom", 4: "bedChange", 5: "poll",
              6: "idleCommit", 7: "fastBoard(on)", 8: "commitPan", 9: "fastBoard(off)",
              10: "xhairSync"}

_drags: dict = defaultdict(lambda: deque(maxlen=MAX_DRAGS))
_obs: dict = defaultdict(lambda: deque(maxlen=MAX_OBS))
_traces: deque = deque(maxlen=MAX_TRACES)


def record_trace(mode: str, dur_ms: float, frames: list, marks: list, longtasks: list) -> None:
    """One gesture, frame by frame, finger-down to finger-up.

    Aggregates said p50 lag 7ms / p95 43ms — fine typically, bad in the tail — and could not say
    WHERE in the gesture the tail lands or what ran beside it. They also could not see the gesture's
    SETUP and TEARDOWN at all: fastBoard(on) ran before the meter started and commitPan /
    fastBoard(off) / the crosshair page-sync ran after it stopped, so a drag that stalls on
    touch-down and on release reported clean. This covers the whole gesture.

    Payload is flat number arrays from the browser; validated for length and type here because an
    unbounded client-supplied list is a memory leak with extra steps.
    """
    if not ON or mode not in PAN_MODES:
        return
    try:
        f = [float(x) for x in frames[:3600]]
        m = [float(x) for x in marks[:6000]]
        lt = [float(x) for x in longtasks[:200]]
    except (TypeError, ValueError):
        return
    with _lock:
        _traces.append({"mode": mode, "dur_ms": float(dur_ms),
                        "frames": f[:len(f) - len(f) % 3],
                        "marks": m[:len(m) - len(m) % 3],
                        "longtasks": lt[:len(lt) - len(lt) % 2]})


def record_drag(mode: str, frames: int, jank: int, worst_ms: float,
                lag_p50: float = 0.0, lag_p95: float = 0.0, lag_worst: float = 0.0,
                beds: int = 0, polls: int = 0, idles: int = 0) -> None:
    """One completed crosshair drag, tagged with the pan driver that was active.

    `lag_*` is TOUCH-TO-PAINT (pointermove -> the frame that shows it). Frame cadence and lag are
    different failures: a drag can hold a perfect 0 jank while trailing the finger, which is
    exactly what 'smooth but horrible' means. A spike measured this technique in
    isolation on the same tablet at **3 ms p50** — so a large number here localises the cost to
    the app AROUND the pan, not to the pan itself.

    `beds/polls/idles` are the mid-drag attribution counters the meter already computed and then
    threw away into a corner badge. `polls` > 0 means a network response re-rendered mid-gesture;
    `idles` > 0 is flagged in crosshair.ts as "a real bug" and has never been measured on a board.
    """
    if not ON or mode not in PAN_MODES:
        return
    with _lock:
        _drags[mode].append({
            "frames": int(frames), "jank": int(jank), "worst_ms": float(worst_ms),
            "lag_p50": float(lag_p50), "lag_p95": float(lag_p95), "lag_worst": float(lag_worst),
            "beds": int(beds), "polls": int(polls), "idles": int(idles)})


def record_obs(kind: str, ms: float, name: str = "") -> None:
    """One PerformanceObserver entry. `name` is the attribution and is the whole point."""
    if not ON or kind not in OBS_KINDS:
        return
    with _lock:
        _obs[kind].append((float(ms), str(name)[:60]))


def tick(name: str, dt: float) -> None:
    """Record one duration (seconds) for `name`. No-op when disabled."""
    if not ON:
        return
    with _lock:
        _samples[name].append(dt)


@contextmanager
def stage(name: str):
    """Time a block. `with perf.stage('warp.cam0'): ...`

    finally-based, so a stage that raises is still recorded — an exception in the hot path is
    exactly when you want the timing.
    """
    if not ON:
        yield
        return
    t0 = perf_counter()
    try:
        yield
    finally:
        tick(name, perf_counter() - t0)


def _pct(sorted_vals: list, q: float) -> float:
    if not sorted_vals:
        return 0.0
    i = min(len(sorted_vals) - 1, int(q * len(sorted_vals)))
    return sorted_vals[i]


def report() -> dict:
    """Per stage: n, p50/p95 in ms, total ms, and share of all measured time.

    `enabled` is explicit so an empty report can never be misread as "everything is fast" when
    the truth is "nobody turned it on".
    """
    with _lock:
        snap = {k: list(v) for k, v in _samples.items()}
        dsnap = {k: list(v) for k, v in _drags.items()}
        osnap = {k: list(v) for k, v in _obs.items()}
        tsnap = list(_traces)
    grand = sum(sum(v) for v in snap.values()) or 1.0
    stages = {}
    for name, vals in snap.items():
        if not vals:
            continue
        sv = sorted(vals)
        total = sum(vals)
        stages[name] = {
            "n": len(vals),
            "p50_ms": round(_pct(sv, 0.50) * 1000.0, 3),
            "p95_ms": round(_pct(sv, 0.95) * 1000.0, 3),
            "total_ms": round(total * 1000.0, 3),
            "share_pct": round(total / grand * 100.0, 1),
        }
    drags = {}
    for mode, rows in dsnap.items():
        if not rows:
            continue
        frames = sum(r["frames"] for r in rows)
        jank = sum(r["jank"] for r in rows)
        lagged = [r for r in rows if r["lag_p50"] > 0]
        drags[mode] = {
            "n": len(rows), "frames": frames, "jank": jank,
            # the number that decides whether a weak tablet feels smooth
            "jank_pct": round(jank / frames * 100.0, 1) if frames else 0.0,
            "worst_ms": round(max(r["worst_ms"] for r in rows), 1),
            "median_worst_ms": round(_pct(sorted(r["worst_ms"] for r in rows), 0.50), 1),
            # touch-to-paint — compare against the 3 ms the isolated spike measured
            "lag_p50_ms": round(_pct(sorted(r["lag_p50"] for r in lagged), 0.50), 1) if lagged else None,
            "lag_p95_ms": round(max(r["lag_p95"] for r in lagged), 1) if lagged else None,
            "lag_worst_ms": round(max(r["lag_worst"] for r in lagged), 1) if lagged else None,
            # what ran mid-drag; polls>0 = a network response re-rendered during the gesture
            "polls": sum(r["polls"] for r in rows),
            "beds": sum(r["beds"] for r in rows),
            "idles": sum(r["idles"] for r in rows),
        }
    client = {}
    for kind, rows in osnap.items():
        if not rows:
            continue
        sv = sorted(r[0] for r in rows)
        worst = sorted(rows, key=lambda r: -r[0])[:5]
        client[kind] = {
            "n": len(rows),
            "p50_ms": round(_pct(sv, 0.50), 1),
            "p95_ms": round(_pct(sv, 0.95), 1),
            "worst_ms": round(sv[-1], 1),
            # attribution: WHICH work blocked the main thread, which the rAF meter cannot say
            "top": [{"ms": round(m, 1), "name": n} for m, n in worst],
        }
    return {"enabled": ON, "max_samples": MAX_SAMPLES,
            "stages": dict(sorted(stages.items(), key=lambda kv: -kv[1]["total_ms"])),
            "drags": drags, "client": client, "traces": tsnap,
            "mark_names": MARK_NAMES}


def reset() -> None:
    with _lock:
        _samples.clear()
        _drags.clear()          # client samples too, or a "reset" lies about the next stint
        _traces.clear()
        _obs.clear()
