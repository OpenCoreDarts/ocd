"""Joint 3-camera intrinsics + rig extrinsics via OpenCV 5 `cv2.calibrateMultiview`.

STATUS: STUB / parallel path. Not wired into the pipeline.

What this is
------------
An *optional* replacement for the per-camera `calibrate_intrinsics.py`
(`cv2.calibrateCamera` ×3) front-end. It calibrates all cameras jointly in one
`cv2.calibrateMultiview` call, which:
  * shares the calibration target across cameras → globally consistent rig,
    expected to pull in the cam1 reproj outlier (15 mm vs ~8 mm for cam0/cam2);
  * supports partial observation (a camera need not see the board every frame);
  * emits per-camera intrinsics in the SAME `cam{N}.json` schema as
    `calibrate_intrinsics.py` (drop-in for `intrinsics.load_for_camera`), plus a
    `rig_extrinsics.json` with cam-to-cam poses.

What this is NOT
----------------
  * It does NOT replace board-frame anchoring or the T20 sector disambiguation
    (`extrinsics.py`) — OpenCV's extrinsics are **relative to camera 0**, not the
    dartboard. You still run the T20 solve, then compose it through the rig.
  * It does NOT replace tip/line detection or the triangulation scorer.
  * It does NOT remove the need for a real calibration capture. Same blocker.

️ Two things to know before relying on this
--------------------------------------------
1. **REQUIRES OpenCV 5.x** (`cv2.calibrateMultiview`). Our env is 4.13 → the call
   is guarded and will raise a clear error. Calibration is OFFLINE: build/run
   OpenCV 5 on a desktop only; the Pi runtime never needs it (it just consumes
   the JSON this writes).
2. **REQUIRES SYNCHRONIZED capture.** The existing `capture_pi.py` captures each
   camera independently (board moved separately) — that data is useless here.
   `calibrateMultiview` needs the *same board pose* seen by ≥2 cameras at the
   *same instant* (one frame from all three cameras per trigger). Expected input layout below.

Input layout (synchronized frame sets)
--------------------------------------
    <frames_dir>/
        set_0000/  cam0.png  cam1.png  cam2.png      # one capture instant
        set_0001/  cam0.png            cam2.png      # cam1 missed → partial OK
        set_0002/  cam0.png  cam1.png  cam2.png
        ...
Each sub-directory is one synchronized instant; `cam{N}.<ext>` is that camera's
view. A missing file means that camera did not observe the board in that set
(handled as partial observation: invalid image points + detectionMask = 0).

Usage
-----
    python3 -m calibration.multiview_calibration \\
        --frames /tmp/calib/synced --cameras 3 --pattern 9x6 --square-mm 25.0

️ The exact Python binding of `cv2.calibrateMultiview` (argument names, in/out
handling, return tuple) could not be verified against a real 5.x build from this
environment. The call is isolated in `_run_calibrate_multiview()` — verify it
with `help(cv2.calibrateMultiview)` on the actual OpenCV 5 install and adjust.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

# Mirror the detection settings used by calibrate_intrinsics.py for parity.
_FIND_FLAGS = (
    cv2.CALIB_CB_ADAPTIVE_THRESH
    | cv2.CALIB_CB_NORMALIZE_IMAGE
    | cv2.CALIB_CB_FAST_CHECK
)
_SUBPIX_CRITERIA = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_MAX_ITER, 30, 0.001)
_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp"}

# Minimum synchronized sets in which a camera must see the board (intrinsics),
# and minimum sets with ≥2 cameras seeing it simultaneously (extrinsics).
_MIN_FRAMES_PER_CAM = 10
_MIN_OVERLAP_SETS = 8


# Data preparation (works on OpenCV 4.x — testable now)

def _build_objpoints(cols: int, rows: int, square_mm: float) -> np.ndarray:
    """Metric object points for a (cols × rows) inner-corner grid, Z=0.

    Unlike intrinsic-only calibration (where scale is arbitrary), the rig
    *translation* scale comes from these points — so they must be in real
    millimetres for `Ts` to be metric.
    """
    pts = np.zeros((cols * rows, 3), dtype=np.float32)
    pts[:, :2] = np.mgrid[0:cols, 0:rows].T.reshape(-1, 2)
    pts[:, :2] *= float(square_mm)
    return pts


def _detect_corners(gray: np.ndarray, cols: int, rows: int):
    """Return sub-pixel (N,2) float32 corners, or None if the board isn't found."""
    found, corners = cv2.findChessboardCorners(gray, (cols, rows), flags=_FIND_FLAGS)
    if not found:
        return None
    corners = cv2.cornerSubPix(gray, corners, (11, 11), (-1, -1), _SUBPIX_CRITERIA)
    return corners.reshape(-1, 2).astype(np.float32)


def _cam_file(set_dir: Path, cam: int) -> Path | None:
    """Find `cam{cam}.<ext>` inside a synchronized-set directory, if present."""
    for ext in _IMG_EXTS:
        p = set_dir / f"cam{cam}{ext}"
        if p.exists():
            return p
    return None


