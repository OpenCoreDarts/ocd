"""Stage 3: solve a pixel->board-mm homography from multi-radius ring/wire correspondences.

Using only the outer-double wire endpoints (all at one radius) makes the homography accurate ON
that ring but wildly wrong in the interior. We use correspondences at THREE radii: the bull centre
(0 mm), the triple-outer ring (107 mm) and the double-outer ring (170 mm), sampled along the 20
wire rays. The board's 20-fold symmetry still leaves a discrete 18*k rotation ambiguity (resolved
later by OCR), so we try all 20 cyclic offsets and keep the lowest reprojection error."""
import cv2
import numpy as np

from calibration.board_model import DOUBLE_OUTER_MM, TRIPLE_OUTER_MM

# Sector-boundary board angles (degrees), x-right/y-up; wires sit between sector centres.
BOUNDARY_DEG = [81.0 - i * 18.0 for i in range(20)]


def model_ring_points(radius_mm: float) -> np.ndarray:
    """20 sector-boundary points at the given radius, ordered by board angle."""
    angs = np.deg2rad(BOUNDARY_DEG)
    return np.c_[radius_mm * np.cos(angs), radius_mm * np.sin(angs)]


def ray_ellipse_point(origin, theta_rad: float, ellipse: dict):
    """Forward intersection of the ray (from `origin` at angle theta) with `ellipse` boundary.
    ellipse = {'center':(cx,cy),'axes':(major,minor),'angle':deg}. Returns (x,y) or None."""
    ox, oy = origin
    ex, ey = ellipse["center"]
    a = ellipse["axes"][0] / 2.0
    b = ellipse["axes"][1] / 2.0
    phi = np.deg2rad(ellipse["angle"])
    cphi, sphi = np.cos(phi), np.sin(phi)
    dx, dy = np.cos(theta_rad), np.sin(theta_rad)
    rx, ry = ox - ex, oy - ey
    # rotate offset & direction into the ellipse's axis frame (rotate by -phi)
    rxe = rx * cphi + ry * sphi
    rye = -rx * sphi + ry * cphi
    dxe = dx * cphi + dy * sphi
    dye = -dx * sphi + dy * cphi
    A = (dxe / a) ** 2 + (dye / b) ** 2
    B = 2.0 * (rxe * dxe / a ** 2 + rye * dye / b ** 2)
    C = (rxe / a) ** 2 + (rye / b) ** 2 - 1.0
    disc = B * B - 4 * A * C
    if disc < 0 or A == 0:
        return None
    sq = np.sqrt(disc)
    ts = [t for t in ((-B + sq) / (2 * A), (-B - sq) / (2 * A)) if t > 1e-6]
    if not ts:
        return None
    t = min(ts)  # nearest forward crossing
    return (ox + t * dx, oy + t * dy)


def reproj_error_mm(H: np.ndarray, px: np.ndarray, board: np.ndarray) -> float:
    ph = np.c_[px, np.ones(len(px))]
    mapped = (H @ ph.T).T
    mapped = mapped[:, :2] / mapped[:, 2:3]
    return float(np.mean(np.linalg.norm(mapped - board, axis=1)))


def solve_known_correspondence(bull_px, triple_px, double_px,
                               extra_rings: dict | None = None):
    """Solve H when image points are already in BOUNDARY_DEG order (known model indices).

    Unlike ``solve_from_detected_wires``, this does **not** search cyclic phase or miss
    slots — the i-th image point is model wire i. Use after colour/metal snaps that
    produce points tagged with board wire indices; phase search would scramble them.
    """
    bull_px = np.asarray(bull_px, float).reshape(1, 2)
    triple_px = np.asarray(triple_px, float)
    double_px = np.asarray(double_px, float)
    if len(triple_px) != 20 or len(double_px) != 20:
        raise ValueError("known correspondence needs exactly 20 triple and 20 double points")
    img_parts = [bull_px, triple_px, double_px]
    model_parts = [
        np.zeros((1, 2)),
        model_ring_points(TRIPLE_OUTER_MM),
        model_ring_points(DOUBLE_OUTER_MM),
    ]
    if extra_rings:
        for r_mm, pts in extra_rings.items():
            pts = np.asarray(pts, float)
            if len(pts) != 20:
                raise ValueError(f"extra ring {r_mm} needs 20 points")
            img_parts.append(pts)
            model_parts.append(model_ring_points(float(r_mm)))
    img = np.vstack(img_parts)
    model = np.vstack(model_parts)
    H, _ = cv2.findHomography(img, model, method=0)
    if H is None:
        return (None, 1e18)
    return (H, reproj_error_mm(H, img, model))


