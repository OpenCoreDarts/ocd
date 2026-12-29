"""Stage 1: fit ellipses to the bull / triple / double ring boundaries on the empty board.

Angled views project the board's concentric circles to ellipses (cv2.fitEllipse).

Strategy:
  1. Build a red+green color mask — the colored ring sectors form two concentric band
     regions (triple ring ~99-107 mm, double ring ~162-170 mm) plus the central bull.
  2. A closed bright light ring around the board, when the camera sees one, says where the board
     is: look for the bands inside it, by their radius from its centre.
  3. Without one (the light is hidden from the camera, the ring is cut off, a bright wall is the
     brightest thing in view), try every plausible centre in the whole picture for a bull inside
     two concentric red-and-green bands.
  4. Not found: the same search with the colours widened less, for a camera that looks at the board
     from a flat angle; then all of it with the light's own colour taken out; then with paler colours.
  5. Triple ring: free ellipse fit; bull: innermost small component inside the triple;
     double ring: ellipse fit with the centre fixed at the triple ring's centre.

What comes out is a complete, plausible set of rings or nothing: a wrong set would be reported as
"only N wires" and send the player looking for the wrong fault.
"""
from __future__ import annotations

import itertools
from typing import Optional

import cv2
import numpy as np

from calibration.board_model import DOUBLE_OUTER_MM, TRIPLE_OUTER_MM
from calibration.io_util import save_overlay


# helpers

def _ellipse_dict(e) -> dict:
    """Convert cv2.fitEllipse result to a plain dict."""
    (cx, cy), (ax, ay), ang = e
    return {"center": (float(cx), float(cy)), "axes": (float(ax), float(ay)), "angle": float(ang)}


def _free_ellipse(mask: np.ndarray):
    """Fit an ellipse to the outer boundary of a binary mask.  Returns cv2 ellipse or None."""
    conts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not conts:
        return None
    pts = np.vstack(conts)
    if len(pts) < 5:
        return None
    try:
        return cv2.fitEllipse(pts)
    except cv2.error:
        return None


def _constrained_ellipse(pts_xy: list, cx: float, cy: float):
    """Fit an ellipse with centre fixed at (cx, cy) using least-squares on the conic.

    Solves  A·x² + B·xy + C·y² = 1  (translated so that centre is the origin),
    then converts to the (centre, axes, angle) form that cv2.fitEllipse returns.
    Returns None if the solution is not a proper ellipse.
    """
    if len(pts_xy) < 5:
        return None
    pts = np.array(pts_xy, dtype=np.float64) - np.array([cx, cy])
    x, y = pts[:, 0], pts[:, 1]
    M = np.column_stack([x ** 2, x * y, y ** 2])
    rhs = np.ones(len(pts))
    params, _, _, _ = np.linalg.lstsq(M, rhs, rcond=None)
    A, B, C = params
    if B ** 2 - 4 * A * C >= 0 or A <= 0 or C <= 0:
        return None                          # not an ellipse
    M_conic = np.array([[A, B / 2], [B / 2, C]])
    eigenvalues, eigenvectors = np.linalg.eigh(M_conic)
    if np.any(eigenvalues <= 0):
        return None
    semi = 1.0 / np.sqrt(eigenvalues)       # semi-axes lengths
    angle = float(np.degrees(np.arctan2(eigenvectors[1, 0], eigenvectors[0, 0])))   # of the first, long axis
    full_axes = (float(2 * semi[0]), float(2 * semi[1]))
    return ((float(cx), float(cy)), full_axes, angle)