def build_observations(
    frames_dir: Path,
    n_cameras: int,
    pattern: tuple[int, int],
    square_mm: float,
):
    """Detect corners across all synchronized sets and assemble multiview arrays.

    Returns
    -------
    obj_points: list[np.ndarray]  length NUM_FRAMES, each (POINTS,3) float32
    image_points: list[list[np.ndarray]]  [cam][frame] -> (POINTS,2) float32
                     (invalid points = (-1,-1) where the camera didn't see it)
    image_sizes: list[(w, h)]  per camera
    detection_mask: np.ndarray (NUM_CAMERAS, NUM_FRAMES) uint8
    n_points: int  corners per board (cols*rows)
    """
    cols, rows = pattern
    n_points = cols * rows
    template = _build_objpoints(cols, rows, square_mm)
    invalid = np.full((n_points, 2), -1.0, dtype=np.float32)

    set_dirs = sorted(d for d in frames_dir.iterdir() if d.is_dir())
    if not set_dirs:
        raise FileNotFoundError(
            f"No synchronized-set sub-directories in {frames_dir}. "
            "Expected <frames_dir>/set_XXXX/cam{N}.png (see module docstring)."
        )

    obj_points: list[np.ndarray] = []
    image_points: list[list[np.ndarray]] = [[] for _ in range(n_cameras)]
    image_sizes: list[tuple[int, int] | None] = [None] * n_cameras
    detection_mask = np.zeros((n_cameras, len(set_dirs)), dtype=np.uint8)

    print(f"Scanning {len(set_dirs)} synchronized set(s) ...", flush=True)
    for j, set_dir in enumerate(set_dirs):
        obj_points.append(template)
        seen = 0
        for cam in range(n_cameras):
            corners = None
            path = _cam_file(set_dir, cam)
            if path is not None:
                img = cv2.imread(str(path))
                if img is not None:
                    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
                    if image_sizes[cam] is None:
                        h, w = gray.shape
                        image_sizes[cam] = (w, h)
                    corners = _detect_corners(gray, cols, rows)

            if corners is not None:
                image_points[cam].append(corners)
                detection_mask[cam, j] = 1
                seen += 1
            else:
                image_points[cam].append(invalid.copy())
        print(f"  {set_dir.name}: {seen}/{n_cameras} cameras saw the board", flush=True)

    # Validate coverage.
    per_cam = detection_mask.sum(axis=1)
    overlap = int((detection_mask.sum(axis=0) >= 2).sum())
    resolved_sizes: list[tuple[int, int]] = []
    for cam in range(n_cameras):
        size = image_sizes[cam]
        if size is None:
            raise RuntimeError(f"cam{cam}: no readable images in any set.")
        resolved_sizes.append(size)
        if per_cam[cam] < _MIN_FRAMES_PER_CAM:
            print(
                f"  WARNING cam{cam}: only {per_cam[cam]} detections "
                f"(want ≥ {_MIN_FRAMES_PER_CAM} for stable intrinsics).",
                flush=True,
            )
    if overlap < _MIN_OVERLAP_SETS:
        print(
            f"  WARNING: only {overlap} sets have ≥2 cameras seeing the board "
            f"(want ≥ {_MIN_OVERLAP_SETS} for stable extrinsics).",
            flush=True,
        )

    return obj_points, image_points, resolved_sizes, detection_mask, n_points


# The OpenCV 5 call (guarded — requires cv2.calibrateMultiview)

def _run_calibrate_multiview(obj_points, image_points, image_sizes, detection_mask):
    """Invoke cv2.calibrateMultiview.

    The Python binding requires Ks, distortions, Rs and Ts as in/out arrays and
    returns them in the result tuple. Large millimetre pattern coordinates are
    rejected as collinear, so the solve runs in a scaled frame and Ts is restored
    to the input units afterwards.
    """
    if not hasattr(cv2, "calibrateMultiview"):
        raise RuntimeError(
            f"cv2.calibrateMultiview is unavailable (OpenCV {cv2.__version__}). "
            "It requires OpenCV 5.x. Calibration is offline — build/run OpenCV 5 "
            "on another machine; the Pi runtime does not need it."
        )

    n_cameras = len(image_points)
    # All cameras pinhole (3× identical OV9732). The 5.x header notes the current
    # implementation does NOT support mixing pinhole/fisheye in one call.
    models = np.full(n_cameras, cv2.CALIB_MODEL_PINHOLE, dtype=np.uint8)

    obj = [np.asarray(o, dtype=np.float32) for o in obj_points]
    img = [[np.asarray(f, dtype=np.float32) for f in cam] for cam in image_points]
    sizes = [tuple(s) for s in image_sizes]
    mask = np.asarray(detection_mask, dtype=np.uint8)

    max_coord = max((float(np.max(np.abs(o))) for o in obj), default=0.0)
    scale = max_coord / 8.0 if max_coord > 8.0 else 1.0
    if scale != 1.0:
        obj = [o / np.float32(scale) for o in obj]

    rms, Ks, distortions, Rs, Ts = cv2.calibrateMultiview(
        obj, img, sizes, mask, models, [], [], [], []
    )
    if scale != 1.0:
        Ts = [np.asarray(t, dtype=np.float64) * scale for t in Ts]
    return float(rms), Ks, distortions, Rs, Ts


