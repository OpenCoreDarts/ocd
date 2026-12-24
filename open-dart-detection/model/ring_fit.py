"""The part of the calibration fit a BOARD runs: do a calibration's rings land on the real board?

Share of the projected double (166 mm) and treble (103 mm) rings on the coloured band (S > 90 and
V > 60) of an empty-board frame, the worse of the two. The rig's
calibration result page and moved-camera check (trainer/camera_fit.py) share ONE definition. It
ships in the trainer package and imports no other `model` module.
"""
from __future__ import annotations

import cv2
import numpy as np

from calibration.undistort import board_to_pixel

BROKEN_BELOW = 0.35
_ANGLES = np.radians(np.arange(0, 360, 2.0))


def ring_on_band(img, H, spec, radius) -> float:
    """Share of the ring at `radius` mm landing on saturated pixels; NaN if too little of it is in the frame."""
    if spec is None:
        p = np.c_[radius * np.cos(_ANGLES), radius * np.sin(_ANGLES), np.ones_like(_ANGLES)] @ np.linalg.inv(H).T
        uv = p[:, :2] / p[:, 2:]
    else:
        pts = [board_to_pixel(H, spec, (radius * np.cos(a), radius * np.sin(a))) for a in _ANGLES]
        uv = np.array([q if q is not None else (-1.0, -1.0) for q in pts])
    h, w = img.shape[:2]
    uv = uv[(uv[:, 0] >= 0) & (uv[:, 0] < w) & (uv[:, 1] >= 0) & (uv[:, 1] < h)].astype(int)
    if len(uv) < 50:
        return float("nan")
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)[uv[:, 1], uv[:, 0]]
    return float(((hsv[:, 1] > 90) & (hsv[:, 2] > 60)).mean())


def score_camera(frames, H, spec) -> float:
    """frames: BGR images of the board. NaN when none could be measured."""
    scores = []
    for img in frames:
        pair = [ring_on_band(img, H, spec, r) for r in (166.0, 103.0)]
        if not np.isnan(pair).any():
            scores.append(min(pair))
    return float(np.median(scores)) if scores else float("nan")