#: The solve accepts this many wires missing; with fewer than 16 of the 20 it has no answer.
MAX_MISSING_WIRES = 4

#: Ways to place the missing wires whose error is this close to the best one get the full search.
_CLOSE_SHARE, _CLOSE_MM = 1.02, 1e-6


def solve_from_detected_wires(bull_px, triple_px, double_px, max_miss: int = MAX_MISSING_WIRES):
    """Solve pixel→board-mm H from N ≤ 20 *measured* wire rays — no invented points.

    triple_px / double_px are N×2 image points on the triple- and double-outer rings,
    ordered by image angle around the bull (projective rays from the board centre keep
    cyclic order, so this order matches board-angle order up to one global phase).

    A miss does not invent a filler: every way to place the (20−N) empty model slots is
    tried, together with every cyclic phase, and the lowest-reprojection H wins.
    Turning the board by a whole sector turns the answer with it and leaves the error as it
    is, up to rounding. So one phase ranks the ways to place the empty slots, ways that are
    turns of each other are ranked once, and only the best few get all 20 phases. With 16
    wires that is about 4,000 fits instead of 96,900. The answer is the same to the last bit
    wherever the wires fit a board at all; points that fit none (more than 100 mm off) may
    get another useless answer, far above any limit a calibration has to meet.
    Measured: dropping any one wire from a 20/20 ~8 mm fit stays ~8 mm here; the old
    fill-then-solve path jumps to 15–30 mm on the same input.
    """
    from itertools import combinations

    bull_px = np.asarray(bull_px, float).reshape(1, 2)
    triple_px = np.asarray(triple_px, float)
    double_px = np.asarray(double_px, float)
    if triple_px.shape != double_px.shape or triple_px.ndim != 2 or triple_px.shape[1] != 2:
        raise ValueError("triple_px and double_px must both be N×2")
    n = len(double_px)
    if n == 0:
        return (None, 1e18)
    if n > 20:
        raise ValueError(f"at most 20 wires, got {n} — thin detections before calling")
    n_miss = 20 - n
    if n_miss > max_miss:
        return (None, 1e18)

    mt = model_ring_points(TRIPLE_OUTER_MM)
    md = model_ring_points(DOUBLE_OUTER_MM)
    bull_model = np.zeros((1, 2))
    img = np.vstack([bull_px, triple_px, double_px])

    def fit(kept, phase):
        model = np.vstack([
            bull_model,
            np.roll(mt, phase, axis=0)[kept],
            np.roll(md, phase, axis=0)[kept],
        ])
        H, _ = cv2.findHomography(img, model, method=0)
        return (None, 1e18) if H is None else (H, reproj_error_mm(H, img, model))

    # n_miss=0 → one empty combination (full 20); else every way to leave n_miss slots empty.
    ways = [[i for i in range(20) if i not in miss] for miss in combinations(range(20), n_miss)]
    error_of: dict[tuple[int, ...], float] = {}
    for kept in ways:
        gaps = tuple(i - kept[0] for i in kept)
        if gaps not in error_of:
            error_of[gaps] = fit(kept, 0)[1]
    limit = min(error_of.values()) * _CLOSE_SHARE + _CLOSE_MM

    best = (None, 1e18)
    for kept in ways:
        if error_of[tuple(i - kept[0] for i in kept)] > limit:
            continue
        for phase in range(20):
            H, err = fit(kept, phase)
            if H is not None and err < best[1]:
                best = (H, err)
    return best
