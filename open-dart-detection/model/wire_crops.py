"""Torch-free native-camera RGB crop & wire-mask builder for Stage-2 WireRefiner.

Shared verbatim between offline dataset building, PyTorch training (with synthetic
calibration-drift mask shift), offline field_replay, and live Pi 5 ONNX serving.
Only depends on numpy, cv2, calibration.*, and trainer.field_mass — zero torch.
"""
from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Sequence

import cv2
import numpy as np

from calibration.board_model import (
    DOUBLE_INNER_MM,
    DOUBLE_OUTER_MM,
    INNER_BULL_MM,
    OUTER_BULL_MM,
    SECTOR_ORDER,
    TRIPLE_INNER_MM,
    TRIPLE_OUTER_MM,
)
from calibration.undistort import _maps_from_spec, undistort_image
from trainer.field_mass import MISS_FIELD, N_FIELDS, _field_ids, field_of, snap_into_field

K_CANDS = 6
CROP_STORE_SIZE = 128
MODEL_IN_SIZE = 96
MASK_SIZE = 24
IMG_CHANNELS = 12       # cur_RGB(3) + prev_RGB(3) + absdiff(3) + wire(1) + ring(1) + parity(1)
CAND_FEAT_DIM = 14      # ring_oh(7) + parity(1) + valid(1) + is_arm_d(1) + head_prob(1) + is_dot(1) + tip_frac(1) + dist_mm(1)
THROW_FEAT_DIM = 5      # geom_ans, geom_3line, geom_sp_norm, d_wire_norm, head_top1_mass
CAM_META_DIM = 3        # cam_valid, board_ward_du, board_ward_dv

RING_EDGES = (
    INNER_BULL_MM,
    OUTER_BULL_MM,
    TRIPLE_INNER_MM,
    TRIPLE_OUTER_MM,
    DOUBLE_INNER_MM,
    DOUBLE_OUTER_MM,
)

# Dark sectors on a standard clock dartboard (sector 20 is index 0 -> dark/red; alternating).
_DARK_SECTORS = frozenset(SECTOR_ORDER[0::2])

# Precomputed LUTs over the 83 board fields (index 0..82) for instant vectorised rendering.
_RING_LUT = np.zeros(N_FIELDS, dtype=np.float32)
_PARITY_LUT = np.zeros(N_FIELDS, dtype=np.float32)
_STATIC_FEAT_LUT = np.zeros((N_FIELDS, 8), dtype=np.float32)


def _init_luts() -> None:
    # 0=BULL, 1=25, 2..21=SI1..20, 22..41=T1..20, 42..61=SO1..20, 62..81=D1..20, 82=MISS
    _RING_LUT[0] = 1.0
    _PARITY_LUT[0] = 1.0
    _STATIC_FEAT_LUT[0, 0] = 1.0
    _STATIC_FEAT_LUT[0, 7] = 1.0

    _RING_LUT[1] = 0.90
    _PARITY_LUT[1] = -1.0
    _STATIC_FEAT_LUT[1, 1] = 1.0
    _STATIC_FEAT_LUT[1, 7] = -1.0

    # ring values: SI 0.35, T 0.80, SO 0.25, D 0.70
    for ring_idx, (base, rval) in enumerate(((2, 0.35), (22, 0.80), (42, 0.25), (62, 0.70))):
        for s in range(1, 21):
            fid = base + (s - 1)
            par = 1.0 if s in _DARK_SECTORS else -1.0
            _RING_LUT[fid] = rval
            _PARITY_LUT[fid] = par
            _STATIC_FEAT_LUT[fid, 2 + ring_idx] = 1.0
            _STATIC_FEAT_LUT[fid, 7] = par

    _RING_LUT[MISS_FIELD] = 0.0
    _PARITY_LUT[MISS_FIELD] = 0.0
    _STATIC_FEAT_LUT[MISS_FIELD, 6] = 1.0
    _STATIC_FEAT_LUT[MISS_FIELD, 7] = 0.0


_init_luts()


def dist_to_nearest_wire_mm(x_mm: float, y_mm: float) -> float:
    """Shortest distance (mm) from board-mm point to any ring or radial wire."""
    r = math.hypot(x_mm, y_mm)
    d_ring = min(abs(r - e) for e in RING_EDGES)
    if r <= OUTER_BULL_MM or r > DOUBLE_OUTER_MM:
        return float(d_ring)
    ang_deg = math.degrees(math.atan2(y_mm, x_mm))
    u = ((90.0 - ang_deg) / 18.0) % 1.0
    d_deg = abs(u - 0.5) * 18.0
    d_wire = r * math.radians(d_deg)
    return float(min(d_ring, d_wire))


def candidate_beds(
    x_mm: float,
    y_mm: float,
    head_top2: Sequence[int] | None = None,
    dot_fid: int | None = None,
    k: int = K_CANDS,
) -> list[int]:
    """Deterministic K-bed local candidate set around board-mm point (x_mm, y_mm).

    Order:
      0: center bed at (x_mm, y_mm)
      1: nearest radially inward distinct bed
      2: nearest radially outward distinct bed
      3: CW sector neighbor (same ring)
      4: CCW sector neighbor (same ring)
      5+: unseen TipNet head top-2 / dot beds, then closest N9 diagonal neighbors, else -1 pad.
    """
    c0 = field_of(x_mm, y_mm)
    r = math.hypot(x_mm, y_mm)
    ang = math.atan2(y_mm, x_mm)
    out = [c0]

    r_in = None
    for dr in (-4.0, -9.0, -16.0, -30.0):
        r2 = max(0.0, r + dr)
        f = field_of(r2 * math.cos(ang), r2 * math.sin(ang))
        if f not in out:
            out.append(f)
            r_in = r2
            break

    r_out = None
    for dr in (+4.0, +9.0, +16.0, +30.0):
        r2 = r + dr
        f = field_of(r2 * math.cos(ang), r2 * math.sin(ang))
        if f not in out:
            out.append(f)
            r_out = r2
            break

    for da in (-math.radians(18.0), +math.radians(18.0)):
        f = field_of(r * math.cos(ang + da), r * math.sin(ang + da))
        if f not in out:
            out.append(f)

    # Extra Stage-1 TipNet head / dot candidates (lifts coverage from 99.3% -> 99.6%+!)
    extras = []
    if head_top2 is not None:
        extras.extend(int(f) for f in head_top2 if 0 <= int(f) < N_FIELDS)
    if dot_fid is not None and 0 <= int(dot_fid) < N_FIELDS:
        extras.append(int(dot_fid))
    for f in extras:
        if len(out) >= k:
            break
        if f not in out:
            out.append(f)

    # Fill any remaining slots with N9 diagonal neighbors (useful near wire corners)
    if len(out) < k:
        for rr in [rr for rr in (r_in, r_out) if rr is not None]:
            for da in (-math.radians(18.0), +math.radians(18.0)):
                if len(out) >= k:
                    break
                f = field_of(rr * math.cos(ang + da), rr * math.sin(ang + da))
                if f not in out:
                    out.append(f)

    while len(out) < k:
        out.append(-1)
    return out[:k]


