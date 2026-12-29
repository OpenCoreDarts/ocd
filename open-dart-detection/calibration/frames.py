"""Shared calibration frame helpers for provenance-aware training.

- composed(cal, cam) -> Hc: mirrors the exact logic of the old load_homographies
  (OFF fallback unless source=="confirmed").
- calibration_id(cal_dir, cams): content-addressed first-16-hex sha256 of the board's camN/calibration.json
  bytes in camera order. Used for RigCalibration PK and per-throw stamping.
- relative_rotation_deg(calA, calB, cam): effective board rotation delta (deg) via sampled points
  mapped through each H and their angles around board centre. Never reads angle off matrix directly.
- apply_rotation, OFF, rot, rot_mm: shared here so training and orientation use one copy
  (no behavior change).

This enables per-rig, per-throw calibration provenance so training warps each throw with the
calibration that was live on *that* rig at capture time.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from typing import Any

import numpy as np


# Fallback orientation offsets (T20 anchor) for calibrations with no confirmed orientation.
# A confirmed one (source=="confirmed") overrides. Shared here so every reader uses one table.
OFF = {0: 3, 1: 11, 2: 12}

# Content id of the bundled calibration frame. build_cache refuses a mismatch so an
# unstamped sample is never warped with a different frame than the one it was labelled on.
LEGACY_EXPECTED_ID = "65c344bd8baefc0b"
# The same id under the name callers use. It is a real calibration: throws can be stamped with it,
# so an id equal to this one does not mean that a throw carries no stamp.
ANCHOR_CAL_ID = LEGACY_EXPECTED_ID

# The cameras of a board that names none. Which cameras a board has is its configuration, never what
# lies on disk: a folder left over from a camera that is gone must not change the board's identity.
DEFAULT_CAMS = (0, 1, 2)


def _load_json(path: str | os.PathLike) -> dict[str, Any]:
    with open(path) as f:
        return json.load(f)


def rot(t: float) -> np.ndarray:
    """Rotation matrix for radians (board space)."""
    c, s = math.cos(t), math.sin(t)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]])


def rot_mm(deg: float) -> np.ndarray:
    """3x3 rotation of board-mm homogeneous points by `deg` counter-clockwise."""
    return rot(math.radians(deg))


def rotate_points(xy, deg) -> np.ndarray:
    """Rotate (N,2) points counter-clockwise by `deg` (scalar or one angle per row) — the
    rig-frame -> board-mm transform. Distances are rotation-invariant but score_at() is NOT, so
    anything that scores a rig-frame prediction must rotate it back first; training, evaluation,
    reports and the benches all do it through this one function (scripts kept forgetting)."""
    a = np.radians(np.asarray(deg, np.float64))
    c, s = np.cos(a), np.sin(a)
    x, y = np.asarray(xy, np.float64).T
    return np.stack([c * x - s * y, s * x + c * y], axis=1)


def apply_rotation(H: np.ndarray, k: int) -> np.ndarray:
    """Compose an 18*k degree rotation in board space onto a pixel->mm homography."""
    return rot_mm(18.0 * k) @ H


def _cal_dict(cal: str | os.PathLike | dict, cam: int) -> dict[str, Any]:
    """`cal` may be a directory containing cam{cam}/calibration.json, or the per-cam dict itself."""
    if isinstance(cal, dict):
        return cal
    return _load_json(os.path.join(str(cal), f"cam{cam}/calibration.json"))


def raw_homography(cal: str | os.PathLike | dict, cam: int) -> np.ndarray:
    """The solved pixel->board-mm homography as stored, WITHOUT the orientation rotation.
    This is the pure geometry (where the camera physically sits); the 18°·k sector rotation on
    top of it is a labelling choice (see composed())."""
    return np.array(_cal_dict(cal, cam)["homography"], float).reshape(3, 3)


def pixel_space(cal: str | os.PathLike | dict, cam: int) -> str:
    """``\"raw\"`` (legacy / zero-dist) or ``\"undistorted\"`` (H expects undistorted pixels)."""
    return str(_cal_dict(cal, cam).get("pixel_space") or "raw")


def undistort_spec(cal: str | os.PathLike | dict, cam: int) -> dict | None:
    """Undistort spec stamped on calibration.json, or None if H is in raw pixels."""
    d = _cal_dict(cal, cam)
    if (d.get("pixel_space") or "raw") != "undistorted":
        return None
    return d.get("undistort")


def map_pixel_to_board(cal: str | os.PathLike | dict, cam: int, px: float, py: float,
                       *, composed_H: bool = True):
    """Raw camera pixel → board-mm. Undistorts first when the cal was solved that way."""
    from calibration.undistort import map_pixel_to_board as _map
    H = composed(cal, cam) if composed_H else raw_homography(cal, cam)
    return _map(H, px, py, undistort_spec(cal, cam))


