"""Wire ∩ ring-metal junction detection (aligntest point class).

The manual aligntest experiment proved sub-pixel free ellipses come from one
specific point class: the junction where a radial wire crosses the ring metal.
Colour-band outer edges and intensity valleys are different physical loci and
gave ellipses tens of px off (double outer ~40 px fat on the major axis).

Detector for the double-outer junction on one wire ray:

  coarse: scan r along the ray for the 2K+1R+1G fingerprint — red double bed
            on one tangential side, green on the other, dark surround outside
  subpixel: on each tangential side (off the radial wire) the bed-colour
            evidence drops to the dark surround at the ring metal; locate that
            edge at sub-pixel and average the two sides. Averaging cancels the
            unknown local ring tangent to first order.

Radial position is all that matters for the ellipse: an error ALONG the ring
moves the point along the curve being fitted. The final anchors come from
ray ∩ fitted-ellipse anyway.
"""
from __future__ import annotations

import math
from typing import Any, Optional

import cv2
import numpy as np

from calibration.board_model import DOUBLE_OUTER_MM, TRIPLE_OUTER_MM
from calibration.homography import ray_ellipse_point
from calibration.io_util import save_overlay
from calibration.rings import detect_rings
from calibration.wires import detect_spokes

# Fallback half wire width in mm when the bright metal band cannot be
# measured: the colour edge is the paint side of the ring wire, the junction
# is the visible wire centre.
_WIRE_HALF_MM = 0.75
# How far past the colour edge the visible blade can extend (px).  The blade
# is a raised strip: seen edge-on (top of image) it is a ~2 px line ON the
# paint boundary; seen obliquely (far left/right) its face shows as a bright
# band up to ~8 px wide.  NOTE this makes the junction the VISIBLE metal
# centre — the aligntest click class — which at the sides sits a couple px
# outside the board-plane paint boundary (blade-height parallax).  That is
# the class the manual ground truth and the eye use.
_BLADE_SEARCH_PX = 12.0
# Junctions worse than this vs the fitted ellipse are trimmed (px).
_TRIM_RESIDUAL_PX = 2.5
_MIN_JUNCTIONS = 6