def _project_board_to_px(H_inv: np.ndarray, x_mm: float, y_mm: float) -> np.ndarray | None:
    v = H_inv @ np.array([float(x_mm), float(y_mm), 1.0], dtype=np.float64)
    if abs(v[2]) < 1e-9 or not np.isfinite(v).all():
        return None
    return np.array([v[0] / v[2], v[1] / v[2]], dtype=np.float64)


def board_ward_dir_px_from_H(H_board: np.ndarray, H_inv: np.ndarray, p_board_mm: Sequence[float] | np.ndarray) -> np.ndarray:
    """Unit pixel vector at `p_board_mm` pointing toward the camera on the board plane (= toward tip end)."""
    # Camera azimuth in board frame from projective depth gradient of H_inv
    az = math.atan2(-float(H_inv[2, 1]), -float(H_inv[2, 0]))
    u0 = _project_board_to_px(H_inv, float(p_board_mm[0]), float(p_board_mm[1]))
    if u0 is None:
        return np.zeros(2, dtype=np.float32)
    near = _project_board_to_px(
        H_inv,
        float(p_board_mm[0]) + 20.0 * math.cos(az),
        float(p_board_mm[1]) + 20.0 * math.sin(az),
    )
    if near is None:
        return np.zeros(2, dtype=np.float32)
    v = near - u0
    n = float(np.linalg.norm(v))
    if not np.isfinite(n) or n < 1e-6:
        return np.zeros(2, dtype=np.float32)
    return (v / n).astype(np.float32)


def _extract_padded_rgb(img_bgr: np.ndarray, u0: int, v0: int, size: int) -> np.ndarray:
    """Extract (size, size, 3) uint8 RGB patch starting at integer (u0, v0), zero-padded at borders."""
    h, w = img_bgr.shape[:2]
    out = np.zeros((size, size, 3), dtype=np.uint8)
    sx0 = max(0, u0)
    sy0 = max(0, v0)
    sx1 = min(w, u0 + size)
    sy1 = min(h, v0 + size)
    if sx1 <= sx0 or sy1 <= sy0:
        return out
    dx0 = sx0 - u0
    dy0 = sy0 - v0
    patch_bgr = img_bgr[sy0:sy1, sx0:sx1]
    out[dy0 : dy0 + (sy1 - sy0), dx0 : dx0 + (sx1 - sx0)] = patch_bgr[:, :, ::-1]
    return out


