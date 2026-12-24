"""Canonical board-space warp (Phase 0, Approach A, Component 1).

A fixed top-down orthographic image in board-mm. board_mm_to_canonical_affine
defines S: board-mm [x,y,1] -> canonical-pixel [u,v,1], with the origin at the
image centre, +x right, and +y UP (so the pixel row v increases downward => y
is flipped). Warping a camera frame into canonical space composes S with the
camera's pixel->board-mm homography H:  canonical_px = S @ H @ camera_px.
"""
from __future__ import annotations

import cv2
import numpy as np

DEFAULT_EXTENT_MM = 200.0       # canvas covers +/- this in x and y (board edge ~170 mm)
DEFAULT_SIZE_PX = 800           # square canonical image (~0.5 mm/px)


def board_mm_to_canonical_affine(extent_mm: float = DEFAULT_EXTENT_MM,
                                 size_px: int = DEFAULT_SIZE_PX) -> np.ndarray:
    """3x3 affine: board-mm [x,y,1] -> canonical pixel [u,v,1].

    x in [-extent, +extent] -> u in [0, size]; y in [-extent, +extent] ->
    v in [size, 0] (y up maps to v down).
    """
    s = size_px / (2.0 * extent_mm)             # pixels per mm
    c = size_px / 2.0
    return np.array([[s,   0.0, c],
                     [0.0, -s,  c],
                     [0.0, 0.0, 1.0]], dtype=np.float64)


def warp_camera_to_canonical(frame: np.ndarray, H: np.ndarray,
                             extent_mm: float = DEFAULT_EXTENT_MM,
                             size_px: int = DEFAULT_SIZE_PX,
                             undistort_spec: dict | None = None) -> np.ndarray:
    """Warp a camera frame into the canonical board image.

    H: pixel->board-mm homography. When the cal was solved on undistorted frames
    (calibration.json ``pixel_space: "undistorted"``), pass the stamped ``undistort``
    spec so the raw frame is remapped into that space first — otherwise the warp
    applies H to the wrong pixel lattice and rings/sectors shear.
    Returns a (size_px, size_px) image (same channel layout as `frame`).
    """
    if undistort_spec is not None:
        from calibration.undistort import undistort_image
        frame = undistort_image(frame, undistort_spec)
    S = board_mm_to_canonical_affine(extent_mm, size_px)
    M = S @ np.asarray(H, dtype=np.float64)
    return cv2.warpPerspective(frame, M, (size_px, size_px))
