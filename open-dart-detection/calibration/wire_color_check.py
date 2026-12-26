"""Colour-boundary scoring for calibration homographies (+ legacy refine helpers).

Objective check
---------------
A dartboard alternates colour every sector (black/white in the singles, red/green in
the triple and double). A sector-boundary wire in the right place has *different*
colours on its two sides; mid-sector has the *same* colour both sides.

  * flips / same / weak / score — see check_homography_colors()
  * **Ring crossings** (``rings.triple_outer`` / ``double_outer``) are the product
    instrument for ring placement — not the triple-band wire headline alone.

Production solve
----------------
``solve_and_check`` uses the **junction blueprint** (``align_blueprint``): wire∩metal
double outer, multi-radius H, phase polish only. The old
``refine_homography_by_color`` radial thrash is kept for experiments but is **not**
on the production path (it optimised the wire headline while parking rings mid-single).

Recipe:
"""
from __future__ import annotations

import math
from typing import Any, Optional

import cv2
import numpy as np

from calibration.board_model import (
    DOUBLE_INNER_MM,
    DOUBLE_OUTER_MM,
    TRIPLE_INNER_MM,
    TRIPLE_OUTER_MM,
)
from calibration.frames import rot_mm
from calibration.homography import BOUNDARY_DEG

# Mid-radius of the coloured beds — strongest R/G signal.
_R_TRIPLE_MM = 0.5 * (TRIPLE_INNER_MM + TRIPLE_OUTER_MM)
_R_DOUBLE_MM = 0.5 * (DOUBLE_INNER_MM + DOUBLE_OUTER_MM)
# Outer-single mid (black/white), between triple outer and double inner.
_R_SINGLE_MM = 0.5 * (TRIPLE_OUTER_MM + DOUBLE_INNER_MM)

# Offsets in pixels perpendicular to the wire (clears the metal spider).
_SIDE_OFFSETS_PX = (5, 7, 9)
_PATCH_R = 3


def _mean_hsv(img_rgb: np.ndarray, x: float, y: float) -> Optional[np.ndarray]:
    h, w = img_rgb.shape[:2]
    xi, yi = int(round(x)), int(round(y))
    x0, x1 = max(0, xi - _PATCH_R), min(w, xi + _PATCH_R + 1)
    y0, y1 = max(0, yi - _PATCH_R), min(h, yi + _PATCH_R + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    patch = img_rgb[y0:y1, x0:x1]
    if patch.size == 0:
        return None
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV).reshape(-1, 3).astype(np.float64)
    return hsv.mean(axis=0)


def color_class(hsv: Optional[np.ndarray]) -> str:
    """Coarse bed colour: R/G (double+triple), W/K (singles), or ?."""
    if hsv is None:
        return "?"
    h, s, v = float(hsv[0]), float(hsv[1]), float(hsv[2])
    if s > 45 and v > 25:
        if h < 18 or h > 155:
            return "R"
        if 35 <= h <= 100:
            return "G"
    if v >= 95 and s < 90:
        return "W"
    if v < 95:
        return "K"
    return "?"


def side_diff_score(hsv_l: Optional[np.ndarray], hsv_r: Optional[np.ndarray]) -> float:
    """Continuous 0..~1: hue separation (when saturated) + value separation (when not)."""
    if hsv_l is None or hsv_r is None:
        return 0.0
    dh = abs(float(hsv_l[0]) - float(hsv_r[0]))
    dh = min(dh, 180.0 - dh)  # OpenCV H is 0..180
    sat = min(float(hsv_l[1]), float(hsv_r[1])) / 255.0
    hue_term = (dh / 90.0) * sat
    val_term = abs(float(hsv_l[2]) - float(hsv_r[2])) / 255.0 * (1.0 - sat)
    return float(hue_term + val_term)


def _sample_sides(img_rgb: np.ndarray, x: float, y: float,
                  dir_x: float, dir_y: float) -> tuple[Optional[np.ndarray], Optional[np.ndarray]]:
    """Average HSV on both sides of a directed wire (dir points along the wire)."""
    n = np.array([-dir_y, dir_x], dtype=np.float64)
    nn = float(np.linalg.norm(n))
    if nn < 1e-9:
        return None, None
    n /= nn
    left, right = [], []
    for o in _SIDE_OFFSETS_PX:
        left.append(_mean_hsv(img_rgb, x - o * n[0], y - o * n[1]))
        right.append(_mean_hsv(img_rgb, x + o * n[0], y + o * n[1]))
    left = [p for p in left if p is not None]
    right = [p for p in right if p is not None]
    if not left or not right:
        return None, None
    return np.mean(left, axis=0), np.mean(right, axis=0)


# Continuous side-difference above this counts as a boundary even when the coarse
# class labels agree (e.g. two slightly different "white" singles still straddle a wire).
_SOFT_FLIP_SCORE = 0.22


def _tally(pairs: list[tuple[str, str, float]]) -> dict[str, Any]:
    flips = same = weak = 0
    scores = []
    details = []
    for cL, cR, sc in pairs:
        scores.append(sc)
        if cL == "?" and cR == "?":
            weak += 1
            verdict = "weak"
        elif cL != cR and cL != "?" and cR != "?":
            flips += 1
            verdict = "flip"
        elif sc >= _SOFT_FLIP_SCORE:
            # measurable colour change even if both sides land in the same coarse bucket
            flips += 1
            verdict = "flip"
        elif cL == "?" or cR == "?":
            weak += 1
            verdict = "weak"
        else:
            same += 1
            verdict = "same"
        details.append({"left": cL, "right": cR, "score": sc, "verdict": verdict})
    n = len(pairs)
    return {
        "n": n,
        "flips": flips,
        "same": same,
        "weak": weak,
        "flip_rate": flips / n if n else 0.0,
        "mean_score": float(np.mean(scores)) if scores else 0.0,
        "details": details,
    }