def unconfirmed_k(cam: int) -> int:
    """The orientation of a camera nobody confirmed yet. The table knows the first three; any other
    camera reads as not turned, and the board asks for the confirmation either way."""
    return OFF.get(cam, 0)


def composed(cal: str | os.PathLike | dict, cam: int) -> np.ndarray:
    """Return the composed homography for `cam` exactly as the old load_homographies did:
    raw homography @ rot(18*k) where k comes from orientation if source=="confirmed", else unconfirmed_k(cam).
    `cal` may be a directory path containing cam{cam}/calibration.json or the per-cam dict itself.
    """
    cdict = _cal_dict(cal, cam)
    raw = np.array(cdict["homography"], float).reshape(3, 3)
    ori = cdict.get("orientation") or {}
    k = unconfirmed_k(cam)
    if ori.get("source") == "confirmed" and ori.get("k") is not None:
        k = int(ori["k"])
    return rot(math.radians(18 * k)) @ raw


def camera_azimuth_deg(cal: str | os.PathLike | dict, cam: int) -> float:
    """Where this camera sits around the board, in board degrees (0° = +x, 90° = board top).

    No intrinsics needed: H maps pixel->board mm, so G = H^-1 maps board->pixel and its third row
    gives the projective depth w = g31·x + g32·y + g33 across the board plane. w grows with distance
    from the camera, so the gradient (g31, g32) points AWAY from it — the camera is at
    atan2(-g32, -g31). Example readings: 130.7° / 358.1° / 226.5° (cam0/1/2), i.e. the expected
    ~120° triangle.
    """
    G = np.linalg.inv(composed(cal, cam))
    return float(np.degrees(np.arctan2(-G[2, 1], -G[2, 0]))) % 360.0


def canonical_camera_order(cal: str | os.PathLike | dict, cams=DEFAULT_CAMS) -> tuple[int, ...]:
    """The order the model's camera channels must be stacked in — by AZIMUTH, not by USB index.

    Channel k is currently physical camera k, which comes from /dev/video enumeration order. That is
    arbitrary: permuting the cameras costs the model 18.6 points of exact score (measured), so two
    identical rigs whose USB order differs would silently lose that much — and another board with a
    rotated camera layout maps entirely different viewpoints onto the same channels, so its data
    would fight the reference instead of reinforcing it.

    Sorting counter-clockwise by azimuth fixes the HANDEDNESS and the relative spacing, which is what
    the model actually keys on. It deliberately does NOT try to fix the starting camera (a rule like
    "start nearest the board top" ties when two cameras are equidistant from it — e.g. a rig with
    cameras at 270°/30°/150°). The remaining freedom is a cyclic shift, which training makes the
    model invariant to (permutation augmentation), and the absolute rotation is already washed out by
    the rotation augmentation.

    Superseded by rig_frame() — see its docstring for why forcing that invariance costs ~7 points of
    exact score, and how anchoring the cyclic start geometrically avoids paying it. Kept for the
    published `azimuth_ccw_v1` models, which must keep loading exactly as they were trained.
    """
    return tuple(sorted(cams, key=lambda c: camera_azimuth_deg(cal, c)))


def rig_frame(cal: str | os.PathLike | dict, cams=DEFAULT_CAMS) -> tuple[tuple[int, ...], float]:
    """The portable rig frame: (channel order, φ) — how to make ANY rig's cameras look like the reference frame.

    Returns the physical camera per model channel, and the board-degrees rotation φ that carries the
    board frame onto the RIG frame (rig = R(-φ) · board). Feed both to rig_homographies().

    Why not just make the model invariant (--cam-perm-aug)? Because invariance is paid for in
    accuracy: forcing it cost 7 points of exact score (80.6% -> 73.6%) on the measured set, since the model
    can no longer use "channel 1's camera sits 96° counter-clockwise of channel 0's" as a prior. The
    cyclic start is not actually unknown, though — it is COMPUTABLE from the calibration. So compute
    it instead of training it away:

      1. sort the cameras counter-clockwise by azimuth (handedness + spacing, as before);
      2. start the cycle at the camera that OPENS THE SMALLEST ANGULAR GAP. Rotation-invariant (it
         depends only on the gaps between cameras, never on where the board's 20 happens to be), so
         two rigs with the same camera layout agree even if one ring is bolted up rotated;
      3. rotate the whole board frame by -φ, φ = azimuth(channel 0), so channel 0's camera always
         sits at rig-azimuth 0°. Labels rotate with it; predictions rotate back (model.infer).

    A PERFECTLY symmetric ring (120°/120°/120° — another board) makes rule 2 a tie, and that is
    harmless rather than a bug: every cyclic start of a symmetric ring lands on the SAME rig-frame
    azimuths (0°/120°/240°) after step 3, so whichever camera wins the tie, the model sees the same
    geometry. The rule only has to be decisive when the ring is lopsided — as the reference ring is (gaps
    95.8°/131.6°/132.6°, so the smallest gap wins by a 36° margin: stable).

    What this does NOT fix: a genuinely different camera SPACING or elevation. Those are real
    geometric differences between rigs, not conventions, and only data can bridge them.
    """
    order = tuple(sorted(cams, key=lambda c: camera_azimuth_deg(cal, c)))   # CCW
    az = [camera_azimuth_deg(cal, c) for c in order]
    n = len(order)
    gaps = [(az[(i + 1) % n] - az[i]) % 360.0 for i in range(n)]            # gap OPENED by camera i
    start = int(np.argmin(gaps))
    order = tuple(order[(start + i) % n] for i in range(n))
    return order, camera_azimuth_deg(cal, order[0])


