"""Stage 1: fit ellipses to the bull / triple / double ring boundaries on the empty board.

Angled views project the board's concentric circles to ellipses (cv2.fitEllipse).

Strategy:
  1. Locate the board area from the bright LED ring (white outer surround).
  2. Build a red+green color mask — the colored ring sectors form two concentric band
     regions (triple ring ~99-107 mm, double ring ~162-170 mm) plus the central bull.
  3. Dilate and find connected components to isolate each band.
  4. Triple ring:  free ellipse fit to the outer boundary (nearly complete arc).
  5. Bull:         free ellipse fit to the bull component (complete arc, small).
  6. Double ring:  constrained ellipse fit with center fixed at the triple-ring center.
     The double ring is partially cut off at the bottom of every camera frame, so the
     free fit gives a biased center; fixing the center to the concentric triple-ring
     reference produces the correct ellipse while still fitting the actual ring pixels.
"""
import cv2
import numpy as np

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
    angle = float(np.degrees(np.arctan2(eigenvectors[1, 1], eigenvectors[0, 1])))
    full_axes = (float(2 * semi[0]), float(2 * semi[1]))
    return ((float(cx), float(cy)), full_axes, angle)


def _outer_pts_from_centre(mask: np.ndarray, cx: float, cy: float,
                            n_angles: int = 720,
                            min_r: int = 50, max_r: int = 450) -> list:
    """Cast rays from (cx, cy) and collect the outermost mask pixel per direction."""
    h, w = mask.shape
    angles = np.linspace(0, 2 * np.pi, n_angles, endpoint=False)
    pts = []
    for a in angles:
        last_hit = None
        for r in range(min_r, max_r):
            xi = int(cx + r * np.cos(a))
            yi = int(cy + r * np.sin(a))
            if xi < 0 or xi >= w or yi < 0 or yi >= h:
                break
            if mask[yi, xi]:
                last_hit = r
        if last_hit and last_hit > 100:      # must be well away from center
            pts.append((cx + last_hit * np.cos(a), cy + last_hit * np.sin(a)))
    return pts


# public API