def _outer_pts_from_centre(mask: np.ndarray, cx: float, cy: float,
                            n_angles: int = 720,
                            min_r: int = 50, max_r: int = 450,
                            min_hit: int = 100) -> list:
    """Cast rays from (cx, cy) and collect the outermost mask pixel per direction; one within `min_hit` of
    the centre is not the ring."""
    h, w = mask.shape
    a = np.linspace(0, 2 * np.pi, n_angles, endpoint=False)
    ca, sa = np.cos(a)[:, None], np.sin(a)[:, None]
    r = np.arange(min_r, max_r)[None, :]
    xi, yi = (cx + r * ca).astype(np.int64), (cy + r * sa).astype(np.int64)
    # A ray ends where it leaves the picture.
    inside = np.logical_and.accumulate((xi >= 0) & (xi < w) & (yi >= 0) & (yi < h), axis=1)
    hit = inside & (mask[np.clip(yi, 0, h - 1), np.clip(xi, 0, w - 1)] > 0)
    last = np.where(hit.any(axis=1), max_r - 1 - np.argmax(hit[:, ::-1], axis=1), 0)
    return [(cx + n * c, cy + n * d) for n, c, d in zip(last.tolist(), ca[:, 0], sa[:, 0]) if n > min_hit]


def _scale_odd(size: int, scale: float) -> int:
    """A kernel size for this picture. The sizes were chosen on 720 lines and stay exactly that near it."""
    if abs(scale - 1.0) <= 0.15:
        return size
    return max(3, int(round(size * scale)) | 1)


