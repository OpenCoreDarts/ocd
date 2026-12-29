"""Serve-side helpers: what the LIVE RIG runs to turn camera frames into a model input and a
model output back into board mm. torch-free on purpose (trainer/throw_source may serve an ONNX
model on a box without torch) — numpy, cv2 and calibration.* only.

Everything here was moved verbatim out of the training/research modules so the
boundary between "the rig runs this" and "offline only" is the module boundary:
  model.data       -> geometry loaders, the 9-channel input builder, denoise, the extent/denoise
                      cache stamps (build_cache bakes them, export_onnx and the rig read them)
  model.auto_label -> intersect_lines_mm (served by model.geometry_tip)
  model.reclassify -> cam_tip_board_mm (served by trainer/drift_monitor)
The training cache build (model.data.build_cache / _process_throw) imports the shared pieces
from here, so train and serve still run the SAME code — that identity is the point.

Trainer imports from this module stay LAZY (inside functions): the two-board test image ships
a slim model/ (only __init__ + constants), and a top-level import there kills it.
"""
from __future__ import annotations

import math

import cv2
import numpy as np

from calibration.canonical import warp_camera_to_canonical
from calibration.dart_line import fit_dart_line
from calibration.frames import composed
from model import paths

# Same values model.data uses (it imports these three from here).  Tests and the training entrypoint rebind
# model.data.CAL / .CACHE / .ROOT to retarget the TRAINING paths; that never reaches the
# defaults below — pass cal_dir / path explicitly when you mean a non-default one.
ROOT = paths.REPO_ROOT
CAL = paths.calibration_dir(ROOT)
CACHE = paths.cache_path(ROOT)


# Pre-input denoise — a TRAIN/SERVE CONVENTION like channel_order, and handled the same way:
# build_cache bakes it into the training pixels and records the name in the npz; export_onnx
# stamps it into the .onnx FROM the cache; the rig reads the stamp and applies it at propose
# time (trainer/throw_source.py). Rationale: the model input is absdiffs of warped frames, and
# sensor noise survives into the diff as spurious signal — denoising raises the dart's SNR in
# the exact tensor the model sees. bilateral_d5 is the benchmarked recipe (9ms/frame
# on the Pi, least pixel disturbance of the candidates, edge-preserving — the tip is an edge).
# DO NOT retune the numbers in place: they are part of the name's meaning; a new recipe is a
# NEW entry.
DENOISE = {
    "": None,
    "bilateral_d5": lambda img: cv2.bilateralFilter(img, 5, 30, 30),
}


def apply_denoise(frames: dict, name: str) -> dict:
    """Apply the named denoise to every frame in {cam: BGR}. "" is a free identity.

    An unknown name is a hard error, never a skip: a model stamped with a denoise this build
    doesn't know would otherwise be served RAW frames — the same silent train/serve mismatch
    class as a wrong channel order (-18.6 points, no error anywhere)."""
    if name not in DENOISE:
        raise ValueError("unknown denoise %r — known: %s (this build may be too old for the "
                         "model it was asked to serve)" % (name, sorted(DENOISE)))
    fn = DENOISE[name]
    if fn is None:
        return frames
    return {c: fn(img) for c, img in frames.items()}


# Grounded representation: camera-agnostic board plane at ~0.5 mm/px, plus coverage masks.
SIZE = 448
# DEFAULTS. Every function below takes extent/size so a cache can be built at another coverage —
# and build_cache RECORDS what it used, export_onnx STAMPS it into the .onnx, and the rig reads the
# stamp back (trainer/throw_source). That chain is not optional: the extent is baked into the cached
# pixels, so a model trained at one extent and served at another is silently wrong in exactly the way
# a wrong channel order is — no error anywhere, 18.6 points gone. Absent stamp = these values, which
# is every earlier published model.
EXTENT = 178.0                          # board edge ~170mm -> small margin
MM_PER_PX = 2 * EXTENT / SIZE          # ~0.79 mm/px at SIZE=448 (was 1.25 at 320/200)


def load_homographies(cal_dir=None, cams=(0, 1, 2)) -> dict:
    cal_dir = cal_dir or CAL
    Hc = {}
    for n in cams:
        # Delegated to shared composed() which includes OFF fallback + confirmed logic.
        # Exact same math as before (no behavior change).
        Hc[n] = composed(cal_dir, n)
    return Hc


