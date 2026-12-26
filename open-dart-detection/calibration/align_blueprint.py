"""Rigid dartboard blueprint alignment.

Mental model (matches the aligntest 5-point ellipse lab + good wire detection)
---------------------------------------------------------------------------
The board is a **known rigid planar figure**. Calibration is *not* "fit every
ring independently". It is:

  1. Find the **radial wires** (angles) — already strong.
  2. Fit **one free ellipse** to the outer double rim (5 DOF; ≥5 points).
     Concentric circles on the board project to *non*-concentric ellipses under
     perspective — never scale the triple ellipse by 170/107 about the same centre.
  3. Optionally refine the **triple** the same way (inner R/G band).
  4. **Intersect** each wire ray (from the bull) with those ellipses → anchors.
  5. Solve **one** plane map (homography H) or, if K is known, **solvePnP**.
  6. Draw the virtual board by **projecting the model** through H (or P=K[R|t]).
     No mid-single valley hacks, no free double radius per ray after that.

Why H and not always 3D
-----------------------
A plane homography is the pixel↔board-mm map on z=0 (8 DOF, ≥4 labeled points).
With known intrinsics K, solvePnP(R,t) is the same plane pose in 3D and is nicer
for multi-view triangulation. Product path today is H (arbitrary cameras, board-
only calib); this module can emit both when K is available.

See also:
(aligntest experiment, kill list of free-radius thrashing).
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np

from calibration.board_model import DOUBLE_OUTER_MM, TRIPLE_OUTER_MM
from calibration.homography import (
    BOUNDARY_DEG,
    ray_ellipse_point,
    MAX_MISSING_WIRES,
    solve_from_detected_wires,
)
from calibration.rings import detect_rings
from calibration.wires import detect_spokes, _ellipse_radius_at


def _fit_ring_ellipses_from_color(
    img_rgb: np.ndarray,
    bull: tuple[float, float],
    triple_prior: dict,
) -> tuple[Optional[dict], Optional[dict], dict[str, Any]]:
    """Free ellipses for triple/double outer from R/G band outer edges.

    Same idea as aligntest: enough points on the rim determine a unique ellipse.
    Centres are free (leave the bull) — required under perspective.
    """
    from calibration.wire_color_check import (
        _ellipse_from_pts,
        _rg_segments_along_ray,
        _triple_double_from_rg_segs,
    )

    bx, by = float(bull[0]), float(bull[1])
    hsv = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2HSV)
    gray = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    tri_cloud: list[tuple[float, float]] = []
    dbl_cloud: list[tuple[float, float]] = []

    for deg in range(0, 360, 3):
        ang = math.radians(float(deg))
        r_te = float(_ellipse_radius_at(triple_prior, ang))
        r_hi = max(r_te * 2.35, r_te + 80.0)
        r_lo = max(40.0, r_te * 0.50)
        segs = _rg_segments_along_ray(hsv, bx, by, ang, r_lo=r_lo, r_hi=r_hi)
        rt, rd = _triple_double_from_rg_segs(
            segs, gray, bx, by, ang, r_tri_expect=r_te, r_board_hi=r_hi,
        )
        if rt is not None and abs(rt - r_te) <= r_te * 0.40:
            tri_cloud.append((bx + rt * math.cos(ang), by + rt * math.sin(ang)))
        if (
            rd is not None
            and rt is not None
            and rd >= rt + 10.0
            and 1.15 <= (rd / max(rt, 1.0)) <= 2.50
        ):
            dbl_cloud.append((bx + rd * math.cos(ang), by + rd * math.sin(ang)))

    te = _ellipse_from_pts(tri_cloud)
    de = _ellipse_from_pts(dbl_cloud)
    info = {
        "n_triple_cloud": len(tri_cloud),
        "n_double_cloud": len(dbl_cloud),
        "triple_ell": te,
        "double_ell": de,
    }
    return te, de, info


def _wire_angles_from_spokes(
    img_rgb: np.ndarray,
    bull: tuple[float, float],
    triple_ellipse: dict,
    double_ellipse: dict,
    cam: int,
    overlay_root=None,
) -> list[float]:
    """Image-space angles of measured sector wires (no gap-fill)."""
    bx, by = float(bull[0]), float(bull[1])
    sp = detect_spokes(
        img_rgb, (bx, by), double_ellipse, cam=cam,
        triple_ellipse=triple_ellipse, overlay_root=overlay_root,
    )
    ends = sp.get("detected_endpoints") or []
    return [math.atan2(ey - by, ex - bx) for ex, ey in ends]


def _anchors_from_wires_and_ellipses(
    bull: tuple[float, float],
    wire_angles: list[float],
    triple_ellipse: dict,
    double_ellipse: dict,
) -> tuple[np.ndarray, np.ndarray]:
    """triple_px, double_px along each measured wire ray."""
    bx, by = float(bull[0]), float(bull[1])
    tri_px, dbl_px = [], []
    for th in wire_angles:
        pt = ray_ellipse_point((bx, by), th, triple_ellipse)
        pd = ray_ellipse_point((bx, by), th, double_ellipse)
        if pt is None or pd is None:
            continue
        tri_px.append(pt)
        dbl_px.append(pd)
    return np.asarray(tri_px, float), np.asarray(dbl_px, float)


def solve_pnp_from_double_anchors(
    bull: tuple[float, float],
    double_px: np.ndarray,
    K: np.ndarray,
    dist: np.ndarray,
) -> tuple[Optional[np.ndarray], Optional[np.ndarray], float, int]:
    """solvePnP with bull + double-outer points; try 20 cyclic wire phases.

    Returns (rvec, tvec, mean_reproj_px, phase) or (None, None, inf, -1).
    """
    bx, by = float(bull[0]), float(bull[1])
    pts = sorted(
        [tuple(p) for p in np.asarray(double_px, float)],
        key=lambda p: math.atan2(p[1] - by, p[0] - bx),
    )
    n = len(pts)
    if n < 6:
        return None, None, float("inf"), -1

    best: Optional[tuple[float, np.ndarray, np.ndarray, int]] = None
    for phase in range(20):
        obj, img = [[0.0, 0.0, 0.0]], [[bx, by]]
        for i, p in enumerate(pts):
            wi = (phase + round(i * 20 / n)) % 20
            a = math.radians(81.0 - 18.0 * wi)
            obj.append([
                DOUBLE_OUTER_MM * math.cos(a),
                DOUBLE_OUTER_MM * math.sin(a),
                0.0,
            ])
            img.append([p[0], p[1]])
        obj_a = np.asarray(obj, np.float64)
        img_a = np.asarray(img, np.float64)
        ok, rvec, tvec = cv2.solvePnP(
            obj_a, img_a, K, dist, flags=cv2.SOLVEPNP_ITERATIVE,
        )
        if not ok:
            continue
        proj, _ = cv2.projectPoints(obj_a, rvec, tvec, K, dist)
        err = float(np.mean(np.linalg.norm(proj.reshape(-1, 2) - img_a, axis=1)))
        if best is None or err < best[0]:
            best = (err, rvec, tvec, phase)
    if best is None:
        return None, None, float("inf"), -1
    return best[1], best[2], best[0], best[3]


def align_blueprint(
    img_rgb: np.ndarray,
    cam: int = 0,
    *,
    try_pnp: bool = True,
    phase_refine: bool = True,
    overlay_root=None,
    already_prepared: bool = False,
    use_undistort: bool = False,
    pixel_space: str = "raw",
) -> dict[str, Any]:
    """Align the rigid virtual board to one empty-board image.

    Pipeline
    --------
    pixel-space choose (raw by default) → bull + triple prior → wire angles →
    wire∩metal junction ellipse for the double outer (colour-band free fit
    only as a fallback) → free triple ellipse from colour → ray∩ellipse
    anchors → H → optional colour phase polish → optional PnP.

    Parameters
    ----------
    already_prepared: if True, ``img_rgb`` is already in the working pixel
        space (caller ran ``prepare_board_image``); do not undistort again.
    use_undistort: only when not already_prepared — opt into gated checkerboard
        undistort (product default is False / raw).
    pixel_space: stamped when already_prepared (caller knows raw vs undistorted).

    Returns dict with H, reproj_mm, ellipses, optional rvec/tvec, and debug info.
    """
    from calibration.junctions import detect_double_outer_junctions
    from calibration.undistort import prepare_board_image

    ud_gate: dict[str, Any] = {}
    if already_prepared:
        work = img_rgb
        # pixel_space argument is authoritative
    else:
        work, pixel_space, _ud, ud_gate = prepare_board_image(
            img_rgb, cam, use_undistort=use_undistort,
        )

    rings = detect_rings(work, cam=cam, overlay_root=overlay_root)
    if rings.get("bull") is None or rings.get("triple_outer") is None:
        return {"ok": False, "code": "no_board", "why": "ring detection failed"}

    bull = rings["bull"]["center"]
    triple_prior = rings["triple_outer"]
    dbl_prior = {  # spoke-band prior only — never geometry
        "center": triple_prior["center"],
        "axes": (triple_prior["axes"][0] * DOUBLE_OUTER_MM / TRIPLE_OUTER_MM,
                 triple_prior["axes"][1] * DOUBLE_OUTER_MM / TRIPLE_OUTER_MM),
        "angle": triple_prior["angle"],
    }
    angles = _wire_angles_from_spokes(
        work, bull, triple_prior, dbl_prior, cam, overlay_root=overlay_root,
    )
    if len(angles) < 12:
        return {"ok": False, "code": "few_wires", "n_wires": len(angles), "why": f"only {len(angles)} wires"}

    jn = detect_double_outer_junctions(work, bull, angles, triple_prior)
    te, de_color, ell_info = _fit_ring_ellipses_from_color(work, bull, triple_prior)
    if jn.get("ok"):
        de = jn["ellipse"]
        double_source = "junctions"
    else:
        de = de_color
        double_source = "color_band"
    if de is None:
        return {"ok": False, "code": "no_double_ring", "why": "outer double ellipse failed", "ellipses": ell_info}
    te_use = te if te is not None else triple_prior

    tri_px, dbl_px = _anchors_from_wires_and_ellipses(bull, angles, te_use, de)
    if len(dbl_px) < 12:
        return {"ok": False, "code": "few_wires", "n_wires": len(dbl_px),
                "why": f"only {len(dbl_px)} anchors", "ellipses": ell_info}

    H, err = solve_from_detected_wires(bull, tri_px, dbl_px)
    if H is None or err > 1e17:
        too_few = len(dbl_px) < 20 - MAX_MISSING_WIRES
        return {"ok": False, "code": "few_wires" if too_few else "solver_failed", "n_wires": len(dbl_px),
                "why": "homography solve failed", "ellipses": ell_info}

    phase_deg = 0.0
    if phase_refine:
        from calibration.wire_color_check import refine_phase_by_color
        H, phase_deg = refine_phase_by_color(
            work, H, lo_deg=-9.0, hi_deg=9.0, step_deg=0.15,
        )

    out: dict[str, Any] = {
        "ok": True,
        "H": H,
        "reproj_mm": float(err),
        "phase_deg": float(phase_deg),
        "n_wires": len(dbl_px),            # the wires the solve used, not every one that was found
        "n_anchors": len(dbl_px),
        "bull": bull,
        # Image-space detections kept so calibrate can stamp them into
        # calibration.json (`anchors`) and /calibrate/verify can score them.
        "wire_angles_rad": [float(a) for a in angles],
        "triple_px": tri_px,
        "double_px": dbl_px,
        "triple_ellipse": te_use,
        "double_ellipse": de,
        "double_source": double_source,
        "n_junctions": int(jn.get("n", 0)) if jn.get("ok") else 0,
        "junction_residual_mean": float(jn.get("residual_mean", float("inf"))),
        "ellipses": ell_info,
        "work_image": work,
        "pixel_space": pixel_space,
        "undistort_gate": ud_gate,
        "method": "blueprint_wire_x_junction_ellipse",
    }

    if try_pnp:
        K_path = Path(__file__).resolve().parent / "intrinsics" / f"cam{cam}.json"
        if K_path.is_file():
            data = json.loads(K_path.read_text())
            K = np.asarray(data["intrinsic_matrix"], float)
            dist = np.asarray(data["distortion_coef"], float)
            rvec, tvec, pnp_err, phase = solve_pnp_from_double_anchors(
                bull, dbl_px, K, dist,
            )
            out["pnp"] = {
                "reproj_px": pnp_err,
                "phase": phase,
                "rvec": rvec,
                "tvec": tvec,
                "K": K,
                "dist": dist,
            }

    return out


def project_model_overlay(img_rgb: np.ndarray, H: np.ndarray) -> np.ndarray:
    """Draw the rigid board model (rings + wires) through H onto the image."""
    Hi = np.linalg.inv(np.asarray(H, float).reshape(3, 3))
    vis = (img_rgb.astype(np.float32) * 0.55).astype(np.uint8)
    angs = np.linspace(0, 2 * np.pi, 360, endpoint=False)
    rings_mm = [
        (6.35, (0, 180, 255), 1),
        (15.9, (0, 180, 255), 1),
        (99.0, (0, 255, 255), 2),
        (107.0, (0, 255, 255), 2),
        (162.0, (0, 200, 255), 2),
        (170.0, (0, 200, 255), 2),
    ]
    for R, col, th in rings_mm:
        mm = np.c_[R * np.cos(angs), R * np.sin(angs)]
        ph = np.c_[mm, np.ones(len(mm))]
        px = (Hi @ ph.T).T
        px = px[:, :2] / px[:, 2:3]
        cv2.polylines(
            vis, [np.round(px).astype(np.int32).reshape(-1, 1, 2)],
            True, col, th, cv2.LINE_AA,
        )
    for deg in BOUNDARY_DEG:
        a = math.radians(deg)
        c, s = math.cos(a), math.sin(a)
        mm = np.array([[15.9 * c, 15.9 * s], [DOUBLE_OUTER_MM * c, DOUBLE_OUTER_MM * s]])
        ph = np.c_[mm, np.ones(2)]
        px = (Hi @ ph.T).T
        px = px[:, :2] / px[:, 2:3]
        cv2.line(
            vis,
            tuple(np.round(px[0]).astype(int)),
            tuple(np.round(px[1]).astype(int)),
            (0, 255, 80), 1, cv2.LINE_AA,
        )
    return vis
