"""Classical tip estimation from two or more camera views — pure functions, no model, no I/O.

Every camera sees the dart as a straight line. The tip is on the board plane, so the board-plane
homography carries each camera's line to a line THROUGH the tip; three correct lines meet at the
contact. Two per-view fitters are offered so the run can tell "the fit" from "the method":

  huber           — cv2.fitLine(DIST_HUBER) over every blob pixel (calibration.dart_line.fit_dart_line,
                    what TipNet's shaft-line input channels are rendered from)
  skeleton_hough  — thin the blob to a 1-px skeleton, take the longest probabilistic-Hough segment;
                    far less pulled by the flight's pixel mass

Per camera we also keep the TIP END of the fitted line: the barrel and flight sit above the board,
so their projection through the plane lands AWAY from the camera, while the tip (on the plane) does
not move — the end nearest the camera is the tip. That gives a per-view tip estimate when only one
line is usable and a cross-check when three are.

Output frame = whatever Hc maps into. With rig-frame homographies (the production cache) that is
RIG mm: rotate with calibration.frames.rotate_points(pt, phi) before scoring.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from itertools import combinations

import cv2
import numpy as np

from concurrent.futures import ThreadPoolExecutor

from calibration.dart_line import fit_dart_line, fit_dart_line_from_raw, line_confidence
from calibration.undistort import map_pixel_to_board
import model.infer as _infer
from model.infer import blob_pixels, blob_pixels_merged, intersect_lines_mm

FITTERS = ("huber", "skeleton_hough")
# Round-2 fitters (image-level family). huber_shaft is live as
# estimate_arbiter's fallback since 0.9.134; ransac stays offline. Originally offline only:
# estimate_tip accepts them, estimate_arbiter / the rig never call them. FITTERS stays the default set.
EXTRA_FITTERS = ("huber_shaft", "ransac")
SHAFT_KEEP = 0.4             # huber_shaft keeps the tip-side 40 % of the blob's extent along the first line
RANSAC_ITERS = 200
RANSAC_BAND_PX = 2.5
RANSAC_MAX_PTS = 4000
MIN_LINE_CONF = 0.1          # the same gate model.infer.render_line applies before drawing a line
# Which diff patches make "the dart" (model.infer): the largest one (shipped), or the largest plus the
# patches on its own line (`colinear`: a black shaft splits the dart in two).
BLOB_VARIANTS = ("largest", "colinear")
# The arbiter's image reading: "off" = the rule served since 0.9.134; "guided" = the shaft fit first, the
# squat-blob fit where both Huber fits miss the gate, and a guided search for the third camera's line wherever
# two lines cross. The trainer draws it per game (DT_GEOM_VISION_SHARE); "off" stays the default here.
VISION_VARIANTS = ("off", "guided")
GUIDED_FITTERS = ("huber_shaft", "huber", "squat_shaft")
# Which "guided" a game ran, stamped on every dart (arb.vision_rev): 1 = 0.11.13–0.11.15, 2 = with the
# shift-tolerant second pass (0.11.16). The field A/B must read the two apart.
VISION_REV = 2
GUIDED_MAX_TIP_MM = 240.0    # a two-line crossing further out than this is not searched in the third camera
# The guided reading's second pass: where the plain difference gives no answer, the whole estimate again with the
# shift-tolerant difference (model.infer.tolerant_diff). It never touches a dart the plain pass answers.


@dataclass
class CamLine:
    cam: int
    n_blob: int
    conf: float
    line_mm: tuple | None            # (point (2), unit direction (2))
    tip_end_mm: np.ndarray | None    # (2)
    # Every fitted line, gate or not (geometry pass): lets a gate be replayed offline. Only
    # line_mm / tip_end_mm (past min_conf) vote in the intersection.
    raw_line_mm: tuple | None = None
    raw_tip_end_mm: np.ndarray | None = None
    fitter: str = ""                 # which fitter produced line_mm (estimate_hybrid mixes them per camera)


@dataclass
class GeomEstimate:
    tip_mm: np.ndarray | None
    spread_mm: float | None
    n_lines: int
    cams: list = field(default_factory=list)
    pairs: dict = field(default_factory=dict)   # (cam_i, cam_j) -> intersection (2)
    answered: bool = False           # estimate_hybrid's verdict (estimate_tip leaves the rule to its caller)
    rule: str | None = None          # "three" (three or more lines) | "two" | None
    guided: bool = False             # the third line came from the guided search (vision "guided")
    tolerant: bool = False           # answered by the shift-tolerant pass after the plain one did not
    tolerant_skipped: bool = False   # the second pass was not started: it could not finish by the deadline


def fit_line_huber(pts):
    return fit_dart_line(pts)


def fit_line_skeleton_hough(pts, shape, hough_thresh: int = 20, min_len: int = 30,
                            max_gap: int = 10):
    """(point, direction, confidence) from the blob's skeleton, or None. Confidence = fraction of
    skeleton pixels within 2 px of the chosen segment's line (1.0 = one straight skeleton)."""
    if pts is None or len(pts) < 5:
        return None
    mask = np.zeros(shape[:2], np.uint8)
    ij = np.rint(pts).astype(int)
    mask[np.clip(ij[:, 1], 0, shape[0] - 1), np.clip(ij[:, 0], 0, shape[1] - 1)] = 255
    sk = cv2.ximgproc.thinning(mask, thinningType=cv2.ximgproc.THINNING_ZHANGSUEN)
    segs = cv2.HoughLinesP(sk, 1, np.pi / 180, hough_thresh, minLineLength=min_len, maxLineGap=max_gap)
    if segs is None:
        return None
    segs = segs.reshape(-1, 4).astype(np.float64)
    lens = np.hypot(segs[:, 2] - segs[:, 0], segs[:, 3] - segs[:, 1])
    x1, y1, x2, y2 = segs[int(np.argmax(lens))]
    d = np.array([x2 - x1, y2 - y1])
    d /= np.linalg.norm(d)
    p = np.array([(x1 + x2) / 2.0, (y1 + y2) / 2.0])
    ys, xs = np.nonzero(sk)
    rel = np.column_stack([xs, ys]).astype(np.float64) - p
    perp = np.abs(rel @ np.array([-d[1], d[0]]))
    return p, d, float((perp < 2.0).mean())


