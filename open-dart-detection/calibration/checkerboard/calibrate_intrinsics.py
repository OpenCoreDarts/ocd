"""Compute per-camera intrinsics from a directory of checkerboard PNG frames.

Reads frames captured by capture_pi.py, detects the 9×6 inner-corner grid in
each image, refines corners to sub-pixel accuracy, then calls
cv2.calibrateCamera to recover the camera matrix K and distortion coefficients.
The result is saved as JSON to calibration/intrinsics/cam{N}.json
(or --out-dir). Those files stay local; the package does not ship them.

Usage
-----
    python3 -m calibration.checkerboard.calibrate_intrinsics \\
        --frames frames/cam0 --cam 0 --pattern 9x6

    python3 -m calibration.checkerboard.calibrate_intrinsics \\
        --frames frames/cam1 --cam 1 --pattern 9x6

    python3 -m calibration.checkerboard.calibrate_intrinsics \\
        --frames frames/cam2 --cam 2 --pattern 9x6

Output JSON schema
------------------
    {
      "intrinsic_matrix": [[fx, 0, cx], [0, fy, cy], [0, 0, 1]],
      "distortion_coef":  [k1, k2, p1, p2, k3],
      "rms_reproj_px":    <float>,
      "image_size":       [width, height],
      "n_frames":         <int>,
      "pattern":          "9x6"
    }
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

# Minimum acceptable frames for a reliable calibration.
_MIN_FRAMES = 10
# RMS reprojection warning threshold (pixels).
_RMS_WARN_THRESHOLD = 1.0


def _build_objpoints(cols: int, rows: int) -> np.ndarray:
    """Return unit-square object points for a (cols × rows) grid.

    Z=0 for all points (planar calibration target).
    For intrinsic calibration the absolute square size is irrelevant; using
    unit spacing (1.0) keeps the scale arbitrary but self-consistent.
    """
    pts = np.zeros((cols * rows, 3), dtype=np.float32)
    pts[:, :2] = np.mgrid[0:cols, 0:rows].T.reshape(-1, 2)
    return pts


def calibrate_from_frames(
    frames_dir: Path,
    cam: int,
    pattern: tuple[int, int],
    out_dir: Path,
) -> dict:
    """Detect corners in all images, run calibrateCamera, and save JSON.

    Parameters
    ----------
    frames_dir: directory containing PNG/JPG/WEBP images.
    cam: camera index used for the output filename.
    pattern: (cols, rows) inner-corner count.
    out_dir: directory where cam{cam}.json will be written.

    Returns
    -------
    dict with the same keys as the saved JSON (plus numpy arrays if needed
    for further processing — the JSON values are plain Python lists/floats).
    """
    cols, rows = pattern
    image_paths = sorted(
        p for p in frames_dir.iterdir()
        if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
    )
    if not image_paths:
        raise FileNotFoundError(f"No images found in {frames_dir}")

    flags = (
        cv2.CALIB_CB_ADAPTIVE_THRESH
        | cv2.CALIB_CB_NORMALIZE_IMAGE
        | cv2.CALIB_CB_FAST_CHECK
    )
    criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_MAX_ITER, 30, 0.001)
    template_obj = _build_objpoints(cols, rows)

    objpoints: list[np.ndarray] = []
    imgpoints: list[np.ndarray] = []
    img_size: tuple[int, int] | None = None
    n_found = 0

    print(f"Processing {len(image_paths)} image(s) from {frames_dir} ...", flush=True)
    for p in image_paths:
        img = cv2.imread(str(p))
        if img is None:
            print(f"  [skip] could not read {p.name}", flush=True)
            continue
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

        if img_size is None:
            h, w = gray.shape
            img_size = (w, h)

        found, corners = cv2.findChessboardCorners(gray, (cols, rows), flags=flags)
        if not found:
            print(f"  [skip] no board in {p.name}", flush=True)
            continue

        corners = cv2.cornerSubPix(gray, corners, (11, 11), (-1, -1), criteria)
        objpoints.append(template_obj)
        imgpoints.append(corners)
        n_found += 1

    n_total = len(image_paths)
    print(f"  Board found in {n_found}/{n_total} images.", flush=True)

    if n_found < _MIN_FRAMES:
        raise RuntimeError(
            f"Only {n_found} usable frames (need ≥ {_MIN_FRAMES}). "
            "Capture more varied frames and try again."
        )

    if img_size is None:
        raise RuntimeError("img_size is None — no images were processed.")

    print("Running calibrateCamera ...", flush=True)
    rms, K, dist, _rvecs, _tvecs = cv2.calibrateCamera(
        objpoints, imgpoints, img_size, None, None
    )
    dist = dist.flatten()

    if rms > _RMS_WARN_THRESHOLD:
        print(
            f"\n  WARNING: RMS reprojection error is {rms:.3f} px  "
            f"(target < {_RMS_WARN_THRESHOLD} px).\n"
            "  Consider recapturing with more varied poses / better sharpness.\n",
            flush=True,
        )

    w, h = img_size
    result = {
        "intrinsic_matrix": K.tolist(),
        "distortion_coef": dist.tolist(),
        "rms_reproj_px": float(rms),
        "image_size": [w, h],
        "n_frames": n_found,
        "pattern": f"{cols}x{rows}",
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"cam{cam}.json"
    out_path.write_text(json.dumps(result, indent=2))
    print(f"\nSaved intrinsics → {out_path}", flush=True)

    fx, fy = K[0, 0], K[1, 1]
    cx, cy = K[0, 2], K[1, 2]
    print(f"  RMS = {rms:.4f} px", flush=True)
    print(f"  fx={fx:.2f}  fy={fy:.2f}  cx={cx:.2f}  cy={cy:.2f}", flush=True)
    print(f"  dist = {dist}", flush=True)

    return result


# CLI entry point

def _parse_pattern(s: str) -> tuple[int, int]:
    parts = s.split("x")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError("Pattern must be CxR e.g. 9x6")
    return int(parts[0]), int(parts[1])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Calibrate camera intrinsics from checkerboard frames.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--frames", required=True,
                        help="Directory containing captured PNG frames.")
    parser.add_argument("--cam", type=int, required=True,
                        help="Camera index (0, 1, or 2) — used for output filename.")
    parser.add_argument("--pattern", default="9x6",
                        help="Inner-corner grid size as CxR.")
    parser.add_argument("--out-dir", default=None,
                        help="Output directory for JSON (default: calibration/intrinsics/ "
                             "relative to the open-dart-detection project root).")
    args = parser.parse_args(argv)

    pattern = _parse_pattern(args.pattern)
    frames_dir = Path(args.frames)

    if args.out_dir is not None:
        out_dir = Path(args.out_dir)
    else:
        # Resolve relative to the project root (two levels above this file).
        out_dir = Path(__file__).resolve().parents[2] / "calibration" / "intrinsics"

    calibrate_from_frames(frames_dir, args.cam, pattern, out_dir)


if __name__ == "__main__":
    main()