def rig_homographies(cal: str | os.PathLike | dict, cams=DEFAULT_CAMS):
    """(Hc, order, φ) with each pixel->board homography pre-rotated into the RIG frame.

    Hc[n] = R(-φ) · composed(cal, n), so every downstream consumer (warp, coverage masks, shaft
    lines) lands in the rig frame with no further change — the rotation rides inside the homography.
    Only the LABEL has to be rotated (board -> rig) at training time, and the prediction rotated back
    (rig -> board) at inference: model.infer.to_rig_mm / to_board_mm.
    """
    order, phi = rig_frame(cal, cams)
    R = rot_mm(-phi)
    return {n: R @ composed(cal, n) for n in cams}, order, phi


def has_calibration(cal_dir: str | os.PathLike, cams=DEFAULT_CAMS) -> bool:
    """Every camera in `cams` has a calibration.json under `cal_dir`. No cameras: no calibration."""
    return bool(cams) and all(
        os.path.isfile(os.path.join(str(cal_dir), f"cam{n}/calibration.json")) for n in cams)


def calibration_id(cal_dir: str | os.PathLike, cams=DEFAULT_CAMS) -> str:
    """First 16 hex chars of sha256 over the raw bytes of every camera's camN/calibration.json, in
    camera order. Content-addressed and idempotent; used as PK for RigCalibration and stamped on
    every throw. A camera without its file raises: an id over the others would name a geometry the
    board does not score with.
    """
    cal_dir = str(cal_dir)
    if not cams:
        raise ValueError("calibration_id: no cameras")
    parts: list[bytes] = []
    for n in sorted(cams):
        p = os.path.join(cal_dir, f"cam{n}/calibration.json")
        with open(p, "rb") as f:
            parts.append(f.read())
    return hashlib.sha256(b"".join(parts)).hexdigest()[:16]


def frame_delta_deg(Ha: np.ndarray, Hb: np.ndarray) -> float:
    """Board-angle difference (deg) between two pixel->board homographies: map identical camera
    points through each and compare their angles about the board centre. Median over samples;
    result normalized to [-180, +180]. Never reads an angle off the perspective matrix."""
    # Sample a cross around nominal image center (1280x720 cams). Direction vectors in board
    # space reveal the relative rotation of the board frame.
    cx, cy = 640.0, 360.0
    deltas = [(0, 0), (0, -80), (80, 0), (0, 80), (-80, 0)]
    pts_cam = [(cx + dx, cy + dy) for dx, dy in deltas]

    # Use identical input points for both Hs; compute per-point delta.
    # Avoids independent filtering + zip misalignment on degenerate/near-centre points.
    deltas_deg: list[float] = []
    for px, py in pts_cam:
        ba = Ha @ np.array([px, py, 1.0], dtype=float)
        bb = Hb @ np.array([px, py, 1.0], dtype=float)
        if ba[2] == 0 or bb[2] == 0:
            continue
        va = ba[:2] / ba[2]
        vb = bb[:2] / bb[2]
        if np.hypot(*va) < 1e-6 or np.hypot(*vb) < 1e-6:
            continue
        aa = float(np.degrees(np.arctan2(va[1], va[0])))
        ab = float(np.degrees(np.arctan2(vb[1], vb[0])))
        d = aa - ab
        d = ((d + 180.0) % 360.0) - 180.0
        deltas_deg.append(d)
    if not deltas_deg:
        return 0.0
    return float(np.median(deltas_deg))