def fit_line_huber_shaft(pts, tip_end_px, keep: float = SHAFT_KEEP, whole=None):
    """Huber on the TIP-SIDE part of the blob only: the flight is the wide far end and pulls a whole-blob fit off
    the shaft. `tip_end_px(point, direction) -> (2)` names the tip-side end of the first (whole-blob) line.
    Confidence = fit_dart_line's formula: elongation + straightness on the kept pixels, span on the whole blob.
    `whole`: fit_line_huber(pts) if the caller already has it."""
    fl = whole if whole is not None else fit_line_huber(pts)
    if fl is None:
        return None
    p, d, _ = fl
    tip = tip_end_px(p, d)
    if tip is None:
        return None
    rel = np.asarray(pts, np.float64) - p
    proj = rel @ d
    t_tip = float((np.asarray(tip, float) - p) @ d)
    lo, hi = float(proj.min()), float(proj.max())
    span = hi - lo
    if span <= 0:
        return None
    if abs(t_tip - hi) < abs(t_tip - lo):
        keep_m = proj >= hi - keep * span
    else:
        keep_m = proj <= lo + keep * span
    sub = np.asarray(pts, np.float32)[keep_m]
    if len(sub) < 5:
        return None
    vx, vy, x0, y0 = cv2.fitLine(sub, cv2.DIST_HUBER, 0, 0.01, 0.01).flatten()
    d2 = np.array([vx, vy], np.float64)
    d2 /= np.linalg.norm(d2)
    p2 = np.array([x0, y0], np.float64)
    return p2, d2, line_confidence(sub, p2, d2, span_override=span)


def fit_line_ransac(pts, iters: int = RANSAC_ITERS, band: float = RANSAC_BAND_PX, seed: int = 0):
    """RANSAC line (deterministic seed), least-squares refit on the inliers. Confidence = inlier share."""
    if pts is None or len(pts) < 5:
        return None
    P = np.asarray(pts, np.float64)
    if len(P) > RANSAC_MAX_PTS:
        P = P[:: int(np.ceil(len(P) / RANSAC_MAX_PTS))]
    rng = np.random.default_rng(seed)
    best, best_n = None, 0
    for _ in range(iters):
        i, j = rng.choice(len(P), 2, replace=False)
        d = P[j] - P[i]
        n = np.linalg.norm(d)
        if n < 1e-6:
            continue
        d /= n
        dist = np.abs((P - P[i]) @ np.array([-d[1], d[0]]))
        inl = dist < band
        k = int(inl.sum())
        if k > best_n:
            best, best_n = inl, k
    if best is None or best_n < 5:
        return None
    vx, vy, x0, y0 = cv2.fitLine(P[best].astype(np.float32), cv2.DIST_L2, 0, 0.01, 0.01).flatten()
    d2 = np.array([vx, vy], np.float64)
    d2 /= np.linalg.norm(d2)
    return np.array([x0, y0], np.float64), d2, best_n / float(len(P))