def check_radial_wires(img_rgb: np.ndarray, H: np.ndarray,
                       radius_mm: float) -> dict[str, Any]:
    """Sample both sides of all 20 model sector-boundary wires at `radius_mm`."""
    H = np.asarray(H, dtype=np.float64).reshape(3, 3)
    H_inv = np.linalg.inv(H)
    pairs = []
    for deg in BOUNDARY_DEG:
        a = math.radians(deg)
        c, s = math.cos(a), math.sin(a)
        p = H_inv @ np.array([radius_mm * c, radius_mm * s, 1.0])
        p = p[:2] / p[2]
        pin = H_inv @ np.array([(radius_mm - 5.0) * c, (radius_mm - 5.0) * s, 1.0])
        pin = pin[:2] / pin[2]
        direction = p - pin
        hsv_l, hsv_r = _sample_sides(img_rgb, float(p[0]), float(p[1]),
                                     float(direction[0]), float(direction[1]))
        pairs.append((color_class(hsv_l), color_class(hsv_r),
                      side_diff_score(hsv_l, hsv_r)))
    out = _tally(pairs)
    out["radius_mm"] = float(radius_mm)
    out["kind"] = "radial"
    return out


def check_ring_crossing(img_rgb: np.ndarray, H: np.ndarray,
                        radius_mm: float, delta_mm: float = 6.0) -> dict[str, Any]:
    """Along each sector *centre* ray, compare colour just inside vs outside `radius_mm`.

    Sector centres sit 9° off the boundary wires. Crossing the triple/double ring should
    change colour (single bed ↔ red/green bed). Same colour inside and out ⇒ ring is off.
    """
    H = np.asarray(H, dtype=np.float64).reshape(3, 3)
    H_inv = np.linalg.inv(H)
    pairs = []
    # Sector centres: halfway between consecutive boundary angles.
    for i, deg in enumerate(BOUNDARY_DEG):
        mid = (deg + BOUNDARY_DEG[(i + 1) % 20]) / 2.0
        # handle wrap (BOUNDARY_DEG decreases)
        if abs(BOUNDARY_DEG[(i + 1) % 20] - deg) > 90:
            mid = (deg + BOUNDARY_DEG[(i + 1) % 20] + 360.0) / 2.0
        a = math.radians(mid)
        c, s = math.cos(a), math.sin(a)
        p_in = H_inv @ np.array([(radius_mm - delta_mm) * c, (radius_mm - delta_mm) * s, 1.0])
        p_out = H_inv @ np.array([(radius_mm + delta_mm) * c, (radius_mm + delta_mm) * s, 1.0])
        p_in = p_in[:2] / p_in[2]
        p_out = p_out[:2] / p_out[2]
        hsv_in = _mean_hsv(img_rgb, float(p_in[0]), float(p_in[1]))
        hsv_out = _mean_hsv(img_rgb, float(p_out[0]), float(p_out[1]))
        pairs.append((color_class(hsv_in), color_class(hsv_out),
                      side_diff_score(hsv_in, hsv_out)))
    out = _tally(pairs)
    out["radius_mm"] = float(radius_mm)
    out["kind"] = "ring"
    return out


def ring_gate_summary(rings: dict) -> dict[str, Any]:
    """Per-ring {flips, same, colored_same, mean_score} for the calibration gate.

    `colored_same` counts non-flip crossings with a SATURATED colour (R/G) on a side — the ring
    clipped into the double bed there, i.e. genuinely off the metal. Non-flips that are
    white/black on both sides are UNREADABLE (printed text, washed beds, foreshortened bottom),
    not wrong — they are excluded, so a geometrically-correct ring is not failed for a patch where
    no colour can be sampled. The gate turns on flips (on-metal confirmation) + colored_same."""
    out: dict[str, Any] = {}
    for name, v in (rings or {}).items():
        if not isinstance(v, dict):
            continue
        det = v.get("details") or []
        colored_same = sum(
            1 for c in det
            if c.get("verdict") == "same" and (c.get("left") in ("R", "G") or c.get("right") in ("R", "G"))
        )
        out[name] = {
            "flips": int(v.get("flips", 0)),
            "same": int(v.get("same", 0)),
            "colored_same": int(colored_same),
            "mean_score": float(v.get("mean_score", 0.0)),
        }
    return out


def rings_pass(rings_gate: dict | None,
               *,
               min_flips: int = 15,
               max_colored_same: int = 1) -> bool:
    """Production ring predicate (the RING half of live /calibrate accept).

    Shared by trainer `_camera_acceptable` and Phase-A reclassify so the offline sieve cannot
    drift from the product gate. Defaults match ``model.constants.CAL_MIN_RING_FLIPS`` /
    ``CAL_MAX_COLORED_SAME`` (15 / 1). Mid-single fails on *flips* with colored_same often 0 —
    never use colored_same alone.
    """
    if not isinstance(rings_gate, dict) or not rings_gate:
        return False
    for name in ("triple_outer", "double_outer"):
        r = rings_gate.get(name)
        if not isinstance(r, dict):
            return False
        if int(r.get("flips") or 0) < int(min_flips):
            return False
        colored_same = r.get("colored_same", r.get("same"))
        if colored_same is None or int(colored_same) > int(max_colored_same):
            return False
    return True


