"""3-camera capture for the trainer and the labeling tool (moved here from labeling).
The median-of-burst is pure and
unit-tested; the cv2 grab + autodarts control are hardware (Pi smoke test).
"""
from __future__ import annotations

import os
import subprocess
import threading
import time

import cv2
import numpy as np

from calibration.frames import DEFAULT_CAMS

DEFAULT_DEVICES = {0: "/dev/video0", 1: "/dev/video2", 2: "/dev/video4"}
DEFAULT_DEVICE_SPEC = ",".join("%d:%s" % (k, v) for k, v in sorted(DEFAULT_DEVICES.items()))


def parse_device_spec(spec: str) -> dict[int, str]:
    """`0:/dev/video0,1:/dev/video2`. The first colon separates index from path, so a
    by-id node that itself contains a colon still parses."""
    return {int(k): v for k, v in (p.split(":", 1) for p in spec.split(",") if p)}


def board_cams(devices: dict[int, str]) -> tuple[int, ...]:
    """The cameras this board scores with: the ones in its device setting, by index. One camera alone
    cannot place a dart, so such a board stays on taps, like a three-camera board nobody calibrated."""
    return tuple(sorted(devices)) if len(devices) >= 2 else DEFAULT_CAMS


def scoring_device_paths(devices: dict[int, str] | None = None) -> list[str]:
    """Configured capture paths, camera index order. Configuration, not open fds."""
    src = DEFAULT_DEVICES if devices is None else devices
    return [src[k] for k in sorted(src)]


def median_burst(frames: list) -> np.ndarray:
    """Pixel-wise median of a burst of same-shape BGR frames -> denoised frame.

    n==3 fast path: the middle of three values is exactly a+b+c-min-max — no stack,
    no sort. np.median on a stacked (3,720,1280,3) burst cost ~0.35-0.5s per event
    on the Pi's FSM hot path; this is ~10ms and bit-identical."""
    if not frames:
        raise ValueError("median_burst: empty frame list")
    if len(frames) == 1:
        return frames[0].astype(np.uint8, copy=True)   # np.median also returned a fresh array
    if len(frames) == 3:
        a = frames[0].astype(np.uint16)
        b = frames[1].astype(np.uint16)
        c = frames[2].astype(np.uint16)
        mid = a + b + c - np.minimum(np.minimum(a, b), c) - np.maximum(np.maximum(a, b), c)
        return mid.astype(np.uint8)
    return np.median(np.stack(frames), axis=0).astype(np.uint8)


def grab_camera(device: str, n: int = 9) -> np.ndarray:
    """Open one V4L2 device (MJPG 1280x720), grab n frames, return median.

    Force the V4L2 backend: OpenCV's default here is GStreamer, which spawns
    pipeline threads, does not release them on cap.release(), and deadlocks the
    next open after a few open/release cycles (UI hangs on save). V4L2 is the
    direct backend with clean open/release.
    """
    cap = cv2.VideoCapture(device, cv2.CAP_V4L2)
    if not cap.isOpened():
        raise RuntimeError(f"could not open camera {device}")
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter.fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    try:
        frames = []
        for _ in range(n):
            ok, f = cap.read()
            if ok:
                frames.append(f)
        if not frames:
            raise RuntimeError(f"no frames from {device}")
        return median_burst(frames)
    finally:
        cap.release()


def capture_frames(devices: dict | None = None, n: int = 9,
                   settle_ms: int = 400) -> dict:
    """Concurrently grab+median all cameras. Returns {cam_index: BGR frame}."""
    devices = devices or DEFAULT_DEVICES
    time.sleep(settle_ms / 1000.0)
    out: dict = {}
    errors: dict = {}

    def _worker(cam: int, dev: str):
        try:
            out[cam] = grab_camera(dev, n)
        except Exception as exc:  # surfaced below as a single error
            errors[cam] = str(exc)

    threads = [threading.Thread(target=_worker, args=(c, d)) for c, d in devices.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if errors:
        raise RuntimeError(f"camera capture failed: {errors}")
    return out


def manual_capture(devices: dict[int, str], n: int = 9, settle_ms: int = 400):
    """The capture for a board without the motion monitor: every camera, or no picture at all.

    Without cameras the board is played by tapping, so a missing one is an answer ({}), not an
    error. All or nothing: a computer that is no dartboard has a webcam at the first path, and
    opening it would film a room and store half a picture set. The reason is printed when it changes."""
    said: list[str | None] = [None]

    def grab() -> dict:
        missing = [d for d in devices.values() if not os.path.exists(d)]
        why = "not connected: " + ", ".join(missing) if missing else None
        frames: dict = {}
        if why is None:
            try:
                frames = capture_frames(devices, n, settle_ms)
            except RuntimeError as e:
                why = str(e)
        if why is not None and why != said[0]:
            print("[cameras] no pictures (%s). Tap the darts on the board." % why, flush=True)
        said[0] = why
        return frames
    return grab


def _systemctl(action: str) -> None:
    subprocess.run(["sudo", "systemctl", action, "autodarts"],
                   capture_output=True, text=True, timeout=15)


def stop_autodarts() -> None:
    _systemctl("stop")


def start_autodarts() -> None:
    _systemctl("start")