def line_to_board_mm(point, direction, H, spec=None, half_px: float = 50.0):
    """Two pixels on the camera-frame line -> board mm (undistort first when `spec` is set, the
    same contract as model.infer.render_line) -> (point_mm, unit_dir_mm), or None if degenerate."""
    point = np.asarray(point, float)
    direction = np.asarray(direction, float)
    a = map_pixel_to_board(H, *(point - half_px * direction), spec)
    b = map_pixel_to_board(H, *(point + half_px * direction), spec)
    if a is None or b is None:
        return None
    a, b = np.asarray(a, float), np.asarray(b, float)
    d = b - a
    n = np.linalg.norm(d)
    if not np.isfinite(n) or n < 1e-6 or np.max(np.abs([a, b])) > 1e5:
        return None
    return a, d / n


def azimuth_deg_from_H(H) -> float:
    """Where the camera sits around the board, in the degrees of the frame H maps into. Same
    derivation as calibration.frames.camera_azimuth_deg (projective-depth gradient of H^-1), but
    on the homography actually in use — so a rig-frame Hc yields a rig-frame azimuth."""
    G = np.linalg.inv(np.asarray(H, float).reshape(3, 3))
    return float(np.degrees(np.arctan2(-G[2, 1], -G[2, 0]))) % 360.0


def tip_end_mm(pts, point, direction, H, spec, azimuth_deg: float):
    """Of the blob's two extreme points along the line, the one whose board position lies toward
    the camera. Returns (2) board mm or None."""
    rel = (np.asarray(pts, float) - point) @ direction
    ends = [point + rel.min() * direction, point + rel.max() * direction]
    mm = [map_pixel_to_board(H, float(e[0]), float(e[1]), spec) for e in ends]
    if any(m is None for m in mm):
        return None
    cam = np.array([np.cos(np.radians(azimuth_deg)), np.sin(np.radians(azimuth_deg))])
    return np.asarray(max(mm, key=lambda m: float(np.dot(m, cam))), float)


def _fit_shaft(pts, H, U, whole=None):
    """fit_line_huber_shaft with the tip-side end taken from the calibration."""
    def tip_px(p, d):
        rel = (np.asarray(pts, float) - p) @ d
        ends = [p + rel.min() * d, p + rel.max() * d]
        mm = [map_pixel_to_board(H, float(e[0]), float(e[1]), U) for e in ends]
        if any(m is None for m in mm):
            return None
        az = np.radians(azimuth_deg_from_H(H))
        cam = np.array([np.cos(az), np.sin(az)])
        return ends[int(np.argmax([float(np.dot(np.asarray(m, float), cam)) for m in mm]))]
    return fit_line_huber_shaft(pts, tip_px, whole=whole)


# _NO_UNDISTORT: the squat fit and the guided search map board mm back to pixels with the plain inverse
# homography. Under an undistort spec that lands in UNDISTORTED pixels while the frames are raw, so both
# refuse a camera with a spec (the camera then reads as with vision "off"). No calibration in the corpus
# carries one (0 of 160 in labeled_game, 0 of 300 in the timing sample); redistorting
# properly (calibration.undistort.board_to_pixel) is the work to do before one does..


def _board_px(H_inv, x_mm: float, y_mm: float):
    v = H_inv @ np.array([float(x_mm), float(y_mm), 1.0], dtype=np.float64)
    if abs(v[2]) < 1e-9 or not np.isfinite(v).all():
        return None
    return np.array([v[0] / v[2], v[1] / v[2]], dtype=np.float64)


def board_ward_dir_px(px_xy, H, H_inv, spec=None, az_deg: float | None = None):
    """Unit pixel vector at `px_xy` pointing toward the camera on the board (toward the tip end of a dart
    there): the image of a 20 mm step toward the camera's azimuth. None where the map breaks down."""
    bm = map_pixel_to_board(H, float(px_xy[0]), float(px_xy[1]), spec)
    if bm is None:
        return None
    a = math.radians(azimuth_deg_from_H(H) if az_deg is None else az_deg)
    near = _board_px(H_inv, float(bm[0]) + 20.0 * math.cos(a), float(bm[1]) + 20.0 * math.sin(a))
    if near is None:
        return None
    v = near - np.asarray(px_xy, dtype=np.float64)
    n = float(np.linalg.norm(v))
    return v / n if np.isfinite(n) and n >= 1e-6 else None


def _board_ward_at_mm(pt_mm, H, H_inv, az_deg: float):
    """(pixel of `pt_mm`, unit pixel vector toward the camera there) or None."""
    u0 = _board_px(H_inv, float(pt_mm[0]), float(pt_mm[1]))
    if u0 is None:
        return None
    a = math.radians(az_deg)
    near = _board_px(H_inv, float(pt_mm[0]) + 20.0 * math.cos(a), float(pt_mm[1]) + 20.0 * math.sin(a))
    if near is None:
        return None
    v = near - u0
    n = float(np.linalg.norm(v))
    return (u0, v / n) if np.isfinite(n) and n >= 1e-6 else None