def wire_color_flips(radial: dict) -> dict[str, int]:
    """Of the 20 wires, how many separate two colours in the treble and in the double ring. From the `radial` part of
    `check_homography_colors`."""
    return {ring: int((radial.get(ring) or {}).get("flips") or 0) for ring in ("triple", "double")}


def enough_wires(n_wires: int, rings_gate: dict | None, wire_colors: dict | None, *,
                 min_wires: int = 18, min_confirmed: int = 16, confirm_flips: int = 19) -> bool:
    """Did the camera see enough wires to trust its solve?

    `min_wires` are enough by themselves. From `min_confirmed` on the picture has to confirm the solve: both rings on
    the metal with no crossing inside a bed, and two colours at the wires, each at `confirm_flips` of 20 or better.
    The rings alone would not do. A solve that lacks wires can slip by 7 mm along the rings and still draw them
    perfectly; only the colours beside the wires show it. Anything that was not measured counts as not confirmed.
    The defaults are `model.constants.CAL_MIN_WIRES`, `CAL_MIN_WIRES_CONFIRMED` and `CAL_CONFIRM_FLIPS`."""
    if n_wires >= min_wires:
        return True
    if n_wires < min_confirmed or not rings_pass(rings_gate, min_flips=confirm_flips, max_colored_same=0):
        return False
    return all(((wire_colors or {}).get(ring) or 0) >= confirm_flips for ring in ("triple", "double"))


def rings_pass_image(img_rgb, H) -> tuple[bool, dict]:
    """Score + gate one (image, H) pair. Returns (pass, ring_gate_summary)."""
    import numpy as np
    rings = check_homography_colors(np.asarray(img_rgb), np.asarray(H)).get("rings") or {}
    summary = ring_gate_summary(rings)
    return rings_pass(summary), summary


def check_homography_colors(img_rgb: np.ndarray, H: np.ndarray) -> dict[str, Any]:
    """Full colour-boundary audit for one camera's solved H on an (undistorted) frame."""
    radial = {
        "triple": check_radial_wires(img_rgb, H, _R_TRIPLE_MM),
        "double": check_radial_wires(img_rgb, H, _R_DOUBLE_MM),
        "single": check_radial_wires(img_rgb, H, _R_SINGLE_MM),
    }
    rings = {
        "triple_outer": check_ring_crossing(img_rgb, H, TRIPLE_OUTER_MM),
        "double_outer": check_ring_crossing(img_rgb, H, DOUBLE_OUTER_MM),
    }
    # Headline: triple radial is the sharpest R/G signal; require it for "looks right".
    tri = radial["triple"]
    return {
        "radial": radial,
        "rings": rings,
        "headline_flip_rate": tri["flip_rate"],
        "headline_mean_score": tri["mean_score"],
        "headline_flips": tri["flips"],
        "headline_same": tri["same"],
        "headline_weak": tri["weak"],
    }


def _board_rot(H: np.ndarray, deg: float) -> np.ndarray:
    """Compose a board-plane rotation onto pixel→mm H (H' = R @ H)."""
    return rot_mm(deg) @ np.asarray(H, dtype=np.float64).reshape(3, 3)


def _colour_score(img_rgb: np.ndarray, H: np.ndarray) -> float:
    """Objective for refinement: triple radial + half-weight double."""
    return (check_radial_wires(img_rgb, H, _R_TRIPLE_MM)["mean_score"]
            + 0.5 * check_radial_wires(img_rgb, H, _R_DOUBLE_MM)["mean_score"])


def refine_phase_by_color(img_rgb: np.ndarray, H: np.ndarray,
                          lo_deg: float = -9.0, hi_deg: float = 9.0,
                          step_deg: float = 0.25) -> tuple[np.ndarray, float]:
    """Search a small board-plane rotation that maximises the colour-boundary score."""
    best_H, best_sc, best_d = np.asarray(H, float).reshape(3, 3), -1.0, 0.0
    for d in np.arange(lo_deg, hi_deg + 1e-9, step_deg):
        Hs = _board_rot(H, float(d))
        sc = _colour_score(img_rgb, Hs)
        if sc > best_sc:
            best_H, best_sc, best_d = Hs, sc, float(d)
    return best_H, best_d


def _intensity_valleys_along_ray(
    gray: np.ndarray, bx: float, by: float, ang: float,
    r_lo: float, r_hi: float, n: int = 160, min_prom: float = 3.0,
) -> list[tuple[float, float]]:
    """Dark valleys along a ray: list of (radius_px, prominence)."""
    rs = np.linspace(max(5.0, r_lo), max(r_lo + 1.0, r_hi), n)
    vals = []
    h, w = gray.shape
    ca, sa = math.cos(ang), math.sin(ang)
    for r in rs:
        x = int(round(bx + r * ca))
        y = int(round(by + r * sa))
        if x < 1 or y < 1 or x >= w - 1 or y >= h - 1:
            vals.append(255.0)
        else:
            vals.append(float(gray[y - 1:y + 2, x - 1:x + 2].mean()))
    sm = np.convolve(vals, np.ones(5) / 5.0, mode="same")
    valleys: list[tuple[float, float]] = []
    for j in range(5, len(sm) - 5):
        if sm[j] <= sm[j - 1] and sm[j] <= sm[j + 1]:
            prom = 0.5 * (sm[j - 4] + sm[j + 4]) - sm[j]
            if prom >= min_prom:
                valleys.append((float(rs[j]), float(prom)))
    return valleys


