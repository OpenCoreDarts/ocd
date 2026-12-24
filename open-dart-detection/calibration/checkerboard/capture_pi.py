"""Headless checkerboard frame capture for per-camera intrinsic calibration.

Run ON the Raspberry Pi (pi@<board-ip>) via SSH.  Captures a set
of diverse checkerboard poses from a single OV9732 camera.  Stops the
autodarts service while capturing, then restarts it on exit.

Device → camera index mapping
------------------------------
  /dev/video0  →  cam0  (mirror of io_util / dataset naming)
  /dev/video2  →  cam1
  /dev/video4  →  cam2

Run commands for all three cameras
------------------------------------
    python3 calibration/checkerboard/capture_pi.py --device /dev/video0 --out frames/cam0 --count 25 --pattern 9x6
    python3 calibration/checkerboard/capture_pi.py --device /dev/video2 --out frames/cam1 --count 25 --pattern 9x6
    python3 calibration/checkerboard/capture_pi.py --device /dev/video4 --out frames/cam2 --count 25 --pattern 9x6

Then on any machine with the frames directory available:
    python3 -m calibration.checkerboard.calibrate_intrinsics --frames frames/cam0 --cam 0 --pattern 9x6
    python3 -m calibration.checkerboard.calibrate_intrinsics --frames frames/cam1 --cam 1 --pattern 9x6
    python3 -m calibration.checkerboard.calibrate_intrinsics --frames frames/cam2 --cam 2 --pattern 9x6
"""
from __future__ import annotations

import argparse
import atexit
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np


# Autodarts service management

_SERVICE_STOPPED = False


def _stop_autodarts() -> None:
    global _SERVICE_STOPPED
    print("Stopping autodarts.service ...", flush=True)
    try:
        result = subprocess.run(
            ["sudo", "systemctl", "stop", "autodarts"],
            capture_output=True, text=True, timeout=15,
        )
        if result.returncode == 0:
            print("  autodarts.service stopped.", flush=True)
            _SERVICE_STOPPED = True
        else:
            print(f"  Warning: stop returned {result.returncode}: {result.stderr.strip()}", flush=True)
    except Exception as exc:
        print(f"  Warning: could not stop autodarts.service: {exc}", flush=True)


def _restart_autodarts() -> None:
    if not _SERVICE_STOPPED:
        return
    print("\nRestarting autodarts.service ...", flush=True)
    try:
        result = subprocess.run(
            ["sudo", "systemctl", "start", "autodarts"],
            capture_output=True, text=True, timeout=15,
        )
        if result.returncode == 0:
            print("  autodarts.service started.", flush=True)
        else:
            print(f"  Warning: start returned {result.returncode}: {result.stderr.strip()}", flush=True)
    except Exception as exc:
        print(f"  Warning: could not restart autodarts.service: {exc}", flush=True)


# Camera helpers

def _open_camera(device: str, width: int = 1280, height: int = 720) -> cv2.VideoCapture:
    cap = cv2.VideoCapture(device)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open camera: {device}")
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter.fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    # Verify what the driver actually gave us.
    actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    print(f"  Camera opened: {actual_w}×{actual_h}", flush=True)
    return cap


def _sharpness(gray: np.ndarray) -> float:
    """Variance of Laplacian — higher = sharper."""
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


# Main capture loop

