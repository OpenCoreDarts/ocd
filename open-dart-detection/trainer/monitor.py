"""High-throughput camera monitor — the motion/event front-end of the detection pipeline.

One reader thread PER camera, each running as fast as the camera delivers (no artificial cap).
EVERY camera measures its own frame-to-frame motion at a FIXED cadence (so thresholds don't depend on
capture fps) and publishes a timestamped latest-value slot. A dedicated FSM thread ticks at
`motion_period` (same as motion_hz, default 20 Hz), triggers on the MAX across fresh cameras, and
owns settle / near-miss / emit. No camera is privileged — putting the FSM inside cam0's reader
collapsed that camera under load and bound system detection rate to its fps.


The V4L2 queue depth is 2, and that is load-bearing: BUFFERSIZE=1 — which this file used to set, on
the theory that one buffer keeps frames fresh — starves the driver and silently costs 37% of the
frame rate (19.0 fps vs 29.9, measured). See start().

Motion signal = COUNT of changed pixels (per-pixel |Δ| > pixel_delta) on a downscaled
frame, NOT the whole-frame mean — a dart is a small localized cluster that the mean
drowns under global noise, but a changed-pixel count makes it stand out. When the count
spikes (dart in flight / landing) then settles, it exposes a throw event with denoised
3-camera frames. Per-throw peak is logged to help tune the threshold.

Reusable beyond the trainer: the real-time detector consumes the same events.

DT_RAW_CAPTURE (default ON since 0.11.16; previously opt-in on a development board): raw MJPEG
passthrough, DT_RAW_CAPTURE=0 turns it off. The 30fps loop stops decoding entirely —
decode was ~90% of the trainer's continuous CPU (rig-measured 45% -> ~12% of a core) — buffers
hold the camera's own JPEG bytes, the motion path decodes a 1/4-scale gray at its 20Hz cadence,
and full BGR is produced on demand (events, calibration, latest). Probed per camera at open;
any backend that won't do it degrades to decoded mode, never to a dead camera.
"""
from __future__ import annotations

from typing import Any
import statistics
import threading
import time
from collections import deque
from dataclasses import replace

import cv2
import numpy as np

from trainer import burst_ledger
from trainer.capture import median_burst
from trainer import perf
from trainer.params import env_flag, env_num
# Pure FSM (no owner camera). Re-export NEAR_MISS_FRAC / pick_trigger for existing importers.
from trainer.motion_fsm import (  # noqa: F401
    NEAR_MISS_FRAC,
    pick_trigger,
    settled_for,
    tick as fsm_tick,
    FsmConfig,
    FsmState,
    DEFAULT_SETTLE_LOW_S,
    DEFAULT_MIN_POST_LAND_FRAMES,
    DEFAULT_STALE_AFTER_S,
)

# A visit is 3 darts; 8 covers a pathological burst without letting a dead client accumulate
# minutes of stale frame sets in RAM on the Pi.
_EVENT_QUEUE_DEPTH = 8

_BC_KERNEL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))


def looks_like_jpeg(f) -> bool:
    """Is this an undecoded MJPEG buffer (CONVERT_RGB=0 capture) rather than a decoded BGR frame?
    V4L2 hands raw frames back as a flat uint8 array; a decoded frame is always 3-D. The SOI
    magic check keeps arbitrary garbage from being treated as an image at all."""
    if f is None or getattr(f, "ndim", 3) >= 3 or f.size < 4:
        return False
    head = f.ravel()[:2]
    return int(head[0]) == 0xFF and int(head[1]) == 0xD8

def to_bgr(f):
    """Decoded view of a buffered frame: BGR passes through, raw MJPEG decodes on demand,
    None for an undecodable (corrupt) raw frame — callers must skip those. This is the one
    seam that lets buffers hold EITHER representation, so a raw-capture rig and a
    decoded-fallback rig (and every existing test, which injects BGR directly) share all the
    consumer code below."""
    if f is None:
        return None
    if getattr(f, "ndim", 0) == 3:
        return f
    return cv2.imdecode(f, cv2.IMREAD_COLOR)


# On one board, cam1 parked at ~20 fps while peers
# held 30. The original 0.6/45s cut (18 fps for 45s) called that ok, and a 16↔23 flap
# kept resetting the timer. Enter at 0.85 of peers (~25.5 fps); leave only at 0.90
# (~27 fps) so a 26 fps bounce does not clear. Persist = one watchdog tick.
HALFRATE_FRAC = 0.85
HALFRATE_RECOVER_FRAC = 0.90
HALFRATE_PERSIST_S = 10.0
HALFRATE_FLOOR = 20.0

# Camera standby: a wake is ready when every camera has
# delivered >= WAKE_READY_FPS over its first full 1 s window AND WAKE_SETTLE_S has passed since it
# opened (auto exposure) — both at once. While waking a camera below that rate WAKE_LATCH_S after
# opening is re-opened at once (the watchdog would wait 10 s); WAKE_TIMEOUT_S or WAKE_MAX_REOPENS
# ends the wake as "failed".
WAKE_READY_FPS = 25.0
WAKE_LATCH_S = 2.0
WAKE_TICK_S = 0.5