def _metal_radius_near(
    gray: np.ndarray, bx: float, by: float, ang: float, r_expect: float,
    window: float = 0.10, min_prom: float = 2.5,
) -> float:
    """Nearest dark valley to r_expect along the ray (fallback: r_expect)."""
    valleys = _intensity_valleys_along_ray(
        gray, bx, by, ang, r_expect * (1.0 - window), r_expect * (1.0 + window),
        min_prom=min_prom,
    )
    if not valleys:
        return float(r_expect)
    return float(min(valleys, key=lambda v: abs(v[0] - r_expect))[0])


def _metal_radius_outer(
    gray: np.ndarray, bx: float, by: float, ang: float,
    r_lo: float, r_hi: float, min_prom: float = 2.5,
) -> tuple[float | None, float]:
    """Outermost strong dark valley in [r_lo, r_hi]. Returns (radius or None, prominence)."""
    valleys = _intensity_valleys_along_ray(
        gray, bx, by, ang, r_lo, r_hi, n=180, min_prom=min_prom,
    )
    if not valleys:
        return None, 0.0
    mx = max(v[1] for v in valleys)
    strong = [v for v in valleys if v[1] >= 0.4 * mx]
    best = max(strong, key=lambda v: v[0])
    return float(best[0]), float(best[1])


def _is_rg_pixel(h: float, s: float, v: float) -> bool:
    """Red / green / orange bed pixel (double + triple colour)."""
    if s < 40.0 or v < 28.0:
        return False
    # OpenCV H is 0..180. Orange doubles sit near H=10–25.
    if h < 25.0 or h > 155.0:
        return True
    if 40.0 <= h <= 100.0:
        return True
    return False


def _rg_segments_along_ray(
    hsv: np.ndarray, bx: float, by: float, ang: float,
    r_lo: float = 35.0, r_hi: float = 380.0, step: float = 1.0,
    min_len: float = 3.0,
) -> list[tuple[float, float]]:
    """R/G colour runs along a ray: list of (r_start, r_end) inclusive."""
    h_img, w_img = hsv.shape[:2]
    ca, sa = math.cos(ang), math.sin(ang)
    segs: list[tuple[float, float]] = []
    in_seg = False
    r0 = 0.0
    last_r = r_lo
    r = r_lo
    while r <= r_hi:
        x = int(round(bx + r * ca))
        y = int(round(by + r * sa))
        if x < 0 or y < 0 or x >= w_img or y >= h_img:
            break
        px = hsv[y, x]
        rg = _is_rg_pixel(float(px[0]), float(px[1]), float(px[2]))
        if rg and not in_seg:
            in_seg = True
            r0 = r
        elif not rg and in_seg:
            if r - 1.0 - r0 >= min_len:
                segs.append((r0, r - step))
            in_seg = False
        last_r = r
        r += step
    if in_seg and last_r - r0 >= min_len:
        segs.append((r0, last_r))
    return segs


def _triple_double_from_rg_segs(
    segs: list[tuple[float, float]],
    gray: np.ndarray,
    bx: float, by: float, ang: float,
    *,
    r_tri_expect: float | None = None,
    r_board_hi: float | None = None,
) -> tuple[float | None, float | None]:
    """Map R/G segments on one ray to (triple_outer_r, double_outer_r).

    Along a radius the board is: inner single → triple (R/G) → outer single →
    double (R/G) → miss. Under strong near-camera foreshortening the two R/G
    bands are only ~30–40 px apart; a concentric scale from the triple ellipse
    puts the double through mid-single ("halving" the outer singles).

    ``r_tri_expect`` (detected triple-ellipse radius on this ray) anchors which
    R/G band is the triple — without it, red number paint / LED bleed at large
    r wins and the free-ellipse cloud explodes (rT=300+).
    """
    r_hi_cap = float(r_board_hi) if r_board_hi is not None else 320.0
    r_te = float(r_tri_expect) if r_tri_expect is not None else None
    # Drop bull noise, hairline blips, and anything past the scoring area.
    segs = [
        (a, b) for a, b in segs
        if b >= 50.0 and (b - a) >= 2.5 and a <= r_hi_cap and b <= r_hi_cap * 1.02
    ]
    if not segs:
        return None, None

    ratio_lo, ratio_hi = 1.15, 2.50  # physical 1.59; room for perspective

    # --- pick triple: INNERMOST segment whose end is in the expect window ---
    # (Nearest-to-expect wrongly picks the double on the foreshortened near
    # side: circular triple-ellipse overestimates, so double-end is closer.)
    tri_end: float | None = None
    tri_idx = 0
    if r_te is not None and r_te > 20:
        # Wide window: near-side true triple can be ~0.7× the circular ellipse.
        lo, hi = r_te * 0.50, r_te * 1.25
        cands = [(i, b) for i, (_a, b) in enumerate(segs) if lo <= b <= hi]
        if cands:
            tri_idx, tri_end = cands[0][0], float(cands[0][1])
        else:
            # Soft fallback: innermost end still below 1.35× expect.
            for i, (_a, b) in enumerate(segs):
                if b <= r_te * 1.35:
                    tri_idx, tri_end = i, float(b)
                    break
    if tri_end is None:
        tri_idx, tri_end = 0, float(segs[0][1])

    # --- pick double: OUTERMOST later segment with a plausible ratio ---
    # (Nearest-to-r_te*1.59 underestimates the far side under perspective and
    # can pick a mid-single ghost; outermost-in-window is the true double.)
    r_de = (r_te * (DOUBLE_OUTER_MM / TRIPLE_OUTER_MM)) if r_te is not None else (tri_end * 1.59)
    dbl_end: float | None = None
    later = [float(b) for i, (_a, b) in enumerate(segs) if i > tri_idx and b >= tri_end + 8.0]
    valid = [b for b in later if ratio_lo <= (b / max(tri_end, 1.0)) <= ratio_hi]
    if valid:
        dbl_end = max(valid)

    if dbl_end is not None:
        return tri_end, dbl_end

    # Single usable band (or no valid later double): valley just outside triple.
    r_lo = tri_end + 10.0
    r_hi = min(max(r_de * 1.20, tri_end * 2.1), tri_end + 160.0, r_hi_cap)
    if r_hi <= r_lo + 5:
        return tri_end, None
    rd, pr = _metal_radius_outer(gray, bx, by, ang, r_lo, r_hi, min_prom=2.0)
    if rd is not None and pr >= 2.0 and rd >= tri_end + 10.0:
        return tri_end, float(rd)
    return tri_end, min(tri_end * (DOUBLE_OUTER_MM / TRIPLE_OUTER_MM), r_hi_cap)