def load_undistort_specs(cal_dir=None, cams=(0, 1, 2)) -> dict:
    """Per-cam undistort specs for cals solved in undistorted pixel space (else None).

    Must travel with the homographies: warp and tip mapping both need them when
    ``pixel_space == "undistorted"``.
    """
    from calibration.frames import undistort_spec
    cal_dir = cal_dir or CAL
    return {n: undistort_spec(cal_dir, n) for n in cams}


def camera_channels(cal_dir=None) -> tuple:
    """Which physical camera feeds each model channel — counter-clockwise by azimuth, NOT by USB
    index. See calibration.frames.canonical_camera_order: permuting cameras costs the trained model
    18.6 points of exact score, so keying channels on /dev/video order makes a rig's data (and a
    model) non-portable. Training and inference MUST both use this."""
    from calibration.frames import canonical_camera_order
    return canonical_camera_order(cal_dir or CAL)


def rig_geometry(cal_dir=None):
    """(Hc, order, phi) for the portable RIG frame — the geometry every rig is mapped into.

    The rotation lives INSIDE the homographies (calibration.frames.rig_homographies), so warping,
    coverage masks and shaft lines all land in the rig frame with no further change. Only labels and
    predictions need converting: to_rig_mm() on the way in, to_board_mm() on the way out.

    The board frame is what a HUMAN needs (sectors, scores). The rig frame is what the MODEL needs:
    it puts every rig's cameras at the same azimuths, so channel 0's parallax always leans the same
    way — which is the prior the model actually learns, and the one --cam-perm-aug had to destroy."""
    from calibration.frames import rig_homographies
    return rig_homographies(cal_dir or CAL)


def to_rig_mm(xy, phi_deg: float):
    """Board mm -> rig mm (the frame the model is trained in). Inverse of to_board_mm."""
    a = math.radians(-phi_deg)
    c, s = math.cos(a), math.sin(a)
    x, y = float(xy[0]), float(xy[1])
    return np.array([c * x - s * y, s * x + c * y], dtype=np.float64)


def to_board_mm(xy, phi_deg: float):
    """Rig mm (model output) -> board mm (what scoring and the UI speak). Inverse of to_rig_mm."""
    a = math.radians(phi_deg)
    c, s = math.cos(a), math.sin(a)
    x, y = float(xy[0]), float(xy[1])
    return np.array([c * x - s * y, s * x + c * y], dtype=np.float64)


def coverage_masks(Hc: dict, order=(0, 1, 2), extent: float = EXTENT, size: int = SIZE) -> np.ndarray:
    """Per-camera validity mask in canonical space: where that camera's frame actually
    maps onto the board (1) vs is off-frame/clipped (0). Camera-fixed -> computed once.
    Per-view validity lets the model down-weight clipped views.
    `order` = physical camera per channel (canonical, azimuth-sorted)."""
    cov = []
    for n in order:
        white = np.full((720, 1280), 255, np.uint8)   # camera resolution
        cov.append(warp_camera_to_canonical(white, Hc[n], extent_mm=extent, size_px=size))
    return np.stack(cov).astype(np.uint8)


BLOB_DIFF_THRESH = 25          # grey levels of |cur - prev| that count as "changed"
BLOB_MIN_AREA = 30             # px: smaller than this is noise, never a dart
MERGE_MIN_AREA = 40            # px: a second patch this small is noise, not a barrel
MERGE_REACH_PX = 260           # px: how far from the largest patch's centroid a second patch may sit
MERGE_BAND_PX = 18             # px: how far off the largest patch's own line its centroid may be


_K3 = np.ones((3, 3), np.uint8)


def tolerant_diff(cur_gray, prev_gray):
    """How far each pixel of `cur` lies OUTSIDE the range its 3×3 neighbourhood had in `prev`, in grey
    levels (uint8). An edge that moved by up to a pixel — the board shifted 0.4 px after an impact,
    a wire ringing — lands inside that range and reads 0; the inside of a new dart does not.
    Saturating 8-bit subtracts: bit-identical to the int16 form the research measured, and SIMD.
    """
    return cv2.max(cv2.subtract(cur_gray, cv2.dilate(prev_gray, _K3)),
                   cv2.subtract(cv2.erode(prev_gray, _K3), cur_gray))