def detect_rings(img_rgb: np.ndarray, cam: int, overlay_root=None) -> dict:
    """Detect the bull, triple-ring outer boundary, and double-ring outer boundary.

    Parameters
    ----------
    img_rgb: uint8 RGB image, 720×1280.
    cam: camera index (0–2); used only for saving the overlay.
    overlay_root: dir to write the debug overlay under (default: CALIB_OUT).

    Returns
    -------
    dict with keys 'bull', 'triple_outer', 'double_outer'.
    Each value is an ellipse-dict  {'center': (cx,cy), 'axes': (ax,ay), 'angle': deg}
    in cv2.fitEllipse convention, or None if detection failed.
    Also saves {overlay_root or CALIB_OUT}/cam{cam}/overlays/stage1_rings.png
    (default: data/calibration_out/, gitignored — never the pinned data/calibration/).
    """
    hsv = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2HSV)
    h_ch, s_ch, v_ch = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    h_img, w_img = img_rgb.shape[:2]

    rings: dict = {"bull": None, "triple_outer": None, "double_outer": None}

    # 1. Board area: brightest/whitest pixels are the outer LED ring.
    bright = ((v_ch > 180) & (s_ch < 80)).astype(np.uint8) * 255
    bright = cv2.morphologyEx(bright, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8), iterations=5)
    conts_led, _ = cv2.findContours(bright, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not conts_led:
        _save_and_return(img_rgb, cam, rings, overlay_root)
        return rings
    led_c = max(conts_led, key=cv2.contourArea)
    M = cv2.moments(led_c)
    bx = M["m10"] / M["m00"]
    by = M["m01"] / M["m00"]

    board_interior = np.zeros((h_img, w_img), np.uint8)
    cv2.drawContours(board_interior, [led_c], -1, 255, -1)
    board_interior = cv2.morphologyEx(
        board_interior, cv2.MORPH_ERODE, np.ones((15, 15), np.uint8), iterations=2
    )

    # 2. Colored ring mask: red + green sectors form the ring bands.
    red_mask = ((h_ch < 15) | (h_ch > 160)) & (s_ch > 60) & (v_ch > 20)
    green_mask = (h_ch >= 55) & (h_ch <= 90) & (s_ch > 60) & (v_ch > 20)
    colored = (red_mask | green_mask).astype(np.uint8) * 255
    colored = cv2.morphologyEx(colored, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8), iterations=3)
    colored = cv2.morphologyEx(
        colored, cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)), iterations=2
    )
    colored = cv2.bitwise_and(colored, board_interior)

    # Dilate to merge fragmented sectors into solid ring bands.
    colored_dil = cv2.morphologyEx(
        colored, cv2.MORPH_DILATE, np.ones((9, 9), np.uint8), iterations=2
    )

    # 3. Assign components to bull / triple / double by RADIUS, not area.
    #    The colored mask holds exactly three structures (bull, triple band,
    #    double band), each possibly split into arcs by uneven light. The old
    #    "largest = double, 2nd = triple" broke two ways on a third rig: the
    #    triple band can out-area the double (off-by-one swap), and a fragmented
    #    double's largest arc can outrank the whole
    #    triple. Radius from a robust centre is immune to both — the two rings
    #    sit at a fixed 170/107 ratio and the bull sits near the centre.
    #    Radius reference: the LED-ring interior centroid (bx, by). It is the
    #    centroid of a CLOSED bright contour, so it does not shift when a colour
    #    band loses an arc — unlike the colored-mask centroid, which a large
    #    asymmetric (partly cut-off) double ring drags off the true centre.
    n_lab, labels, stats, centroids = cv2.connectedComponentsWithStats(colored_dil)
    comps = []                                   # (area, i, med_r_from_LED_centre)
    for i in range(1, n_lab):
        area = stats[i, cv2.CC_STAT_AREA]
        if area < 1000:
            continue
        cx, cy = float(centroids[i, 0]), float(centroids[i, 1])
        if np.linalg.norm([cx - bx, cy - by]) >= 250:
            continue
        yy, xx = np.nonzero(labels == i)
        med_r = float(np.median(np.hypot(xx - bx, yy - by)))
        comps.append((float(area), i, med_r))
    if len(comps) < 2:
        return _save_and_return(img_rgb, cam, rings, overlay_root)

    # The two ring bands are the two largest colored structures. Order them by
    # radius: the outer is the double, the inner the triple.
    two_biggest = sorted(comps, key=lambda t: t[0])[-2:]
    inner, outer = sorted(two_biggest, key=lambda t: t[2])
    r_triple, r_double = inner[2], outer[2]

    def _ring_mask(seed, other_r):
        """The ring's seed component, plus any OTHER component that is nearer this
        ring's radius than the other's AND comparable in size to the seed. The size
        gate is what keeps this safe on a whole ring: a real fragment (the ring's
        other half) is comparable to the seed and gets reunited, while noise speckle
        (tiny arcs, LED glints) is a fraction of the seed and is left out, so a
        camera whose rings are intact fits exactly as before."""
        seed_area, seed_i, seed_r = seed
        m = np.zeros_like(colored_dil)
        m[labels == seed_i] = 255
        for area, i, med_r in comps:
            if i == seed_i or med_r < 0.72 * r_triple:
                continue
            near_this = abs(med_r - seed_r) <= abs(med_r - other_r)
            if near_this and area >= 0.15 * seed_area:
                m[labels == i] = 255
        return m

    triple_mask = _ring_mask(inner, r_double)
    double_mask = _ring_mask(outer, r_triple)

    # 4. Triple ring: free ellipse fit (nearly complete arc, ~358°).
    e_triple = _free_ellipse(triple_mask)
    if e_triple is None:
        return _save_and_return(img_rgb, cam, rings, overlay_root)
    t_cx, t_cy = float(e_triple[0][0]), float(e_triple[0][1])
    rings["triple_outer"] = _ellipse_dict(e_triple)

    # 5. Bull: the innermost small component, near the robust centre. Gated on
    #    radius (well inside the triple), not on distance to the triple ellipse
    #    centre — under perspective that centre is offset from the bull, and on a
    #    fragmented triple it is offset badly enough to reject a real bull.
    ring_ids = {inner[1], outer[1]}
    bull_cands = [
        (area, i, med_r) for area, i, med_r in comps
        if i not in ring_ids and med_r < 0.70 * r_triple
    ]
    if bull_cands:
        bull_cands.sort(key=lambda t: t[2])      # smallest radius = the bull
        bull_mask = (labels == bull_cands[0][1]).astype(np.uint8) * 255
        e_bull = _free_ellipse(bull_mask)
        rings["bull"] = _ellipse_dict(e_bull) if e_bull is not None else None

    # 6. Double ring: constrained ellipse fit with centre fixed at the
    #    triple-ring centre.  The ring is partially cut off at the bottom
    #    of every camera frame; a free fit drifts badly.
    #    NOTE: under strong perspective, concentric board circles do NOT share
    #    an image centre — this constraint is an approximation. Calibration
    #    refine (wire_color_check) later places double endpoints on metal
    #    valleys along each ray instead of scaling the triple ellipse.
    d_pts = _outer_pts_from_centre(double_mask, t_cx, t_cy)
    e_double = _constrained_ellipse(d_pts, t_cx, t_cy)
    if e_double is None:                     # fallback: free fit
        e_double = _free_ellipse(double_mask)
    rings["double_outer"] = _ellipse_dict(e_double) if e_double is not None else None

    return _save_and_return(img_rgb, cam, rings, overlay_root)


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
