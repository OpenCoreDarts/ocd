"""Camera extrinsics: per-camera solvePnP + T20-orientation solver.

Public API
----------
ray_to_board(K, dist, R, t, px) -> (x_mm, y_mm)
    Back-project a single image pixel to the board plane (z=0).

build_camera_extrinsics(cam, t20_tip_px, K, dist) -> dict
    Run the brute-force T20-orientation loop for one camera and return
    {"R", "t", "P", "reproj_px", "offset"}.
"""
import math

import cv2
import numpy as np

from calibration.board_model import DOUBLE_OUTER_MM, TRIPLE_OUTER_MM, score_at
from calibration.io_util import averaged_empty_board
from calibration.rings import detect_rings
from calibration.wires import detect_spokes


# Geometry helpers

def _boundary_world(j: int) -> list:
    """World-space point on the outer-double boundary for wire index j (0-based).

    The canonical T20 wire sits at 81° in world coordinates; each subsequent
    wire is 18° clockwise (i.e. −18° in standard math angle).
    """
    a = math.radians(81 - 18 * j)
    return [DOUBLE_OUTER_MM * math.cos(a), DOUBLE_OUTER_MM * math.sin(a), 0.0]


def _derived_double(rings: dict) -> dict:
    """Derive a double-ring ellipse from the detected triple-ring ellipse.

    The double ring was often partially occluded during detection, so we
    recompute it analytically from the triple ring by scaling the axes by
    DOUBLE_OUTER_MM / TRIPLE_OUTER_MM (same projected centre + angle).
    """
    te = rings["triple_outer"]
    s = DOUBLE_OUTER_MM / TRIPLE_OUTER_MM
    return {
        "center": te["center"],
        "axes": (te["axes"][0] * s, te["axes"][1] * s),
        "angle": te["angle"],
    }


# Public API

def ray_to_board(K: np.ndarray, dist: np.ndarray,
                 R: np.ndarray, t: np.ndarray,
                 px) -> tuple[float, float]:
    """Back-project an image pixel to the board plane (z=0).

    Parameters
    ----------
    K: (3, 3) camera matrix.
    dist: distortion coefficients (passed to cv2.undistortPoints).
    R: (3, 3) rotation matrix (world→camera).
    t: (3, 1) or (3) translation vector.
    px: image point [u, v] (pixels).

    Returns
    -------
    (x_mm, y_mm) board-plane coordinates in millimetres.
    """
    u = cv2.undistortPoints(
        np.array(px, dtype=np.float64).reshape(1, 1, 2),
        K, dist, P=K,
    ).reshape(2)
    Kinv = np.linalg.inv(K)
    d_cam = Kinv @ np.array([u[0], u[1], 1.0])
    C = (-R.T @ t).flatten()      # camera centre in world coords
    d = (R.T @ d_cam).flatten()   # ray direction in world coords
    s = -C[2] / d[2]
    p = C + s * d
    return float(p[0]), float(p[1])


def build_camera_extrinsics(
    cam: int,
    t20_tip_px,
    K: np.ndarray,
    dist: np.ndarray,
) -> dict:
    """Compute extrinsics for one camera via solvePnP + T20-sector orientation.

    Strategy
    --------
    1. Detect the bull ellipse + wire endpoints from the averaged empty board.
    2. Sort the 20 wire endpoints by their image angle around the bull centre.
    3. For each of the 20 possible cyclic offsets *j* (0–19):
       - Assign world points: bull → (0,0,0); wire[i] → boundary_world((j+i)%20).
       - Run cv2.solvePnP (ITERATIVE).
       - Back-project the T20-anchor tip pixel to the board plane.
       - Check whether the resulting board label is in sector 20.
    4. Pick the offset where the T20 tip lands in sector 20 (ties broken by
       lowest reprojection error).

    Parameters
    ----------
    cam: camera index 0–2.
    t20_tip_px: [u, v] pixel of a known T20 dart tip (used only for
                  orientation disambiguation, NOT for scoring).
    K: (3, 3) camera intrinsic matrix.
    dist: distortion coefficients.

    Returns
    -------
    dict with keys:
      "R": (3, 3) rotation matrix
      "t": (3, 1) translation vector
      "P": (3, 4) projection matrix  K @ [R | t]
      "reproj_px": mean reprojection error (pixels)
      "offset": winning cyclic offset j (0–19)
    """
    img = averaged_empty_board(cam)
    rings = detect_rings(img, cam)
    bx, by = rings["bull"]["center"]

    double_ell = _derived_double(rings)
    sp = detect_spokes(img, (bx, by), double_ell, cam)
    eps = np.array(sp["endpoints"], dtype=np.float64)

    # Sort endpoints by image-space angle around the bull centre (ascending).
    eps = eps[np.argsort(np.arctan2(eps[:, 1] - by, eps[:, 0] - bx))]

    best = None
    for off in range(20):
        world = np.array(
            [[0.0, 0.0, 0.0]] + [_boundary_world((off + i) % 20) for i in range(20)],
            dtype=np.float32,
        )
        imgp = np.array([[bx, by]] + eps.tolist(), dtype=np.float32)

        ok, rvec, tvec = cv2.solvePnP(
            world, imgp, K, dist, flags=cv2.SOLVEPNP_ITERATIVE
        )
        if not ok:
            continue

        R, _ = cv2.Rodrigues(rvec)
        lbl = score_at(*ray_to_board(K, dist, R, tvec, t20_tip_px))
        sec20 = None if lbl in ("MISS", "BULL", "25") else int(lbl[1:])

        proj, _ = cv2.projectPoints(world, rvec, tvec, K, dist)
        reproj = float(np.linalg.norm(proj.reshape(-1, 2) - imgp, axis=1).mean())

        # Primary sort key: correct sector first (0 if sec20==20, else 1).
        key = (0 if sec20 == 20 else 1, reproj)
        if best is None or key < best[0]:
            best = (key, R, tvec, K @ np.hstack([R, tvec]), reproj, off, sec20)

    if best is None:
        raise RuntimeError(f"solvePnP failed for all offsets on cam{cam}")

    _, R, tvec, P, reproj, off, sec20 = best
    return {
        "R": R,
        "t": tvec,
        "P": P,
        "reproj_px": reproj,
        "offset": off,
    }