def _ellipse_from_pts(pts: list) -> dict | None:
    pts_a = np.asarray(pts, np.float32).reshape(-1, 1, 2)
    if len(pts_a) < 5:
        return None
    try:
        (cx, cy), (ax, ay), ang = cv2.fitEllipse(pts_a)
    except cv2.error:
        return None
    return {"center": (float(cx), float(cy)), "axes": (float(ax), float(ay)), "angle": float(ang)}


def refine_rings_outer_metal_ellipses(
    img_rgb: np.ndarray, H: np.ndarray, bull: tuple[float, float],
    triple_ellipse: dict | None = None,
) -> tuple[np.ndarray | None, float, dict[str, Any]]:
    """Pull triple/double onto the coloured ring outer edges (free ellipses).

    Dark-valley snap often locks double-INNER or the number/LED metal, leaving
    H's double through mid-single on the camera-near side ("halving" the outer
    singles). Colour is the right signal:

      1. Along rays, find R/G segments (triple band + double band), capped by
         the detected triple ellipse so number-ring / LED paint cannot win
      2. Outer edge of each band = that ring's outer metal
      3. Free ellipses (centre may leave the bull — correct under perspective)
      4. BOUNDARY wire endpoints at bull-ray ∩ those ellipses
      5. ``solve_known_correspondence``

    Returns (H, reproj_mm, info) or (None, nan, info) on failure.
    """
    from calibration.homography import ray_ellipse_point, solve_known_correspondence
    from calibration.wires import _ellipse_radius_at

    H = np.asarray(H, dtype=np.float64).reshape(3, 3)
    H_inv = np.linalg.inv(H)
    bx, by = float(bull[0]), float(bull[1])
    hsv = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2HSV)
    gray = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    tri_cloud: list[tuple[float, float]] = []
    dbl_cloud: list[tuple[float, float]] = []
    n_color_double = 0
    n_valley_double = 0

    # Dense image-angle sample. Cap each ray by the triple-ellipse radius so a
    # red number or LED cannot become a "double" at r=300+.
    for deg in range(0, 360, 3):
        ang = math.radians(float(deg))
        if triple_ellipse is not None:
            r_tri_ell = float(_ellipse_radius_at(triple_ellipse, ang))
            r_hi = max(r_tri_ell * 2.35, r_tri_ell + 80.0)
            r_lo = max(40.0, r_tri_ell * 0.50)
        else:
            r_hi, r_lo = 300.0, 40.0
        segs = _rg_segments_along_ray(hsv, bx, by, ang, r_lo=r_lo, r_hi=r_hi)
        r_te = float(_ellipse_radius_at(triple_ellipse, ang)) if triple_ellipse is not None else None
        rt, rd = _triple_double_from_rg_segs(
            segs, gray, bx, by, ang, r_tri_expect=r_te, r_board_hi=r_hi,
        )
        if rt is None or rd is None:
            continue
        # Keep only physically-plausible pairs (drops LED bleed that slipped in).
        ratio = rd / max(rt, 1.0)
        if ratio < 1.15 or ratio > 2.50:
            continue
        # Also reject if triple wandered far from the colour-mask ellipse.
        if r_te is not None and abs(rt - r_te) > r_te * 0.40:
            continue
        tri_cloud.append((bx + rt * math.cos(ang), by + rt * math.sin(ang)))
        dbl_cloud.append((bx + rd * math.cos(ang), by + rd * math.sin(ang)))
        if len(segs) >= 2:
            n_color_double += 1
        else:
            n_valley_double += 1

    info: dict[str, Any] = {
        "n_triple_cloud": len(tri_cloud),
        "n_double_cloud": len(dbl_cloud),
        "n_color_double": n_color_double,
        "n_valley_double": n_valley_double,
        "method": "rg_band_outer",
    }
    if len(tri_cloud) < 16 or len(dbl_cloud) < 16:
        info["fail"] = "cloud"
        return None, float("nan"), info
    te, de = _ellipse_from_pts(tri_cloud), _ellipse_from_pts(dbl_cloud)
    if te is None or de is None:
        info["fail"] = "ellipse"
        return None, float("nan"), info
    info["triple_ell"] = te
    info["double_ell"] = de

    # Reject a double ellipse that collapsed onto the triple (still mid-single).
    ta = 0.5 * (te["axes"][0] + te["axes"][1])
    da = 0.5 * (de["axes"][0] + de["axes"][1])
    if da < ta * 1.22:
        info["fail"] = "double_too_close"
        info["triple_mean_ax"] = ta
        info["double_mean_ax"] = da
        return None, float("nan"), info

    tri_pts, dbl_pts = [], []
    for deg in BOUNDARY_DEG:
        a = math.radians(deg)
        p = H_inv @ np.array([100.0 * math.cos(a), 100.0 * math.sin(a), 1.0])
        p = p[:2] / p[2]
        ang = math.atan2(p[1] - by, p[0] - bx)
        pt = ray_ellipse_point((bx, by), ang, te)
        pd = ray_ellipse_point((bx, by), ang, de)
        if pt is None or pd is None:
            info["fail"] = "ray"
            return None, float("nan"), info
        tri_pts.append(pt)
        dbl_pts.append(pd)

    H2, err = solve_known_correspondence(bull, tri_pts, dbl_pts)
    return H2, float(err) if not math.isnan(err) else float("nan"), info