def _undistorted_rgb_patch(img_bgr: np.ndarray, spec: dict, u0: int, v0: int, size: int) -> np.ndarray:
    """The (size, size, 3) RGB patch at (u0, v0) of the UNDISTORTED frame, remapping only that
    window: the same pixels as undistort_image + _extract_padded_rgb at a fraction of the cost
    (six full 720p remaps per dart were most of the serve-time budget on a Pi)."""
    h, w = img_bgr.shape[:2]
    sw, sh = spec["image_size"]
    if (w, h) != (int(sw), int(sh)):
        return _extract_padded_rgb(undistort_image(img_bgr, spec), u0, v0, size)
    map1, map2 = _maps_from_spec(spec)
    out = np.zeros((size, size, 3), dtype=np.uint8)
    sx0, sy0 = max(0, u0), max(0, v0)
    sx1, sy1 = min(w, u0 + size), min(h, v0 + size)
    if sx1 <= sx0 or sy1 <= sy0:
        return out
    patch = cv2.remap(img_bgr, map1[sy0:sy1, sx0:sx1], map2[sy0:sy1, sx0:sx1],
                      interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    out[sy0 - v0: sy1 - v0, sx0 - u0: sx1 - u0] = patch[:, :, ::-1]
    return out


def _cams_of(H_boards, cams: Sequence[int] | None) -> tuple[int, ...]:
    """The cameras asked for, else every camera the geometry has."""
    if cams is not None:
        return tuple(int(c) for c in cams)
    return tuple(sorted(H_boards)) if isinstance(H_boards, dict) else tuple(range(len(H_boards)))


def extract_native_crops(
    cur_frames: dict[int, np.ndarray],
    prev_frames: dict[int, np.ndarray],
    H_boards: dict[int, np.ndarray],
    p0_board_mm: Sequence[float] | np.ndarray,
    ud_specs: dict[int, dict | None] | None = None,
    crop_size: int = CROP_STORE_SIZE,
    cams: Sequence[int] | None = None,
) -> dict:
    """Extract native-resolution RGB crops around projected board point `p0_board_mm`, one per camera.

    `cams` defaults to every camera in `H_boards`, by number. Row i of every array is camera
    `cams[i]`: a row is a place in the arrays, not a camera number. V = len(cams):
      cams:        the camera numbers, row by row
      cur_crops:   (V, crop_size, crop_size, 3) uint8 RGB
      prev_crops:  (V, crop_size, crop_size, 3) uint8 RGB
      origins:     (V, 2) int32 top-left (u0, v0) in native (or undistorted) camera pixels
      cam_meta:    (V, 3) float32 [cam_valid, board_ward_du, board_ward_dv]
      H_boards:    (V, 3, 3) float64 pixel->board_mm homographies
    """
    cams = _cams_of(H_boards, cams)
    n = len(cams)
    half = crop_size // 2
    cur_crops = np.zeros((n, crop_size, crop_size, 3), dtype=np.uint8)
    prev_crops = np.zeros((n, crop_size, crop_size, 3), dtype=np.uint8)
    origins = np.zeros((n, 2), dtype=np.int32)
    cam_meta = np.zeros((n, CAM_META_DIM), dtype=np.float32)
    Hs = np.zeros((n, 3, 3), dtype=np.float64)

    for idx, c in enumerate(cams):
        H = np.asarray(H_boards[c], dtype=np.float64).reshape(3, 3)
        Hs[idx] = H
        cur = cur_frames.get(c)
        prv = prev_frames.get(c)
        if cur is None or prv is None:
            continue
        spec = ud_specs.get(c) if ud_specs else None
        try:
            H_inv = np.linalg.inv(H)
        except np.linalg.LinAlgError:
            continue
        uv = _project_board_to_px(H_inv, float(p0_board_mm[0]), float(p0_board_mm[1]))
        if uv is None:
            continue
        h, w = cur.shape[:2]
        uc, vc = int(round(float(uv[0]))), int(round(float(uv[1])))
        u0, v0 = uc - half, vc - half
        origins[idx, 0] = u0
        origins[idx, 1] = v0
        valid = (-16 <= uc <= w + 16) and (-16 <= vc <= h + 16)
        if not valid:
            continue
        if spec is not None:
            cur_crops[idx] = _undistorted_rgb_patch(cur, spec, u0, v0, crop_size)
            prev_crops[idx] = _undistorted_rgb_patch(prv, spec, u0, v0, crop_size)
        else:
            cur_crops[idx] = _extract_padded_rgb(cur, u0, v0, crop_size)
            prev_crops[idx] = _extract_padded_rgb(prv, u0, v0, crop_size)
        if cur_crops[idx].max() == 0:
            continue
        bw = board_ward_dir_px_from_H(H, H_inv, p0_board_mm)
        cam_meta[idx, 0] = 1.0
        cam_meta[idx, 1] = bw[0]
        cam_meta[idx, 2] = bw[1]

    return {
        "cams": cams,
        "cur_crops": cur_crops,
        "prev_crops": prev_crops,
        "origins": origins,
        "cam_meta": cam_meta,
        "H_boards": Hs,
    }


def render_board_maps_and_masks(
    u_origin: float,
    v_origin: float,
    H_board: np.ndarray,
    cands: Sequence[int],
    *,
    out_size: int = MODEL_IN_SIZE,
    mask_size: int = MASK_SIZE,
    drift_mm: tuple[float, float] = (0.0, 0.0),
    drift_rot_deg: float = 0.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Render nominal calibration maps (3, out_size, out_size) and K exact sub-cell masks (K, mask_size, mask_size).

    `drift_mm` and `drift_rot_deg` shift/rotate the board coordinate lookup WITHOUT moving the RGB pixels —
    our core training augmentation that forces the refiner to register nominal wires to real physical wires!
    """
    k = len(cands)
    us = np.arange(out_size, dtype=np.float64) + float(u_origin)
    vs = np.arange(out_size, dtype=np.float64) + float(v_origin)
    U, V = np.meshgrid(us, vs)

    H = np.asarray(H_board, dtype=np.float64).reshape(3, 3)
    W = H[2, 0] * U + H[2, 1] * V + H[2, 2]
    inv_W = np.where(np.abs(W) > 1e-9, 1.0 / np.where(np.abs(W) > 1e-9, W, 1.0), 0.0)
    X = (H[0, 0] * U + H[0, 1] * V + H[0, 2]) * inv_W
    Y = (H[1, 0] * U + H[1, 1] * V + H[1, 2]) * inv_W

    if drift_rot_deg != 0.0:
        a = math.radians(drift_rot_deg)
        ca, sa = math.cos(a), math.sin(a)
        X, Y = ca * X - sa * Y, sa * X + ca * Y
    if drift_mm[0] != 0.0 or drift_mm[1] != 0.0:
        X = X + float(drift_mm[0])
        Y = Y + float(drift_mm[1])

    F = _field_ids(X, Y).astype(np.int32)

    # 1-px nominal wire edges (where bed changes horizontally or vertically)
    wire = np.zeros((out_size, out_size), dtype=np.float32)
    dh = F[:, 1:] != F[:, :-1]
    dv = F[1:, :] != F[:-1, :]
    wire[:, 1:] = np.maximum(wire[:, 1:], dh.astype(np.float32))
    wire[:, :-1] = np.maximum(wire[:, :-1], dh.astype(np.float32))
    wire[1:, :] = np.maximum(wire[1:, :], dv.astype(np.float32))
    wire[:-1, :] = np.maximum(wire[:-1, :], dv.astype(np.float32))

    nom_maps = np.stack([wire, _RING_LUT[F], _PARITY_LUT[F]], axis=0).astype(np.float32)

    # Exact sub-cell area fractions at (mask_size, mask_size)
    stride = out_size // mask_size
    assert stride * mask_size == out_size
    F4 = F.reshape(mask_size, stride, mask_size, stride)
    masks = np.zeros((k, mask_size, mask_size), dtype=np.float32)
    inv_area = 1.0 / float(stride * stride)
    for idx, cid in enumerate(cands):
        if 0 <= int(cid) < N_FIELDS:
            masks[idx] = (F4 == int(cid)).sum(axis=(1, 3)).astype(np.float32) * inv_area
    return nom_maps, masks


def build_cand_features(
    p0_board_mm: Sequence[float],
    cands: Sequence[int],
    head_probs_83: np.ndarray | None = None,
    dot_fid: int | None = None,
    tip_fields: Sequence[int] | None = None,
    *,
    arm_d_fid: int | None = None,
) -> np.ndarray:
    """Build (K, 14) candidate feature matrix combining static board geometry + Stage-1 priors."""
    k = len(cands)
    feat = np.zeros((k, CAND_FEAT_DIM), dtype=np.float32)
    p0_dict = {"x": float(p0_board_mm[0]), "y": float(p0_board_mm[1])}
    c0 = field_of(p0_dict["x"], p0_dict["y"]) if arm_d_fid is None else int(arm_d_fid)
    n_tips = len(tip_fields) if tip_fields else 0

    for idx, cid in enumerate(cands):
        cid = int(cid)
        if cid < 0 or cid >= N_FIELDS:
            continue
        feat[idx, :8] = _STATIC_FEAT_LUT[cid]
        feat[idx, 8] = 1.0                                      # valid_cand
        feat[idx, 9] = 1.0 if cid == c0 else 0.0                # is_arm_d
        if head_probs_83 is not None:
            feat[idx, 10] = float(head_probs_83[cid])           # head_prob
        if dot_fid is not None and int(dot_fid) == cid:
            feat[idx, 11] = 1.0                                 # is_dot
        if n_tips > 0 and tip_fields is not None:
            feat[idx, 12] = sum(1 for tf in tip_fields if int(tf) == cid) / float(n_tips)
        if cid == field_of(p0_dict["x"], p0_dict["y"]):
            dist = 0.0
        else:
            sn = snap_into_field(p0_dict, cid)
            dist = math.hypot(sn["x"] - p0_dict["x"], sn["y"] - p0_dict["y"])
        feat[idx, 13] = min(dist, 40.0) / 20.0
    return feat


def build_throw_features(
    geom_answered: bool,
    geom_is_3line: bool,
    geom_spread_mm: float,
    d_wire_mm: float,
    head_top1_mass: float,
) -> np.ndarray:
    """Build (5) global Stage-1 throw context vector."""
    sp = float(geom_spread_mm) if (geom_spread_mm is not None and math.isfinite(geom_spread_mm)) else 20.0
    dw = float(d_wire_mm) if (d_wire_mm is not None and math.isfinite(d_wire_mm)) else 20.0
    return np.array(
        [
            1.0 if geom_answered else 0.0,
            1.0 if geom_is_3line else 0.0,
            min(max(sp, 0.0), 20.0) / 20.0,
            min(max(dw, 0.0), 20.0) / 20.0,
            min(max(float(head_top1_mass), 0.0), 1.0),
        ],
        dtype=np.float32,
    )


def build_refiner_inputs(
    cur_crops: np.ndarray,
    prev_crops: np.ndarray,
    origins: np.ndarray,
    H_boards: np.ndarray,
    cands: Sequence[int],
    cand_feat: np.ndarray,
    throw_feat: np.ndarray,
    cam_meta: np.ndarray,
    *,
    out_size: int = MODEL_IN_SIZE,
    mask_size: int = MASK_SIZE,
    crop_offsets: np.ndarray | None = None,
    drift_mm: tuple[float, float] = (0.0, 0.0),
    drift_rot_deg: float = 0.0,
    cam_dropout_mask: Sequence[bool] | None = None,
) -> dict[str, np.ndarray]:
    """Assemble the exact numpy inputs for one throw -> WireRefiner / ONNX Runtime (unbatched).

    `cur_crops` / `prev_crops`: (V, S, S, 3) uint8 RGB where S >= out_size (e.g. 128).
    `crop_offsets`: optional (V, 2) int (du, dv) sub-crop offset inside the stored SxS crop;
                    defaults to centered ((S - out_size) // 2).
    """
    store_size = int(cur_crops.shape[1])
    margin = (store_size - out_size) // 2
    k = len(cands)

    n = int(cur_crops.shape[0])
    img = np.zeros((n, IMG_CHANNELS, out_size, out_size), dtype=np.float32)
    cand_masks = np.zeros((n, k, mask_size, mask_size), dtype=np.float32)
    meta = cam_meta.astype(np.float32).copy()

    for c in range(n):
        if cam_dropout_mask is not None and cam_dropout_mask[c]:
            meta[c, 0] = 0.0
        if meta[c, 0] <= 0.5:
            continue
        du = int(crop_offsets[c, 0]) if crop_offsets is not None else margin
        dv = int(crop_offsets[c, 1]) if crop_offsets is not None else margin
        du = max(0, min(store_size - out_size, du))
        dv = max(0, min(store_size - out_size, dv))

        cur_f = cur_crops[c, dv : dv + out_size, du : du + out_size].astype(np.float32) * (1.0 / 255.0)
        prv_f = prev_crops[c, dv : dv + out_size, du : du + out_size].astype(np.float32) * (1.0 / 255.0)
        diff_f = np.abs(cur_f - prv_f)

        u0 = float(origins[c, 0]) + du
        v0 = float(origins[c, 1]) + dv
        nom_maps, masks = render_board_maps_and_masks(
            u0,
            v0,
            H_boards[c],
            cands,
            out_size=out_size,
            mask_size=mask_size,
            drift_mm=drift_mm,
            drift_rot_deg=drift_rot_deg,
        )

        img[c, 0:3] = cur_f.transpose(2, 0, 1)
        img[c, 3:6] = prv_f.transpose(2, 0, 1)
        img[c, 6:9] = diff_f.transpose(2, 0, 1)
        img[c, 9:12] = nom_maps
        cand_masks[c] = masks

    return {
        "img": img,
        "cand_masks": cand_masks,
        "cand_feat": cand_feat.astype(np.float32),
        "throw_feat": throw_feat.astype(np.float32),
        "cam_meta": meta,
    }


HEAD_MISS_MIN_MASS = 0.5     # a head MISS below this mass does not replace an on-board dot (the arbiter's rule)


def stage1_summary(
    p0_mm: Sequence[float],
    *,
    dot_mm: dict | None,
    no_position: bool = False,
    head: dict | None = None,
    head_q83: np.ndarray | None = None,
    geom_answered: bool = False,
    est=None,
    tips: Sequence[dict] = (),
    k: int = K_CANDS,
    hints: bool = True,
) -> dict:
    """What the refiner is told about one dart, from stage 1's own answers. THE one derivation:
    the offline replay builder (model.build_wire_crops) and the trainer's serve path
    (trainer.pipeline.wire_refine) both call it, so a dart reads the same in training,
    evaluation and on a board.

    `p0_mm` is the point stage 1 serves (geometry's shifted point, else the head/tip choice);
    `dot_mm` the model's own point (None = no proposal); `head` is Proposal.raw["head"] and
    `head_q83` its 83 field masses; `est` the geometry estimate (or None when it did not land);
    `tips` the cameras' tip ends in board mm (geom_arbiter.tip_set). `hints=False` is the path
    without the old model (TipNet v2 step 3): no dot, no head, no head masses; the candidates are
    the fields around p0 only."""
    p0 = (float(p0_mm[0]), float(p0_mm[1]))
    if not hints:
        dot_mm, head, head_q83 = None, None, None
    if not hints:
        dot_fid = -1
    elif dot_mm is None or no_position:
        dot_fid = MISS_FIELD
    else:
        dot_fid = field_of(float(dot_mm["x"]), float(dot_mm["y"]))
    if not hints:
        head_fid, hmass, top2 = -1, 0.0, [-1, -1]
    elif isinstance(head, dict) and "field" in head and "snapped_mm" in head:
        hf = int(head["field"])
        hmass = float(head.get("mass") or 0.0)
        head_fid = dot_fid if (hf == MISS_FIELD and dot_fid != MISS_FIELD and hmass < HEAD_MISS_MIN_MASS) else hf
        top2 = [head_fid, int(head.get("second", head_fid))]
    else:
        head_fid, hmass, top2 = dot_fid, 0.0, [dot_fid, dot_fid]
    if head_q83 is not None:
        q83 = np.asarray(head_q83, np.float16)
    else:
        q83 = np.zeros(N_FIELDS, dtype=np.float16)
        if isinstance(head, dict) and "field" in head:
            q83[int(head["field"])] = float(head.get("mass") or 0.0)
            if "second" in head:
                q83[int(head["second"])] = float(head.get("second_mass") or 0.0)
    ga = bool(geom_answered)
    g3 = bool(ga and getattr(est, "rule", None) == "three")
    sp = getattr(est, "spread_mm", None)
    gsp = float(sp) if (sp is not None and math.isfinite(sp)) else 99.0
    tips = list(tips)
    tfids = np.full(max(3, len(tips)), -1, dtype=np.int16)      # stored rows are three wide
    for ti, tp in enumerate(tips):
        tfids[ti] = field_of(float(tp["x"]), float(tp["y"]))
    return {
        "p0_mm": np.array(p0, dtype=np.float32),
        "arm_d_fid": field_of(p0[0], p0[1]),
        "dot_fid": int(dot_fid),
        "head_fid": int(head_fid),
        "head_probs": q83,
        "head_top1_mass": float(hmass),
        "head_top2": np.array(top2[:2], dtype=np.int16),
        "geom_ans": ga,
        "geom_3l": g3,
        "geom_sp": gsp,
        "d_wire": dist_to_nearest_wire_mm(p0[0], p0[1]),
        "tip_fields": tfids,
        "cands_k6": np.array(candidate_beds(p0[0], p0[1], top2 if hints else None, dot_fid if hints else None, k=k),
                             dtype=np.int16),
    }


def refiner_inputs_from_summary(summ: dict, crops: dict) -> dict[str, np.ndarray]:
    """The model's inputs for one dart from stage1_summary() + extract_native_crops(): the exact
    steps the training set's evaluation path takes (model.train_wire_refiner.WireCropDataset)."""
    p0 = np.asarray(summ["p0_mm"], np.float64)
    cands = [int(c) for c in summ["cands_k6"]]
    tips = [int(t) for t in summ["tip_fields"] if int(t) >= 0]
    cf = build_cand_features((float(p0[0]), float(p0[1])), cands,
                             np.asarray(summ["head_probs"], np.float32), int(summ["dot_fid"]),
                             tips, arm_d_fid=int(summ["arm_d_fid"]))
    tf = build_throw_features(bool(summ["geom_ans"]), bool(summ["geom_3l"]), float(summ["geom_sp"]),
                              float(summ["d_wire"]), float(summ["head_top1_mass"]))
    return build_refiner_inputs(crops["cur_crops"], crops["prev_crops"], crops["origins"], crops["H_boards"],
                                cands, cf, tf, crops["cam_meta"])


PERCAM_IN_SIZE = 160      # model.percam_tipnet's input (kept here so a rig needs no torch)
# The models read cameras tilted up to about 18 degrees as well as upright ones, so a camera inside
# this limit is left alone and its picture stays bit-identical.
CAM_VERT_DEADZONE_DEG = 20.0


def cam_vert_angle_deg(H_board: np.ndarray, deadzone_deg: float = CAM_VERT_DEADZONE_DEG) -> float:
    """OpenCV rotation angle (deg) that aligns a camera's board-center `ward(0, 0)` to the nearest
    vertical axis `{(0, -1), (0, +1)}`, returning `0.0` inside `+-deadzone_deg`.

    Cameras mounted upright (`-90 deg`) or upside-down (`+90 deg`) return `0.0` so their crops
    remain bit-identical. Sideways (`+-90 deg` roll) or angled
    (`+-45 deg`) mounts are turned upright/downward before PerCamTipNet and WireRefiner, because
    both models were trained on upright and upside-down cameras and misread a sideways picture.
    Purely affine homographies with no perspective gradient return `0.0`."""
    H = np.asarray(H_board, dtype=np.float64).reshape(3, 3)
    try:
        H_inv = np.linalg.inv(H)
    except np.linalg.LinAlgError:
        return 0.0
    if math.hypot(float(H_inv[2, 0]), float(H_inv[2, 1])) < 1e-12:
        return 0.0
    wc = board_ward_dir_px_from_H(H, H_inv, (0.0, 0.0)).astype(np.float64)
    n = float(np.linalg.norm(wc))
    if not np.isfinite(n) or n < 1e-6:
        return 0.0
    wc = wc / n
    # OpenCV getRotationMatrix2D(a) applies R(a) = [[cos a, sin a], [-sin a, cos a]].
    # R(a) @ wc = (0, -1) => a_up = atan2(wc_x, -wc_y); R(a) @ wc = (0, +1) => a_dn = atan2(-wc_x, wc_y).
    a_up = math.degrees(math.atan2(float(wc[0]), -float(wc[1])))
    a_dn = math.degrees(math.atan2(-float(wc[0]), float(wc[1])))
    alpha = a_up if abs(a_up) <= abs(a_dn) else a_dn
    if abs(alpha) <= float(deadzone_deg):
        return 0.0
    return float(alpha)


def cam_vert_stamp(cam_angles: Sequence[float] | np.ndarray | None) -> list[float] | None:
    """Compact `[a0, a1, a2]` turn-angle list (rounded to 0.1 deg) when any camera was turned, else None."""
    if cam_angles is None:
        return None
    vals = [round(float(a), 1) for a in cam_angles]
    return vals if any(v != 0.0 for v in vals) else None


def extract_cam_vert_crops(
    cur_frames: dict[int, np.ndarray] | None,
    prev_frames: dict[int, np.ndarray] | None,
    H_boards: dict[int, np.ndarray] | Sequence[np.ndarray] | np.ndarray,
    p0_board_mm: Sequence[float] | np.ndarray,
    ud_specs: dict[int, dict | None] | None = None,
    *,
    crop_size: int = PERCAM_IN_SIZE,
    cams: Sequence[int] | None = None,
    enabled: bool = True,
    deadzone_deg: float = CAM_VERT_DEADZONE_DEG,
) -> dict:
    """Shared crop extractor for both PerCamTipNet (`PERCAM_IN_SIZE=160`) and WireRefiner
    (`MODEL_IN_SIZE=96`), across live serving and offline `model/eval_*` tools.

    Turns any rolled camera (`|angle| > deadzone_deg`) to nearest vertical using its board-center
    `ward(0, 0)` when `enabled=True`. For each turned camera, `cur_crops`, `prev_crops`, `cam_meta`
    (ward vector), `H_boards`, and `origins` (`[0, 0]`) are all expressed in the rotated crop frame
    so `percam_point`, shaft triangulation, and `refiner_inputs_from_summary` (wire/ring/parity and
    candidate masks) all stay in exact sub-pixel lockstep with zero separate unrotation step.

    Fast path: when `enabled=False` or every camera has `angle == 0.0` (all upright and upside-down
    rigs), delegates directly to `extract_native_crops` so crops, origins, `H_boards`, and
    `cam_meta` are bit-identical."""
    cur_f = cur_frames if cur_frames is not None else {}
    prv_f = prev_frames if prev_frames is not None else {}
    cams = _cams_of(H_boards, cams)
    H_dict = H_boards if isinstance(H_boards, dict) else {c: H_boards[c] for c in cams}
    angles = np.zeros(len(cams), dtype=np.float64)
    if enabled:
        for idx, c in enumerate(cams):
            H = H_dict.get(c)
            if H is not None:
                angles[idx] = cam_vert_angle_deg(H, deadzone_deg=deadzone_deg)

    if not np.any(angles != 0.0):
        cr = extract_native_crops(cur_f, prv_f, H_dict, p0_board_mm, ud_specs,
                                  crop_size=crop_size, cams=cams)
        cr["cam_angles"] = angles
        return cr

    # Extract standard unrotated crops so 0-deg cameras stay bit-identical and invalid cameras keep
    # cam_meta[:, 0] == 0, then replace only valid rolled cameras with single-warp rotations from a
    # padded square large enough that rotating before slicing adds zero border padding at any angle.
    cr = extract_native_crops(cur_f, prv_f, H_dict, p0_board_mm, ud_specs,
                              crop_size=crop_size, cams=cams)
    store_size = int(math.ceil(crop_size * math.sqrt(2.0))) + 4
    if (store_size - crop_size) % 2 != 0:
        store_size += 1
    pad = (store_size - crop_size) // 2
    rot_center = ((store_size - 1) * 0.5, (store_size - 1) * 0.5)
    T_slice = np.array([[1.0, 0.0, -float(pad)], [0.0, 1.0, -float(pad)], [0.0, 0.0, 1.0]], dtype=np.float64)

    for idx, c in enumerate(cams):
        ang = float(angles[idx])
        if cr["cam_meta"][idx, 0] < 0.5:
            angles[idx] = 0.0
            continue
        if ang == 0.0:
            continue
        cr_big = extract_native_crops(cur_f, prv_f, H_dict, p0_board_mm, ud_specs,
                                      crop_size=store_size, cams=(c,))
        M_rot = np.eye(3, dtype=np.float64)
        M_rot[:2] = cv2.getRotationMatrix2D(rot_center, ang, 1.0)
        cur_rot = cv2.warpAffine(cr_big["cur_crops"][0], M_rot[:2], (store_size, store_size),
                                 flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        prv_rot = cv2.warpAffine(cr_big["prev_crops"][0], M_rot[:2], (store_size, store_size),
                                 flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        cr["cur_crops"][idx] = cur_rot[pad : pad + crop_size, pad : pad + crop_size]
        cr["prev_crops"][idx] = prv_rot[pad : pad + crop_size, pad : pad + crop_size]
        w_in = cr["cam_meta"][idx, 1:3].astype(np.float64)
        w_rot = M_rot[:2, :2] @ w_in
        wn = float(np.linalg.norm(w_rot))
        if wn > 1e-6:
            cr["cam_meta"][idx, 1:3] = (w_rot / wn).astype(np.float32)
        T_orig_big = np.array(
            [[1.0, 0.0, float(cr_big["origins"][0, 0])],
             [0.0, 1.0, float(cr_big["origins"][0, 1])],
             [0.0, 0.0, 1.0]],
            dtype=np.float64,
        )
        M_tot = T_slice @ M_rot
        cr["H_boards"][idx] = cr["H_boards"][idx] @ T_orig_big @ np.linalg.inv(M_tot)
        cr["origins"][idx, 0] = 0
        cr["origins"][idx, 1] = 0

    cr["cam_angles"] = angles
    return cr


def percam_input(cur: np.ndarray, prv: np.ndarray, ward: Sequence[float] | np.ndarray) -> np.ndarray:
    """(11, S, S) float32 for the per-camera tip detector (TipNet v2 step 3) from two (S, S, 3) uint8
    RGB crops and the camera's board-ward unit vector. THE one place its input is built: training,
    evaluation and the trainer's shadow call it."""
    c = cur.astype(np.float32) * (1.0 / 255.0)
    p = prv.astype(np.float32) * (1.0 / 255.0)
    s = c.shape[0]
    x = np.empty((11, s, s), np.float32)
    x[0:3], x[3:6], x[6:9] = c.transpose(2, 0, 1), p.transpose(2, 0, 1), np.abs(c - p).transpose(2, 0, 1)
    x[9], x[10] = float(ward[0]), float(ward[1])
    return x


def percam_point(
    tip_uv: np.ndarray,
    conf: np.ndarray,
    views: Sequence[int],
    origins: np.ndarray,
    H_boards,
    min_conf: float = 0.5,
    *,
    p0: Sequence[float] | np.ndarray | None = None,
    p0_multiview: bool = False,
    soft_conf: float = 0.20,
    split_mm: float = 12.0,
    agree_mm: float = 15.0,
) -> np.ndarray | None:
    """The board point from the detector's views: each view's tip pixel maps straight to the board
    plane. Acceptance requires at least one confident view (`conf >= min_conf`). When strong views
    agree within `split_mm`, returns their median (exact baseline on calibrated rigs). When strong
    views disagree (e.g. one camera bumped), rejects the outlier via 2-view consensus (allowing a
    corroborating view with `conf >= soft_conf`), falling back to multi-view `p0` tie-break when a
    2-view split has no 3rd corroborator. With more than three views the largest agreeing group
    decides (`_largest_group`), since the closest pair may be the two that are wrong.

    `views` are rows of `origins` and `H_boards`, not camera numbers."""
    proj = []
    for k, c in enumerate(views):
        u = np.asarray(tip_uv[k], float) + np.asarray(origins[c], float)
        v = np.asarray(H_boards[c], float) @ np.array([u[0], u[1], 1.0])
        if abs(float(v[2])) < 1e-12:
            continue
        q = v[:2] / v[2]
        if np.isfinite(q).all():
            proj.append((int(c), q, float(conf[k])))
    strong = [(c, q, w) for c, q, w in proj if w >= min_conf]
    if not strong:
        return None
    if len(strong) == 1:
        return strong[0][1]

    s_pts = [q for _, q, _ in strong]
    max_s_dist = max(
        float(np.linalg.norm(s_pts[i] - s_pts[j]))
        for i in range(len(s_pts))
        for j in range(i + 1, len(s_pts))
    )
    if max_s_dist <= split_mm:
        return np.median(np.array(s_pts), axis=0)

    strong_cams = {c for c, _, _ in strong}
    pool = [(c, q, w) for c, q, w in proj if w >= soft_conf]
    if len(pool) > 3:
        return _largest_group(pool, strong_cams, p0 if p0_multiview else None, agree_mm)
    best_pair = None
    best_d = float("inf")
    for i in range(len(pool)):
        for j in range(i + 1, len(pool)):
            ci_, qi, wi = pool[i]
            cj_, qj, wj = pool[j]
            if (ci_ not in strong_cams) and (cj_ not in strong_cams):
                continue
            d = float(np.linalg.norm(qi - qj))
            if d <= _agree_limit_mm(qi, qj, agree_mm) and d < best_d:
                best_d = d
                best_pair = (pool[i], pool[j])

    if best_pair is not None:
        (ci_, qi, _), (cj_, qj, _) = best_pair
        if (ci_ in strong_cams) and (cj_ in strong_cams):
            return 0.5 * (qi + qj)
        return qi if ci_ in strong_cams else qj

    if p0 is not None and p0_multiview and len(strong) == 2:
        p0_arr = np.asarray(p0, float)
        d0 = float(np.linalg.norm(strong[0][1] - p0_arr))
        d1 = float(np.linalg.norm(strong[1][1] - p0_arr))
        if _start_decides(min(d0, d1), max(d0, d1)):
            return strong[0][1] if d0 <= d1 else strong[1][1]

    return np.median(np.array(s_pts), axis=0)


def _agree_limit_mm(qa: np.ndarray, qb: np.ndarray, agree_mm: float) -> float:
    """How far two views of one dart may lie apart: calibrations are looser toward the rim."""
    r_mid = 0.5 * (float(np.hypot(*qa)) + float(np.hypot(*qb)))
    return max(agree_mm, 0.095 * r_mid)


def _start_decides(d_near: float, d_far: float) -> bool:
    """The start point tells two answers apart: right beside one, clearly away from the other."""
    return d_near <= 12.0 and d_far >= max(18.0, 2.0 * d_near)


def _largest_group(pool: list, strong: set, p0, agree_mm: float) -> np.ndarray:
    """The point of the largest group of agreeing views (four or more that do not all agree).

    A group is one view and every view within the agreement limit of it, with at least one sure
    view. Most sure views first, then most views, then the tightest. Two groups of the same size
    that share no view (two cameras against two) are told apart by the start point `p0` where it
    is clearly on one side. Unsure views back a group but are not averaged in."""
    groups = []
    for i, (_, qi, _) in enumerate(pool):
        d = [float(np.linalg.norm(qi - q)) for _, q, _ in pool]
        rows = [j for j, (_, q, _) in enumerate(pool) if d[j] <= _agree_limit_mm(qi, q, agree_mm)]
        sure = [j for j in rows if pool[j][0] in strong]
        if len(rows) > 1 and sure:
            pt = np.median(np.array([pool[j][1] for j in sure]), axis=0)
            groups.append(((-len(sure), -len(rows), float(np.mean([d[j] for j in rows]))), set(rows), pt))
    if not groups:
        return np.median(np.array([q for c, q, _ in pool if c in strong]), axis=0)
    groups.sort(key=lambda g: g[0])
    best = groups[0]
    rival = next((g for g in groups[1:] if g[0][:2] == best[0][:2] and not (g[1] & best[1])), None)
    if rival is not None and p0 is not None:
        d_best, d_rival = (float(np.linalg.norm(g[2] - np.asarray(p0, float))) for g in (best, rival))
        if _start_decides(d_rival, d_best):
            return rival[2]
    return best[2]


class PerCamORT:
    """Torch-free ONNX Runtime wrapper for the per-camera tip detector."""

    def __init__(self, onnx_path: str, threads: int = 1):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = int(threads)
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.sess = ort.InferenceSession(onnx_path, opts, providers=["CPUExecutionProvider"])

    def predict(self, crops: np.ndarray) -> tuple:
        """crops (V, 11, 160, 160) -> (tip_uv (V, 2), shaft_dir (V, 2), conf (V))."""
        tip, shaft, conf, _ = self.sess.run(["tip_uv", "shaft_dir", "conf", "heatmap"], {"crop": crops})
        return tip, shaft, conf


_COARSE_K9 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))


class CoarseVoteFinder:
    """Torch-free ~8 ms multi-view board-plane diff voting start-point finder (TipNet v2 Stage 3).

    Precomputes a per-calibration (G x G) board-grid -> half-res camera-pixel LUT once, then at dart
    time samples dilated max-RGB |cur - prev| across all views and scores each board cell by
    `second + 0.8 * third + 0.1 * largest` of the views' values (only the tip on z=0 aligns across
    >=2 cameras). A view that is not there counts as 0; from four cameras on the weakest do not count,
    so a covered camera costs nothing and a score means the same on every board.
    Shared verbatim between offline benchmark (`model.eval_coarse_start`) and live `Step3Shadow`.
    """

    def __init__(self, H_boards: dict[int, np.ndarray], ud_specs: dict | None,
                 frame_hw: tuple[int, int] = (720, 1280), grid: int = 112, extent_mm: float = 220.0,
                 ds: int = 2):
        self.grid = int(grid)
        self.extent_mm = float(extent_mm)
        self.ds = int(ds)
        h, w = self.frame_hw = (int(frame_hw[0]), int(frame_hw[1]))
        self.cams = _cams_of(H_boards, None)
        rows = max(3, len(self.cams))
        hd, wd = h // ds, w // ds
        xs = np.linspace(-extent_mm, extent_mm, grid, dtype=np.float64)
        ys = np.linspace(extent_mm, -extent_mm, grid, dtype=np.float64)
        self.gx, self.gy = np.meshgrid(xs, ys)
        self.inside = (self.gx * self.gx + self.gy * self.gy) <= (extent_mm * extent_mm)

        self.u_idx = np.zeros((rows, grid, grid), np.int32)
        self.v_idx = np.zeros((rows, grid, grid), np.int32)
        self.valid = np.zeros((rows, grid, grid), bool)
        pts_flat = np.stack([self.gx.ravel(), self.gy.ravel()], axis=1)
        ones = np.ones((len(pts_flat), 1), np.float64)
        hom = np.hstack([pts_flat, ones])

        for i, c in enumerate(self.cams):
            if H_boards[c] is None:
                continue
            H = np.asarray(H_boards[c], np.float64).reshape(3, 3)
            spec = ud_specs.get(c) if ud_specs else None
            try:
                Hinv = np.linalg.inv(H)
            except np.linalg.LinAlgError:
                continue
            proj = hom @ Hinv.T
            w_ok = np.abs(proj[:, 2]) > 1e-9
            uv = np.full((len(pts_flat), 2), -1.0, np.float64)
            uv[w_ok] = proj[w_ok, :2] / proj[w_ok, 2:3]
            if spec is not None:
                map1, map2 = _maps_from_spec(spec)
                mh, mw = map1.shape[:2]
                uu = np.rint(uv[:, 0]).astype(np.int32)
                vv = np.rint(uv[:, 1]).astype(np.int32)
                in_m = (uu >= 0) & (uu < mw) & (vv >= 0) & (vv < mh)
                uv_raw = np.full_like(uv, -1.0)
                uv_raw[in_m, 0] = map1[vv[in_m], uu[in_m]]
                uv_raw[in_m, 1] = map2[vv[in_m], uu[in_m]]
                uv = uv_raw
            ui = np.rint(uv[:, 0] / ds).astype(np.int32).reshape(grid, grid)
            vi = np.rint(uv[:, 1] / ds).astype(np.int32).reshape(grid, grid)
            ok = (ui >= 0) & (ui < wd) & (vi >= 0) & (vi < hd) & self.inside
            self.valid[i] = ok
            self.u_idx[i] = np.clip(ui, 0, max(0, wd - 1))
            self.v_idx[i] = np.clip(vi, 0, max(0, hd - 1))

    def _peak_at(self, score: np.ndarray, iy: int, ix: int) -> np.ndarray:
        y0, y1 = max(0, iy - 1), min(self.grid, iy + 2)
        x0, x1 = max(0, ix - 1), min(self.grid, ix + 2)
        w = np.maximum(0.0, score[y0:y1, x0:x1])
        ws = float(w.sum())
        if ws > 1e-6:
            return np.array([
                float((w * self.gx[y0:y1, x0:x1]).sum() / ws),
                float((w * self.gy[y0:y1, x0:x1]).sum() / ws),
            ], dtype=np.float64)
        return np.array([float(self.gx[iy, ix]), float(self.gy[iy, ix])], dtype=np.float64)

    def score_map(self, cur_frames: dict[int, np.ndarray], prev_frames: dict[int, np.ndarray]) -> np.ndarray:
        ds = self.ds
        maps = np.zeros((len(self.valid), self.grid, self.grid), np.float32)
        for i, c in enumerate(self.cams):
            cur, prv = cur_frames.get(c), prev_frames.get(c)
            if cur is None or prv is None or cur.shape != prv.shape or not self.valid[i].any():
                continue
            if cur.shape[:2] != self.frame_hw:      # the lookup was built for another picture size
                continue
            dc = cv2.absdiff(cur[::ds, ::ds], prv[::ds, ::ds])
            dm = np.maximum(np.maximum(dc[:, :, 0], dc[:, :, 1]), dc[:, :, 2])
            dm = cv2.dilate(dm, _COARSE_K9)
            vals = dm[self.v_idx[i], self.u_idx[i]].astype(np.float32)
            ok = self.valid[i]
            v_ok = vals[ok]
            if v_ok.size == 0:
                continue
            med = float(np.median(v_ok))
            mad = float(np.median(np.abs(v_ok - med)))
            thr = max(8.0, med + 3.0 * max(mad, 1.0))
            clean = np.maximum(0.0, vals - thr)
            clean[~ok] = 0.0
            maps[i] = np.minimum(clean, 40.0)
        maps.sort(axis=0)
        score = maps[-2] + 0.8 * maps[-3] + 0.1 * maps[-1]
        return cv2.GaussianBlur(score, (3, 3), 0.8)

    def locate_topk(self, cur_frames: dict[int, np.ndarray], prev_frames: dict[int, np.ndarray],
                    k: int = 2, sep_mm: float = 45.0, min_score: float = 2.0) -> list[tuple[np.ndarray, float]]:
        """Return up to k well-separated ((x_mm, y_mm), peak_score) candidates."""
        score = self.score_map(cur_frames, prev_frames)
        work = score.copy()
        out = []
        sep2 = sep_mm * sep_mm
        for _ in range(k):
            idx = int(np.argmax(work))
            peak = float(work.ravel()[idx])
            if peak < min_score:
                break
            iy, ix = divmod(idx, self.grid)
            pt = self._peak_at(score, iy, ix)
            out.append((pt, peak))
            if len(out) < k:
                d2 = (self.gx - pt[0]) ** 2 + (self.gy - pt[1]) ** 2
                work[d2 < sep2] = 0.0
        return out

    def locate(self, cur_frames: dict[int, np.ndarray], prev_frames: dict[int, np.ndarray],
               min_score: float = 2.0) -> tuple[np.ndarray | None, float]:
        """Return ((x_mm, y_mm) or None, peak_score)."""
        cands = self.locate_topk(cur_frames, prev_frames, k=1, min_score=min_score)
        return cands[0] if cands else (None, 0.0)


_PER_VIEW = ("img", "cand_masks", "cam_meta")


def fit_views(inputs: dict[str, np.ndarray], n: int, clarity: Iterable[float] | None = None) -> dict[str, np.ndarray]:
    """The refiner inputs with exactly `n` views, the number the installed model was trained on.

    Fewer: the missing places stay empty, which is what a board of `n` cameras feeds when one of them
    has no picture. More: the `n` clearest usable views, in camera order. `clarity` is one number per
    view (the per-camera model's certainty); without it the first views count as the clearest."""
    v = int(inputs["img"].shape[0])
    if v == n:
        return inputs
    if v < n:
        return {**inputs, **{k: np.concatenate([inputs[k], np.zeros((n - v, *inputs[k].shape[1:]), inputs[k].dtype)])
                             for k in _PER_VIEW}}
    clear = [0.0] * v if clarity is None else [float(c) for c in clarity]
    usable = inputs["cam_meta"][:, 0] > 0.5
    keep = sorted(sorted(range(v), key=lambda i: (not usable[i], -clear[i], i))[:n])
    return {**inputs, **{k: inputs[k][keep] for k in _PER_VIEW}}


class WireRefinerORT:
    """Torch-free ONNX Runtime wrapper for Pi 5 and offline field_replay serving."""

    def __init__(self, onnx_path: str, threads: int = 4):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = int(threads)
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.sess = ort.InferenceSession(onnx_path, opts, providers=["CPUExecutionProvider"])
        views = next(i.shape[1] for i in self.sess.get_inputs() if i.name == "img")
        self.n_views = views if isinstance(views, int) else None       # None: takes any number

    def predict(self, inputs: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
        if self.n_views is not None:
            inputs = fit_views(inputs, self.n_views)
        feed = {
            "img": inputs["img"][None],
            "cand_masks": inputs["cand_masks"][None],
            "cand_feat": inputs["cand_feat"][None],
            "throw_feat": inputs["throw_feat"][None],
            "cam_meta": inputs["cam_meta"][None],
        }
        logits, vis_logits, view_w = self.sess.run(["logits", "vis_logits", "view_w"], feed)
        if not (isinstance(logits, np.ndarray) and isinstance(vis_logits, np.ndarray)
                and isinstance(view_w, np.ndarray)):
            raise TypeError("wire refiner expected dense ndarray outputs")
        logits = logits[0]
        vis_logits = vis_logits[0]
        ex = np.exp(logits - logits.max())
        probs = ex / np.maximum(ex.sum(), 1e-9)
        return {
            "logits": logits,
            "probs": probs,
            "vis_logits": vis_logits,
            "view_w": view_w[0],
        }