def _diff_components(cur, prev, tolerant: bool = False):
    """(n_labels, labels, stats, centroids) of the thresholded, closed motion diff, or None when empty.
    `tolerant`: count a pixel as changed only outside its neighbourhood's range (tolerant_diff)."""
    cg, pg = cv2.cvtColor(cur, cv2.COLOR_BGR2GRAY), cv2.cvtColor(prev, cv2.COLOR_BGR2GRAY)
    d = tolerant_diff(cg, pg) if tolerant else cv2.absdiff(cg, pg)
    _, m = cv2.threshold(d, BLOB_DIFF_THRESH, 255, cv2.THRESH_BINARY)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    nlab, lab, stats, cent = cv2.connectedComponentsWithStats(m, connectivity=8)
    if nlab < 2:
        return None
    i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    if stats[i, cv2.CC_STAT_AREA] < BLOB_MIN_AREA:
        return None
    return i, lab, stats, cent


def _component_pixels(lab, stats, ids) -> np.ndarray:
    """(x, y) of every pixel of the given components, in row-major order — searched inside their
    bounding box only (the same pixels in the same order as a whole-frame np.where, a fraction of the
    work)."""
    x0 = min(int(stats[k, cv2.CC_STAT_LEFT]) for k in ids)
    y0 = min(int(stats[k, cv2.CC_STAT_TOP]) for k in ids)
    x1 = max(int(stats[k, cv2.CC_STAT_LEFT] + stats[k, cv2.CC_STAT_WIDTH]) for k in ids)
    y1 = max(int(stats[k, cv2.CC_STAT_TOP] + stats[k, cv2.CC_STAT_HEIGHT]) for k in ids)
    crop = lab[y0:y1, x0:x1]
    ys, xs = np.where(crop == ids[0]) if len(ids) == 1 else np.where(np.isin(crop, ids))
    return np.column_stack([xs + x0, ys + y0]).astype(np.float32)


def blob_pixels(cur, prev, tolerant: bool = False):
    """Largest motion-diff blob in the CAMERA frame (where the dart is a clean line)."""
    c = _diff_components(cur, prev, tolerant)
    if c is None:
        return None
    i, lab, stats, _ = c
    return _component_pixels(lab, stats, [i])


def blob_pixels_merged(cur, prev, reach_px: float = MERGE_REACH_PX, band_px: float = MERGE_BAND_PX,
                       min_area: int = MERGE_MIN_AREA, tolerant: bool = False):
    """The largest blob PLUS every other patch whose centroid lies on the largest blob's own fitted line.

    A dart whose shaft has no contrast against what is behind it (a black shaft over the black number
    ring) shows up as two patches: the flight and the metal barrel, with the
    invisible shaft between them. `blob_pixels` keeps the flight and throws the barrel away — in 372 of
    that session's 417 camera views — and a flight alone has no line to fit. Patches on the same line as
    the largest one are the same dart; a patch beside the line is not (another dart, a hand, a shadow).
    Offline, same frames: three-line throws 1 % -> 6 % there, 36 % -> 47 % on the development rig.
    Research variant: `model.geom.run --blob colinear`; nothing served reads it until that run says so.
    `tolerant`: the shift-tolerant difference (`_diff_components`)."""
    return blob_pixels_merged_fit(cur, prev, reach_px, band_px, min_area, tolerant)[0]


def blob_pixels_merged_fit(cur, prev, reach_px: float = MERGE_REACH_PX, band_px: float = MERGE_BAND_PX,
                           min_area: int = MERGE_MIN_AREA, tolerant: bool = False):
    """(blob_pixels_merged's pixels, the raw cv2.fitLine of exactly those pixels or None). The largest
    patch is fitted to decide the merge; when nothing is merged that fit IS the whole-blob Huber line,
    and the geometry stage reuses it instead of fitting the same pixels again."""
    c = _diff_components(cur, prev, tolerant)
    if c is None:
        return None, None
    i, lab, stats, cent = c
    main = _component_pixels(lab, stats, [i])
    if len(main) < 5:
        return main, None
    raw = cv2.fitLine(main, cv2.DIST_HUBER, 0, 0.01, 0.01)
    vx, vy, x0, y0 = raw.ravel()
    keep = [i]
    for j in range(1, len(stats)):
        if j == i or stats[j, cv2.CC_STAT_AREA] < min_area:
            continue
        dx, dy = cent[j][0] - x0, cent[j][1] - y0
        if math.hypot(dx, dy) <= reach_px and abs(dx * vy - dy * vx) <= band_px:
            keep.append(j)
    if len(keep) == 1:
        return main, raw
    return _component_pixels(lab, stats, keep), None