def relative_rotation_deg(calA: str | os.PathLike | dict, calB: str | os.PathLike | dict, cam: int) -> float:
    """Effective relative board rotation (deg) between two calibrations' COMPOSED frames — i.e.
    including the 18°·k orientation. This is what training/warping actually uses, and the exact
    measurement that caught the −9.3° cam1 divergence, so it is what the retrain gate compares.

    For a pure k difference of +1, expect ~+18°. Identity cals -> 0.0.
    NOT the right metric for "did a camera move?" — a fresh solve's auto-detected k differs from a
    human-confirmed one, which shows up here as a spurious 18°·n. Use drift_deg() for that.
    """
    return frame_delta_deg(composed(calA, cam), composed(calB, cam))


def drift_deg(calA: str | os.PathLike | dict, calB: str | os.PathLike | dict, cam: int) -> float:
    """GEOMETRIC drift (deg) between two calibrations for one camera: "has the camera moved?"

    Compares the RAW homographies (pure geometry) and folds the result into the ±9° sector
    residual. Rationale: orientation (18°·k) is a discrete labelling that does not drift — it
    changes only when the board is rotated, and it is human-confirmed precisely because the
    auto-detector is unreliable. A freshly solved calibration therefore carries an arbitrary
    sector offset vs the live one, and comparing composed frames would report a bogus 18°/36°
    "drift" on a perfectly healthy rig (observed on the real rig: +18.00°, −35.98°, +0.06°).
    A camera that physically moves changes the geometry CONTINUOUSLY — that is what this catches.

    Returns a signed residual in [-9, +9]. Note a real move of ≥9° aliases into a neighbouring
    sector; such a move also wrecks the reprojection error, which the caller checks separately.
    """
    d = frame_delta_deg(raw_homography(calA, cam), raw_homography(calB, cam))
    return ((d + 9.0) % 18.0) - 9.0


def assert_legacy_calibration_pin(cal_dir: str | os.PathLike) -> None:
    """Hard-fail if `cal_dir` 's calibration_id differs from the pinned LEGACY_EXPECTED_ID.
    Used by model.data in build/retrain paths (runtime, not import) and by retrain gate
    to protect the frame used for all pre-provenance samples. Mismatch aborts rather than
    silently training on a different warp.
    """
    got = calibration_id(cal_dir)
    if got != LEGACY_EXPECTED_ID:
        raise RuntimeError(
            f"legacy calibration pin mismatch for {cal_dir}: got id={got} != {LEGACY_EXPECTED_ID}. "
            "data/calibration/ must not be mutated."
        )


# Re-export for modules that did "from calibration.orientation import apply_rotation"
# (kept for no behavior change; the impl now lives here).
__all__ = [
    "OFF",
    "DEFAULT_CAMS",
    "LEGACY_EXPECTED_ID",
    "ANCHOR_CAL_ID",
    "composed",
    "raw_homography",
    "pixel_space",
    "undistort_spec",
    "map_pixel_to_board",
    "calibration_id",
    "has_calibration",
    "unconfirmed_k",
    "relative_rotation_deg",
    "drift_deg",
    "assert_legacy_calibration_pin",
    "apply_rotation",
    "rot",
    "rot_mm",
]


if __name__ == "__main__":
    # Smoke / diagnostic:  python -m calibration.frames [other_cal_dir]
    # 1. legacy pin check on data/calibration (exit 1 on mismatch)
    # 2. identity + pure-k 18° gauge sanity for relative_rotation_deg
    # 3. with an argument: per-cam frame delta other_cal_dir vs dev — the exact
    #    measurement that caught the −9.3° cam1 divergence.
    import sys

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    dev = os.path.join(root, "data", "calibration")
    cid = calibration_id(dev)
    ok = cid == LEGACY_EXPECTED_ID
    print("dev cal id: %s (pin %s)" % (cid, "MATCH" if ok else "MISMATCH — expected " + LEGACY_EXPECTED_ID))
    for cam in (0, 1, 2):
        d = relative_rotation_deg(dev, dev, cam)
        assert abs(d) < 1e-6, "identity cam%d delta %.3f" % (cam, d)
    base = {"homography": [1, 0, 0, 0, 1, 0, 0, 0, 1.0],
            "orientation": {"k": 0, "source": "confirmed", "resolved": True}}
    plus1 = {**base, "orientation": {"k": 1, "source": "confirmed", "resolved": True}}
    g = relative_rotation_deg(plus1, base, 0)
    assert abs(g - 18.0) < 1e-6, "pure-k gauge expected +18°, got %.3f" % g
    print("identity=0° and +18° k-gauge OK")
    if len(sys.argv) > 1:
        other = sys.argv[1]
        for cam in (0, 1, 2):
            print("cam%d: %s vs dev = %+.2f°" % (cam, other, relative_rotation_deg(other, dev, cam)))
    if not ok:
        sys.exit(1)