def _color_masks(hsv: np.ndarray, *, relaxed: bool = False) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (red, green, colored): red and green as 0/1, both together cleaned of speckle as 0/255."""
    h_ch, s_ch, v_ch = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    if relaxed:
        red = ((h_ch < 18) | (h_ch > 155)) & (s_ch > 40) & (v_ch > 18)
        green = (h_ch >= 35) & (h_ch <= 95) & (s_ch > 40) & (v_ch > 18)
    else:
        red = ((h_ch < 15) | (h_ch > 160)) & (s_ch > 60) & (v_ch > 20)
        green = (h_ch >= 55) & (h_ch <= 90) & (s_ch > 60) & (v_ch > 20)
    scale = min(hsv.shape[:2]) / 720.0
    k_close, k_open = _scale_odd(5, scale), _scale_odd(3, scale)
    colored = (red | green).astype(np.uint8) * 255
    colored = cv2.morphologyEx(colored, cv2.MORPH_CLOSE, np.ones((k_close, k_close), np.uint8), iterations=3)
    colored = cv2.morphologyEx(
        colored, cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_open, k_open)), iterations=2
    )
    return red.astype(np.uint8), green.astype(np.uint8), colored


def _norm_ellipse_dist(x: float, y: float, ed: dict) -> float:
    """Normalized radius of (x, y) inside ellipse `ed` (1.0 = on boundary, <1 = inside)."""
    cx, cy = ed["center"]
    ax, ay = ed["axes"]
    if ax <= 1e-3 or ay <= 1e-3:
        return 1e9
    ang = np.radians(ed["angle"])
    ca, sa = float(np.cos(ang)), float(np.sin(ang))
    dx, dy = x - cx, y - cy
    u = dx * ca + dy * sa
    v = -dx * sa + dy * ca
    return float(np.hypot(u / (ax / 2.0), v / (ay / 2.0)))


def _ellipse_mean_r(ed: dict) -> float:
    return float(ed["axes"][0] + ed["axes"][1]) / 4.0


#: The double ring's outer edge against the treble ring's, seen at an angle: 1.53-2.04 on good pictures.
_DOUBLE_TO_TRIPLE = (1.18, 2.15)
#: The bull against the treble ring with the widening of the colours taken off again: 0.149 on every board, and
#: 0.14-0.17 on good pictures.
_BULL_TO_TRIPLE = (0.125, 0.20)
#: How much of the treble ring must be coloured, and how much of the space inside it may be, against the ring:
#: 0.9 and up to 0.05 on good pictures, 0.4 and 0.9 in noise.
_MIN_RING_FILLED = 0.5
_MAX_GAP_TO_RING = 0.25

#: The search without a light ring looks at this many patches of colour, the largest first. A board has a bull and
#: two bands, in arcs at worst; a noisy picture has thousands.
_MAX_PATCHES = 40
#: ... and tries this many different sets of them as the treble ring. On a board the first is nearly always the one.
_MAX_BANDS = 20


def _bull_fits(bull: dict, triple: dict, widened: float) -> bool:
    """Is the bull the right size for this treble ring, and near its middle?

    The double ring with something coloured around the board passes for a treble with its double, and a speck
    near the middle passes for a bull. The size of one against the other gives both away."""
    r_tri = _ellipse_mean_r(triple) - widened
    return (r_tri > 0 and _BULL_TO_TRIPLE[0] <= (_ellipse_mean_r(bull) - widened) / r_tri <= _BULL_TO_TRIPLE[1]
            and _norm_ellipse_dist(*bull["center"], triple) < 0.65)


def _rings_sane(rings: dict, h_img: int, w_img: int, widened: float) -> bool:
    """Can these three be the rings of one board? `widened`: how many pixels the colours were dilated."""
    bull, tri, dbl = rings["bull"], rings["triple_outer"], rings["double_outer"]
    if bull is None or tri is None or dbl is None:
        return False
    t_ax = sorted(tri["axes"])
    if t_ax[0] < 0.06 * min(h_img, w_img) or t_ax[1] > 1.35 * max(h_img, w_img) or t_ax[1] / t_ax[0] > 3.5:
        return False
    return (_DOUBLE_TO_TRIPLE[0] <= _ellipse_mean_r(dbl) / _ellipse_mean_r(tri) <= _DOUBLE_TO_TRIPLE[1]
            and _bull_fits(bull, tri, widened))


def _stands_alone(colored: np.ndarray, triple: dict) -> bool:
    """Is there a gap between the bull and the treble ring? In a picture full of colour or of noise any ring can
    be found, but the space inside it is as coloured as the ring."""
    h, w = colored.shape
    around, gap = np.zeros((h, w), np.uint8), np.zeros((h, w), np.uint8)
    for size, value in ((0.75, 1), (0.40, 0)):
        cv2.ellipse(gap, (triple["center"], tuple(size * v for v in triple["axes"]), triple["angle"]), value, -1)
    cv2.ellipse(around, (triple["center"], triple["axes"], triple["angle"]), 1, -1)
    cv2.ellipse(around, (triple["center"], tuple(0.92 * v for v in triple["axes"]), triple["angle"]), 0, -1)
    on_ring, in_gap = (float((colored[m > 0] > 0).mean()) if m.any() else 0.0 for m in (around, gap))
    return on_ring > _MIN_RING_FILLED and in_gap < _MAX_GAP_TO_RING * on_ring


def _angular_coverage(mask: np.ndarray, cx: float, cy: float, n_bins: int = 36) -> float:
    """The share of the directions around (cx, cy) in which the mask has something."""
    ys, xs = np.nonzero(mask)
    ang = np.arctan2(ys - cy, xs - cx)
    bins = np.clip(((ang + np.pi) / (2.0 * np.pi) * n_bins).astype(np.int32), 0, n_bins - 1)
    return len(np.unique(bins)) / float(n_bins)


def _is_bicolor(red_px: int, green_px: int, min_share: float) -> bool:
    tot = red_px + green_px
    return tot > 0 and min(red_px, green_px) / float(tot) >= min_share


def _ring_ids(seed, other_r: float, comps: list, r_triple: float) -> list:
    """The components of the ring `seed` belongs to. A component is (area, label, median radius).

    That is the seed, plus any OTHER component that is nearer this ring's radius than the other's AND
    comparable in size to the seed. The size gate is what keeps this safe on a whole ring: a real fragment
    (the ring's other half) is comparable to the seed and gets reunited, while noise speckle (tiny arcs,
    glints) is a fraction of the seed and is left out, so a camera whose rings are intact fits the same."""
    seed_area, seed_i, seed_r = seed
    return [seed_i] + [i for area, i, med_r in comps
                       if i != seed_i and med_r >= 0.72 * r_triple and area >= 0.15 * seed_area
                       and abs(med_r - seed_r) <= abs(med_r - other_r)]


def _mask_of(labels: np.ndarray, ids) -> np.ndarray:
    lut = np.zeros(int(labels.max()) + 1, np.uint8)
    lut[list(ids)] = 255
    return lut[labels]


def _double_ellipse(double_mask: np.ndarray, t_cx: float, t_cy: float, **rays):
    """Double ring: ellipse fit with the centre fixed at the triple ring's centre. The ring is partly cut off
    at the bottom of a camera's picture and a free fit drifts badly.

    Under strong perspective concentric board circles do NOT share an image centre, so this is an
    approximation; the solve places the double's anchors on the wires' own crossings later."""
    e = _constrained_ellipse(_outer_pts_from_centre(double_mask, t_cx, t_cy, **rays), t_cx, t_cy)
    return e if e is not None else _free_ellipse(double_mask)


def _no_rings() -> dict:
    return {"bull": None, "triple_outer": None, "double_outer": None}


def _light_ring(hsv: np.ndarray):
    """The outline of the largest bright white thing in the picture (the light ring, if the camera sees it)."""
    bright = ((hsv[:, :, 2] > 180) & (hsv[:, :, 1] < 80)).astype(np.uint8) * 255
    bright = cv2.morphologyEx(bright, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8), iterations=5)
    conts, _ = cv2.findContours(bright, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    return max(conts, key=cv2.contourArea) if conts else None


def _detect_with_led_ring(hsv: np.ndarray, colored_clean: np.ndarray, h_img: int, w_img: int) -> dict:
    """The rings inside the closed bright ring of light around the board."""
    rings = _no_rings()
    # 1. Board area: the inside of the light ring.
    led_c = _light_ring(hsv)
    if led_c is None:
        return rings
    M = cv2.moments(led_c)
    if M["m00"] <= 1e-6:                     # a speck of light has no area and no centre
        return rings
    bx = M["m10"] / M["m00"]
    by = M["m01"] / M["m00"]

    board_interior = np.zeros((h_img, w_img), np.uint8)
    cv2.drawContours(board_interior, [led_c], -1, 255, -1)
    board_interior = cv2.morphologyEx(
        board_interior, cv2.MORPH_ERODE, np.ones((15, 15), np.uint8), iterations=2
    )

    # 2. Dilate to merge fragmented sectors into solid ring bands.
    colored = cv2.bitwise_and(colored_clean, board_interior)
    colored_dil = cv2.morphologyEx(colored, cv2.MORPH_DILATE, np.ones((9, 9), np.uint8), iterations=2)

    # 3. Assign components to bull / triple / double by RADIUS, not area.
    #    The colored mask holds exactly three structures (bull, triple band, double band), each possibly
    #    split into arcs by uneven light. "Largest = double, 2nd = triple" breaks two ways: the triple band
    #    can out-area the double, and a fragmented double's largest arc can outrank the whole triple.
    #    Radius from a robust centre is immune to both — the two rings sit at a fixed 170/107 ratio and the
    #    bull sits near the centre.
    #    Radius reference: the light ring's centroid (bx, by). It is the centroid of a CLOSED bright contour,
    #    so it does not shift when a colour band loses an arc — unlike the colored mask's centroid, which a
    #    large asymmetric (partly cut-off) double ring drags off the true centre.
    n_lab, labels, stats, centroids = cv2.connectedComponentsWithStats(colored_dil)
    comps = []                                   # (area, label, median radius from the light ring's centre)
    for i in range(1, n_lab):
        area = stats[i, cv2.CC_STAT_AREA]
        if area < 1000:
            continue
        cx, cy = float(centroids[i, 0]), float(centroids[i, 1])
        if np.linalg.norm([cx - bx, cy - by]) >= 250:
            continue
        yy, xx = np.nonzero(labels == i)
        comps.append((float(area), i, float(np.median(np.hypot(xx - bx, yy - by)))))
    if len(comps) < 2:
        return rings

    # The two ring bands are the two largest colored structures. Order them by radius: the outer is the
    # double, the inner the triple.
    two_biggest = sorted(comps, key=lambda t: t[0])[-2:]
    inner, outer = sorted(two_biggest, key=lambda t: t[2])
    r_triple, r_double = inner[2], outer[2]
    triple_mask = _mask_of(labels, _ring_ids(inner, r_double, comps, r_triple))
    double_mask = _mask_of(labels, _ring_ids(outer, r_triple, comps, r_triple))

    # 4. Triple ring: free ellipse fit (nearly complete arc, ~358°).
    e_triple = _free_ellipse(triple_mask)
    if e_triple is None:
        return rings
    rings["triple_outer"] = _ellipse_dict(e_triple)

    # 5. Bull: the innermost small component, near the robust centre. Gated on radius (well inside the
    #    triple), not on distance to the triple ellipse's centre — under perspective that centre is offset
    #    from the bull, and on a fragmented triple it is offset badly enough to reject a real bull.
    bull_cands = [(med_r, i) for _, i, med_r in comps if i not in (inner[1], outer[1]) and med_r < 0.70 * r_triple]
    if bull_cands:
        e_bull = _free_ellipse(_mask_of(labels, [min(bull_cands)[1]]))
        rings["bull"] = _ellipse_dict(e_bull) if e_bull is not None else None

    # 6. Double ring.
    e_double = _double_ellipse(double_mask, *rings["triple_outer"]["center"])
    rings["double_outer"] = _ellipse_dict(e_double) if e_double is not None else None
    return rings if _rings_sane(rings, h_img, w_img, widened=8) else _no_rings()


def _detect_without_led_ring(red_u8: np.ndarray, green_u8: np.ndarray, colored_clean: np.ndarray,
                             widen: int = 2) -> dict:
    """The rings with nothing to say where the board is: a bull inside two concentric bands, both red AND
    green, around any plausible centre in the picture.

    The two colours are what tells a board from a red surround, a coloured wall or a poster.
    `widen`: how often the colours are dilated to join the sectors of a band. From a flat angle the treble and
    the double ring are only a few pixels apart on the far side, and too much of it joins the two."""
    h_img, w_img = colored_clean.shape
    short, img_area = float(min(h_img, w_img)), float(h_img * w_img)
    scale = short / 720.0
    k_dil = _scale_odd(9, scale)
    widened, dil = widen * (k_dil // 2), colored_clean
    if widen:
        dil = cv2.morphologyEx(dil, cv2.MORPH_DILATE, np.ones((k_dil, k_dil), np.uint8), iterations=widen)
    n_lab, labels, stats, centroids = cv2.connectedComponentsWithStats(dil)

    area_min_ring = max(250.0, 800.0 * scale * scale)
    comps: dict[int, tuple] = {}                 # label -> (area, some of its xs and ys, red pixels, green pixels)
    centers: list[tuple[float, float]] = []
    for i in (1 + np.argsort(-stats[1:, cv2.CC_STAT_AREA], kind="stable")[:_MAX_PATCHES]).tolist():
        x0, y0, bw, bh, area = (int(v) for v in stats[i])
        if area < max(100.0, 350.0 * scale * scale):
            continue
        box = (slice(y0, y0 + bh), slice(x0, x0 + bw))
        here = labels[box] == i
        red_px, green_px = int(red_u8[box][here].sum()), int(green_u8[box][here].sum())
        bicolor = _is_bicolor(red_px, green_px, 0.08)
        if not bicolor and area > 0.03 * img_area:
            continue                             # a surround or a wall of one colour
        yy, xx = np.nonzero(here)
        some = slice(None, None, 1 + area // 500)     # enough for a median radius
        comps[i] = (float(area), xx[some] + x0, yy[some] + y0, red_px, green_px)
        # The board's centre is near the bull's, and near the middle of either band.
        if area <= 0.06 * img_area and max(bw, bh) < 3.0 * min(bw, bh):
            centers.append((float(centroids[i, 0]), float(centroids[i, 1])))
        if bicolor and area >= area_min_ring:
            e = _free_ellipse(here.astype(np.uint8) * 255)
            if e is not None:
                centers.append((float(e[0][0]) + x0, float(e[0][1]) + y0))
    if len(comps) < 3:
        return _no_rings()

    uniq_centers: list[tuple[float, float]] = []
    for c in centers:
        if all(np.hypot(c[0] - ux, c[1] - uy) > 12.0 * scale for ux, uy in uniq_centers):
            uniq_centers.append(c)

    best_score, best_rings = -1.0, _no_rings()
    bands: dict[frozenset, Optional[dict]] = {}  # the components of a treble -> its ellipse, None if it is no ring
    bulls: dict[int, Optional[dict]] = {}
    tried = set()
    for bx, by in uniq_centers:
        near = [(area, i, float(np.median(np.hypot(xx - bx, yy - by)))) for i, (area, xx, yy, _, _) in comps.items()
                if np.hypot(centroids[i, 0] - bx, centroids[i, 1] - by) < 0.65 * short]
        seeds = sorted((t for t in near if t[0] >= area_min_ring and t[2] >= 0.05 * short
                        and _is_bicolor(comps[t[1]][3], comps[t[1]][4], 0.08)), reverse=True)[:6]
        for a, b in itertools.combinations(seeds, 2):
            inner, outer = sorted((a, b), key=lambda t: t[2])
            r_triple, r_double = inner[2], outer[2]
            if r_triple < 0.06 * short or not _DOUBLE_TO_TRIPLE[0] <= r_double / r_triple <= _DOUBLE_TO_TRIPLE[1]:
                continue
            tri_ids = _ring_ids(inner, r_double, near, r_triple)
            dbl_ids = _ring_ids(outer, r_triple, near, r_triple)
            key = (frozenset(tri_ids), frozenset(dbl_ids))
            if key in tried or not all(_is_bicolor(sum(comps[i][3] for i in ids), sum(comps[i][4] for i in ids), 0.10)
                                       for ids in (tri_ids, dbl_ids)):
                continue

            if key[0] not in bands:
                if len(bands) >= _MAX_BANDS:
                    return best_rings
                triple_mask = _mask_of(labels, tri_ids)
                e_triple = _free_ellipse(triple_mask)
                triple = _ellipse_dict(e_triple) if e_triple is not None else None
                if triple is not None:           # a ring is hollow; a patch of colour is not
                    filled = np.count_nonzero(triple_mask) / max(1.0, np.pi * triple["axes"][0] * triple["axes"][1] / 4.0)
                    if filled >= 0.72 or not _stands_alone(dil, triple):
                        triple = None
                bands[key[0]] = triple
            triple = bands[key[0]]
            if triple is None or _norm_ellipse_dist(bx, by, triple) >= 0.55:
                continue
            t_cx, t_cy = triple["center"]
            tried.add(key)                       # another centre inside it finds the same two bands

            bull_cands = [(float(np.median(np.hypot(comps[i][1] - t_cx, comps[i][2] - t_cy))), i) for _, i, _ in near
                          if i not in tri_ids and i not in dbl_ids
                          and _norm_ellipse_dist(*centroids[i], triple) < 0.65]
            if not bull_cands or min(bull_cands)[0] >= 0.65 * r_triple:
                continue
            bull_id = min(bull_cands)[1]
            if bull_id not in bulls:
                e_bull = _free_ellipse(_mask_of(labels, [bull_id]))
                bulls[bull_id] = _ellipse_dict(e_bull) if e_bull is not None else None
            bull = bulls[bull_id]
            if bull is None or not _bull_fits(bull, triple, widened):
                continue
            double_mask = _mask_of(labels, dbl_ids)
            e_double = _double_ellipse(double_mask, t_cx, t_cy, min_r=max(10, int(0.45 * r_triple)),
                                       max_r=int(np.hypot(h_img, w_img)), min_hit=max(20, int(0.85 * r_triple)))
            if e_double is None:
                continue
            cand = {"bull": bull, "triple_outer": triple, "double_outer": _ellipse_dict(e_double)}
            if not _rings_sane(cand, h_img, w_img, widened):
                continue

            cov_t, cov_d = (_angular_coverage(m, t_cx, t_cy) for m in (_mask_of(labels, tri_ids), double_mask))
            if cov_t < 0.45 or cov_d < 0.30:
                continue
            ratio = _ellipse_mean_r(cand["double_outer"]) / _ellipse_mean_r(triple)
            score = (2.0 * cov_t + cov_d + max(0.0, 1.0 - abs(ratio - DOUBLE_OUTER_MM / TRIPLE_OUTER_MM) / 0.60)
                     + (0.3 if _is_bicolor(comps[bull_id][3], comps[bull_id][4], 0.08) else 0.0))
            if score > best_score:
                best_score, best_rings = score, cand
    return best_rings


def ring_diagnostics(img_rgb: np.ndarray) -> dict:
    """What the search had to go on, as a few numbers: how much light ring, how much red and green."""
    h_img, w_img = img_rgb.shape[:2]
    hsv = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2HSV)
    ring = _light_ring(hsv)
    out = {"w": w_img, "h": h_img,
           "led_pct": round(100.0 * (cv2.contourArea(ring) if ring is not None else 0.0) / (h_img * w_img), 1)}
    for name, relaxed in (("", False), ("relaxed_", True)):
        red, green, colored = _color_masks(hsv, relaxed=relaxed)
        out.update({name + "red_pct": round(100.0 * float(red.mean()), 2),
                    name + "green_pct": round(100.0 * float(green.mean()), 2),
                    name + "comps": cv2.connectedComponents(colored)[0] - 1})
    return out


def _white_balance(img_rgb: np.ndarray) -> np.ndarray:
    """Normalize RGB channels by their 95th percentile so warm/cool room lights
    don't tint cream sisal into the red/green masks."""
    flat = img_rgb.reshape(-1, 3)
    p95 = np.percentile(flat, 95, axis=0).astype(np.float32)
    if float(np.min(p95)) < 10.0:
        return img_rgb
    scale = float(np.mean(p95)) / np.maximum(p95, 1.0)
    return np.clip(img_rgb.astype(np.float32) * scale, 0, 255).astype(np.uint8)