def render_line(H, S, point, direction, undistort_spec=None, size: int = SIZE):
    """Fit a dart shaft line in the camera frame, warp it into canonical board-space,
    draw it full-extent. The 3 cameras' warped lines all pass through the in-plane tip,
    so their intersection is the contact (the barrel-bias fix).
    `point`/`direction` are in raw camera pixels; when H is undistorted-space, points
    are undistorted before the homography (same contract as warp_camera_to_canonical)."""
    # `size` must match the warp the caller is building, not the module default — the shaft-line
    # channels are stacked with the diff channels, so a stale SIZE here is a shape error at best and
    # a silently misaligned channel at worst.
    out = np.zeros((size, size), np.uint8)
    from calibration.undistort import map_pixel_to_board

    def warp(uv):
        bm = map_pixel_to_board(H, float(uv[0]), float(uv[1]), undistort_spec)
        if bm is None:
            return np.array([np.nan, np.nan])
        c = S @ np.array([bm[0], bm[1], 1.0])
        return c[:2]

    c1, c2 = warp(point - 50 * direction), warp(point + 50 * direction)
    if not (np.all(np.isfinite(c1)) and np.all(np.isfinite(c2))):
        return out
    v = c2 - c1
    nv = np.linalg.norm(v)
    if nv < 1e-6 or np.max(np.abs([c1, c2])) > 1e5:
        return out
    v /= nv
    a, b = c1 - 2000 * v, c2 + 2000 * v
    cv2.line(out, tuple(a.astype(int)), tuple(b.astype(int)), 255, 3)
    return out


def throw_to_input(cur_frames: dict, prev_frames: dict, Hc: dict, cov: np.ndarray,
                   S: np.ndarray, *, order, denoise: str,
                   Ud: dict | None = None, extent: float = EXTENT, size: int = SIZE,
                   blob: str = "largest") -> np.ndarray:
    """Build the 9-channel model input for one throw at INFERENCE time — identical to
    build_cache (3 diffs + 3 shaft-lines + 3 coverage), so train/inference match.
    cur_frames/prev_frames: {cam_index: BGR}. `order` = physical camera per channel (canonical,
    azimuth-sorted — MUST match what the cache was built with, or the model reads the wrong camera
    into each channel and silently loses 18.6 points). `denoise` = the model's stamped pre-input
    denoise (same contract — must match the cache, comes from the .onnx metadata).
    `Ud` = per-cam undistort specs from load_undistort_specs (None entries for raw-pixel cals).
    `order` and `denoise` are keyword-only with NO default on purpose: both silently cost the
    model its accuracy when wrong, so every caller must say which convention it is serving.
    Returns (9, SIZE, SIZE) uint8."""
    cur_frames = apply_denoise(cur_frames, denoise)
    prev_frames = apply_denoise(prev_frames, denoise)
    Ud = Ud or {}
    diffs, lines = [], []
    for n in order:
        cur, prev = cur_frames[n], prev_frames[n]
        ud = Ud.get(n)
        #  These MUST use the caller's extent/size, not the module defaults. `S` is already a
        # parameter, so a caller passing a model-specific affine while the warp silently used the
        # constants would build an input the model was never trained on — the failure this whole
        # extent-stamping chain exists to prevent.
        wc = warp_camera_to_canonical(cur, Hc[n], extent_mm=extent, size_px=size,
                                      undistort_spec=ud)
        wr = warp_camera_to_canonical(prev, Hc[n], extent_mm=extent, size_px=size,
                                      undistort_spec=ud)
        diffs.append(cv2.absdiff(cv2.cvtColor(wc, cv2.COLOR_BGR2GRAY),
                                 cv2.cvtColor(wr, cv2.COLOR_BGR2GRAY)))
        bp = blob_fn_for(blob)(cur, prev)
        fl = fit_dart_line(bp) if bp is not None else None
        lines.append(render_line(Hc[n], S, fl[0], fl[1], undistort_spec=ud, size=size)
                     if (fl is not None and fl[2] > 0.1)
                     else np.zeros((size, size), np.uint8))
    return np.concatenate([np.stack(diffs), np.stack(lines), cov], axis=0).astype(np.uint8)