def fit_line_squat_shaft(pts, H, H_inv, spec=None, az_deg: float | None = None):
    """A flight-heavy, squat blob (a camera looking along the dart) fails both Huber fits: the wide flight
    wings ruin the elongation term. Take the board-ward 45 % of the blob along the calibration's own
    board-ward direction (not the first Huber axis, which the flight bends), drop the flight-wide bins,
    fit Huber there and score the span on the whole blob. (point, direction, conf) or None."""
    if pts is None or len(pts) < 100 or spec is not None:
        return None                  # see _NO_UNDISTORT
    P = np.asarray(pts, dtype=np.float64)
    c_px = P.mean(axis=0)
    v_board = board_ward_dir_px(c_px, H, H_inv, spec, az_deg)
    if v_board is None:
        return None
    v_perp = np.array([-v_board[1], v_board[0]], dtype=np.float64)
    rel = P - c_px
    s = rel @ v_board
    t = rel @ v_perp
    s_max = float(s.max())
    full_span = s_max - float(s.min())
    if full_span < 35.0:
        return None
    cut = s_max - 0.45 * full_span
    m_tip = s >= cut
    if int(m_tip.sum()) < 20:
        return None
    s_tip, t_tip = s[m_tip], t[m_tip]
    n_bins = 6
    edges = np.linspace(cut, s_max + 1e-6, n_bins + 1)
    bin_idx = np.clip(np.digitize(s_tip, edges) - 1, 0, n_bins - 1)
    widths = np.zeros(n_bins, dtype=np.float64)
    counts = np.zeros(n_bins, dtype=np.int32)
    for b in range(n_bins):
        mb = bin_idx == b
        counts[b] = int(mb.sum())
        if counts[b] >= 3:
            tb = t_tip[mb]
            widths[b] = float(np.percentile(tb, 95) - np.percentile(tb, 5))
    tip_widths = [widths[b] for b in range(n_bins // 2, n_bins) if counts[b] >= 3]
    if not tip_widths:
        return None
    w_ref = max(6.0, float(np.median(tip_widths)))
    keep_bins = (counts >= 3) & (widths <= max(18.0, 2.5 * w_ref))
    sub = P[m_tip][keep_bins[bin_idx]].astype(np.float32)
    if len(sub) < 15:
        sub = P[m_tip].astype(np.float32)
    vx, vy, x0, y0 = cv2.fitLine(sub, cv2.DIST_HUBER, 0, 0.01, 0.01).flatten()
    d2 = np.array([vx, vy], dtype=np.float64)
    dn = float(np.linalg.norm(d2))
    if dn < 1e-6:
        return None
    d2 /= dn
    if abs(float(np.dot(d2, v_board))) < 0.57:
        return None
    p2 = np.array([x0, y0], dtype=np.float64)
    return p2, d2, line_confidence(sub, p2, d2, span_override=full_span)


_K5 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))