def detect_halfrate(fps: dict, low_since: dict, now: float,
                    frac: float = HALFRATE_FRAC, persist_s: float = HALFRATE_PERSIST_S,
                    floor: float = HALFRATE_FLOOR, recover_frac: float = HALFRATE_RECOVER_FRAC):
    """Flag a camera delivering well under its peers — the OV9732 USB-isoc latch
    (docs/PERFORMANCE_PI.md) and the slower 20 fps "parked" state that the original
    half-rate cut missed. A trainer restart clears it; this just NOTICES it. Pure, so it
    is testable without cameras or threads.

    A camera is "low" only when the median of the OTHER cameras is at least `floor` — so we never
    react when everything is slow (a global problem: CPU, a stalled queue), only to one camera
    falling behind healthy peers — and this one is under `frac` of that median. `low_since[c]` is the
    wall-clock it went low (None = healthy); it is called **stuck** only once it has HELD low for
    `persist_s`. Once low, only `recover_frac` of peers (not the enter-cut) clears the timer, so a
    26 fps bounce through a 25.5 fps line does not reset. Mutates `low_since` and returns
    (low_since, stuck, health).

    Observe-only: when EVERY camera sits under `floor` for `persist_s`, `health["_global"]` is
    `"low_global"`. Those cameras are never added to `stuck` — stuck drives re-open, which is not
    justified for a global stall."""
    cams = sorted(c for c in fps if c != "_global")
    stuck, health = [], {}
    for c in cams:
        others = sorted(fps.get(o, 0.0) for o in cams if o != c)
        ref = others[len(others) // 2] if others else 0.0        # median of the other cameras
        rate = fps.get(c, 0.0)
        already_low = low_since.get(c) is not None
        if ref < floor:
            low_since[c] = None
            health[c] = "ok"
        elif already_low and rate >= recover_frac * ref:
            low_since[c] = None                                  # real recovery: back at peer rate
            health[c] = "ok"
        elif already_low or rate < frac * ref:
            if not already_low:                                   # None (not 0.0) is "healthy": a
                low_since[c] = now                                # legitimate timestamp can be 0.0
            if now - low_since[c] >= persist_s:
                stuck.append(c)
                health[c] = "half_rate"
            else:
                health[c] = "low"
        else:
            low_since[c] = None
            health[c] = "ok"
    all_slow = bool(cams) and all(fps.get(c, 0.0) < floor for c in cams)
    if all_slow:
        if low_since.get("_global") is None:
            low_since["_global"] = now
        health["_global"] = "low_global" if now - low_since["_global"] >= persist_s else "ok"
    else:
        low_since["_global"] = None
        health["_global"] = "ok"
    return low_since, stuck, health


def plan_reopens(stuck, cam_reopens, quiet: bool, enabled: bool, max_reopens: int = 3):
    """Which stuck cameras to re-open now. Pure, so the decision is testable without cameras.

    Re-opening a camera releases and re-acquires its V4L2 device, which re-negotiates the USB isoc
    config — the same thing a process restart does to clear the half-rate latch, but for ONE camera
    and without killing the game. Two hard gates:
      * `quiet` — never re-open while the board is active; a re-open drops ~1-2s of frames, which
        mid-throw would lose the throw. Only in the gaps between visits.
      * `max_reopens` — if re-opening did not clear it after a few tries, stop and let it be
        surfaced as a restart candidate, rather than thrashing a camera that will not come back.
    Empty list when disabled or not quiet."""
    if not (enabled and quiet):
        return []
    return [c for c in stuck if cam_reopens.get(c, 0) < max_reopens]


def cam_reopen_enabled(env=None) -> bool:
    """Whether the watchdog may re-open a stuck camera. Default ON; DT_CAM_REOPEN=0 kills it."""
    return env_flag("DT_CAM_REOPEN", True, env)


def _median_of(cam, frames, older=()):
    """Decode a camera's burst and take its median — THE one place a stored picture is made from
    frames. With the test-kit capture on (DT_BURST_KEEP, trainer.burst_ledger) the picture is noted
    with the frames it came from; that is a few references, no work on the settle path."""
    return _decode_median(cam, frames, older)[0]


def _decode_median(cam, frames, older=()):
    """_median_of plus the burst's NEWEST decoded frame (None when nothing decodes): the straddle
    check compares the two, on frames already decoded for the median."""
    decoded = [b for b in map(to_bgr, frames) if b is not None]
    if not decoded:
        return None, None
    img = median_burst(decoded)
    if burst_ledger.active():
        raw = len(decoded) == len(frames) and all(looks_like_jpeg(f) for f in frames)
        burst_ledger.note(img, cam, frames, older, raw)
    return img, decoded[-1]


def burst_straddle(medians: dict, newest: dict, min_px: int) -> dict:
    """The cameras whose burst straddled the landing: {cam: changed px} where the median and the
    newest frame differ by at least `min_px` (board_change_per_cam). A dart in the newest frame
    only loses the median's majority vote and is erased from the stored picture (one
    landing measured 289 / 124 / 412 px; settled bursts read 0 px, measured on 320 throws
    from three rigs). Empty when nothing straddled or the check is off (`min_px` <= 0)."""
    if min_px <= 0 or not medians or not newest:
        return {}
    both = {c: medians[c] for c in medians if newest.get(c) is not None}
    if not both:
        return {}
    change = board_change_per_cam(both, {c: newest[c] for c in both})
    return {c: n for c, n in change.items() if n >= min_px}


def board_change_per_cam(a: dict, b: dict, size=(320, 180), delta: int = 25) -> dict:
    """Changed-pixel count per camera between two frame sets (downscaled, noise-opened)."""
    out = {}
    for c in sorted(set(a) & set(b)):
        ga = cv2.cvtColor(cv2.resize(a[c], size), cv2.COLOR_BGR2GRAY)
        gb = cv2.cvtColor(cv2.resize(b[c], size), cv2.COLOR_BGR2GRAY)
        m = (cv2.absdiff(ga, gb) > delta).astype(np.uint8)
        out[c] = int(cv2.morphologyEx(m, cv2.MORPH_OPEN, _BC_KERNEL).sum())
    return out


def chroma_change_per_cam(a: dict, b: dict, size=(320, 180), delta: int = 25) -> dict:
    """Changed-pixel count per camera on the CHROMA channels only (LAB a/b), same
    downscale + threshold + noise-open as board_change_per_cam.

    The grayscale content count is blind to a chroma-only change: a rainbow-lit anchor
    compared under a different LED phase can hold luminance while the colour shifts,
    so a poisoned anchor can read as "empty" to the
    gray path. Observe-only companion — compute it ONLY at the low-cadence anchor
    recheck sites (takeout_recheck), never per-frame (rig CPU frugality rule)."""
    out = {}
    for c in sorted(set(a) & set(b)):
        la = cv2.cvtColor(cv2.resize(a[c], size), cv2.COLOR_BGR2LAB)
        lb = cv2.cvtColor(cv2.resize(b[c], size), cv2.COLOR_BGR2LAB)
        d = cv2.absdiff(la, lb)[:, :, 1:]              # drop L: chroma only
        m = (d.max(axis=2) > delta).astype(np.uint8)   # change in EITHER chroma channel
        out[c] = int(cv2.morphologyEx(m, cv2.MORPH_OPEN, _BC_KERNEL).sum())
    return out


def board_change(a: dict, b: dict, size=(320, 180), delta: int = 25) -> int:
    """Did the board change? The MAX over every camera present in BOTH frame sets.

    It used to read CAMERA 0 ONLY, and that lost darts. Repeated misses all around double 2: a dart
    there sits at the far outer edge, well away from cam0 and at a steep angle, so cam0 sees almost
    no change. `inc` came back 0, the throw was classified as a bounce-out and discarded, while cam1
    and cam2 could see it perfectly, which is exactly why pressing Detect now found it instantly and
    put it in about the right place.

    Three cameras exist so that a dart invisible to one is visible to another. Asking only one of
    them threw that away, and it failed in a REGION of the board rather than at random — which is why
    it looked like always double 2.

    MAX is the right reduction for both jobs this serves:
      new dart: it has landed if ANY camera can see it       -> max > _THROW_THRESH
      takeout: the board is clear only if EVERY camera agrees -> max ~ 0 < _EMPTY_THRESH
    """
    per = board_change_per_cam(a, b, size, delta)
    return max(per.values()) if per else 0


def board_content(frames: dict, empty: dict, size=(320, 180), delta: int = 25) -> int:
    """How much dart is ON the board: the SUM over cameras of changed pixels vs the empty-board
    reference. board_change is a MAX ('did ANYTHING change at all'); this AGGREGATES so a removed
    dart always lowers it — even when a different camera still sees a different dart. It is the
    measure is_pull() needs to tell an ADDED dart (content goes up = throw) from a REMOVED one
    (content goes down = pull)."""
    per = board_change_per_cam(frames, empty, size, delta)
    return sum(per.values())


def is_pull(prev: dict, cur: dict, empty: dict, ratio: float = 0.7,
            size=(320, 180), delta: int = 25) -> bool:
    """Did the board LOSE a dart between the last settled state `prev` and the current one `cur`?

    A throw ADDS a dart, so content-vs-empty goes UP; a pull or a hand reaching in REMOVES one, so it
    goes DOWN. The 'did a dart land?' gate uses board_change, which is ABSOLUTE — a removed dart
    changes as many pixels as an added one — so a PARTIAL pull (board not yet empty, so the takeout
    check misses it) reads exactly like a throw and gets scored as a phantom. This checks DIRECTION.

    Returns True only on a CLEAR drop (after < ratio * before). A real throw RAISES content, so it can
    never trip this — the guard can only ever turn a phantom throw into a takeout, never invent a dart.
    before == 0 (first dart of a visit, prev is the empty reference) is never a pull."""
    before = board_content(prev, empty, size, delta)
    after = board_content(cur, empty, size, delta)
    return before > 0 and after < before * ratio


def settled_now(low_frames: int, need: int) -> bool:
    """The motion engine's own 'board is settled' call: True once motion has been below the settle
    threshold for `need` consecutive samples (a frame-count hysteresis, frame-rate-adaptive), instead
    of a fixed wall-clock timer. See the fps table (133 ms @15fps, 67 ms @30fps for need=2)."""
    return low_frames >= max(1, need)


def motion_pixels(prev_gray, cur_gray, pixel_delta: int, kernel):
    """Frame-to-frame changed-pixel count between two grayscale motion frames (already resized).

    The same denoise the FSM has always used on cam0: per-pixel |Δ| over `pixel_delta`, then a
    morphological OPEN to drop scattered sensor noise and keep clusters. Extracted so EVERY camera
    can run it — the motion TRIGGER used to watch cam0 alone, and a dart in cam0's steep-angle blind
    arc (the lower-right / D2) never crossed the threshold, so the pipeline never woke. Returns
    (changed_px, mask); the mask feeds cam0's red debug view.
    """
    mask = (cv2.absdiff(cur_gray, prev_gray) > pixel_delta).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    return int(mask.sum()), mask


def _times(bundle) -> dict:
    """motion_at / landed_at of a dequeued throw, rounded to the millisecond; {} without one."""
    if not isinstance(bundle, dict):
        return {}
    out = {}
    for k in ("motion_at", "landed_at"):
        v = bundle.get(k)
        if isinstance(v, (int, float)):
            out[k] = round(float(v), 3)
    return out


class CameraMonitor:
    """Multi-camera reader + dedicated FSM thread that exposes settled throw events.

    Each camera gets its own reader thread (fresh frames) and publishes fixed-cadence changed-pixel
    motion; a separate FSM thread triggers on the MAX across *fresh* cameras and emits a denoised
    3-camera frame set per throw. No reader owns the FSM.
    """

    def __init__(self, devices: dict, motion_thresh: int = 40, pixel_delta: int = 25,
                 settle_s: float = 0.25, cooldown_s: float = 1.0, burst: int = 5,
                 motion_hz: float = 20.0, motion_size=(320, 180),
                 motion_sample_hz: float | None = None,
                 min_settled: int = 3, settle_max_s: float = 1.25,
                 driver: str = "maxcam", composite_thresh: int = 139,
                 composite_hz: float | None = None, composite_on: bool = True,
                 raw_capture: bool | None = None,
                 settle_low_s: float | None = None,
                 stale_after_s: float | None = None, kick=None, debug_dir: str | None = None,
                 shadow_states: bool = True):
        self.devices = devices
        # DT_NEARMISS_DUMP=1 (trainer.nearmiss_recorder): None unless asked for — then the camera
        # and motion loops also append to its ring, and near-misses / some darts are written out.
        self._nm = None
        if debug_dir:
            from trainer.nearmiss_recorder import NearMissRecorder
            self._nm = NearMissRecorder(debug_dir)
            print("[monitor] near-miss capture ON -> %s" % debug_dir, flush=True)
        # Optional threading.Semaphore released once per queued event (_emit) so the
        # decision worker wakes immediately instead of sleeping out its 400ms tick.
        self._kick = kick
        # Settle-path regression instrumentation (ship-gate for the 0.9.5 de-stall):
        # rolling timings + episode counters, surfaced via /status.settle and per-
        # decision elog rows (signals). The 0.445s invariant hid for weeks because
        # nothing aggregated these; v1's stuck-FSM takeout miss had no counter.
        self._settle_hist = deque(maxlen=32)      # (settled_s, emit_ms) per emit
        self._seg_ms_hist = deque(maxlen=32)
        self.fsm_counters = {"motion_starts": 0, "emits": 0, "stuck_episodes": 0, "cooldown_rearms": 0}
        self._moving_since = None
        # When the motion of the current throw began (the dart arriving), for the decision log's
        # landing -> visible timing ("detection lag ... after hitting the
        # number ring"). Taken into the throw's bundle at emit.
        self._motion_started_at = None
        self._stuck_flagged = False
        self._last_settled_s = None
        # Optional trainer event bus (EventBus, attached by __main__ after create_app).
        # The FSM thread publishes ADVISORY cues from here — motion_start at the
        # idle->moving transition, impact at emit — so LEDs react in realtime instead
        # of after the decision path. Advisory = cosmetic: no consumer may score off
        # them (docs/EVENTS_API.md); publish is fire-and-forget and never raises.
        self.bus = None
        # DT_TRACE_SETTLE: 1 = why the post-land gate waits (emit_wait), 2 = tick-level trace.
        # Read once here — it was re-read from os.environ up to 4x per 20Hz FSM tick.
        self._trace_settle = env_num("DT_TRACE_SETTLE", 0, int)
        self._trace_prev_tick = None            # last traced tick (DT_TRACE_SETTLE=2)
        self._prev_low_since = 0.0              # last tick's low_since (speculation kick edge)
        # Raw MJPEG passthrough (DT_RAW_CAPTURE, default on since 0.11.16): cap.read() returns the camera's
        # own JPEG bytes and NOTHING is decoded at 30fps — the motion path decodes a 1/4-scale
        # gray (1.6ms vs 5.4ms full, rig-measured) at its 20Hz cadence, and full BGR
        # is decoded only where a consumer actually needs it (events, calibration, /latest).
        # Decode was ~90% of the trainer's continuous CPU (45% of a core -> ~12% with this on).
        # Per-camera PROBED at open: _raw[c] is what actually runs, because CONVERT_RGB=0 is a
        # backend quirk — on this build it needs FORMAT=-1 first, and a build that ignores it
        # must degrade to today's decoded mode, never to a dead camera.
        if raw_capture is None:
            # Default ON since 0.11.16: four months on a development board, then on
            # field boards, and DT_FRAME_STORE=jpeg3 stores camera JPEGs ONLY where the buffers hold
            # them — without this a rig silently keeps the lossless picture.
            raw_capture = env_flag("DT_RAW_CAPTURE", True)
        self.raw_capture = bool(raw_capture)
        self._raw: dict = {c: False for c in devices}
        self.motion_thresh = motion_thresh      # changed-pixel count that counts as "motion"
        self.pixel_delta = pixel_delta          # per-pixel intensity change to count as changed
        self.settle_s = settle_s
        self.burst = burst
        # Frame-typed majority-vote safety for post-land median. NOT the same unit
        # as settle_low_s (hysteresis seconds). `min_settled` kept as the constructor name for
        # call-site compatibility; stored as min_post_land_frames.
        self.min_post_land_frames = int(min_settled)
        self.settle_max_s = settle_max_s
        self.cooldown_s = cooldown_s
        # DT_COOLDOWN_REARM: read the board at a cooldown's edge when the cooldown refused motion
        # over the trigger (motion_fsm). Read once, as cooldown_s.
        from trainer import params as _params
        self.cooldown_rearm = bool(_params.COOLDOWN_REARM)
        self.motion_period = 1.0 / motion_hz     # the DECIDER's clock (FSM tick; settle timing)
        # The NOTICERS' clock, deliberately separate. A reader computes motion only when
        # `now - m_last >= motion_sample_period`, and that gate ALIASES against frame arrival:
        # at 30fps a 1/20s gate can only fire every SECOND frame, so the shipped "20 Hz" is 15 Hz
        # effective and half of every camera's frames never enter the motion path — on a signal
        # that IS a brief impact transient. 0 => compute on every delivered frame (0.158 ms/frame,
        # rig-measured; ~8% of one core for 3 cams at 30fps).
        #  Default is None => exactly the 0.8.0 cadence. Sampling faster changes the magnitude of
        # each reading, so `motion_thresh` must be re-derived ON A BOARD before this becomes a
        # default — never flip it for every rig on arithmetic alone.
        self.motion_sample_period = (self.motion_period if motion_sample_hz is None
                                     else (0.0 if float(motion_sample_hz) <= 0
                                           else 1.0 / float(motion_sample_hz)))
        self.settle_low_s = (DEFAULT_SETTLE_LOW_S if settle_low_s is None
                             else float(settle_low_s))
        self.stale_after_s = (DEFAULT_STALE_AFTER_S if stale_after_s is None
                              else float(stale_after_s))
        self.motion_size = motion_size
        self._caps: dict = {}
        self._latest: dict = {c: None for c in devices}
        self._seq: dict = {c: 0 for c in devices}      # bumped per DELIVERED frame;
                                                       # lets a consumer tell new from repeat
        self._buf: dict = {c: deque(maxlen=burst) for c in devices}
        self._fps: dict = {c: 0.0 for c in devices}
        # --- half-rate camera watchdog (docs/PERFORMANCE_PI.md). Detects a camera latched at ~half
        # rate (publishes it in camera_health() -> /status) and, in V2, RE-OPENS just that camera to
        # clear the latch — never a process restart (that killed a game once), only between visits,
        # a bounded number of tries. Disable the acting half with DT_CAM_REOPEN=0 (detection stays).
        # Wall-clock of the last frame each camera actually delivered. The fps counter is computed
        # INSIDE the reader loop, so when a camera stops delivering (unplugged, or the driver hands
        # back a dead handle) cap.read() BLOCKS and the loop never runs again — leaving _fps frozen
        # at its last good value FOREVER. Verified by pulling cam2 live: it read a healthy 30.2 fps
        # for the whole two minutes it was physically unplugged, and the watchdog never fired.
        # So liveness has to be judged from outside the loop, by this timestamp.
        self._last_frame_ts: dict = {c: 0.0 for c in devices}
        self._cam_low_since: dict = {c: None for c in devices}    # wall-clock a cam went low (None=ok)
        self._cam_health: dict = {c: "ok" for c in devices}       # ok | low | half_rate; "_global" too
        self._cam_stuck_n: dict = {c: 0 for c in devices}         # times each cam has latched
        self._cam_reopens: dict = {c: 0 for c in devices}         # re-open attempts THIS latch (reset on ok)
        self._cam_gaveup: set = set()                             # logged "restart recommended" already
        self._reopen_req: dict = {c: threading.Event() for c in devices}   # watchdog -> reader signal
        self._last_motion_ts = 0.0                                # quiet gate (updated by FSM)
        self._halfrate_frac = env_num("DT_CAM_HALFRATE_FRAC", HALFRATE_FRAC)
        self._halfrate_recover_frac = env_num("DT_CAM_HALFRATE_RECOVER_FRAC", HALFRATE_RECOVER_FRAC)
        self._halfrate_persist_s = env_num("DT_CAM_HALFRATE_PERSIST_S", HALFRATE_PERSIST_S)
        self._watchdog_period = env_num("DT_CAM_WATCHDOG_S", 10.0)
        # Default ON: an off-by-default fixer protects nobody. DT_CAM_REOPEN=0 is the kill
        # switch (detection stays, re-open does not act).
        self._reopen_enabled = cam_reopen_enabled()
        self._reopen_quiet_s = env_num("DT_CAM_REOPEN_QUIET_S", 3.0)
        self._reopen_max = env_num("DT_CAM_REOPEN_MAX", 3, int)
        self._stale_s = env_num("DT_CAM_STALE_S", 5.0)   # no frames this long = dead
        self._motion = 0
        # per-camera (value, ts, seq) — never a bare int: max() over tuples compares element-wise
        # and would silently return a wrong number.
        self._motion_per_cam: dict = {c: (0, 0.0, 0) for c in devices}
        # Peak motion per camera since the last _fsm_step read. Camera readers publish at 20 Hz
        # while _on_emit can block the FSM thread ~130 ms decoding burst JPEGs; without a latch, a
        # dart landing during _on_emit gets overwritten back to 0 before the next tick.
        self._motion_latch: dict = {c: 0 for c in devices}
        # ---- shadow A/B (fix B): both trigger arms computed every tick; maxcam drives by default ----
        self.driver = driver if driver in ("maxcam", "composite", "union") else "maxcam"
        self.composite_thresh = composite_thresh          # thresh_b (provisional; raw peaks re-cut it)
        self.composite_on = composite_on
        self.composite_period = 1.0 / (composite_hz or motion_hz)
        self._composite = None                            # set_composite() builds it; None => B off
        self._comp_gen = 0                                # bumps on rebuild so readers drop stale warps
        # per-cam board-space mask: None or (mask, ts, seq)
        self._cmask: dict = {c: None for c in devices}
        self._a_now = 0                                   # raw instantaneous A / B (debug)
        self._b_now = None
        self._a_run = 0                                   # running episode peak, raw (accumulate/tick)
        self._b_run = None
        self._a_last = 0                                  # snapshot of the run peaks at the last emit
        self._b_last = None
        self._events = deque(maxlen=_EVENT_QUEUE_DEPTH)   # FIFO of {frames, flight, peak} bundles
        self.dropped_events = 0                           # how many oldest events were discarded
        self._last = None                                 # most recently dequeued bundle (shims)
        # per-VISIT settled-state chain (motion-as-segmenter). Appended on every motion-settle,
        # DECOUPLED from the cooldown-gated trigger, so a cooldown-swallowed dart still leaves a state.
        # Shadow-only in Phase 1: retained + measured, drives nothing.
        self._states: list = []
        # the shadow reconcile's settled-state chain (DT_SHADOW_RECONCILE); the class default keeps it so
        # a monitor built without the switch behaves as before, the trainer passes the switch
        self.shadow_states = bool(shadow_states)
        self._seg_armed = False                       # mirrored from FsmState for reset_states()
        self._near_misses: list = []                  # drained by the poll path into the event log
        self.last_peak = 0
        self._peak_since_ref = 0                # max motion since the board was last agreed on
        self._flight = None                     # motion-peak frames of the last emitted event
        self._flight_pending = None             # candidate peak frames while state == "moving"
        self._suppress_until = 0.0              # ignore motion until this time (after a pull)
        self._fsm_last_tick = None              # wall clock of last _fsm_step (liveness)
        # Emit identity for IGNORE-cooldown release. landed_at of
        # the latest emit; a release for any other emit is a no-op. _release_floor
        # is (emit_ref, rewound_last_trigger) so a racing tick write-back cannot
        # undo a release — twin of _honor_live_suppress, pointed the other way.
        self._last_emit_landed_at = None
        self._release_floor = None
        # per-camera motion debug view — selecting a cam for /motion.jpg (default 0). Last-writer
        # on one shared slot would flicker between viewpoints.
        self._dbg_per_cam: dict = {c: None for c in devices}
        self._dbg_cam = 0
        self._kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        self._lock = threading.Lock()
        self._run = False
        self._stopping = threading.Event()   # wakes the watchdog out of its sleep on stop()
        self._threads: list = []
        # Camera standby: "on" (also before the first start, as always), "asleep", "waking", "failed".
        # Transitions hold _power_lock (a button and a game start can race); never scoring_lock.
        self._cam_state = "on"
        self._power_lock = threading.Lock()
        self._opened_at: dict = {c: 0.0 for c in devices}   # wall clock each device last opened
        self._wake: dict = {}                    # the current/last wake: t0, trigger, reopens, result
        self.on_wake_done: Any = None            # callback(info) once a wake is ready or has failed
        self.wake_settle_s = env_num("DT_CAMERA_WAKE_SETTLE_S", 1.5)
        self.wake_timeout_s = env_num("DT_CAMERA_WAKE_TIMEOUT_S", 15.0)
        self.wake_max_reopens = env_num("DT_CAMERA_WAKE_MAX_REOPENS", 3, int)
        self._fsm_state = FsmState()
        self._fsm_stale_ticks: dict = {c: 0 for c in devices}
        # State watcher (DT_ACCEPT_MODE=state_shadow). None = off: the
        # FSM thread never ticks it. enable_watch() turns it on; the thread only writes a latest-only
        # "still" marker here, the decide worker pops it (pop_still) and does the looking.
        self._watch_cfg: Any = None          # trainer.state_watch.WatchConfig once enabled
        self._watch_state: Any = None        # trainer.state_watch.WatchState
        self._still: dict | None = None
        self.lights_quiet_fn: Any = None
        # watcher diagnostics (41 of 54 darts never reached still_px before the live
        # verdict flash): per lights-on moment, how long the board had been still and how still it
        # got since the last motion; and markers lost for too few still frames.
        self._watch_diag: dict = {"cuts_dropped": 0, "markers_dropped": 0}
        self._lit_log: deque = deque(maxlen=8)
        self._watch_prev_quiet = True
        self._watch_min_change: int | None = None

    def _open_cap(self, dev, raw: bool = False):
        """Open one camera with the capture properties that make it deliver full rate. Factored out
        of start() so the half-rate watchdog can re-open a single latched camera the same way."""
        cap = cv2.VideoCapture(dev, cv2.CAP_V4L2)
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter.fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        cap.set(cv2.CAP_PROP_FPS, 30)
        # NOT 1. A single V4L2 buffer STARVES THE DRIVER: while userspace holds the only buffer,
        # the driver has nowhere to put the next frame, so every frame that arrives in the
        # dequeue->requeue gap is dropped. Measured on this rig, 1280x720 MJPG, cam0:
        #     BUFFERSIZE=1 -> 19.0 fps      BUFFERSIZE=2 -> 29.9 fps      (=4, =8, default: 29.9)
        # It cost 37% of the frame rate, and it did so INVISIBLY: v4l2-ctl --get-parm keeps
        # reporting the 30 fps we negotiated. It was the whole of the "FPS drop bug" — not USB
        # bandwidth (we use 24% of the cap), not bus contention (one camera alone is just as
        # slow), not auto-exposure (killing every LED in the room moves fps by exactly zero), not
        # the CPU (Python decodes all 3x720p30 = 90 fps fine). One line of our own code.
        # 2, not the default 4: two is the SMALLEST depth that keeps the driver fed, so we get
        # the full rate while bounding how stale a frame can be when a reader thread stalls. That
        # matters — a stale frame set is exactly how darts got erased from the median burst.
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 2)
        if raw:
            # Undecoded MJPEG passthrough. FORMAT=-1 must come first: without it this OpenCV/V4L2
            # build ignores CONVERT_RGB=0 entirely and read() returns nothing while spinning at
            # 100% CPU (measured on the rig). The reader PROBES the first frame and
            # falls back to decoded mode if either failure shape shows up.
            cap.set(cv2.CAP_PROP_FORMAT, -1)
            cap.set(cv2.CAP_PROP_CONVERT_RGB, 0)
        return cap

    def start(self):
        """Open every camera and launch reader + FSM + watchdog threads (non-blocking)."""
        self._run = True
        for c, dev in self.devices.items():
            self._caps[c] = self._open_cap(dev, raw=self.raw_capture)
            self._opened_at[c] = time.time()
            t = threading.Thread(target=self._reader, args=(c,), daemon=True,
                                 name="reader-cam%s" % c)
            t.start()
            self._threads.append(t)
        tf = threading.Thread(target=self._fsm_loop, daemon=True, name="motion-fsm")
        tf.start()
        self._threads.append(tf)
        tw = threading.Thread(target=self._watchdog, daemon=True, name="cam-watchdog")
        tw.start()
        self._threads.append(tw)

    def _fsm_config(self) -> FsmConfig:
        return FsmConfig(
            motion_thresh=self.motion_thresh,
            composite_thresh=self.composite_thresh,
            driver=self.driver,
            settle_s=self.settle_s,
            cooldown_s=self.cooldown_s,
            settle_max_s=self.settle_max_s,
            settle_low_s=self.settle_low_s,
            min_post_land_frames=self.min_post_land_frames,
            stale_after_s=self.stale_after_s,
            near_miss_frac=NEAR_MISS_FRAC,
            cooldown_rearm=self.cooldown_rearm,
        )

    def _fsm_loop(self):
        """Fixed-cadence FSM — never runs inside a camera reader.

         One uncaught exception used to KILL this thread forever:
        `_median_frames` raced a camera reader on `self._buf` (`deque mutated during
        iteration`), the thread died, and auto throws/takeouts stopped while manual
        /detect still worked. Snapshot the buffer under the lock, and never let a
        single tick take down the loop.
        """
        period = self.motion_period
        while self._run:
            t_loop = time.time()
            try:
                self._fsm_step(t_loop)
            except Exception as e:
                import traceback
                print("[monitor] motion-fsm tick failed (continuing): %s\n%s"
                      % (e, traceback.format_exc()[-800:]), flush=True)
            # sleep the remainder of the period (interruptible via _stopping)
            remain = period - (time.time() - t_loop)
            if remain > 0 and self._stopping.wait(remain):
                return

    def _fsm_step(self, now: float) -> None:
        """One FSM tick: copy publishes under the lock, decide outside, apply actions."""
        self._fsm_last_tick = now
        with self._lock:
            published = {}
            for c, (val, ts, seq) in self._motion_per_cam.items():
                latched = self._motion_latch.get(c, 0)
                self._motion_latch[c] = 0
                published[c] = (max(val, latched), ts, seq)
            cmasks = dict(self._cmask)
            comp = self._composite
            fps_snap = dict(self._fps)
            suppress_until = self._suppress_until
            state = self._fsm_state.copy()
            state.suppress_until = suppress_until
            # mirror run peaks / peak_since_ref that host may have reset externally
            state.a_run = self._a_run
            state.b_run = self._b_run
            state.peak_since_ref = self._peak_since_ref

        # combine outside the lock (never hold buffer lock across combine)
        b_now = None
        if comp is not None:
            masks = {}
            for cc, slot in cmasks.items():
                if slot is None:
                    continue
                mask, ts, seq = slot
                if seq <= 0 and ts <= 0.0:
                    continue
                if (now - ts) >= self.stale_after_s - 1e-9:
                    continue
                masks[cc] = mask
            b_now = comp.combine(masks) if masks else 0

        # post-land readiness for an in-flight settle — COUNT-ONLY. This gate used to
        # compute (and discard) the full 3-cam median per tick, ~0.4s on the FSM
        # thread; readiness is a question about timestamps.
        post_land_ok = True
        if state.phase == "moving" and state.low_since > 0.0:
            if now - state.low_since >= self.settle_s:
                post_land_ok = self._settled_ready(state.low_since,
                                                   self.min_post_land_frames)

        new_state, actions = fsm_tick(published, state, now, self._fsm_config(),
                                      b_now=b_now, post_land_ok=post_land_ok)
        if self._trace_settle == 2 and \
                (new_state.phase == "moving" or state.phase == "moving" or actions):
            # Tick-level trace: actual cadence + trig +
            # low_since around a throw. The 0.445s waited defies every model built
            # from reading — this shows what the ticks really do.
            prev = self._trace_prev_tick
            self._trace_prev_tick = now
            print("[monitor] tick t=%.3f dt=%s trig=%.2f low_since=%s waited=%s acts=%s"
                  % (now % 1000.0,
                     ("%.3f" % (now - prev)) if prev else "-",
                     (new_state.a_now / max(1, self.motion_thresh)),
                     ("%.3f" % (new_state.low_since % 1000.0)) if new_state.low_since else "0",
                     ("%.3f" % (now - new_state.low_since)) if new_state.low_since else "-",
                     [a.get("type") for a in actions] or ""), flush=True)
        if self._watch_cfg is not None:
            # BEFORE the real actions (0.11.62): an emit decodes its burst inline here (~110 ms on the
            # Pi 5) while the camera threads push the 5-frame buffer past `now`. Run after it, the
            # watcher found too few still frames on 33 of 54 darts. Keeping
            # references costs a list slice; its own try: a watcher bug never costs an emit.
            try:
                self._watch_tick(published, now, suppress_until)
            except Exception as e:  # noqa: BLE001
                print("[monitor] state watcher tick failed (continuing): %s" % e, flush=True)
        self._apply_fsm_actions(new_state, actions, now, fps_snap, b_now)

    # ---- FSM action handlers (dispatched by _apply_fsm_actions) --------------------------------

    def _capture_flight_pending(self) -> None:
        """The newest frame per camera as the flight candidate (motion start / flight peak)."""
        with self._lock:
            self._flight_pending = {
                cc: (self._buf[cc][-1][1].copy() if self._buf[cc] else None)
                for cc in self._caps
            }

    def _on_motion_start(self, a: dict, fps_snap: dict) -> None:
        self.fsm_counters["motion_starts"] += 1
        with self._lock:
            self._motion_started_at = a.get("ts")
        self._capture_flight_pending()
        print("[monitor] motion start (a=%d b=%s driver=%s)"
              % (a["a_now"], "-" if a.get("b_now") is None else a["b_now"],
                 a.get("driver", self.driver)), flush=True)
        if self.bus is not None:
            self.bus.publish("motion_start", {"peak": int(a["a_now"])})

    def _on_flight_peak(self, a: dict, fps_snap: dict) -> None:
        self._capture_flight_pending()

    def _on_cooldown_rearm(self, a: dict, fps_snap: dict) -> None:
        """The FSM re-armed at a cooldown's edge over motion the cooldown refused. The throw is
        dated by that burst (`motion_at` = its first tick over the trigger), not by the edge."""
        self.fsm_counters["cooldown_rearms"] += 1
        with self._lock:
            self._motion_started_at = a.get("ts")
        self._capture_flight_pending()
        print("[monitor] re-armed at the cooldown edge (blocked peak %d, %.2f s before)"
              % (int(a.get("peak") or 0), float(a.get("at") or 0.0) - float(a.get("ts") or 0.0)),
              flush=True)

    def _on_near_miss(self, a: dict, fps_snap: dict) -> None:
        rec = {
            "ts": a["ts"],
            "trig_peak": a["trig_peak"],
            "peak_a": a["peak_a"],
            "peak_b": a["peak_b"],
            "thresh_a": a["thresh_a"],
            "thresh_b": a["thresh_b"],
            "driver": a["driver"],
            "fps": {str(cc): round(fps_snap.get(cc, 0.0), 1) for cc in self._caps},
        }
        with self._lock:
            if len(self._near_misses) < 64:
                self._near_misses.append(rec)
        if self._nm is not None:
            self._nm.dump("near_miss", rec)

    def _on_emit_wait(self, a: dict, fps_snap: dict) -> None:
        # DT_TRACE_SETTLE=1: why is the post-land gate not ready while the board
        # is already quiet? (rig emits at a constant waited≈0.445s
        # regardless of settle_s, while buffer math says 3 fresh frames exist by
        # ~0.1s — this names the starving camera or exposes timestamp skew.)
        if self._trace_settle != 1:
            return
        la = a["landed_at"]
        with self._lock:
            counts = {c: sum(1 for ft, _ in self._buf[c] if ft >= la)
                      for c in self._caps}
            newest = {c: (round(self._buf[c][-1][0] - la, 3)
                          if self._buf[c] else None) for c in self._caps}
        print("[monitor] emit_wait waited=%.3f fresh=%s newest-landed=%s"
              % (a["waited"], counts, newest), flush=True)

    def _on_segment(self, a: dict, fps_snap: dict) -> None:
        if not self.shadow_states:
            return                    # DT_SHADOW_RECONCILE off: no chain, no median per segment
        # Shadow settled-state chain — inline and synchronous ON PURPOSE.
        # v1 offloaded this to a background worker and the first field
        # takeout stalled the FSM 0.8s into an impossible state
        # (reverted). With the 3-frame fast median + picked[-3:] the inline
        # cost is ~10-100ms (was 0.35s), which the settle absorbs safely.
        _t0 = time.time()
        snap = self._settled_frames(a["landed_at"], 1) or self._median_frames()
        if snap:
            with self._lock:
                self._states.append(snap)
        _seg_ms = round((time.time() - _t0) * 1000.0, 1)
        with self._lock:
            self._seg_ms_hist.append(_seg_ms)
        if self._trace_settle == 2:
            print("[monitor] segment handler took %.3fs" % (_seg_ms / 1000.0),
                  flush=True)

    def _on_emit(self, a: dict, fps_snap: dict) -> None:
        if self._nm is not None and self._nm.want_emit():
            self._nm.dump("emit", {"apeak": a.get("apeak"), "landed_at": a.get("landed_at")})
        _t0 = time.time()
        landed = a["landed_at"]
        waited = a["waited"]
        apeak = a["apeak"]
        need = a.get("fallback_min_frames", self.min_post_land_frames)
        # _settled_frames / _median_frames take self._lock themselves (copy-under-
        # lock, decode outside). Never wrap them in an outer with self._lock —
        # self._lock is a non-reentrant Lock, and a double acquire deadlocks the
        # motion-fsm thread (shape: auto dead, /status green;
        # repro: test_settle_stats healthy_fast episodes after buffer times fall
        # behind landed_at). Same rule as the segment handler above.
        ev, newest = self._settled_burst(landed, need)
        if ev is None:
            ev, newest = self._settled_burst(landed, 1)
        if ev is None:
            ev, newest = self._median_frames(), None
        # A burst that straddled the landing loses the dart to the median: take it again (bounded).
        ev, straddle = self._unstraddle(ev, newest, landed)
        with self._lock:
            flight = self._flight_pending
            self._flight_pending = None
            self._a_last, self._b_last = a.get("a_run", 0), a.get("b_run")
            motion_at, self._motion_started_at = self._motion_started_at, None
        self._emit(ev, flight=flight, peak=apeak, settled_s=waited,
                   landed_at=landed, straddle=straddle, motion_at=motion_at,
                   rearm=a.get("rearm"))
        with self._lock:
            self._settle_hist.append((round(float(waited), 3),
                                      round((time.time() - _t0) * 1000.0, 1)))
            self._last_settled_s = round(float(waited), 3)
        self.fsm_counters["emits"] += 1
        if self._trace_settle == 2:
            print("[monitor] emit handler took %.3fs (median before queue+kick)"
                  % (time.time() - _t0), flush=True)
        print("[monitor] THROW event (a=%d b=%s, settled in %.2fs)"
              % (apeak, "-" if self._b_last is None else self._b_last, waited),
              flush=True)

    _ACTION_HANDLERS = {
        "motion_start": _on_motion_start,
        "flight_peak": _on_flight_peak,
        "near_miss": _on_near_miss,
        "emit_wait": _on_emit_wait,
        "segment": _on_segment,
        "emit": _on_emit,
        "cooldown_rearm": _on_cooldown_rearm,
    }

    def _apply_fsm_actions(self, new_state: FsmState, actions: list, now: float,
                           fps_snap: dict, b_now) -> None:
        # suppress() runs on the HTTP/decision thread and may have advanced
        # _suppress_until after this tick copied state. Writing new_state back
        # would roll that window to 0 and let leftover pull motion emit — field
        # motion_start 89ms after takeout, then auto-bounce Δ=-409.
        actions = self._honor_live_suppress(new_state, actions, now)
        for a in actions:
            handler = self._ACTION_HANDLERS.get(a.get("type"))
            if handler is not None:            # freeze_skip: no host side-effect beyond state
                handler(self, a, fps_snap)

        # Early wake for speculative inference (DT_SPECULATE): the moment the low
        # window OPENS, kick the decision worker — it finds no event queued yet,
        # falls through to _maybe_speculate(), and has the model's answer ready
        # ~0.25s before the emit. A no-op when the worker isn't wired or the
        # pipeline has speculation off.
        if (new_state.phase == "moving" and new_state.low_since > 0.0
                and self._prev_low_since == 0.0):
            if self._kick is not None:
                self._kick.release()
        self._prev_low_since = new_state.low_since if new_state.phase == "moving" else 0.0

        # Stuck-FSM watchdog (observe-only): a moving phase that never emits is the
        # signature of the v1 takeout regression (0.8s stall, impossible
        # state, pull undetected). Counted + logged; visible in /status.settle.
        if new_state.phase == "moving":
            if self._moving_since is None:
                self._moving_since = now
            elif not self._stuck_flagged and now - self._moving_since > 15.0:
                self._stuck_flagged = True
                self.fsm_counters["stuck_episodes"] += 1
                print("[monitor] ⚠ FSM stuck in moving >15s — episode never emitted "
                      "(stuck_episodes=%d)" % self.fsm_counters["stuck_episodes"],
                      flush=True)
        else:
            self._moving_since = None
            self._stuck_flagged = False

        self._honor_live_release(new_state, actions, now)

        with self._lock:
            self._fsm_state = new_state
            self._motion = new_state.motion
            self._a_now = new_state.a_now
            self._b_now = new_state.b_now
            self._a_run = new_state.a_run
            self._b_run = new_state.b_run
            self._peak_since_ref = new_state.peak_since_ref
            self._last_motion_ts = new_state.last_motion_ts
            self._seg_armed = new_state.seg_armed
            for c, n in new_state.stale_ticks.items():
                self._fsm_stale_ticks[c] = n

    def _reader(self, c):
        """One camera's reader thread. On the way out (sleep / stop) it releases its OWN device: a
        capture is only ever released by the thread that reads it, so a sleep can never pull a
        device out from under a read() in flight."""
        try:
            self._reader_loop(c)
        finally:
            if not self._run:
                cap = self._caps.get(c)
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass

    def _reader_loop(self, c):
        cap = self._caps[c]
        n, t0 = 0, time.time()
        m_prev = None
        m_last = 0.0
        c_last = 0.0                          # composite cadence timer (per thread)
        wprev, wgen = None, -1                # this cam's previous WARPED gray + its composite generation
        want_raw, probed, fails = self.raw_capture, not self.raw_capture, 0
        while self._run:
            if self._reopen_req[c].is_set():
                # V2: clear a half-rate latch by re-acquiring THIS device (re-negotiates the USB isoc
                # config). We own `cap` in this thread, so the release+reopen is race-free. Only ever
                # signalled during a quiet window (plan_reopens), so no throw is in flight.
                self._reopen_req[c].clear()
                try:
                    cap.release()
                except Exception:
                    pass
                cap = self._open_cap(self.devices[c], raw=self.raw_capture)
                self._caps[c] = cap
                self._opened_at[c] = time.time()
                with self._lock:
                    self._fps[c] = 0.0                # the old rate says nothing about the new open
                n, t0 = 0, time.time()                # fresh fps window — the old rate is meaningless
                m_prev = None                         # motion baseline invalid across a re-open
                want_raw, probed, fails = self.raw_capture, not self.raw_capture, 0   # re-probe
                print("[monitor] cam%s re-opened to clear a half-rate latch" % c, flush=True)
                continue
            with perf.stage("read.cam%s" % c):        # how long the camera itself blocks
                ok, f = cap.read()
            if not ok or f is None:
                if want_raw and not probed:
                    # One failure shape of CONVERT_RGB=0: the capture delivers NOTHING and read()
                    # returns False instantly (a busy spin, measured). A healthy slow start BLOCKS
                    # in read() instead, so failures only accumulate when raw mode is truly dead.
                    fails += 1
                    if fails >= 100:
                        want_raw, probed = False, True
                        try:
                            cap.release()
                        except Exception:
                            pass
                        cap = self._open_cap(self.devices[c], raw=False)
                        self._caps[c] = cap
                        n, t0, fails = 0, time.time(), 0
                        print("[monitor] cam%s raw passthrough delivered no frames — "
                              "decoded fallback" % c, flush=True)
                    else:
                        time.sleep(0.02)
                continue
            if not probed:
                # The other failure shape: the backend IGNORES CONVERT_RGB=0 and hands back decoded
                # BGR — harmless, run exactly as before. A flat buffer with a JPEG magic = raw works.
                probed, fails = True, 0
                is_raw = looks_like_jpeg(f)
                with self._lock:
                    self._raw[c] = is_raw
                if is_raw:
                    print("[monitor] cam%s raw MJPEG passthrough active" % c, flush=True)
                else:
                    want_raw = False
                    if self.raw_capture:
                        print("[monitor] cam%s CONVERT_RGB=0 ignored by backend — decoded frames"
                              % c, flush=True)
            now = time.time()
            with perf.stage("buffer.cam%s" % c):      # lock hold: 3 threads contend here
                with self._lock:
                    self._latest[c] = f
                    self._seq[c] = self._seq[c] + 1
                    self._buf[c].append((now, f))    # timestamped: we must know which frames post-date
                                                     # the landing, or the median votes the dart away
            if self._nm is not None:
                self._nm.add_frame(c, now, f)
            n += 1
            self._last_frame_ts[c] = now      # liveness, readable while this loop is blocked
            if now - t0 >= 1.0:
                with self._lock:
                    self._fps[c] = n / (now - t0)
                n, t0 = 0, now
            if now - m_last >= self.motion_sample_period:
                # EVERY camera measures its own frame-to-frame motion (fix A: MAX over cams) AND warps
                # its gray into the board frame for the composite (fix B). cam0's thread runs the one
                # FSM, triggering on a THRESHOLD-NORMALIZED signal so A (camera px) and B (board px)
                # are comparable and `union` is a scale-correct OR. Default driver is maxcam.
                m_last = now
                with perf.stage("motion.cam%s" % c):   # resize + gray + morphology (fix A cost)
                    if self._raw.get(c):
                        # Raw mode: scaled JPEG decode straight to the motion plane (1.6ms vs a
                        # 5.4ms full decode, rig-measured) — the ONLY decode this frame ever gets.
                        # Counts are threshold-compatible with the resize path: idle noise floor 0
                        # on both, dart-sized blob within 4% (rig frames).
                        g = cv2.imdecode(f, cv2.IMREAD_REDUCED_GRAYSCALE_4)
                        if g is None:                  # corrupt JPEG: skip this motion sample
                            continue
                        if (g.shape[1], g.shape[0]) != tuple(self.motion_size):
                            g = cv2.resize(g, self.motion_size)
                    else:
                        g = cv2.cvtColor(cv2.resize(f, self.motion_size), cv2.COLOR_BGR2GRAY)
                    if m_prev is not None:
                        changed, mask = motion_pixels(m_prev, g, self.pixel_delta, self._kernel)
                if m_prev is not None:
                    # Publish only — no cross-camera work in the reader.
                    with self._lock:
                        prev_seq = self._motion_per_cam[c][2]
                        self._motion_per_cam[c] = (changed, now, prev_seq + 1)
                        if changed > self._motion_latch.get(c, 0):
                            self._motion_latch[c] = changed
                        self._dbg_per_cam[c] = (g, mask)
                    if self._nm is not None:
                        self._nm.add_motion(c, now, changed)
                    # ---- board-space motion mask at the composite cadence (per-cam warp) ----
                    comp = self._composite
                    if comp is not None and now - c_last >= self.composite_period:
                        c_last = now
                        if wgen != self._comp_gen:          # maps rebuilt (recalibrate) -> drop stale prev
                            wprev, wgen = None, self._comp_gen
                        with perf.stage("warp.cam%s" % c):
                            w = comp.warp(c, g)
                            if wprev is not None:
                                cm = comp.cam_mask(c, wprev, w)
                                with self._lock:
                                    prev_m = self._cmask.get(c)
                                    mseq = (prev_m[2] + 1) if prev_m is not None else 1
                                    self._cmask[c] = (cm, now, mseq)
                        wprev = w
                m_prev = g
            time.sleep(0)

    def _median_frames(self) -> dict:
        """Median of each camera's ring buffer. Snapshot under the lock first —
        readers append to the same deques; iterating a live deque races
        (`RuntimeError: deque mutated during iteration`) and used to kill the
        motion-fsm thread (auto dead, manual /detect fine).
        Same pattern as snapshot() / _settled_frames: lock only for the copy.
        """
        with self._lock:
            bufs = {c: [f for _, f in self._buf[c]] for c in self._caps if self._buf[c]}
        out = {}
        for c, frames in bufs.items():
            img = _median_of(c, frames)
            if img is not None:
                out[c] = img
        return out

    # ---- state watcher (shadow) -----------------------------------------------------------------

    def enable_watch(self, config, lights_quiet_fn=None) -> None:
        """Turn the state watcher on (trainer.state_watch.WatchConfig). lights_quiet_fn: zero-arg
        callable, False while an LED flash, a celebration or a pending turn flip is lit."""
        from trainer.state_watch import WatchState
        with self._lock:
            self._watch_state = WatchState()
            self._still = None
            self.lights_quiet_fn = lights_quiet_fn
            self._watch_cfg = config

    def _watch_tick(self, published: dict, now: float, suppress_until: float) -> None:
        """FSM thread: one watcher step on the same published slots the motion FSM just read. On a
        still action it keeps references to that moment's buffered frames (no decode, no median, no
        event, no worker kick): the buffer holds only the last few frames, and by the time the
        decide worker gets to the marker a verdict flash may have lit and a hand come in — the
        field's first state_shadow game saw 2 of 56 darts on their own that way."""
        from trainer.state_watch import tick as watch_tick
        from trainer import params
        suppressed = now < float(suppress_until or 0.0)
        quiet = not suppressed
        fn = self.lights_quiet_fn
        if quiet and fn is not None:
            try:
                quiet = bool(fn())
            except Exception:  # noqa: BLE001 — cannot tell: treat the lights as lit (no look)
                quiet = False
        prev_since = self._watch_state.still_since if self._watch_state is not None else None
        prev_emit = self._watch_state.last_still_emit if self._watch_state is not None else None
        fresh = [int(v[0]) for v in published.values()
                 if v is not None and (now - v[1]) < self._watch_cfg.stale_after_s]
        change = max(fresh) if fresh else None
        new, acts = watch_tick(published, self._watch_state, now, self._watch_cfg,
                               lights_quiet=quiet, allow_cut=not suppressed)
        with self._lock:
            if self._watch_prev_quiet and not quiet and not suppressed:
                # recorded BEFORE this tick's change: the flash itself changes the picture
                self._lit_log.append({"at": now, "still_for": round(now - prev_since, 3) if prev_since else 0.0,
                                      "min_change": self._watch_min_change})
            if change is not None and change >= 3 * self._watch_cfg.still_px:
                self._watch_min_change = None                   # motion (≈ the FSM's 40): start over
            elif quiet and change is not None:
                self._watch_min_change = (change if self._watch_min_change is None
                                          else min(self._watch_min_change, change))
            self._watch_prev_quiet = quiet
            self._watch_state = new
            if not acts:
                return
            act = acts[-1]
            cut = bool(act.get("cut"))
            until = now - float(params.STATE_CUT_MARGIN_S) if cut else now
            need = 2 if cut else 3
            snap = {}
            for c in self._caps:
                fr = [f for t, f in self._buf[c] if act["since"] <= t <= until][-3:]
                if len(fr) < need:              # too few still frames: no marker
                    self._watch_diag["cuts_dropped" if cut else "markers_dropped"] += 1
                    if not cut:                 # not fired: retry on the next tick, not a recheck_s later
                        self._watch_state = replace(new, last_still_emit=prev_emit)
                    return
                snap[c] = fr                    # references: each read is a new object (as _settled_frames)
            self._still = dict(act, at=now, frames=snap)

    def watch_diag(self) -> tuple[dict, list]:
        """(counters, lights-on records since the last call) — for the shadow's rows."""
        with self._lock:
            lit = list(self._lit_log)
            self._lit_log.clear()
            return dict(self._watch_diag), lit

    def pop_still(self):
        """The latest still marker (with its own frames), or None. Popped once."""
        with self._lock:
            s, self._still = self._still, None
        return s

    def still_frames(self, still, single: bool = False):
        """The settled picture of a still marker: per camera the median of its kept frames, or with
        `single` only the newest one decoded (a recheck's cheap first diff: 3 decodes, not 9 + 3
        medians). None if a camera's frames do not decode. Like _settled_frames, but it never notes
        the picture in the burst ledger: a shadow look is not a stored picture."""
        kept = (still or {}).get("frames") or {}
        out = {}
        for c, frames in kept.items():
            use = frames[-1:] if single else frames
            decoded = [b for b in map(to_bgr, use) if b is not None]
            if not decoded:
                return None
            out[c] = decoded[0] if len(decoded) == 1 else median_burst(decoded)
        return out or None

    def _settled_frames(self, landed_at: float, min_frames: int = 3):
        """Median of ONLY the frames captured after `landed_at` — i.e. after the dart came to rest.

        Returns None if any camera has fewer than `min_frames` such frames, meaning "not yet — wait".

        This exists because median_burst is a per-pixel MAJORITY VOTE. The buffer holds the last 5
        frames; at 7.5 fps that spans 0.67 s, so most of it PRE-DATES the landing. A dart in 2 of 5
        frames loses the vote and is wiped out, and detection is handed a board that looks exactly
        like the one before the throw — `inc = 0` on every camera at once, which is precisely what
        the rig logged while darts around 2/17 kept going missing.

        A frame captured after the dart stopped moving always contains the dart. These do.
        """
        return self._settled_burst(landed_at, min_frames)[0]

    def _settled_burst(self, landed_at: float, min_frames: int = 3):
        """_settled_frames plus each camera's newest decoded frame: (medians, newest), or
        (None, None) when a camera has fewer than `min_frames` fresh frames."""
        # Lock ONLY for the buffer read + the "enough fresh frames?" gate (both read shared
        # state). The median runs outside it — see snapshot() for the measured cost of not
        # doing that. The None-gate stays inside: it is a decision about the buffer's contents.
        picked = {}
        with self._lock:
            for c in self._caps:
                fresh = [f for t, f in self._buf[c] if t >= landed_at]
                if len(fresh) < max(1, min_frames):
                    return None, None
                # The freshest 3 (not the whole burst): 3 post-land frames IS the
                # designed majority-vote requirement (min_post_land_frames), and a
                # 3-frame median takes median_burst's exact no-sort fast path —
                # ~10ms instead of the ~0.35-0.5s that stalled every dart's settle.
                picked[c] = (fresh[-3:], fresh[:-3])
        out, newest = {}, {}
        for c, (frames, older) in picked.items():    # raw mode: decode happens HERE, off the 30fps
            img, last = _decode_median(c, frames, older)   # loop, once per event
            if img is not None:
                out[c] = img
                newest[c] = last
        return (out or None), (newest or None)

    def _unstraddle(self, ev, newest, landed_at):
        """(frames, straddle record or None). A burst that straddled the landing (the dart in the
        newest frame only) is taken again after BURST_STRADDLE_WAIT_S, at most
        BURST_STRADDLE_RETRIES times; a settled burst costs one downscaled diff per camera and no
        wait. Bounded: a camera that delivers no fresh frames within BURST_STRADDLE_FRAME_WAIT_S,
        or a hand still moving after the last retry, hands on the latest frames as they are —
        never a hang, never a second emit."""
        from trainer import params
        min_px = int(params.BURST_STRADDLE_PX or 0)
        hit = burst_straddle(ev or {}, newest or {}, min_px)
        if not hit:
            return ev, None
        first = dict(hit)
        retries, outcome = 0, "gave_up"
        cap = max(0, int(params.BURST_STRADDLE_RETRIES or 0))
        while hit and retries < cap:
            retries += 1
            since = time.time()
            time.sleep(max(0.0, float(params.BURST_STRADDLE_WAIT_S)))
            deadline = time.time() + max(0.0, float(params.BURST_STRADDLE_FRAME_WAIT_S))
            ev2, new2 = self._settled_burst(since, 3)
            while ev2 is None and time.time() < deadline:
                time.sleep(0.02)
                ev2, new2 = self._settled_burst(since, 3)
            if ev2 is None:
                outcome = "no_frames"
                break
            ev, newest = ev2, new2
            hit = burst_straddle(ev, newest or {}, min_px)
        if not hit:
            outcome = "recaptured"
        rec = {"cams": {str(c): n for c, n in sorted(first.items())},
               "after": {str(c): n for c, n in sorted(hit.items())} if outcome != "no_frames" else None,
               "retries": retries, "outcome": outcome, "min_px": min_px,
               "landed_at": landed_at}
        print("[monitor] burst straddled the landing on cam(s) %s — %s after %d re-capture(s)"
              % (",".join(str(c) for c in sorted(first)), outcome, retries), flush=True)
        return ev, rec

    def settle_stats(self) -> dict:
        """Rolling settle-path health for /status.settle (ship-gate instrumentation).

        settled_s_p50 creeping toward 0.45 = the de-stall regressed; stuck_episodes
        > 0 = the v1 failure class (episode never emitted — takeouts/throws lost);
        emits far below motion_starts is normal (waggle, pulls) but a sudden ratio
        shift on a rig is worth a look."""
        with self._lock:
            hist = list(self._settle_hist)
            segs = list(self._seg_ms_hist)
            last = self._fsm_last_tick
        def _p50(xs):
            return round(statistics.median(xs), 3) if xs else None
        age = None if last is None else round(time.time() - last, 3)
        return {"n": len(hist),
                "settled_s_p50": _p50([h[0] for h in hist]),
                "emit_ms_p50": _p50([h[1] for h in hist]),
                "segment_ms_p50": _p50(segs),
                "last_tick_age_s": age,
                **dict(self.fsm_counters)}

    def _settled_ready(self, landed_at: float, min_frames: int) -> bool:
        """COUNT-ONLY twin of _settled_frames' None-gate: does every camera hold
        `min_frames` frames captured after `landed_at`? No decode, no median —
        the FSM readiness check runs per tick and must cost microseconds."""
        with self._lock:
            for c in self._caps:
                n = 0
                for ft, _ in self._buf[c]:
                    if ft >= landed_at:
                        n += 1
                if n < max(1, min_frames):
                    return False
        return True

    def snapshot(self) -> dict:
        """Median-denoised current frame set {cam_index: BGR} from each camera's buffer.

        The lock is held ONLY to copy frame references, never across `median_burst`. Measured on
        the rig: holding it across the median cost cam1/cam2 8.6s of append-stalls in 3 minutes
        while cam0 paid 13ms (cam0 wins the race, the others queue). Stored frames are never
        mutated — each cap.read() yields a fresh array — so medianing our own reference copy
        outside the lock is safe, and holding those references keeps evicted frames alive.
        """
        with self._lock:
            bufs = {c: [f for _, f in self._buf[c]] for c in self._caps if self._buf[c]}
        out = {}
        for c, frames in bufs.items():
            img = _median_of(c, frames)
            if img is not None:
                out[c] = img
        return out

    def reset_states(self) -> None:
        """Clear the per-visit settled-state chain (call at visit start)."""
        with self._lock:
            self._states = []
            self._seg_armed = False
            self._fsm_state.seg_armed = False
            self._fsm_state.low_trig_since = None

    def states(self) -> list:
        """The ordered settled frame-sets captured this visit (a copy of the list; frames shared)."""
        with self._lock:
            return list(self._states)

    def latest(self, c: int = 0) -> dict:
        """The newest raw frame from ONE camera, as a {c: BGR} dict — cheap enough to call a few
        times a second. snapshot() medians 5 frames across all 3 cameras, which is far too much work
        for the "did the board change?" reconcile poll (which only ever looks at camera 0)."""
        with self._lock:
            f = self._latest.get(c)
        b = to_bgr(f)                      # decode/copy OUTSIDE the lock; frames are never mutated
        if b is None:
            return {}
        return {c: (b.copy() if b is f else b)}     # a decode is already a fresh array

    def calibration_frames(self, n: int = 30, timeout_s: float = 6.0,
                           period_s: float = 0.01) -> dict:
        """Average n DISTINCT frames per camera into a denoised empty-board reference.

         It used to sleep 50ms and take whatever was in _latest, n times — counting SLEEPS, not
        frames. That only yields n distinct frames if every camera runs faster than 20fps. A camera
        at 4fps contributed ~6 real frames with each counted five times, so its "average of 30" had
        less than half the noise reduction (sqrt(6) vs sqrt(30)) while looking identical to the eye.
        The wire detector works on sub-pixel gradient peaks, so that extra noise moves endpoints and
        inflates reprojection error — measured on this rig as cam1 8.6 -> 15.4mm and cam2 8.4 ->
        14.3mm with NOTHING physically changed, and passing again whenever the cameras ran at speed.
        At the same time, cam0 was dropping to 3.7fps at throw time.

        Now it waits for the frame COUNTER to move, so every camera contributes n genuinely
        different frames however slowly it delivers. timeout_s bounds the wait: a dead camera must
        not hang a calibration, and a short average is still better than a duplicated one.
        """
        acc = {c: None for c in self._caps}
        cnt = {c: 0 for c in self._caps}
        seen = {c: -1 for c in self._caps}
        deadline = time.time() + max(0.5, timeout_s)
        while time.time() < deadline:
            with self._lock:
                latest = dict(self._latest)
                seqs = dict(self._seq)
            progressed = False
            for c, f in latest.items():
                if f is None or cnt[c] >= n or seqs.get(c, 0) == seen[c]:
                    continue                       # no frame, done, or the SAME frame as last time
                seen[c] = seqs.get(c, 0)
                b = to_bgr(f)
                if b is None:                      # corrupt raw frame: consume the seq, skip it
                    continue
                fa = b.astype(np.float32)
                acc[c] = fa if acc[c] is None else acc[c] + fa
                cnt[c] += 1
                progressed = True
            if all(cnt[c] >= n for c in self._caps):
                break
            if not progressed:
                time.sleep(period_s)               # nothing new yet — yield rather than spin
        for c in self._caps:
            if cnt[c] and cnt[c] < n:
                print("[monitor] calibration: cam%d gave only %d/%d distinct frames "
                      "(slow camera) — fit will be noisier" % (c, cnt[c], n), flush=True)
        out = {}
        for c in self._caps:
            a = acc[c]
            if cnt[c] and a is not None:         # a counted camera always has a sum
                out[c] = (a / cnt[c]).astype(np.uint8)
        return out

    def spec_frames(self):
        """(frames, low_since) for SPECULATIVE inference (DT_SPECULATE): the current
        low-window's earliest post-quiet evidence, or None when no settle is in
        progress. low_since is the correlation key — the emit bundle carries the
        same value, so a speculation is matched to its event exactly, never by
        heuristic. Advisory: the caller must verify frames before trusting."""
        with self._lock:
            fs = self._fsm_state
            ls = fs.low_since if fs.phase == "moving" else 0.0
        if not ls:
            return None
        ev = self._settled_frames(ls, 1)
        if ev is None:
            # The worker wakes the instant the low window OPENS — usually before any
            # post-quiet frame has landed in the buffer (only 4/32
            # darts got speculated). Fall back to the freshest frames: the dart is
            # already at rest through the wobble tail, and the SHADOW comparison
            # measures whatever accuracy cost the earlier evidence carries.
            ev = self._settled_frames(time.time() - 0.2, 1)
        return (ev, ls) if ev else None

    def recent_board(self):
        """Fast median of each camera's freshest frames — a cheap 'what does the board
        look like RIGHT NOW' for observe-only rechecks (takeout forensics).
        Never used for scoring."""
        return self._settled_frames(time.time() - 0.2, 1)

    def _emit(self, frames, *, flight, peak, settled_s=None, landed_at=None, straddle=None,
              motion_at=None, rearm=None):
        """Queue ONE settled throw with everything that belongs to it.

        frames/flight/peak were three separate attributes assigned together and read
        separately. Bundling is not tidiness: with a queue, separate reads desync the
        moment two throws are pending, and dart #2 gets scored against dart #1's
        flight frames and impact peak.
        """
        with self._lock:
            # Count BEFORE appending. deque(maxlen=…) discards the oldest silently on append.
            if len(self._events) == self._events.maxlen:
                self.dropped_events += 1
                print("[monitor] event queue full — dropping oldest (%d total)"
                      % self.dropped_events, flush=True)
            self._events.append({"frames": frames, "flight": flight, "peak": peak,
                                 "landed_at": landed_at, "motion_at": motion_at,
                                 **({"straddle": straddle} if straddle else {}),
                                 **({"rearm": rearm} if rearm else {})})
            # Identity MUST be published before k.release() below. A decision
            # worker woken by the kick calls release_cooldown(landed_at); if
            # this is still None it returns False (stale_emit) and the IGNORE
            # keeps the 1.0 s cooldown — tonight's swallowed dart, sporadically.
            self._last_emit_landed_at = landed_at
        if self._kick is not None:
            self._kick.release()          # wake the decision worker NOW, not next tick
        if self.bus is not None:          # realtime advisory cue: the dart has settled
            self.bus.publish("impact", {"peak": int(peak),
                                 "settled_s": (round(float(settled_s), 3)
                                               if settled_s is not None else None)})

    def poll_event(self):
        """Consume the OLDEST pending settled throw and return its FRAMES.

        Deliberately NOT the bundle: `ev` is a frame dict to every caller and to eight fake
        monitors in the suite. Bundle fields are published onto last_peak / _flight at DEQUEUE
        so they mean "belonging to the event just handed out".
        """
        with self._lock:
            if not self._events:
                return None
            b = self._events.popleft()
            self._last = b
            self.last_peak = b["peak"]
            self._flight = b["flight"]
            return b["frames"]

    def poll_event_bundle(self):
        """Same consume, whole bundle — decide_once() uses this and drops separate peak/flight reads."""
        with self._lock:
            if not self._events:
                return None
            b = self._events.popleft()
            self._last = b
            self.last_peak = b["peak"]
            self._flight = b["flight"]
            return b

    def pop_near_misses(self) -> list:
        """Consume near-miss records (motion bursts that got partway to the trigger and died).

        Drained by the poll path into the event log, same idiom as pop_flight(). These are the only
        evidence a missed dart ever leaves — everything else in the system counts events that fired.
        """
        with self._lock:
            out, self._near_misses = self._near_misses, []
            return out

    def pop_flight(self):
        """Consume the flight (motion-peak) frames of the last emitted throw event, else None.
        Decoded on the way out (outside the lock): raw-capture buffers hold JPEG bytes, but every
        consumer of a flight frame expects BGR, same as before."""
        with self._lock:
            fl, self._flight = self._flight, None
        if fl:
            fl = {cc: to_bgr(f) for cc, f in fl.items()}
        return fl

    def _honor_live_suppress(self, new_state: FsmState, actions: list, now: float) -> list:
        """Drop trigger actions from a tick that raced a concurrent suppress()."""
        with self._lock:
            live_until = float(self._suppress_until or 0.0)
        # live_until == 0.0 means no suppress was ever armed — never drop then (a bare `now <=
        # live_until` would swallow a legitimate cue at now==0, and more importantly reads
        # "suppress active" when it is not). Only an actual future window suppresses.
        if live_until > 0.0 and now <= live_until:
            drop = {"motion_start", "flight_peak", "emit", "cooldown_rearm"}
            actions = [a for a in actions if a.get("type") not in drop]
            new_state.phase = "idle"
            new_state.low_since = 0.0
            new_state.suppress_until = live_until
            new_state.forget_blocked()
            new_state.rearm = None
        else:
            new_state.suppress_until = max(float(getattr(new_state, "suppress_until", 0.0) or 0.0),
                                           live_until)
        return actions

    def _rearm_if_blocked(self, fs: FsmState, now: float, blocked_peak: int, cur_a: int) -> int:
        """If an IGNORE cooldown was just cancelled and real motion (>= motion_thresh) already
        occurred while that cooldown was blocking the FSM, re-arm into 'moving' so the dart is
        settled and emitted instead of silently lost (one board missed 3 of 3).
        Caller holds self._lock."""
        suppressed = self._suppress_until > 0.0 and now <= self._suppress_until
        if suppressed or fs.phase != "idle" or blocked_peak < self.motion_thresh:
            return 0
        fs.phase = "moving"
        fs.apeak = max(int(fs.apeak or 0), blocked_peak)
        fs.npeak = max(float(fs.npeak or 0.0), blocked_peak / max(1, self.motion_thresh))
        fs.low_since = 0.0 if cur_a >= self.motion_thresh else now
        return blocked_peak

    def _honor_live_release(self, new_state: FsmState, actions: list,
                            now: float | None = None) -> None:
        """Re-apply an IGNORE cooldown rewind that raced this tick's write-back.

        Twin of _honor_live_suppress, pointed the other way.
        A newer emit in this tick owns last_trigger; otherwise the floor's rewind (and any
        re-arm for motion blocked during the cancelled cooldown) survives the copy that was
        taken before release_cooldown ran.
        """
        rearmed = 0
        prev_rearmed = 0
        with self._lock:
            floor = self._release_floor
            if floor is None:
                return
            emit_ref, rewound, keep, prev_rearmed = floor
            if any(a.get("type") == "emit" and a.get("landed_at") != emit_ref for a in actions):
                self._release_floor = None
                return
            if self._last_emit_landed_at == emit_ref:
                new_state.last_trigger = rewound
                new_state.forget_blocked()     # release_cooldown handled what it blocked
                if keep <= 0.0:
                    t_now = time.time() if now is None else now
                    blocked = max(prev_rearmed, int(new_state.a_run or 0))
                    rearmed = self._rearm_if_blocked(new_state, t_now, blocked,
                                                     int(new_state.a_now or 0))
            self._release_floor = None
        if rearmed and not prev_rearmed:
            self._capture_flight_pending()
            print("[monitor] re-armed after ignore (a=%d)" % rearmed, flush=True)

    def release_cooldown(self, emit_ref, *, keep_s: float | None = None):
        """Hand back a throw-cooldown minted by an IGNORE settle.

        emit_ref is that emit's landed_at. A release for any emit other than the
        latest is a no-op — a lagged worker must not rewind a newer THROW window.
        If real motion (>= motion_thresh) already landed while that cancelled cooldown
        was blocking the FSM, re-arm immediately into 'moving' so the dart is not lost.
        Returns True if last_trigger was rewound; False for missing_ref / stale
        emit; the string "no_fsm" if _fsm_state is gone (must not look like
        worker lag in cooldown_release_skipped).
        """
        if emit_ref is None:
            return False
        from trainer import params as _params
        keep = float(_params._IGNORE_COOLDOWN_S if keep_s is None else keep_s)
        rearmed = 0
        with self._lock:
            fs = self._fsm_state
            if fs is None:
                return "no_fsm"
            if self._last_emit_landed_at != emit_ref:
                return False
            now = time.time()
            rewound = now - self.cooldown_s + max(0.0, keep)
            fs.last_trigger = rewound
            fs.forget_blocked()                # re-armed below from a_run, or not at all
            latched = max(self._motion_latch.values(), default=0)
            has_live_pub = any(seq > 0 for _, _, seq in self._motion_per_cam.values())
            cur_a = (max((v for v, _, _ in self._motion_per_cam.values()), default=0)
                     if has_live_pub else int(fs.a_now or 0))
            blocked = max(int(fs.a_run or 0), latched)
            if keep <= 0.0:
                rearmed = self._rearm_if_blocked(fs, now, blocked, cur_a)
                if rearmed:
                    for c in list(self._motion_latch):
                        self._motion_latch[c] = 0
            self._release_floor = (emit_ref, rewound, keep, rearmed)
        if rearmed:
            self._capture_flight_pending()
            print("[monitor] re-armed after ignore (a=%d)" % rearmed, flush=True)
        return True

    def release_pull_cooldown(self, emit_ref) -> float | None:
        """Hand back the throw cooldown the pull's own settle started (DT_PULL_RELEASES_COOLDOWN,
): the post-pull suppress alone sets the first-dart edge.

        Call it right after suppress(), so release_cooldown's re-arm finds nothing to re-arm on.
        `emit_ref` is the pull's settle (its landed_at); any other emit (a dart thrown into the
        confirm wait) keeps its cooldown. Returns the old edge (wall clock) when one was handed
        back, None otherwise (stale or missing ref, no FSM, or the cooldown already over)."""
        if emit_ref is None:
            return None
        with self._lock:
            fs = self._fsm_state
            if fs is None or self._last_emit_landed_at != emit_ref:
                return None
            edge = float(fs.last_trigger) + float(self.cooldown_s)
        if edge <= time.time():
            return None
        return edge if self.release_cooldown(emit_ref, keep_s=0.0) is True else None

    def suppress(self, seconds: float):
        """Ignore motion + drop any pending event for `seconds` (e.g. while the hand clears
        the board after a takeout / when starting a new visit).

        Flushes the whole queue: anything parked before the hand arrived is not trustworthy.
        """
        with self._lock:
            self._events.clear()
            self._last = None
            self._flight = None
            until = time.time() + seconds
            self._suppress_until = until
            self._a_run = 0
            self._b_run = 0 if self._composite is not None else None
            for c in list(self._motion_latch):
                self._motion_latch[c] = 0
            fs = self._fsm_state
            if fs is not None:
                fs.suppress_until = until
                fs.phase = "idle"
                fs.low_since = 0.0
                fs.a_run = 0
                fs.b_run = self._b_run
                fs.forget_blocked()
                fs.rearm = None

    def set_composite(self, Hc, order=(0, 1, 2)) -> None:
        """(Re)build the board-space composite from THIS rig's own board-frame homographies. Called
        after geometry load and again on /calibrate reload. Any failure leaves B off and the driver
        degrades to maxcam — B must never block the trigger."""
        if not self.composite_on:
            return
        try:
            from trainer.composite import CompositeMotion
            comp = CompositeMotion(Hc, order=order, pixel_delta=self.pixel_delta,
                                   src_size=self.motion_size)
            with self._lock:
                self._composite = comp
                self._comp_gen += 1                        # readers drop any warp from the old maps
                self._cmask = {c: None for c in self.devices}
                self._b_run = 0
                self._b_last = 0
            print("[monitor] composite enabled (%d cams, thresh_b=%d, driver=%s)"
                  % (len(Hc), self.composite_thresh, self.driver), flush=True)
        except Exception as e:
            print("[monitor] composite unavailable (%s) — maxcam only" % e, flush=True)
            with self._lock:
                self._composite = None

    def signals(self, emitted: bool) -> dict:
        """Both trigger arms for the decision log. emitted=True (poll_throw/ignore, the FSM fired) ->
        peaks = the snapshot taken AT emit; emitted=False (detect_forced/review_add, no emit) -> peaks
        = the current running episode peak (the flight is still present). b-fields are None when B is
        off (excluded from the 2x2 downstream)."""
        with self._lock:
            has_b = self._composite is not None
            pa = self._a_last if emitted else self._a_run
            pb = (self._b_last if emitted else self._b_run) if has_b else None
            return {"motion_a": int(self._a_now),
                    "motion_b": (int(self._b_now) if self._b_now is not None else None),
                    "peak_a": int(pa),
                    "peak_b": (int(pb) if pb is not None else None),
                    "thresh_a": int(self.motion_thresh),
                    "thresh_b": int(self.composite_thresh),
                    "driver": self.driver,
                    # settle-path regression visibility: every gate-decision elog row
                    # ships the settle time of the emit it decided on (0.9.5 gate)
                    "settled_s": self._last_settled_s,
                    # landing -> visible: when the throw's motion began (the dart
                    # arriving) and when it came to rest, wall clock. Only for an emitted throw.
                    **(_times(self._last) if emitted else {})}

    @property
    def motion(self) -> int:
        """Live motion level: the MAX frame-to-frame changed-pixel count across all cameras — the same
        metric the FSM triggers on (per-cam in self._motion_per_cam). MAX, not cam0, so a dart quiet on
        cam0 but moving in another view still registers here and in the decision log.
        Public value stays RAW a_now (never the normalized trigger) so /motion.jpg and /poll stay
        on a changed-pixel scale."""
        return self._motion

    @property
    def peak_since_ref(self) -> int:
        """Max motion seen since reset_peak() — i.e. since the board was last agreed on."""
        with self._lock:
            return self._peak_since_ref

    def reset_peak(self) -> None:
        """Call whenever we accept a new picture of the board (a commit, a new reference, a
        re-baseline). From here on, 'has anything moved?' means 'since THAT'."""
        with self._lock:
            self._peak_since_ref = 0
            self._a_run = 0
            self._b_run = 0 if self._composite is not None else None
            self._fsm_state.peak_since_ref = 0
            self._fsm_state.a_run = 0
            self._fsm_state.b_run = self._b_run


    def fps(self) -> dict:
        """Per-camera measured capture rate {cam_index: fps}."""
        with self._lock:
            return {c: round(v, 1) for c, v in self._fps.items()}

    def _watchdog(self):
        """Watch per-camera fps for the half-rate latch, publish it (camera_health() -> /status),
        and in V2 act on it: re-open just the stuck camera, only while the board is quiet, a bounded
        number of times. It never restarts the process — that was the lesson of a self-inflicted
        mid-game restart. Set DT_CAM_REOPEN=0 to keep detection but not act."""
        while self._run:
            if self._stopping.wait(self._watchdog_period):   # interruptible: stop() joins with a 2s
                return                                       # timeout, a bare sleep() burned it
            if self._cam_state != "on":
                continue                  # a wake has its own, faster latch check (_waker)
            now = time.time()
            with self._lock:
                fps = dict(self._fps)
            # A camera delivering NOTHING must not read as healthy. Feed the detector a 0 so it is
            # surfaced and the re-open path (the right recovery for a replugged camera) can act.
            stale = set()
            for c in list(fps):
                last = self._last_frame_ts.get(c, 0.0)
                if last and now - last > self._stale_s:
                    fps[c] = 0.0
                    stale.add(c)
            if stale:
                with self._lock:
                    for c in stale:
                        self._fps[c] = 0.0
            low_since, stuck, health = detect_halfrate(
                fps, self._cam_low_since, now,
                frac=self._halfrate_frac, persist_s=self._halfrate_persist_s,
                recover_frac=self._halfrate_recover_frac)
            quiet = (now - self._last_motion_ts) > self._reopen_quiet_s
            newly, reopening, gaveup = [], [], []
            with self._lock:
                self._cam_low_since = low_since
                for c in health:
                    prev = self._cam_health.get(c)
                    self._cam_health[c] = health[c]
                    if c == "_global":
                        continue
                    if health[c] == "half_rate" and prev != "half_rate":
                        self._cam_stuck_n[c] = self._cam_stuck_n.get(c, 0) + 1
                        newly.append(c)
                    if health[c] == "ok" and prev != "ok":
                        self._cam_reopens[c] = 0          # latch cleared -> reset the per-latch tries
                        self._cam_gaveup.discard(c)
                for c in plan_reopens(stuck, self._cam_reopens, quiet,
                                      self._reopen_enabled, self._reopen_max):
                    self._cam_reopens[c] += 1
                    self._cam_low_since[c] = None         # fresh window: re-detect only if it stays low
                    self._reopen_req[c].set()
                    reopening.append(c)
                # stuck, re-opening exhausted, still not recovered -> surface a restart, once
                for c in stuck:
                    if (self._reopen_enabled and self._cam_reopens.get(c, 0) >= self._reopen_max
                            and c not in self._cam_gaveup):
                        self._cam_gaveup.add(c)
                        gaveup.append(c)
            for c in newly:                               # log OUTSIDE the lock (I/O)
                peers = max((v for cc, v in fps.items() if cc != c), default=0.0)
                print("[monitor] cam%s stuck at half rate: %.1f fps vs peers ~%.1f"
                      % (c, fps.get(c, 0.0), peers), flush=True)
            for c in reopening:
                print("[monitor] cam%s re-opening to clear the latch (attempt %d/%d, board quiet)"
                      % (c, self._cam_reopens[c], self._reopen_max), flush=True)
            for c in gaveup:
                print("[monitor] cam%s still half-rate after %d re-opens — a trainer restart is the "
                      "next step" % (c, self._reopen_max), flush=True)

    def camera_health(self) -> dict:
        """Per-camera health for /status + the health beat. status is ok | low | half_rate; a
        half_rate camera has held ~<85%% of its peers for the persist window — the OV9732 latch
        and the 20 fps parked state that sat above the old 60%% cut.
        stuck_count is how many times it has latched this process; reopens is how many times the
        watchdog has re-acquired it this latch to try to clear it.
        `_global.status` is ok | low_global — observe-only; never a reopen/restart trigger."""
        now = time.time()
        if self._cam_state == "asleep":
            # standby, not a fault: no "no_frames", so the low-fps banner and telemetry stay calm
            out = {str(c): {"fps": 0.0, "status": "asleep", "last_frame_age_s": None,
                            "stuck_count": self._cam_stuck_n.get(c, 0), "reopens": 0,
                            "raw": False} for c in self.devices}
            out["_global"] = {"status": "asleep"}
            return out
        with self._lock:
            out = {}
            for c in self.devices:
                last = self._last_frame_ts.get(c, 0.0)
                # no_frames is NOT half_rate: one is a camera that stopped, the other one that is
                # slow. Reporting a stopped camera as "ok" (or as merely slow) is how a rig can run
                # on two cameras and look fine — see _last_frame_ts.
                dead = bool(last and now - last > self._stale_s)
                out[str(c)] = {"fps": 0.0 if dead else round(self._fps.get(c, 0.0), 1),
                               "status": "no_frames" if dead else self._cam_health.get(c, "ok"),
                               "last_frame_age_s": (round(now - last, 1) if last else None),
                               "stuck_count": self._cam_stuck_n.get(c, 0),
                               "reopens": self._cam_reopens.get(c, 0),
                               # raw MJPEG passthrough actually running (DT_RAW_CAPTURE probed OK)
                               "raw": bool(self._raw.get(c, False))}
            out["_global"] = {"status": self._cam_health.get("_global", "ok")}
            return out

    def debug_jpeg(self, cam: int | None = None):
        """Monochrome with motion in red (a noise view) — for tuning.

        Per-camera (`_dbg_per_cam`); default cam is `_dbg_cam` (0). Not last-writer-wins on a
        shared slot — that would flicker between viewpoints.
        """
        c = self._dbg_cam if cam is None else cam
        with self._lock:
            d = self._dbg_per_cam.get(c)
        if d is None:
            return None
        g, mask = d
        vis = cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
        vis[mask > 0] = (0, 0, 255)
        cv2.putText(vis, "cam%d motion %d  (thresh %d)" % (c, self._motion, self.motion_thresh),
                    (6, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1)
        ok, buf = cv2.imencode(".jpg", vis)
        return buf.tobytes() if ok else None

    # ---- camera standby --------------------------------

    @property
    def camera_state(self) -> str:
        """on | asleep | waking | failed."""
        return self._cam_state

    def wake_info(self) -> dict:
        """The current or last wake: trigger, ms to ready, reopens, per-camera fps at ready."""
        return dict(self._wake)

    def _halt_threads(self) -> None:
        """Stop reader/FSM/watchdog/waker threads; each reader releases its own device on exit."""
        self._run = False
        self._stopping.set()
        for c in self.devices:
            self._reopen_req[c].clear()
        for t in self._threads:
            if t is not threading.current_thread():
                t.join(timeout=3.0)
        for c, t in [(t.name, t) for t in self._threads]:
            if t.is_alive() and c.startswith("reader-cam"):
                # a read() blocked on a dead device: its thread cannot release it, so do it here
                # (what stop() always did) — the device is gone anyway
                cap = self._caps.get(int(c[len("reader-cam"):]))
                try:
                    if cap is not None:
                        cap.release()
                except Exception:
                    pass
        self._threads = []

    def _reset_stream_state(self) -> None:
        """Forget everything the cameras delivered: a woken monitor starts from nothing, so no
        consumer (snapshot, settle, /status fps, readiness) can read a frame or rate from before."""
        with self._lock:
            self._caps = {}
            for c in self.devices:
                self._latest[c] = None
                self._buf[c].clear()
                self._fps[c] = 0.0
                self._last_frame_ts[c] = 0.0
                self._cam_low_since[c] = None
                self._cam_health[c] = "ok"
                self._cam_reopens[c] = 0
                self._motion_per_cam[c] = (0, 0.0, 0)
                self._motion_latch[c] = 0
                self._dbg_per_cam[c] = None
                self._cmask[c] = None
                self._opened_at[c] = 0.0
            self._cam_health["_global"] = "ok"
            self._events.clear()
            self._motion = 0
            self._flight = None
            self._flight_pending = None
            self._fsm_state = FsmState()
            self._still = None

    def sleep(self, reason: str = "timer") -> bool:
        """Close every camera; the process and its HTTP server keep running. False if already asleep."""
        with self._power_lock:
            if self._cam_state == "asleep":
                return False
            self._halt_threads()
            self._reset_stream_state()
            self._cam_state = "asleep"
            self._wake = {"slept_at": time.time(), "sleep_reason": reason}
            print("[monitor] cameras asleep (%s)" % reason, flush=True)
            return True

    def wake(self, trigger: str = "request") -> bool:
        """Open the cameras again (non-blocking): state goes "waking", and the waker thread moves it
        to "on" once every camera is ready, or to "failed". False if not asleep/failed."""
        with self._power_lock:
            if self._cam_state not in ("asleep", "failed"):
                return False
            if self._cam_state == "failed":
                self._halt_threads()
                self._reset_stream_state()
            self._stopping = threading.Event()
            self._wake = {"t0": time.time(), "trigger": trigger, "reopens": 0}
            self._cam_state = "waking"
            self.start()
            tw = threading.Thread(target=self._waker, daemon=True, name="cam-waker")
            tw.start()
            self._threads.append(tw)
            return True

    def wait_ready(self, timeout_s: float | None = None) -> str:
        """Block until the wake ends (or the timeout) and return the state. Never call it while
        holding scoring_lock: a wake takes seconds."""
        end = time.time() + (self.wake_timeout_s + 1.0 if timeout_s is None else timeout_s)
        while self._cam_state == "waking" and time.time() < end:
            time.sleep(0.05)
        return self._cam_state

    def _wake_ready(self, now: float) -> tuple[bool, list]:
        """(every camera ready, cameras still latched past WAKE_LATCH_S since their open)."""
        ready, latched = True, []
        with self._lock:
            fps = dict(self._fps)
        for c in self.devices:
            opened = self._opened_at.get(c, 0.0)
            age = now - opened if opened else 0.0
            ok = fps.get(c, 0.0) >= WAKE_READY_FPS and age >= self.wake_settle_s
            if not ok:
                ready = False
                if opened and age >= WAKE_LATCH_S + 1.0 and fps.get(c, 0.0) < WAKE_READY_FPS:
                    latched.append(c)
        return ready, latched

    def _waker(self):
        """The wake's own checker: every WAKE_TICK_S, done when every camera is ready; a camera still
        below WAKE_READY_FPS WAKE_LATCH_S into its window is re-opened by its reader (the same path
        the watchdog uses, but now, not 10 s later). Timeout or too many re-opens -> "failed"."""
        w = self._wake
        while self._run and self._cam_state == "waking":
            if self._stopping.wait(WAKE_TICK_S):
                return
            now = time.time()
            ready, latched = self._wake_ready(now)
            if ready:
                with self._lock:
                    fps = {str(c): round(self._fps.get(c, 0.0), 1) for c in self.devices}
                w.update(result="ready", ms=int((now - w["t0"]) * 1000), fps=fps)
                self._cam_state = "on"
                break
            for c in latched:
                if w["reopens"] >= self.wake_max_reopens:
                    break
                w["reopens"] += 1
                self._opened_at[c] = now          # the reader re-stamps it when the re-open lands
                self._reopen_req[c].set()
            if now - w["t0"] >= self.wake_timeout_s:
                with self._lock:
                    fps = {str(c): round(self._fps.get(c, 0.0), 1) for c in self.devices}
                bad = [str(c) for c in self.devices if fps[str(c)] < WAKE_READY_FPS]
                w.update(result="failed", ms=int((now - w["t0"]) * 1000), fps=fps, cameras=bad)
                self._cam_state = "failed"
                break
        cb = self.on_wake_done
        if cb is not None and w.get("result"):
            try:
                cb(dict(w))
            except Exception as e:  # noqa: BLE001 — a listener must never kill the waker
                print("[monitor] wake listener failed: %s" % e, flush=True)

    def stop(self):
        """Stop all reader threads and release the cameras."""
        self._run = False
        self._stopping.set()
        for t in self._threads:
            t.join(timeout=2.0)
        for cap in self._caps.values():
            cap.release()