def _bed_evidence(
    img_rgb: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(red, green, dark_outside, bright) float32 maps in ~[0,1], smoothed.

    red/green: channel dominance of the bed paint (0 on wires, surround, glow
    of the *other* colour).  dark_outside: dark AND uncoloured — the black
    surround; LED glow on the surround reads as colour and is suppressed.
    bright: max-channel value — the shiny blade reads bright, surround dark.
    """
    f = img_rgb.astype(np.float32)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    red = np.clip((r - np.maximum(g, b)) / 255.0, 0.0, 1.0)
    green = np.clip((g - np.maximum(r, b)) / 255.0, 0.0, 1.0)
    v = np.max(f, axis=2)
    dark = np.clip((140.0 - v) / 80.0, 0.0, 1.0) * (1.0 - red) * (1.0 - green)
    bright = v / 255.0
    k = (3, 3)
    return cv2.blur(red, k), cv2.blur(green, k), cv2.blur(dark, k), cv2.blur(bright, k)


def _local_radial_scale(r_tri_px: float, r_dbl_px: float) -> float:
    """px per board-mm radially AT the double ring, on one ray.

    Along a ray from the bull, r_mm -> r_px is a 1D projective map
    f(m) = a*m / (1 + b*m).  Bull (0 -> 0), triple outer (107 -> r_tri_px) and
    the candidate double outer (170 -> r_dbl_px) pin a and b; f'(170) is the
    local scale.  The average r_tri/107 is up to 2x wrong at the grazing
    (near-camera) rim, which is exactly where offsets must shrink.
    """
    R1, R2 = float(r_tri_px), float(r_dbl_px)
    fallback = R1 / TRIPLE_OUTER_MM
    denom = (TRIPLE_OUTER_MM * DOUBLE_OUTER_MM) * (R2 - R1)
    if denom <= 1e-9:
        return fallback
    b = (DOUBLE_OUTER_MM * R1 - TRIPLE_OUTER_MM * R2) / denom
    a = R1 * (1.0 + b * TRIPLE_OUTER_MM) / TRIPLE_OUTER_MM
    d = 1.0 + b * DOUBLE_OUTER_MM
    if a <= 0.0 or d <= 0.0:
        return fallback
    return a / (d * d)


# Candidate sample offsets (px).  The blades are raised strips: seen obliquely
# their faces show as bright bands several px wide, and how wide depends on
# where on the rim you are — so the tangential offset (clear the radial blade)
# and the outward offset (land in the thin dark gap past the ring blade,
# before Winmau's printed text / the number ring) cannot be single numbers.
# The coarse scorer tries each and keeps the best-supported combination.
_MT_CANDS = (3.5, 5.5, 8.0)
_ORR_CANDS = (2.5, 4.5, 7.0)


def _inner_offset(s_loc: float) -> float:
    """Radial offset into the double bed — mid-bed, tracking foreshortening."""
    return min(max(3.0 * s_loc + 1.5, 2.5), 8.0)


def _bilin(m: np.ndarray, x: float, y: float) -> float:
    h, w = m.shape
    if x < 1.0 or y < 1.0 or x >= w - 2.0 or y >= h - 2.0:
        return 0.0
    x0, y0 = int(x), int(y)
    fx, fy = x - x0, y - y0
    return float(
        m[y0, x0] * (1 - fx) * (1 - fy)
        + m[y0, x0 + 1] * fx * (1 - fy)
        + m[y0 + 1, x0] * (1 - fx) * fy
        + m[y0 + 1, x0 + 1] * fx * fy
    )


def _coarse_junction(
    red: np.ndarray, green: np.ndarray, dark: np.ndarray,
    bx: float, by: float, theta: float,
    r_lo: float, r_hi: float, r_tri: float,
) -> Optional[tuple[float, float, int, float]]:
    """Best fingerprint radius on the ray.

    Returns (r, score, red_side, mt) — red_side = +1 if the +tangent side is
    the red bed, mt the tangential offset that saw the beds — or None if
    nothing scores.
    """
    ca, sa = math.cos(theta), math.sin(theta)
    ta, tb = -sa, ca
    best: Optional[tuple[float, float, int, float]] = None
    r = r_lo
    while r <= r_hi:
        mr = _inner_offset(_local_radial_scale(r_tri, r))
        px, py = bx + r * ca, by + r * sa
        ix, iy = px - mr * ca, py - mr * sa
        rg_best, side, mt_best = 0.0, +1, _MT_CANDS[0]
        for mt in _MT_CANDS:
            rg_pos = _bilin(red, ix + mt * ta, iy + mt * tb) * _bilin(green, ix - mt * ta, iy - mt * tb)
            rg_neg = _bilin(green, ix + mt * ta, iy + mt * tb) * _bilin(red, ix - mt * ta, iy - mt * tb)
            if max(rg_pos, rg_neg) > rg_best:
                rg_best = max(rg_pos, rg_neg)
                side = +1 if rg_pos >= rg_neg else -1
                mt_best = mt
        dk_best = 0.0
        for orr in _ORR_CANDS:
            ox, oy = px + orr * ca, py + orr * sa
            dk = _bilin(dark, ox + mt_best * ta, oy + mt_best * tb) \
                * _bilin(dark, ox - mt_best * ta, oy - mt_best * tb)
            dk_best = max(dk_best, dk)
        score = rg_best * dk_best
        if score > 0.0 and (best is None or score > best[1]):
            best = (r, score, side, mt_best)
        r += 1.0
    if best is None or best[1] < 0.005:
        return None
    return best


def _edge_on_side(
    ev: np.ndarray,
    bx: float, by: float, theta: float,
    sgn: int, mt: float, r_star: float, s_loc: float,
) -> Optional[float]:
    """Sub-pixel radius where bed-colour evidence drops to the surround.

    Samples the colour-evidence map along the ray, offset off the radial wire
    by sgn*mt, around the coarse junction radius r_star.  s_loc is the local
    px-per-mm AT the double ring (the bed can be 3 px thin at the grazing rim).
    """
    ca, sa = math.cos(theta), math.sin(theta)
    ox, oy = -sa * sgn * mt, ca * sgn * mt
    step = 0.5
    win_in = max(6.0 * s_loc, 4.0)
    win_out = max(4.0 * s_loc, 3.0)
    rs = np.arange(r_star - win_in, r_star + win_out + step, step)
    prof = np.array([_bilin(ev, bx + r * ca + ox, by + r * sa + oy) for r in rs])
    inner = prof[rs <= r_star - max(1.2 * s_loc, 1.0)]
    if len(inner) < 2:
        return None
    plateau = float(np.median(inner))
    if plateau < 0.05:
        return None
    # 0.25, not 0.5: the bright blade blooms over the last ~1 px of paint, so
    # the mid-ramp crossing sits inside the true boundary; a low threshold
    # reads the outer tail of the ramp (top-arc click agreement 1.46 -> 0.92 px)
    thr = 0.25 * plateau
    hold = max(2, int(round(1.5 * s_loc / step)))  # must STAY dark, not a speck
    for i in range(1, len(prof)):
        if prof[i - 1] >= thr > prof[i] and np.all(prof[i:i + hold] < plateau * 0.6):
            frac = (prof[i - 1] - thr) / max(prof[i - 1] - prof[i], 1e-6)
            return float(rs[i - 1] + frac * step)
    return None


def _metal_outer_edge(
    bright: np.ndarray,
    bx: float, by: float, theta: float,
    sgn: int, mt: float, r_edge: float,
) -> Optional[float]:
    """Sub-pixel outer edge of the bright blade band, walking out from the
    colour edge.  Returns None when there is no clear bright→dark drop before
    the search cap (then the caller falls back to a fixed half wire width)."""
    ca, sa = math.cos(theta), math.sin(theta)
    ox, oy = -sa * sgn * mt, ca * sgn * mt
    step = 0.5
    rs = np.arange(r_edge - 1.0, r_edge + _BLADE_SEARCH_PX + step, step)
    prof = np.array([_bilin(bright, bx + r * ca + ox, by + r * sa + oy) for r in rs])
    near = prof[rs <= r_edge + 4.0]
    if len(near) == 0:
        return None
    i_peak = int(np.argmax(near))
    peak = float(near[i_peak])
    floor = float(np.min(prof))
    if peak - floor < 0.15:
        return None
    thr = 0.5 * (peak + floor)
    for i in range(i_peak + 1, len(prof)):
        if prof[i - 1] >= thr > prof[i] and np.all(prof[i:i + 3] < thr + 0.05):
            frac = (prof[i - 1] - thr) / max(prof[i - 1] - prof[i], 1e-6)
            return float(rs[i - 1] + frac * step)
    return None


def _radial_residuals(ell: dict, pts: np.ndarray) -> np.ndarray:
    cx, cy = ell["center"]
    out = []
    for x, y in pts:
        th = math.atan2(y - cy, x - cx)
        p = ray_ellipse_point((cx, cy), th, ell)
        if p is None:
            out.append(float("inf"))
            continue
        r_e = math.hypot(p[0] - cx, p[1] - cy)
        out.append(abs(math.hypot(x - cx, y - cy) - r_e))
    return np.asarray(out, float)


def _fit_ellipse(pts: np.ndarray) -> Optional[dict]:
    if len(pts) < 5:
        return None
    arr = np.asarray(pts, np.float32).reshape(-1, 1, 2)
    try:
        (cx, cy), (ax, ay), ang = cv2.fitEllipseDirect(arr)
    except cv2.error:
        return None
    if not (np.isfinite(cx) and np.isfinite(ax) and ax > 0 and ay > 0):
        return None
    return {"center": (float(cx), float(cy)), "axes": (float(ax), float(ay)),
            "angle": float(ang)}


def detect_double_outer_junctions(
    img_rgb: np.ndarray,
    bull: tuple[float, float],
    wire_angles: list[float],
    triple_ellipse: dict,
) -> dict[str, Any]:
    """Junction points + free ellipse for the outer double spider.

    bull/wire_angles/triple_ellipse come from detect_rings/detect_spokes on the
    same (undistorted or raw — caller's contract) image.
    """
    red, green, dark, bright = _bed_evidence(img_rgb)
    bx, by = float(bull[0]), float(bull[1])

    pts: list[tuple[float, float]] = []
    used_angles: list[float] = []
    scores: list[float] = []
    for th in wire_angles:
        tri_pt = ray_ellipse_point((bx, by), th, triple_ellipse)
        if tri_pt is None:
            continue
        r_tri = math.hypot(tri_pt[0] - bx, tri_pt[1] - by)
        coarse = _coarse_junction(
            red, green, dark, bx, by, th,
            r_lo=1.30 * r_tri, r_hi=2.15 * r_tri, r_tri=r_tri,
        )
        if coarse is None:
            continue
        r_star, score, red_side, mt = coarse
        s_loc = _local_radial_scale(r_tri, r_star)
        e_pos = _edge_on_side(red if red_side > 0 else green, bx, by, th, +1, mt, r_star, s_loc)
        e_neg = _edge_on_side(green if red_side > 0 else red, bx, by, th, -1, mt, r_star, s_loc)
        if e_pos is None or e_neg is None:
            continue
        if abs(e_pos - e_neg) > 14.0:  # sides must roughly agree (tangent skew)
            continue
        sides = []
        for sgn, e in ((+1, e_pos), (-1, e_neg)):
            m = _metal_outer_edge(bright, bx, by, th, sgn, mt, e)
            if m is not None and 0.5 <= m - e <= _BLADE_SEARCH_PX:
                sides.append(0.5 * (e + m))  # centre of the visible blade
            else:
                sides.append(e + _WIRE_HALF_MM * s_loc)
        r_j = 0.5 * (sides[0] + sides[1])
        pts.append((bx + r_j * math.cos(th), by + r_j * math.sin(th)))
        used_angles.append(th)
        scores.append(score)

    result: dict[str, Any] = {
        "ok": False, "n": len(pts), "points": np.asarray(pts, float),
        "angles": used_angles, "scores": scores, "ellipse": None,
        "residual_mean": float("inf"), "residual_max": float("inf"),
    }
    if len(pts) < _MIN_JUNCTIONS:
        result["why"] = f"only {len(pts)} junctions"
        return result

    pts_a = np.asarray(pts, float)
    ell = _fit_ellipse(pts_a)
    while ell is not None and len(pts_a) > _MIN_JUNCTIONS:
        res = _radial_residuals(ell, pts_a)
        worst = int(np.argmax(res))
        if res[worst] <= _TRIM_RESIDUAL_PX:
            break
        pts_a = np.delete(pts_a, worst, axis=0)
        ell = _fit_ellipse(pts_a)
    if ell is None:
        result["why"] = "ellipse fit failed"
        return result

    res = _radial_residuals(ell, pts_a)
    result.update(
        ok=True, n=len(pts_a), points=pts_a, ellipse=ell,
        residual_mean=float(np.mean(res)), residual_max=float(np.max(res)),
    )
    return result


def double_outer_from_frame(
    img_rgb: np.ndarray,
    cam: int = 0,
    overlay_root=None,
) -> dict[str, Any]:
    """Full auto path on one frame: rings → wires → double-outer junctions.

    Runs in the caller's pixel space (pass an undistorted image to work
    undistorted).  overlay_root=None writes stage overlays to CALIB_OUT
    (data/calibration_out/, gitignored scratch — never the pinned anchor)
    via detect_rings/detect_spokes.
    """
    rings = detect_rings(img_rgb, cam=cam, overlay_root=overlay_root)
    if rings.get("bull") is None or rings.get("triple_outer") is None:
        return {"ok": False, "why": "ring detection failed", "n": 0}
    bull = rings["bull"]["center"]
    tri = rings["triple_outer"]
    dbl_prior = {  # band prior for spoke detection only — never geometry
        "center": tri["center"],
        "axes": (tri["axes"][0] * DOUBLE_OUTER_MM / TRIPLE_OUTER_MM,
                 tri["axes"][1] * DOUBLE_OUTER_MM / TRIPLE_OUTER_MM),
        "angle": tri["angle"],
    }
    sp = detect_spokes(
        img_rgb, bull, dbl_prior, cam=cam,
        triple_ellipse=tri, overlay_root=overlay_root,
    )
    bx, by = float(bull[0]), float(bull[1])
    angles = [
        math.atan2(ey - by, ex - bx)
        for ex, ey in (sp.get("detected_endpoints") or [])
    ]
    if len(angles) < _MIN_JUNCTIONS:
        return {"ok": False, "why": f"only {len(angles)} wires", "n": 0}

    out = detect_double_outer_junctions(img_rgb, bull, angles, tri)
    out["bull"] = bull
    out["triple_ellipse"] = tri
    if overlay_root is not None:
        _save_junction_overlay(img_rgb, cam, out, overlay_root)
    return out


def _save_junction_overlay(img_rgb, cam, result, overlay_root) -> None:
    vis = img_rgb.copy()
    if result.get("ellipse") is not None:
        e = result["ellipse"]
        cv2.ellipse(
            vis,
            (int(round(e["center"][0])), int(round(e["center"][1]))),
            (int(round(e["axes"][0] / 2)), int(round(e["axes"][1] / 2))),
            e["angle"], 0, 360, (255, 0, 255), 1, cv2.LINE_AA,
        )
    for x, y in np.atleast_2d(result.get("points", np.zeros((0, 2)))):
        cv2.drawMarker(vis, (int(round(x)), int(round(y))), (255, 255, 0),
                       cv2.MARKER_CROSS, 9, 1, cv2.LINE_AA)
    save_overlay(cam, "stage2b_junctions", vis, root=overlay_root)