def guided_third_line(cur, prev, pt_mm, H, H_inv, spec=None, az_deg: float | None = None):
    """The third camera's line, searched near where two other cameras' lines cross: crop along the
    image of a dart standing at `pt_mm` (away from the camera, 220 px), threshold the colour difference
    against the crop's own noise, keep the longest shaft-like component starting near the crossing and
    fit a FREE Huber line (never forced through the crossing, so it can disagree). CamLine with cam -1,
    fitter "guided_3rd", or None."""
    if spec is not None:
        return None                  # see _NO_UNDISTORT
    if az_deg is None:
        az_deg = azimuth_deg_from_H(H)
    bv = _board_ward_at_mm(pt_mm, H, H_inv, az_deg)
    if bv is None:
        return None
    u0, v_board = bv
    v_away = -v_board
    v_perp = np.array([-v_away[1], v_away[0]], dtype=np.float64)
    H_img, W_img = cur.shape[:2]
    if u0[0] < -40 or u0[0] > W_img + 40 or u0[1] < -40 or u0[1] > H_img + 40:
        return None
    corners = np.array([u0 + s * v_away + t * v_perp for s in (-20.0, 220.0) for t in (-125.0, 125.0)])
    x1 = max(0, int(math.floor(corners[:, 0].min())))
    y1 = max(0, int(math.floor(corners[:, 1].min())))
    x2 = min(W_img, int(math.ceil(corners[:, 0].max())) + 1)
    y2 = min(H_img, int(math.ceil(corners[:, 1].max())) + 1)
    if x2 - x1 < 20 or y2 - y1 < 20:
        return None
    d_c = cv2.absdiff(cur[y1:y2, x1:x2], prev[y1:y2, x1:x2])
    d_roi = cv2.max(cv2.max(d_c[:, :, 0], d_c[:, :, 1]), d_c[:, :, 2])
    med = float(np.median(d_roi))
    mad = float(np.median(np.abs(d_roi.astype(np.float32) - med)))
    thr = min(24.0, max(12.0, med + 5.0 * max(mad, 1.0)))
    ys_r, xs_r = np.where(d_roi >= thr)
    if len(xs_r) < 25:
        return None
    dx = (xs_r + x1).astype(np.float64) - u0[0]
    dy = (ys_r + y1).astype(np.float64) - u0[1]
    s = dx * v_away[0] + dy * v_away[1]
    t = dx * v_perp[0] + dy * v_perp[1]
    cone = (s >= -15.0) & (s <= 220.0) & (np.abs(t) <= 35.0 + 0.45 * np.maximum(0.0, s))
    if int(cone.sum()) < 25:
        return None
    m_roi = np.zeros((y2 - y1, x2 - x1), dtype=np.uint8)
    m_roi[ys_r[cone], xs_r[cone]] = 255
    m_roi = cv2.morphologyEx(m_roi, cv2.MORPH_CLOSE, _K5)
    nlab, lab, stats, cent = cv2.connectedComponentsWithStats(m_roi, connectivity=8)
    if nlab < 2:
        return None
    cand = []
    for j in range(1, nlab):
        if int(stats[j, cv2.CC_STAT_AREA]) < 20:
            continue
        cy, cx = np.where(lab == j)
        sj = ((cx + x1).astype(np.float64) - u0[0]) * v_away[0] + ((cy + y1).astype(np.float64) - u0[1]) * v_away[1]
        if float(sj.min()) <= 95.0:
            cand.append((float(sj.max()) - float(sj.min()), int(stats[j, cv2.CC_STAT_AREA]), j))
    if not cand:
        return None
    cand.sort(reverse=True)
    best_j = cand[0][2]
    cy, cx = np.where(lab == best_j)
    main_pts = np.column_stack([cx + x1, cy + y1]).astype(np.float32)
    if len(main_pts) < 15:
        return None
    vx, vy, x0, y0 = cv2.fitLine(main_pts, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
    keep = [best_j]
    for j in range(1, nlab):
        if j == best_j or stats[j, cv2.CC_STAT_AREA] < 20:
            continue
        if abs((float(cent[j][0]) + x1 - x0) * vy - (float(cent[j][1]) + y1 - y0) * vx) <= 14.0:
            keep.append(j)
    if len(keep) == 1:
        pts = main_pts
    else:
        cy, cx = np.where(np.isin(lab, keep))
        pts = np.column_stack([cx + x1, cy + y1]).astype(np.float32)
    P = pts.astype(np.float64)
    s_all = (P[:, 0] - u0[0]) * v_away[0] + (P[:, 1] - u0[1]) * v_away[1]
    full_span = float(s_all.max() - s_all.min())
    if full_span < 30.0:
        return None
    fl = None
    m_tip = s_all <= float(s_all.min()) + 0.45 * full_span
    for sub, span_ov in ((pts[m_tip], full_span), (pts, None)):
        if len(sub) < 15:
            continue
        vx, vy, x0, y0 = cv2.fitLine(sub, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        d2 = np.array([vx, vy], dtype=np.float64)
        dn = float(np.linalg.norm(d2))
        if dn < 1e-6:
            continue
        d2 /= dn
        if abs(float(np.dot(d2, v_away))) < 0.766:
            continue
        p2 = np.array([x0, y0], dtype=np.float64)
        conf = line_confidence(sub, p2, d2, span_override=span_ov)
        if conf > MIN_LINE_CONF:
            fl = (p2, d2, conf)
            break
    if fl is None:
        return None
    p2, d2, conf = fl
    lm = line_to_board_mm(p2, d2, H, spec)
    if lm is None:
        return None
    te = tip_end_mm(pts, p2, d2, H, spec, az_deg)
    return CamLine(-1, len(pts), float(conf), lm, te, lm, te, "guided_3rd")


def estimate_tip(cur: dict, prev: dict, Hc: dict, Ud: dict | None, cams=(0, 1, 2),
                 fitter: str = "huber", min_conf: float = MIN_LINE_CONF, blob: str = "largest") -> GeomEstimate:
    """cur/prev: {cam: BGR frame}. Hc: {cam: 3x3 pixel->mm}. Ud: {cam: undistort spec | None}.
    `blob`: see BLOB_VARIANTS. Both names are looked up on this module at call time (test seam)."""
    if fitter not in FITTERS + EXTRA_FITTERS:
        raise ValueError("unknown fitter %r (known: %s)" % (fitter, FITTERS + EXTRA_FITTERS))
    if blob not in BLOB_VARIANTS:
        raise ValueError("unknown blob variant %r (known: %s)" % (blob, BLOB_VARIANTS))
    blob_fn = blob_pixels if blob == "largest" else blob_pixels_merged
    Ud = Ud or {}
    out = GeomEstimate(None, None, 0)
    usable = []
    for n in cams:
        pts = blob_fn(cur[n], prev[n])
        n_blob = 0 if pts is None else int(len(pts))
        fl = None
        if pts is not None:
            if fitter == "huber":
                fl = fit_line_huber(pts)
            elif fitter == "skeleton_hough":
                fl = fit_line_skeleton_hough(pts, cur[n].shape)
            elif fitter == "ransac":
                fl = fit_line_ransac(pts)
            else:                                       # huber_shaft
                fl = _fit_shaft(pts, Hc[n], Ud.get(n))
        if fl is None:
            out.cams.append(CamLine(n, n_blob, 0.0, None, None))
            continue
        point, direction, conf = fl
        lm = line_to_board_mm(point, direction, Hc[n], Ud.get(n))
        te = tip_end_mm(pts, point, direction, Hc[n], Ud.get(n), azimuth_deg_from_H(Hc[n])) \
            if lm is not None else None
        if conf <= min_conf:
            out.cams.append(CamLine(n, n_blob, float(conf), None, None, lm, te))
            continue
        out.cams.append(CamLine(n, n_blob, float(conf), lm, te, lm, te))
        if lm is not None:
            usable.append((n, lm))
    out.n_lines = len(usable)
    for i in range(len(usable)):
        for j in range(i + 1, len(usable)):
            r = intersect_lines_mm([usable[i][1], usable[j][1]])
            if r is not None:
                out.pairs[(usable[i][0], usable[j][0])] = r[0]
    if len(usable) >= 2:
        r = intersect_lines_mm([lm for _, lm in usable])
        if r is not None:
            out.tip_mm, out.spread_mm = r[0], r[1]
    return out


# The arbiter's rule: huber, else huber_shaft, under a 20° two-line gate and tips within 25 mm.
# Before that the fitter was huber alone. The huber+skeleton_hough pair is not Pi-feasible:
# skeleton_hough's thinning costs ~67 ms p50 / ~190 ms p90 per fallback view, and its
# probabilistic Hough is not stable under a crop. Kept as a parameter for offline research only.
TWO_LINE_MIN_DEG = 20.0
TWO_LINE_TIP_MM = 25.0       # was 15 mm for both tips, until the sweep raised it
TIGHT_MM = 5.0


def estimate_arbiter(cur: dict, prev: dict, Hc: dict, Ud: dict | None, cams=(0, 1, 2),
                     min_conf: float = MIN_LINE_CONF, theta_deg: float = TWO_LINE_MIN_DEG,
                     d_mm: float = TWO_LINE_TIP_MM, fitters: tuple = ("huber", "huber_shaft"),
                     blob: str = "largest", vision: str = "off",
                     deadline: float | None = None, tolerant_pass: bool = True) -> GeomEstimate:
    """Per camera the first of `fitters` whose line passes the gate (a later fitter runs ONLY where the earlier
    ones missed it). `blob`: see BLOB_VARIANTS (the trainer passes DT_GEOM_BLOB, `colinear` since 0.9.158).
    Answered = three lines with spread < 5 mm, or exactly two lines crossing at >= theta with EITHER tip end within
    d_mm of the crossing (both tip ends and 15 mm until 0.9.135; model.geom.candidates' C1 keeps the old two-line
    check for reading the exports). A camera whose line fails the gate still carries that line's tip end in
    raw_line_mm / raw_tip_end_mm (never a vote): the arbiter's third source is built from every fitted line.
    With more than three cameras "three lines" is the largest set of three or more that meet and
    confirm each other (_largest_crossing).
    Otherwise identical to model.geom.candidates (C1, or C2 then C1 with both
    fitters) — a parity test runs the offline rule on this function's own lines.

    `vision` "guided" (VISION_VARIANTS) replaces `fitters` with GUIDED_FITTERS and, where exactly two lines
    cross within GUIDED_MAX_TIP_MM, searches the third camera near the crossing (guided_third_line); a third
    line that brings the spread under 5 mm makes it a three-line answer, anything else leaves the two-line
    result as it was. Reproduces the research's V4_col_sf_v2_v3b row for row.


    And where that gives no answer, the same reading again on the shift-tolerant difference (`tolerant`
    on the result). If that does
    not answer either, the first pass's unanswered estimate is returned, as before the second pass."""
    if blob not in BLOB_VARIANTS:
        raise ValueError("unknown blob variant %r (known: %s)" % (blob, BLOB_VARIANTS))
    if vision not in VISION_VARIANTS:
        raise ValueError("unknown vision variant %r (known: %s)" % (vision, VISION_VARIANTS))
    if vision == "guided":
        t0 = time.perf_counter()
        first = _estimate_arbiter_pass(cur, prev, Hc, Ud, cams, min_conf, theta_deg, d_mm, GUIDED_FITTERS,
                                       blob, True, False)
        if first.answered or not tolerant_pass:
            return first
        # `deadline` (time.perf_counter() seconds, the arbiter's): the second pass costs about what the
        # first did; started where it cannot finish in time it would only turn "unanswered" (with tip
        # ends for arm d) into a timeout (without them) and hold the dart to the deadline. Skip it then.
        if deadline is not None and time.perf_counter() + (time.perf_counter() - t0) > deadline:
            first.tolerant_skipped = True
            return first
        second = _estimate_arbiter_pass(cur, prev, Hc, Ud, cams, min_conf, theta_deg, d_mm, GUIDED_FITTERS,
                                        blob, True, True)
        if second.answered:
            second.tolerant = True
            return second
        return first                 # neither answered: the plain pass's lines, as before
    return _estimate_arbiter_pass(cur, prev, Hc, Ud, cams, min_conf, theta_deg, d_mm, fitters, blob,
                                  False, False)


_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="geom-cam")
PARALLEL_CAMS: bool = True     # a test whose stand-in fitters keep state across cameras turns this off


def _crossing_sin(a: CamLine, b: CamLine) -> float:
    """Sine of the angle between two cameras' lines; 0 where one has none."""
    if a.line_mm is None or b.line_mm is None:
        return 0.0
    d1, d2 = a.line_mm[1], b.line_mm[1]
    return abs(d1[0] * d2[1] - d1[1] * d2[0])


def _backed(lines: list, tip: np.ndarray, min_sin: float, d_mm: float) -> bool:
    """Whether every line of a tight crossing is confirmed by the others.

    Cameras that face each other see a dart along the same line. Any third line crosses that pair in
    one point, wherever it lies, so the tight crossing says nothing about the third line. A line
    counts as confirmed when the others still cross without it, or when another camera's tip end
    lies at the crossing (the two-line rule's evidence). The tip end of a line that was searched for
    at the crossing is no evidence: it lies there by construction."""
    for c in lines:
        rest = [o for o in lines if o is not c]
        if any(_crossing_sin(a, b) >= min_sin for a, b in combinations(rest, 2)):
            continue
        if not any(o.tip_end_mm is not None and o.fitter != "guided_3rd"
                   and np.linalg.norm(o.tip_end_mm - tip) <= d_mm for o in rest):
            return False
    return True


def _largest_crossing(lines: list, theta_deg: float, d_mm: float):
    """(tip_mm, spread_mm, lines) of the largest set of three or more lines that meet and confirm each
    other, or None. Boards with more than three cameras: one bad line is dropped, not averaged in.
    Two sets of the same size that name different points answer nothing."""
    min_sin = float(np.sin(np.radians(theta_deg)))
    for size in range(len(lines), 2, -1):
        found = []
        for sub in combinations(lines, size):
            r = intersect_lines_mm([c.line_mm for c in sub])
            if r is not None and r[1] < TIGHT_MM and _backed(list(sub), r[0], min_sin, d_mm):
                found.append((r[0], float(r[1]), list(sub)))
        if found:
            best = min(found, key=lambda f: f[1])
            same = all(np.linalg.norm(f[0] - best[0]) <= TIGHT_MM for f in found)
            return best if same else None
    return None


def _cam_line(n, cur_n, prev_n, H, U, fitters, min_conf, blob, tolerant):
    """One camera's line: (CamLine, chosen?). The first of `fitters` whose line passes the gate; the
    whole-blob Huber line is fitted ONCE and shared by the merge decision, the shaft fit and the huber
    fitter (it was fitted up to three times on the same pixels; speed-up, same numbers)."""
    whole = None
    # the keyword only when set, and the fit-returning merge only when the module's own blob function is
    # in place: a blob function patched in by a test predates both
    if blob != "largest" and blob_pixels_merged is _infer.blob_pixels_merged:
        pts, raw = _infer.blob_pixels_merged_fit(cur_n, prev_n, tolerant=tolerant)
        if raw is not None:
            whole = fit_dart_line_from_raw(pts, raw)
    else:
        blob_fn = blob_pixels if blob == "largest" else blob_pixels_merged
        pts = blob_fn(cur_n, prev_n, tolerant=True) if tolerant else blob_fn(cur_n, prev_n)
    n_blob = 0 if pts is None else int(len(pts))
    best_conf = 0.0
    raw_lm = raw_te = None           # the first fitted line, gate or not: its tip end is the third source
    if pts is not None:
        Hinv = None
        for fitter in fitters:
            if fitter in ("huber", "huber_shaft") and whole is None:
                whole = fit_line_huber(pts)
            if fitter == "squat_shaft" and Hinv is None:
                Hinv = np.linalg.inv(np.asarray(H, dtype=np.float64).reshape(3, 3))
            fl = (whole if fitter == "huber"
                  else _fit_shaft(pts, H, U, whole=whole) if fitter == "huber_shaft"
                  else fit_line_squat_shaft(pts, H, Hinv, U) if fitter == "squat_shaft"
                  else fit_line_skeleton_hough(pts, cur_n.shape))
            if fl is None:
                continue
            best_conf = max(best_conf, float(fl[2]))
            lm = line_to_board_mm(fl[0], fl[1], H, U)
            if lm is None:
                continue
            te = tip_end_mm(pts, fl[0], fl[1], H, U, azimuth_deg_from_H(H))
            if raw_lm is None:
                raw_lm, raw_te = lm, te
            if fl[2] <= min_conf:
                continue
            return CamLine(n, n_blob, float(fl[2]), lm, te, lm, te, fitter), True
    return CamLine(n, n_blob, best_conf, None, None, raw_lm, raw_te), False


def _guided_lines(cur, prev, Hc, Ud, missing, tip_mm) -> list:
    """guided_third_line for every camera without a line."""
    out = []
    for k in missing:
        H = np.asarray(Hc[k], dtype=np.float64).reshape(3, 3)
        g = guided_third_line(cur[k], prev[k], tip_mm, Hc[k], np.linalg.inv(H), Ud.get(k))
        if g is not None and g.line_mm is not None:
            g.cam = k
            out.append(g)
    return out


def _estimate_arbiter_pass(cur, prev, Hc, Ud, cams, min_conf, theta_deg, d_mm, fitters, blob, guided,
                           tolerant) -> GeomEstimate:
    """One reading of the frames: `guided` adds the squat fit (in `fitters`) and the third-line search;
    `tolerant` builds the blobs from the shift-tolerant difference."""
    Ud = Ud or {}
    out = GeomEstimate(None, None, 0)
    # The cameras are independent: OpenCV and NumPy release the GIL, so the threads run them at once
    # (speed-up; the result is the same objects in the same camera order).
    lines = list(_POOL.map(lambda n: _cam_line(n, cur[n], prev[n], Hc[n], Ud.get(n), fitters, min_conf,
                                               blob, tolerant), cams)) if PARALLEL_CAMS and len(cams) > 1 else \
        [_cam_line(n, cur[n], prev[n], Hc[n], Ud.get(n), fitters, min_conf, blob, tolerant) for n in cams]
    out.cams = [c for c, _ in lines]
    usable = [c for c, chosen in lines if chosen]
    out.n_lines = len(usable)
    if len(usable) < 2:
        return out
    r = intersect_lines_mm([c.line_mm for c in usable])
    if r is None:
        return out
    out.tip_mm, out.spread_mm = r[0], r[1]
    missing = [c.cam for c in out.cams if c.line_mm is None]
    if len(out.cams) > 3 and (len(usable) > 2 or guided):
        near = float(np.hypot(r[0][0], r[0][1])) <= GUIDED_MAX_TIP_MM
        extra = _guided_lines(cur, prev, Hc, Ud, missing, r[0]) if guided and near and len(usable) == 2 else []
        hit = _largest_crossing(usable + extra, theta_deg, d_mm)
        if hit is not None:
            out.tip_mm, out.spread_mm, used = hit
            searched = {c.cam: c for c in used if c.fitter == "guided_3rd"}
            out.cams = [searched.get(c.cam, c) for c in out.cams]
            out.n_lines, out.answered, out.rule, out.guided = len(used), True, "three", bool(searched)
            return out
        if len(usable) > 2:
            return out
    elif guided and len(usable) == 2 and float(np.hypot(r[0][0], r[0][1])) <= GUIDED_MAX_TIP_MM:
        if len(missing) == 1:
            k = missing[0]
            Hk = np.asarray(Hc[k], dtype=np.float64).reshape(3, 3)
            g3 = guided_third_line(cur[k], prev[k], r[0], Hc[k], np.linalg.inv(Hk), Ud.get(k))
            if g3 is not None and g3.line_mm is not None:
                r3 = intersect_lines_mm([usable[0].line_mm, usable[1].line_mm, g3.line_mm])
                if r3 is not None and r3[1] < TIGHT_MM:
                    g3.cam = k
                    out.cams = [g3 if c.cam == k else c for c in out.cams]
                    out.tip_mm, out.spread_mm, out.n_lines = r3[0], float(r3[1]), 3
                    out.answered, out.rule, out.guided = True, "three", True
                    return out
    if len(usable) == 3:
        out.answered, out.rule = bool(r[1] < TIGHT_MM), "three"
    else:
        d1, d2 = usable[0].line_mm[1], usable[1].line_mm[1]
        sin = abs(d1[0] * d2[1] - d1[1] * d2[0])
        tips_ok = any(c.tip_end_mm is not None and np.linalg.norm(c.tip_end_mm - r[0]) <= d_mm for c in usable)
        out.answered, out.rule = bool(sin >= np.sin(np.radians(theta_deg)) and tips_ok), "two"
    if not out.answered:
        out.rule = None
    return out