def _attempts(img_rgb: np.ndarray):
    """The searches, the most trusted first; each one runs only if the ones before it found no board."""
    hsv = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2HSV)
    yield _detect_with_led_ring(hsv, _color_masks(hsv)[2], *img_rgb.shape[:2])
    # The noise of a dark picture is speckled with "red" and "green", which joins the bands to each other.
    calm = cv2.GaussianBlur(img_rgb, (0, 0), 2.0 * min(img_rgb.shape[:2]) / 720.0)
    # A warm lamp turns the cream beds into "red", a cold one into "green"; a dim one leaves the colours pale.
    for balanced, relaxed in ((False, False), (True, False), (True, True)):
        hsv = cv2.cvtColor(_white_balance(calm) if balanced else calm, cv2.COLOR_RGB2HSV)
        masks = _color_masks(hsv, relaxed=relaxed)
        for widen in (2, 1, 0):
            yield _detect_without_led_ring(*masks, widen=widen)


# public API

def detect_rings(img_rgb: np.ndarray, cam: int, overlay_root=None) -> dict:
    """Detect the bull, triple-ring outer boundary, and double-ring outer boundary.

    Parameters
    ----------
    img_rgb: uint8 RGB image.
    cam: camera index; used only for saving the overlay.
    overlay_root: dir to write the debug overlay under (default: CALIB_OUT).

    Returns
    -------
    dict with keys 'bull', 'triple_outer', 'double_outer'.
    Each value is an ellipse-dict  {'center': (cx,cy), 'axes': (ax,ay), 'angle': deg}
    in cv2.fitEllipse convention, or None if detection failed.
    Also saves {overlay_root or CALIB_OUT}/cam{cam}/overlays/stage1_rings.png
    (default: data/calibration_out/, gitignored — never the pinned data/calibration/).
    """
    for rings in _attempts(img_rgb):
        if rings["triple_outer"] is not None:
            return _save_and_return(img_rgb, cam, rings, overlay_root)
    return _save_and_return(img_rgb, cam, _no_rings(), overlay_root)


# overlay helper (also returns rings so callers can do return _save...)

def _save_and_return(img_rgb: np.ndarray, cam: int, rings: dict, overlay_root=None) -> dict:
    vis = img_rgb.copy()
    colours = {"bull": (255, 0, 0), "triple_outer": (0, 255, 0), "double_outer": (0, 0, 255)}
    for k, ed in rings.items():
        if ed is None:
            continue
        cv2.ellipse(vis, (ed["center"], ed["axes"], ed["angle"]), colours[k], 2)
    save_overlay(cam, "stage1_rings", vis, root=overlay_root)
    return rings