def _as_rotation_matrix(R) -> np.ndarray:
    """calibrateMultiview returns a Rodrigues vector; older notes assumed a 3×3."""
    arr = np.asarray(R, dtype=np.float64)
    if arr.size == 9:
        return arr.reshape(3, 3)
    if arr.size == 3:
        mat, _ = cv2.Rodrigues(arr.reshape(3, 1))
        return mat
    raise ValueError("rotation must be a 3×3 matrix or a Rodrigues vector")


# Output (matches existing schemas)

def _write_outputs(out_dir: Path, n_cameras, pattern, image_sizes,
                   detection_mask, rms, Ks, distortions, Rs, Ts) -> None:
    """Write per-camera cam{N}.json (intrinsics schema) + rig_extrinsics.json."""
    cols, rows = pattern
    out_dir.mkdir(parents=True, exist_ok=True)
    per_cam = detection_mask.sum(axis=1)

    for cam in range(n_cameras):
        K = np.asarray(Ks[cam], dtype=np.float64)
        dist = np.asarray(distortions[cam], dtype=np.float64).flatten()
        w, h = image_sizes[cam]
        result = {  # identical schema to calibrate_intrinsics.py
            "intrinsic_matrix": K.tolist(),
            "distortion_coef": dist.tolist(),
            "rms_reproj_px": float(rms),  # joint RMS (per-cam not separated here)
            "image_size": [int(w), int(h)],
            "n_frames": int(per_cam[cam]),
            "pattern": f"{cols}x{rows}",
            "source": "calibrateMultiview",  # provenance marker (extra key, ignored by loader)
        }
        path = out_dir / f"cam{cam}.json"
        path.write_text(json.dumps(result, indent=2))
        print(f"  wrote {path}", flush=True)

    rig = {
        "frame": "camera0",  # Rs[0]=I, Ts[0]=0 — poses are RELATIVE TO CAM 0
        "overall_rms_px": float(rms),
        "cameras": [
            {
                "camera": cam,
                "R": _as_rotation_matrix(Rs[cam]).tolist(),
                "t": np.asarray(Ts[cam], dtype=np.float64).reshape(3).tolist(),
            }
            for cam in range(n_cameras)
        ],
        "note": (
            "Extrinsics are camera-0-relative, NOT board-relative. To get the "
            "dartboard frame, run extrinsics.py's T20 solve on one camera and "
            "compose through these cam-to-cam poses."
        ),
    }
    rig_path = out_dir / "rig_extrinsics.json"
    rig_path.write_text(json.dumps(rig, indent=2))
    print(f"  wrote {rig_path}", flush=True)


def calibrate_multiview(
    frames_dir: Path,
    n_cameras: int,
    pattern: tuple[int, int],
    square_mm: float,
    out_dir: Path,
) -> dict:
    """End-to-end: detect → calibrateMultiview → write JSON. Returns a summary."""
    obj, imgp, sizes, mask, n_pts = build_observations(
        frames_dir, n_cameras, pattern, square_mm
    )
    print("Running cv2.calibrateMultiview ...", flush=True)
    rms, Ks, distortions, Rs, Ts = _run_calibrate_multiview(obj, imgp, sizes, mask)
    print(f"  overall RMS = {rms:.4f} px", flush=True)
    _write_outputs(out_dir, n_cameras, pattern, sizes, mask, rms, Ks, distortions, Rs, Ts)
    return {"overall_rms_px": rms, "n_cameras": n_cameras, "n_sets": mask.shape[1]}


# CLI

def _parse_pattern(s: str) -> tuple[int, int]:
    parts = s.split("x")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError("Pattern must be CxR e.g. 9x6")
    return int(parts[0]), int(parts[1])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Joint multi-camera calibration (OpenCV 5 calibrateMultiview).",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--frames", required=True,
                        help="Dir of synchronized sets: <frames>/set_XXXX/cam{N}.png")
    parser.add_argument("--cameras", type=int, default=3, help="Number of cameras.")
    parser.add_argument("--pattern", default="9x6", help="Inner-corner grid CxR.")
    parser.add_argument("--square-mm", type=float, required=True,
                        help="Checkerboard square size in mm (sets metric rig scale).")
    parser.add_argument("--out-dir", default=None,
                        help="Output dir (default: calibration/intrinsics/).")
    args = parser.parse_args(argv)

    out_dir = (
        Path(args.out_dir) if args.out_dir is not None
        else Path(__file__).resolve().parent / "intrinsics"
    )
    calibrate_multiview(
        Path(args.frames), args.cameras, _parse_pattern(args.pattern),
        args.square_mm, out_dir,
    )


if __name__ == "__main__":
    main()