def snap_wires_to_color_edges(
    img_rgb: np.ndarray,
    H: np.ndarray,
    bull: tuple[float, float],
    triple_ellipse: dict,
    double_ellipse: dict,
    search_deg: float = 4.0,
    step_deg: float = 0.25,
    *,
    metal_radii: bool = True,
) -> tuple[np.ndarray, np.ndarray]:
    """Snap each model wire ray by colour; place endpoints on metal rings.

    1. Angular snap to max R/G colour edge (sector wires).
    2. Along that ray, place triple/double OUTER on a dark metal valley near the
       H-predicted radius. Prefer the **outermost** strong valley so we do not lock
       onto double-INNER (which puts the drawn double through mid-single).

    Returns (triple_px, double_px) in BOUNDARY_DEG order for ``solve_known_correspondence``.
    """
    from calibration.wires import _ellipse_radius_at
    from calibration.homography import ray_ellipse_point

    H = np.asarray(H, dtype=np.float64).reshape(3, 3)
    H_inv = np.linalg.inv(H)
    bx, by = float(bull[0]), float(bull[1])
    gray = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    hsv = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2HSV) if metal_radii else None
    tri_pts, dbl_pts = [], []
    for deg in BOUNDARY_DEG:
        a0 = math.radians(deg)
        p = H_inv @ np.array([_R_TRIPLE_MM * math.cos(a0), _R_TRIPLE_MM * math.sin(a0), 1.0])
        p = p[:2] / p[2]
        seed = math.degrees(math.atan2(p[1] - by, p[0] - bx))
        best_ang, best_sc = seed, -1.0
        for da in np.arange(-search_deg, search_deg + 1e-9, step_deg):
            ang = seed + float(da)
            ar = math.radians(ang)
            sc = 0.0
            for ell, frac, w in ((triple_ellipse, 0.90, 1.0), (double_ellipse, 0.96, 0.45)):
                # Sample on the ray from the bull — free ellipses are not bull-centred.
                p_ell = ray_ellipse_point((bx, by), ar, ell)
                if p_ell is None:
                    r = _ellipse_radius_at(ell, ar) * frac
                    x = bx + r * math.cos(ar)
                    y = by + r * math.sin(ar)
                else:
                    x = bx + (p_ell[0] - bx) * frac
                    y = by + (p_ell[1] - by) * frac
                hsv_l, hsv_r = _sample_sides(img_rgb, x, y, math.cos(ar), math.sin(ar))
                sc += w * side_diff_score(hsv_l, hsv_r)
            if sc > best_sc:
                best_sc, best_ang = sc, ang
        ar = math.radians(best_ang)
        ca, sa = math.cos(ar), math.sin(ar)
        if metal_radii:
            # Prefer R/G band outer edges (true triple/double). Cap by the
            # detected triple ellipse so number-ring / LED red cannot win.
            # Expected triple radius along this ray (from bull, not ellipse centre).
            p_te = ray_ellipse_point((bx, by), ar, triple_ellipse)
            r_tri_ell = (
                math.hypot(p_te[0] - bx, p_te[1] - by)
                if p_te is not None
                else float(_ellipse_radius_at(triple_ellipse, ar))
            )
            r_hi = max(r_tri_ell * 2.35, r_tri_ell + 80.0)
            r_lo = max(40.0, r_tri_ell * 0.50)
            hsv_img = hsv if hsv is not None else cv2.cvtColor(img_rgb, cv2.COLOR_RGB2HSV)
            segs = _rg_segments_along_ray(hsv_img, bx, by, ar, r_lo=r_lo, r_hi=r_hi)
            rt_c, rd_c = _triple_double_from_rg_segs(
                segs, gray, bx, by, ar,
                r_tri_expect=r_tri_ell, r_board_hi=r_hi,
            )
            # Triple must sit near the colour-mask ellipse — otherwise we latched
            # onto number-ring / LED red at r=300+.
            if (
                rt_c is not None
                and abs(rt_c - r_tri_ell) <= r_tri_ell * 0.40
            ):
                rt = rt_c
            else:
                rt, _ = _metal_radius_outer(
                    gray, bx, by, ar, r_tri_ell * 0.85, r_tri_ell * 1.15, min_prom=3.0,
                )
                if rt is None:
                    rt = _metal_radius_near(gray, bx, by, ar, r_tri_ell, window=0.12)
            if (
                rd_c is not None
                and rt is not None
                and rd_c >= rt + 10.0
                and 1.15 <= (rd_c / max(rt, 1.0)) <= 2.50
                and rd_c <= r_hi
            ):
                rd = rd_c
            else:
                # Valley in [triple+gap, board_hi], not around the (possibly mid-single) H prior.
                base = float(rt) + 12.0
                rd, _ = _metal_radius_outer(
                    gray, bx, by, ar, base,
                    min(r_hi, max(base + 30.0, float(rt) * 2.2)), min_prom=2.5,
                )
                if rd is None or rd < float(rt) + 10:
                    # Perspective-aware scale from colour-mask triple, not H.
                    rd = min(float(rt) * (DOUBLE_OUTER_MM / TRIPLE_OUTER_MM), r_hi)
            tri_pts.append((bx + rt * ca, by + rt * sa))
            dbl_pts.append((bx + rd * ca, by + rd * sa))
        else:
            # Free ellipses are NOT concentric with the bull under perspective —
            # must ray-cast from the bull, not add ellipse-centre radius.
            pt = ray_ellipse_point((bx, by), ar, triple_ellipse)
            pd = ray_ellipse_point((bx, by), ar, double_ellipse)
            if pt is None or pd is None:
                rt = _ellipse_radius_at(triple_ellipse, ar)
                rd = _ellipse_radius_at(double_ellipse, ar)
                tri_pts.append((bx + rt * ca, by + rt * sa))
                dbl_pts.append((bx + rd * ca, by + rd * sa))
            else:
                tri_pts.append((float(pt[0]), float(pt[1])))
                dbl_pts.append((float(pd[0]), float(pd[1])))
    return np.asarray(tri_pts, dtype=np.float64), np.asarray(dbl_pts, dtype=np.float64)


