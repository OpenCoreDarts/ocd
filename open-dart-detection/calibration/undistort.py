"""Lens-distortion helpers — OpenCV Brown–Conrady via the per-camera checkerboard JSONs.

Contract
--------
When a calibration is solved on an *undistorted* frame, the stored homography maps
**undistorted pixels → board-mm**. Every runtime consumer must then either:

  * remap full frames with ``undistort_image`` before ``warpPerspective`` / detect, or
  * push tip/blob points through ``undistort_points`` before ``H @ p``.

Legacy calibrations without ``pixel_space: "undistorted"`` keep working as raw-pixel H.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any, Optional

import cv2
import numpy as np

# Keep all source pixels; crop FOV slightly rather than inventing black borders
# (alpha=1 was warping the LED ring into nonsense on these OV9732 coeffs).
DEFAULT_ALPHA = 0.0


def as_K(spec: dict) -> np.ndarray:
    return np.asarray(spec["K"], dtype=np.float64).reshape(3, 3)


def as_dist(spec: dict) -> np.ndarray:
    return np.asarray(spec["dist"], dtype=np.float64).reshape(-1)


def as_newK(spec: dict) -> np.ndarray:
    return np.asarray(spec["newK"], dtype=np.float64).reshape(3, 3)


def distortion_is_meaningful(dist) -> bool:
    d = np.asarray(dist, dtype=np.float64).ravel()
    return bool(d.size) and float(np.max(np.abs(d))) > 1e-9


def build_undistort_spec(
    K: np.ndarray,
    dist: np.ndarray,
    image_size: tuple[int, int],
    alpha: float = DEFAULT_ALPHA,
) -> Optional[dict[str, Any]]:
    """Build a serialisable undistort spec, or None if dist is effectively zero.

    image_size is (width, height) — OpenCV convention.
    """
    K = np.asarray(K, dtype=np.float64).reshape(3, 3)
    dist = np.asarray(dist, dtype=np.float64).reshape(-1)
    if not distortion_is_meaningful(dist):
        return None
    w, h = int(image_size[0]), int(image_size[1])
    newK, _roi = cv2.getOptimalNewCameraMatrix(K, dist, (w, h), float(alpha), (w, h))
    return {
        "K": K.tolist(),
        "dist": dist.tolist(),
        "newK": np.asarray(newK, dtype=np.float64).tolist(),
        "alpha": float(alpha),
        "image_size": [w, h],
    }


def spec_for_camera(cam: int, image_size: tuple[int, int] = (1280, 720),
                    alpha: float = DEFAULT_ALPHA) -> Optional[dict[str, Any]]:
    """Load checkerboard (or estimated) intrinsics and build a spec. None if zero dist."""
    from calibration.intrinsics import load_for_camera
    K, dist = load_for_camera(cam)
    return build_undistort_spec(K, dist, image_size, alpha=alpha)


@lru_cache(maxsize=12)
def _maps(K_key: tuple, dist_key: tuple, newK_key: tuple, w: int, h: int):
    K = np.array(K_key, dtype=np.float64).reshape(3, 3)
    dist = np.array(dist_key, dtype=np.float64)
    newK = np.array(newK_key, dtype=np.float64).reshape(3, 3)
    return cv2.initUndistortRectifyMap(K, dist, None, newK, (w, h), cv2.CV_32FC1)


def _maps_from_spec(spec: dict):
    w, h = spec["image_size"]
    K = as_K(spec)
    dist = as_dist(spec)
    newK = as_newK(spec)
    return _maps(tuple(K.ravel()), tuple(dist.ravel()), tuple(newK.ravel()), int(w), int(h))


def undistort_image(img: np.ndarray, spec: Optional[dict]) -> np.ndarray:
    """Remap a BGR/RGB/gray frame into the undistorted pixel space of `spec`.

    If `spec` is None, returns `img` unchanged (legacy / zero-dist path).
    """
    if spec is None:
        return img
    h, w = img.shape[:2]
    sw, sh = spec["image_size"]
    if (w, h) != (int(sw), int(sh)):
        # Rebuild maps for this size (rare — cams are fixed 1280×720).
        K, dist = as_K(spec), as_dist(spec)
        newK2, _ = cv2.getOptimalNewCameraMatrix(K, dist, (w, h), float(spec.get("alpha", 0.0)), (w, h))
        map1, map2 = cv2.initUndistortRectifyMap(K, dist, None, newK2, (w, h), cv2.CV_32FC1)
    else:
        map1, map2 = _maps_from_spec(spec)
    return cv2.remap(img, map1, map2, interpolation=cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_CONSTANT)


def undistort_points(pts: np.ndarray, spec: Optional[dict]) -> np.ndarray:
    """Map Nx2 raw-pixel points into the undistorted image (same space as undistort_image).

    Returns Nx2 float64. `spec is None` → identity.
    """
    pts = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
    if spec is None or len(pts) == 0:
        return pts.copy()
    raw = pts.reshape(-1, 1, 2).astype(np.float64)
    und = cv2.undistortPoints(raw, as_K(spec), as_dist(spec), P=as_newK(spec))
    return und.reshape(-1, 2)


def map_pixel_to_board(H: np.ndarray, px: float, py: float,
                       spec: Optional[dict] = None) -> Optional[tuple[float, float]]:
    """pixel (raw camera) → board-mm via optional undistort then H (pixel→mm)."""
    if spec is not None:
        u = undistort_points(np.array([[px, py]], dtype=np.float64), spec)[0]
        px, py = float(u[0]), float(u[1])
    v = np.asarray(H, dtype=np.float64).reshape(3, 3) @ np.array([px, py, 1.0])
    if abs(v[2]) < 1e-9:
        return None
    return (float(v[0] / v[2]), float(v[1] / v[2]))


def board_to_pixel(H, spec, mm) -> np.ndarray | None:
    """Raw camera pixel of a board point: Newton on the forward map, so distortion needs no second formula.

    A board calls it for the ring-fit score (model/ring_fit.py)."""
    g = np.linalg.inv(np.asarray(H, float)) @ np.array([mm[0], mm[1], 1.0])
    uv = g[:2] / g[2]
    def f(p):
        return np.array(map_pixel_to_board(H, float(p[0]), float(p[1]), spec), float)
    for _ in range(12):
        e = np.asarray(mm, float) - f(uv)
        if np.linalg.norm(e) < 0.01:
            return uv
        J = np.column_stack([f(uv + (1, 0)) - f(uv), f(uv + (0, 1)) - f(uv)])
        uv = uv + np.linalg.solve(J, e)
    return None


# Board-plane calibrate default: do NOT apply checkerboard undistort.
# OV9732 board-measured k≈0; cam0's high-order poly inflates a differently-aimed
# framing by ~38% and kills wires. Opt in only with a gate.
_MAX_BOARD_SCALE_INFLATE = 1.15


def prepare_board_image(
    img: np.ndarray,
    cam: int,
    *,
    use_undistort: bool = False,
) -> tuple[np.ndarray, str, Optional[dict], dict]:
    """Choose pixel space for empty-board detect/solve.

    Parameters
    ----------
    img: raw camera RGB/BGR uint8.
    cam: camera index (loads checkerboard JSON if any).
    use_undistort: if False (product default), always return raw.
                    if True, apply checkerboard undistort only when a sanity
                    gate says the board did not inflate / vanish.

    Returns
    -------
    work, pixel_space ("raw"|"undistorted"), ud_spec or None, gate dict
    """
    h, w = img.shape[:2]
    ud = spec_for_camera(cam, image_size=(w, h))
    gate: dict = {"use_undistort_requested": bool(use_undistort), "applied": False}
    if not use_undistort or ud is None:
        gate["reason"] = "prefer_raw" if not use_undistort else "no_distortion_coeffs"
        return img, "raw", None, gate

    und = undistort_image(img, ud)
    # Sanity: triple-ellipse mean axis must not grow >15% (one board's cam0 blew up ~38%).
    try:
        from calibration.rings import detect_rings
        r_raw = detect_rings(img, cam=cam, overlay_root=None)
        r_und = detect_rings(und, cam=cam, overlay_root=None)
    except Exception as e:  # pragma: no cover
        gate.update({"ok": False, "reason": f"ring_detect_error:{e}"})
        return img, "raw", None, gate

    if r_raw.get("triple_outer") is None and r_und.get("triple_outer") is not None:
        gate.update({"ok": True, "reason": "raw_rings_failed_undistort_ok", "applied": True})
        return und, "undistorted", ud, gate
    if r_und.get("triple_outer") is None:
        gate.update({"ok": False, "reason": "undistort_killed_rings"})
        return img, "raw", None, gate
    if r_raw.get("triple_outer") is None:
        gate.update({"ok": True, "reason": "raw_also_failed", "applied": True})
        return und, "undistorted", ud, gate

    ax_r = 0.5 * (r_raw["triple_outer"]["axes"][0] + r_raw["triple_outer"]["axes"][1])
    ax_u = 0.5 * (r_und["triple_outer"]["axes"][0] + r_und["triple_outer"]["axes"][1])
    scale = float(ax_u / max(ax_r, 1e-6))
    gate["triple_axis_scale"] = scale
    if scale > _MAX_BOARD_SCALE_INFLATE:
        gate.update({"ok": False, "reason": "board_inflated", "applied": False})
        return img, "raw", None, gate
    gate.update({"ok": True, "reason": "undistort_ok", "applied": True})
    return und, "undistorted", ud, gate