def cache_denoise(path: str | None = None) -> str:
    """The denoise baked into the cache on disk — "" for every cache built before it existed.
    export_onnx stamps THIS (never a flag) so the model can only claim what it was trained on."""
    d = np.load(path or CACHE, allow_pickle=True)
    return str(d["denoise"]) if "denoise" in d else ""


def cache_blob(path: str | None = None) -> str:
    """Which diff patches the cache's shaft-line channels were fitted to — "largest" for every cache
    built before the key existed. export_onnx stamps THIS as `input_blob`; the rig fits the same."""
    d = np.load(path or CACHE, allow_pickle=True)
    return str(d["blob"]) if "blob" in d.files else "largest"


def cache_burst_agg(path: str | None = None) -> str:
    """How a camera's JPEG burst was averaged into the cache's pictures — "median3" for every cache
    built before the key existed. export_onnx stamps anything else as `burst_agg`; a rig that
    does not serve that averaging refuses the model."""
    try:
        d = np.load(path or CACHE, allow_pickle=True)
    except FileNotFoundError:
        return "median3"                 # no cache to ask (an export from weights alone): the default
    return str(d["burst_agg"]) if "burst_agg" in d.files else "median3"


BLOB_VARIANTS = ("largest", "colinear")


def blob_fn_for(blob: str):
    if blob not in BLOB_VARIANTS:
        raise ValueError("unknown blob variant %r (known: %s)" % (blob, BLOB_VARIANTS))
    return blob_pixels if blob == "largest" else blob_pixels_merged


def cache_extent(path: str | None = None) -> tuple[float, int]:
    """(extent_mm, size_px) the cache's pixels were warped at. A cache without them is one built
    before the keys existed and means the historical (178.0, 448) — same fail-safe rule as `frame` and
    `denoise`. export_onnx stamps this into the model so the rig can rebuild the identical warp."""
    d = np.load(path or CACHE, allow_pickle=True)
    e = float(d["extent"]) if "extent" in d.files else EXTENT
    z = int(d["size_px"]) if "size_px" in d.files else SIZE
    return e, z


def intersect_lines_mm(lines):
    """Least-squares point closest to all 2D lines [(point, unit_dir), ...]; returns
    (pt (2), spread_mm = max point-to-line distance) or None if degenerate/parallel."""
    A = np.zeros((2, 2))
    b = np.zeros(2)
    for p, d in lines:
        n = np.array([-d[1], d[0]])                 # unit normal
        P = np.outer(n, n)
        A += P
        b += P @ p
    if abs(np.linalg.det(A)) < 1e-9:
        return None
    pt = np.linalg.solve(A, b)
    spread = max(abs(np.dot(np.array([-d[1], d[0]]), pt - p)) for p, d in lines)
    return pt, float(spread)


def cam_tip_board_mm(cur, prev, cal, cam: int):
    """Board-mm tip for ONE camera from a motion diff (cur vs prev) — the training
    blob+line core, shared verbatim with the live drift monitor.

    Tip pixel = extremity of the largest motion blob closer to the projected bull
    (0,0 board) via the composed H. Mapped with map_pixel_to_board (same contract
    as inference) — never raw 3×3 algebra. Returns (x_mm, y_mm) or None when there
    is no usable blob / line / mapping for this camera (omitted, not invented).
    """
    from calibration.dart_line import fit_dart_line
    from calibration.frames import map_pixel_to_board

    if cur is None or prev is None:
        return None
    pts = blob_pixels(cur, prev)
    if pts is None or len(pts) < 5:
        return None
    fl = fit_dart_line(pts)
    if fl is None or fl[2] < 0.05:
        return None
    # extremities along principal axis
    mean = pts.mean(axis=0)
    axis = fl[1]
    proj = (pts - mean) @ axis
    e1 = pts[int(np.argmin(proj))]
    e2 = pts[int(np.argmax(proj))]
    # tip = end closer to bull in board space under this H
    try:
        b1 = map_pixel_to_board(cal, cam, float(e1[0]), float(e1[1]))
        b2 = map_pixel_to_board(cal, cam, float(e2[0]), float(e2[1]))
    except Exception:
        return None
    if b1 is None or b2 is None:
        return None
    d1 = float(np.hypot(b1[0], b1[1]))
    d2 = float(np.hypot(b2[0], b2[1]))
    tip_b = b1 if d1 < d2 else b2
    return (float(tip_b[0]), float(tip_b[1]))