def _headline_score(img_rgb: np.ndarray, H: np.ndarray) -> float:
    """Objective for refinement: triple colour score + small bonus per flip.

    Prefer fewer mid-sector landings (flips) without ignoring continuous separation.
    """
    t = check_radial_wires(img_rgb, H, _R_TRIPLE_MM)
    return float(t["mean_score"] + 0.015 * t["flips"])


def refine_homography_by_color(
    img_rgb: np.ndarray,
    H: np.ndarray,
    bull: tuple[float, float],
    triple_ellipse: dict,
    double_ellipse: dict,
) -> tuple[np.ndarray, float, dict[str, Any]]:
    """Colour-guided refinement after the combinatorial wire solve.

    1. Micro-rotate board phase to maximise R/G edge score.
    2. Snap each wire ray to max R/G edge; place radii on **outermost** metal valleys.
    3. ``solve_known_correspondence`` (fixed wire indices).
    4. Tight phase polish + second snap; keep best by colour score.
    5. Free ellipses from outer-metal clouds → ray∩ellipse → re-solve (fixes double sitting
       mid-single when nearest-valley locked onto double-inner). Accept if wire score holds.

    Returns (H, reproj_mm, info).
    """
    from calibration.homography import solve_known_correspondence

    H0 = np.asarray(H, dtype=np.float64).reshape(3, 3)
    sc0 = _headline_score(img_rgb, H0)
    info: dict[str, Any] = {"score_before": sc0}
    candidates: list[tuple[np.ndarray, float, float]] = []  # H, colour_score, reproj

    def _consider(Hcand, err):
        if Hcand is None or err > 1e17:
            return
        sc = _headline_score(img_rgb, Hcand)
        candidates.append((np.asarray(Hcand, float).reshape(3, 3), sc, float(err)))

    _consider(H0, 1e9)  # baseline (reproj filled later if chosen)

    Hp, d0 = refine_phase_by_color(img_rgb, H0, lo_deg=-9.0, hi_deg=9.0, step_deg=0.2)
    info["phase1_deg"] = d0
    _consider(Hp, 1e9)

    tri_px, dbl_px = snap_wires_to_color_edges(
        img_rgb, Hp, bull, triple_ellipse, double_ellipse,
        search_deg=5.0, step_deg=0.2,
    )
    H1, err1 = solve_known_correspondence(bull, tri_px, dbl_px)
    _consider(H1, err1)

    if H1 is not None and err1 <= 1e17:
        H2, d1 = refine_phase_by_color(img_rgb, H1, lo_deg=-3.0, hi_deg=3.0, step_deg=0.05)
        info["phase2_deg"] = d1
        _consider(H2, err1)

        tri2, dbl2 = snap_wires_to_color_edges(
            img_rgb, H2, bull, triple_ellipse, double_ellipse,
            search_deg=3.0, step_deg=0.1,
        )
        H3, err3 = solve_known_correspondence(bull, tri2, dbl2)
        _consider(H3, err3)

        if H3 is not None and err3 <= 1e17:
            H4, d2 = refine_phase_by_color(img_rgb, H3, lo_deg=-1.5, hi_deg=1.5, step_deg=0.05)
            info["phase3_deg"] = d2
            _consider(H4, err3)

    # Prefer highest colour score; break ties with lower reproj.
    candidates.sort(key=lambda t: (-t[1], t[2]))
    H_out, sc_out, err_out = candidates[0]
    if err_out >= 1e9:
        tri_px, dbl_px = snap_wires_to_color_edges(
            img_rgb, H_out, bull, triple_ellipse, double_ellipse,
            search_deg=2.5, step_deg=0.15,
        )
        H_r, err_r = solve_known_correspondence(bull, tri_px, dbl_px)
        if H_r is not None and err_r <= 1e17 and _headline_score(img_rgb, H_r) >= sc_out - 1e-6:
            H_out, err_out = H_r, err_r
        else:
            err_out = float("nan")

    # Outer free ellipses from R/G band edges: fix double mid-single on the near
    # side. After accepting, re-snap wire angles (phase can drift when radii move
    # a lot) so sector colour score stays product-good.
    outer_info: dict[str, Any] = {"iters": 0, "accepted": False}
    info["outer_ellipse"] = outer_info
    for it in range(2):
        H_ell, err_ell, ell_info = refine_rings_outer_metal_ellipses(
            img_rgb, H_out, bull, triple_ellipse=triple_ellipse,
        )
        outer_info.update(
            {k: ell_info[k] for k in ell_info if k not in ("triple_ell", "double_ell")}
        )
        outer_info["iters"] = it + 1
        if H_ell is None or math.isnan(err_ell) or err_ell >= 1e17:
            break
        # Re-phase + angular re-snap, but take radii from the free ellipses
        # (metal_radii=False). Colour-metal re-snap was putting the double back
        # through mid-single on the near side and undoing the free-ellipse fix.
        te = ell_info.get("triple_ell") or triple_ellipse
        de = ell_info.get("double_ell") or double_ellipse
        Hp, d_ph = refine_phase_by_color(img_rgb, H_ell, lo_deg=-4.0, hi_deg=4.0, step_deg=0.1)
        outer_info["phase_deg"] = d_ph
        tri_px, dbl_px = snap_wires_to_color_edges(
            img_rgb, Hp, bull, te, de,
            search_deg=3.0, step_deg=0.15, metal_radii=False,
        )
        H_fix, err_fix = solve_known_correspondence(bull, tri_px, dbl_px)
        if H_fix is None or err_fix >= 1e17:
            H_fix, err_fix = H_ell, err_ell
        tri_chk = check_radial_wires(img_rgb, H_fix, _R_TRIPLE_MM)
        mean_ell = float(tri_chk["mean_score"])
        flips_ell = int(tri_chk["flips"])
        # Free-ellipse H often rotates phase to fit noisy ring points and
        # tanks the sector-wire score. Only accept when wires stay product-good
        # (colour-band snap alone already fixes mid-single on most cams).
        sc_before_outer = float(sc_out)
        if mean_ell < 0.40 or flips_ell < 15 or mean_ell < sc_before_outer - 0.08:
            outer_info["score_rejected"] = mean_ell
            outer_info["flips_rejected"] = flips_ell
            break
        delta = float(np.linalg.norm(H_fix - H_out))
        H_out = H_fix
        sc_out = _headline_score(img_rgb, H_fix)
        err_out = err_fix
        triple_ellipse = te
        double_ellipse = de
        outer_info["accepted"] = True
        outer_info["score"] = mean_ell
        outer_info["flips"] = flips_ell
        outer_info["delta_H"] = delta
        if delta < 8.0 or it >= 1:
            break

    info["score_after"] = sc_out
    info["reproj_mm"] = float(err_out) if not math.isnan(err_out) else None
    return H_out, float(err_out) if not math.isnan(err_out) else float("nan"), info