def capture(
    device: str,
    out_dir: Path,
    count: int,
    pattern: tuple[int, int],
    sharpness_threshold: float = 80.0,
    min_corner_displacement: float = 40.0,
) -> None:
    """Capture `count` diverse, sharp checkerboard frames to `out_dir`.

    Parameters
    ----------
    device: V4L2 device path, e.g. '/dev/video0'.
    out_dir: Directory to write numbered PNG frames.
    count: Target number of frames to capture.
    pattern: (cols, rows) inner-corner count.
    sharpness_threshold: Minimum Laplacian variance; blurrier frames skipped.
    min_corner_displacement: Minimum mean corner displacement (px) vs last
                              saved frame; ensures pose variety.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    cols, rows = pattern

    cap = _open_camera(device)
    try:
        _capture_loop(cap, out_dir, count, cols, rows,
                      sharpness_threshold, min_corner_displacement)
    finally:
        cap.release()


def _capture_loop(
    cap: cv2.VideoCapture,
    out_dir: Path,
    count: int,
    cols: int,
    rows: int,
    sharpness_threshold: float,
    min_corner_displacement: float,
) -> None:
    flags = (
        cv2.CALIB_CB_ADAPTIVE_THRESH
        | cv2.CALIB_CB_NORMALIZE_IMAGE
        | cv2.CALIB_CB_FAST_CHECK
    )

    saved = 0
    last_corners: np.ndarray | None = None
    frame_num = 0

    print(
        f"\nCapturing {count} frames  (pattern {cols}×{rows})\n"
        "  Move the checkerboard slowly through the camera view:\n"
        "    — fill corners and centre of the frame\n"
        "    — vary distance (closer / farther)\n"
        "    — tilt the board (left/right, up/down, rotate)\n"
        "  Keep the board steady for a moment to get a sharp frame.\n"
        "  Press Ctrl-C to stop early.\n",
        flush=True,
    )

    while saved < count:
        ret, frame = cap.read()
        if not ret:
            print("  Warning: frame grab failed — retrying ...", flush=True)
            time.sleep(0.05)
            continue

        frame_num += 1
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        found, corners = cv2.findChessboardCorners(gray, (cols, rows), flags=flags)
        if not found:
            if frame_num % 30 == 0:
                print("  (no board detected)", flush=True)
            continue

        # Sharpness check.
        sharp = _sharpness(gray)
        if sharp < sharpness_threshold:
            if frame_num % 10 == 0:
                print(f"  blurry ({sharp:.1f} < {sharpness_threshold}), skipping", flush=True)
            continue

        # Subpixel refinement.
        criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_MAX_ITER, 30, 0.001)
        corners = cv2.cornerSubPix(gray, corners, (11, 11), (-1, -1), criteria)

        # Pose-diversity check.
        if last_corners is not None:
            dx = float(np.mean(np.linalg.norm(corners.reshape(-1, 2) - last_corners.reshape(-1, 2), axis=1)))
            if dx < min_corner_displacement:
                continue  # Too similar to last saved frame — keep moving.
        else:
            dx = float("inf")

        # Save.
        fname = out_dir / f"{saved:04d}.png"
        cv2.imwrite(str(fname), frame)
        last_corners = corners
        saved += 1
        print(f"  captured {saved}/{count}  (sharpness={sharp:.0f}, mean_corner_dx={dx:.1f}px)", flush=True)


# CLI entry point

def _parse_pattern(s: str) -> tuple[int, int]:
    parts = s.split("x")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError("Pattern must be CxR e.g. 9x6")
    return int(parts[0]), int(parts[1])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Capture checkerboard calibration frames from an OV9732 camera on the Pi.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--device", default="/dev/video0",
                        help="V4L2 device path.")
    parser.add_argument("--out", required=True,
                        help="Output directory for PNG frames.")
    parser.add_argument("--count", type=int, default=25,
                        help="Number of frames to capture.")
    parser.add_argument("--pattern", default="9x6",
                        help="Inner-corner grid size as CxR.")
    parser.add_argument("--sharpness", type=float, default=80.0,
                        help="Minimum Laplacian variance (blurry-frame threshold).")
    parser.add_argument("--min-displacement", type=float, default=40.0,
                        help="Minimum mean corner displacement (px) vs last saved frame.")
    args = parser.parse_args(argv)

    pattern = _parse_pattern(args.pattern)
    out_dir = Path(args.out)

    _stop_autodarts()
    atexit.register(_restart_autodarts)

    try:
        capture(
            device=args.device,
            out_dir=out_dir,
            count=args.count,
            pattern=pattern,
            sharpness_threshold=args.sharpness,
            min_corner_displacement=args.min_displacement,
        )
        print(f"\nDone — {args.count} frames saved to {out_dir}", flush=True)
    except KeyboardInterrupt:
        print("\nInterrupted by user.", flush=True)
    finally:
        _restart_autodarts()
        atexit.unregister(_restart_autodarts)


if __name__ == "__main__":
    main()
