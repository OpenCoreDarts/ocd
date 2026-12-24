"""Per-view dart shaft-line fitting (robust) + confidence.

The board-contact pixel is often occluded or below the diff threshold for
darts angled away from a camera, but the 2D shaft axis is recoverable in
every view (flight + barrel are symmetric about it).  This module fits that
axis robustly and scores how trustworthy it is; the triangulation scorer
back-projects confident lines to 3D planes and intersects them
(calibration/triangulate.py).

Confidence is the product of three [0, 1] factors:
- elongation  (span along the axis / span across it; 1 when >= 8x)
- axis length (1 when the blob spans >= 200 px)
- straightness (penalises large perpendicular-residual RMS vs the span)

A dart pointing straight at the camera (short round blob — the BULL case)
scores low by construction and the scorer falls back to point triangulation.
"""
from __future__ import annotations

from typing import Optional

import cv2
import numpy as np

from calibration.tip_extract import dart_blob


def fit_dart_line(
    pts: Optional[np.ndarray],
) -> Optional[tuple[np.ndarray, np.ndarray, float]]:
    """Fit a robust 2D line to blob pixels.

    Parameters
    ----------
    pts: (N, 2) float32 array of (x, y) pixel coordinates, or None.

    Returns
    -------
    (point, direction, confidence) — point (2) on the line, direction (2)
    unit vector (sign arbitrary), confidence in [0, 1].  None if pts is None
    or has fewer than 5 points.
    """
    if pts is None or len(pts) < 5:
        return None

    return fit_dart_line_from_raw(pts, cv2.fitLine(pts, cv2.DIST_HUBER, 0, 0.01, 0.01))


def fit_dart_line_from_raw(pts, raw) -> tuple[np.ndarray, np.ndarray, float]:
    """fit_dart_line's result from a `cv2.fitLine(pts, DIST_HUBER, 0, 0.01, 0.01)` a caller already
    ran on these exact pixels (model.infer.blob_pixels_merged fits the largest patch to decide the
    merge): the same numbers without fitting twice."""
    vx, vy, x0, y0 = np.asarray(raw).flatten()
    direction = np.array([vx, vy], dtype=np.float64)
    direction /= np.linalg.norm(direction)
    point = np.array([x0, y0], dtype=np.float64)
    return point, direction, line_confidence(pts, point, direction)


def line_confidence(pts, point, direction, span_override: float | None = None) -> float:
    """How much a fitted line through `pts` looks like a dart shaft, in [0, 1]:
    elongation x span x straightness. The ONE definition — model/geometry_tip scores its own line
    fits with it too, so retuning the live detector cannot silently drift from the replay.

    span_override: take the span term from another pixel set (geometry_tip's huber_shaft fits the
    tip-side part only, which is short by construction and would always fail the span term)."""
    rel = np.asarray(pts, np.float64) - point
    proj = rel @ direction
    perp = rel @ np.array([-direction[1], direction[0]])

    span = float(proj.max() - proj.min())
    perp_span = float(perp.max() - perp.min())
    rms = float(np.sqrt(np.mean(perp**2)))

    elong = span / max(perp_span, 1e-6)
    c_elong = float(np.clip((elong - 2.0) / 6.0, 0.0, 1.0))
    c_span = float(np.clip(((span if span_override is None else span_override) - 40.0) / 160.0,
                           0.0, 1.0))
    c_straight = float(np.clip(1.0 - 4.0 * rms / max(span, 1e-6), 0.0, 1.0))
    return c_elong * c_span * c_straight


def extract_line(anchor_dir: str, cam: int, session: str) -> Optional[dict]:
    """Fit the shaft line for one anchor frame.

    Returns ``{"point": [x, y], "dir": [dx, dy], "confidence": float}`` in
    raw pixel coordinates, or None.  NOTE: the fit happens in *distorted*
    pixel space; with the current estimated intrinsics distortion is zero so
    this is exact.  When real (distorted) intrinsics land, refitting on
    undistorted points is a known refinement.
    """
    blob = dart_blob(anchor_dir, cam, session)
    if blob is None:
        return None
    res = fit_dart_line(blob[0])
    if res is None:
        return None
    point, direction, conf = res
    return {
        "point": [float(point[0]), float(point[1])],
        "dir": [float(direction[0]), float(direction[1])],
        "confidence": float(conf),
    }