def solve_and_check(
    img_rgb: np.ndarray,
    cam: int,
    *,
    refine: bool = True,
    use_undistort: bool = False,
) -> dict[str, Any]:
    """Blueprint align (junction double) → colour gate report.

    ``refine`` is kept for API compatibility; the production path is the
    junction blueprint (phase polish inside ``align_blueprint``). The old
    colour/metal radial refine is no longer applied — it optimised the wire
    headline while parking rings mid-single.
    """
    from calibration.align_blueprint import align_blueprint
    from calibration.undistort import prepare_board_image

    work, pixel_space, _ud, ud_gate = prepare_board_image(
        img_rgb, cam, use_undistort=use_undistort,
    )
    bp = align_blueprint(
        work,
        cam=cam,
        try_pnp=False,
        phase_refine=bool(refine),
        already_prepared=True,
        pixel_space=pixel_space,
    )
    if not bp.get("ok"):
        return {"ok": False, "why": bp.get("why", "blueprint failed")}
    H = bp["H"]
    err = float(bp["reproj_mm"])
    report = check_homography_colors(work, H)
    report["ok"] = True
    report["reproj_mm"] = err
    report["n_detected"] = int(bp.get("n_wires", 0))
    report["n_junctions"] = int(bp.get("n_junctions", 0))
    report["double_source"] = bp.get("double_source")
    report["junction_residual_mean"] = bp.get("junction_residual_mean")
    report["pixel_space"] = pixel_space
    report["undistort_gate"] = ud_gate
    report["H"] = H
    report["work_image"] = work
    report["refine"] = {
        "method": bp.get("method"),
        "phase_deg": bp.get("phase_deg"),
        "double_source": bp.get("double_source"),
    }
    # Explicit ring-crossing summary (the instrument that matters for rings).
    rings = report.get("rings") or {}
    report["ring_crossings"] = {
        name: {
            "flips": int(v.get("flips", 0)),
            "same": int(v.get("same", 0)),
        }
        for name, v in rings.items()
        if isinstance(v, dict)
    }
    return report
