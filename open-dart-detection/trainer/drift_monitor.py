"""Passive cross-camera agreement drift monitor.

All three cameras warp into the same board frame, so a real dart's per-camera tip
estimates should agree. A camera that moved is the persistent odd one out.

Never auto-recalibrates. The only product action is a nudge: "cam N may have
moved — run drift check / recalibrate".

On by default since 0.11.82; DT_DRIFT_MONITOR=0 turns it off. It is
DIAGNOSTIC ONLY: /status.calibration.agreement and a `drift_observe` decision-log line. It never
changes a score or a label and the player sees nothing from it — the player's "a camera moved"
notice is trainer/camera_fit.py. One sample per visit is too noisy to warn a
player on (17-56 mm single samples on a still, freshly calibrated board).
observe() runs on a background thread (pipeline/score.py drift_observe_async) while /status
reads snapshot(), so both hold the monitor's lock.
"""
from __future__ import annotations

import math
import threading
from collections import deque
import numpy as np

from calibration.undistort import map_pixel_to_board
from trainer import params


def tips_from_pixels(pixels: dict, homographies: dict, undistort_specs: dict | None = None) -> dict:
    """Warp each camera's pixel tip into board-mm via that camera's H.

    This is the sketch in: per-throw localisations, not the empty-board
    re-solve. A missing / unmappable cam is omitted, not invented.
    """
    specs = undistort_specs or {}
    out = {}
    for cam, uv in pixels.items():
        if uv is None:
            continue
        H = homographies.get(cam)
        if H is None:
            continue
        mapped = map_pixel_to_board(np.asarray(H, dtype=np.float64),
                                    float(uv[0]), float(uv[1]), specs.get(cam))
        if mapped is not None:
            out[int(cam)] = (float(mapped[0]), float(mapped[1]))
    return out


def tips_from_frames(frames: dict, prev_frames: dict, cal_root) -> dict:
    """Per-camera board-mm tips for one committed throw from the LIVE in-memory
    frames (cur vs the throw's prev frames), via the SAME blob+line core the
    offline path uses (model.infer.cam_tip_board_mm — mapped with
    map_pixel_to_board over the composed H, same contract as inference).

    A camera with no usable blob / line / mapping is omitted, not invented.
    Lazy import: model.infer is only pulled in when the monitor actually runs."""
    from model.infer import cam_tip_board_mm

    out = {}
    for cam in sorted(set(frames) & set(prev_frames)):
        try:
            cam_i = int(cam)
        except (TypeError, ValueError):
            continue
        tip = cam_tip_board_mm(frames[cam], prev_frames[cam], cal_root, cam_i)
        if tip is not None:
            out[cam_i] = (float(tip[0]), float(tip[1]))
    return out


def residuals_mm(tips: dict) -> dict:
    """Per-camera distance (mm) to the robust consensus (median of all tips).

    With three cameras the median ignores one outlier, so a drifted camera
    cannot pull the reference toward itself. Needs at least two tips.
    """
    pts = [(c, xy) for c, xy in tips.items() if xy is not None]
    if len(pts) < 2:
        return {}
    mx = float(np.median([p[0] for _, p in pts]))
    my = float(np.median([p[1] for _, p in pts]))
    return {c: math.hypot(p[0] - mx, p[1] - my) for c, p in pts}


def odd_camera(residuals: dict) -> int | None:
    """The camera with the largest residual. Needs three: with two tips the median is their
    midpoint, both residuals are equal, and neither camera is the odd one."""
    if len(residuals) < 3:
        return None
    return max(residuals, key=lambda c: residuals[c])


class DriftMonitor:
    """Rolling per-camera median residual. Flags a persistent single-camera outlier.

    A one-off bad throw (transient, any camera) does not warn. A camera whose
    residual stays above `warn_mm` for `min_hits` of the last `window` throws
    does — that's a move, not a noisy dart.
    """

    def __init__(self, window: int = 8, warn_mm: float = 8.0, min_hits: int = 4):
        self.window = int(window)
        self.warn_mm = float(warn_mm)
        self.min_hits = int(min_hits)
        self._hist: dict[int, deque] = {}
        self._lock = threading.Lock()

    def observe(self, tips: dict) -> dict:
        with self._lock:
            return self._observe(tips)

    def _observe(self, tips: dict) -> dict:
        res = residuals_mm(tips)
        # Only a three-camera sample can say which camera disagrees. A two-camera one is logged
        # (per_cam_mm) but adds no hit: the 37.0/37.0 pair counted for
        # both cameras and flagged cam 0 on a board recalibrated minutes before.
        if len(res) >= 3:
            for cam, val in res.items():
                hist = self._hist.setdefault(cam, deque(maxlen=self.window))
                hist.append(float(val))
        flagged = None
        for cam, hist in self._hist.items():
            if len(hist) < self.min_hits:
                continue
            recent = list(hist)[-self.window:]
            hits = sum(1 for v in recent if v >= self.warn_mm)
            if hits >= self.min_hits:
                flagged = cam
                break
        nudge = None
        if flagged is not None:
            nudge = ("cam %d may have moved — run drift check / recalibrate"
                     % flagged)
        return {
            "enabled": True,
            "per_cam_mm": {str(k): round(v, 2) for k, v in res.items()},
            "odd_camera": odd_camera(res),
            "flagged": flagged,
            "nudge": nudge,
            "window": self.window,
            "warn_mm": self.warn_mm,
        }

    def snapshot(self) -> dict:
        with self._lock:
            return self._snapshot()

    def _snapshot(self) -> dict:
        last = {}
        for cam, hist in self._hist.items():
            if hist:
                last[str(cam)] = round(float(np.median(hist)), 2)
        flagged = None
        for cam, hist in self._hist.items():
            if len(hist) < self.min_hits:
                continue
            hits = sum(1 for v in hist if v >= self.warn_mm)
            if hits >= self.min_hits:
                flagged = cam
                break
        return {
            "enabled": True,
            "rolling_median_mm": last,
            "flagged": flagged,
            "nudge": (None if flagged is None else
                      "cam %d may have moved — run drift check / recalibrate" % flagged),
        }


def maybe_build(enabled: bool | None = None) -> DriftMonitor | None:
    if enabled is None:
        enabled = params.DRIFT_MONITOR
    if not enabled:
        return None
    return DriftMonitor(window=params.DRIFT_WINDOW, warn_mm=params.DRIFT_WARN_MM,
                        min_hits=params.DRIFT_MIN_HITS)
