"""OpenCV 5 calibrateMultiview binding: required in/out arrays and millimetre poses."""
from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from calibration.multiview_calibration import (
    _run_calibrate_multiview,
    _write_outputs,
)


pytestmark = pytest.mark.skipif(
    not hasattr(cv2, "calibrateMultiview"),
    reason="cv2.calibrateMultiview requires OpenCV 5.x",
)


def _project_board(K, rvec, tvec, cols, rows, square_mm):
    obj = np.zeros((cols * rows, 3), dtype=np.float32)
    obj[:, :2] = np.mgrid[0:cols, 0:rows].T.reshape(-1, 2) * float(square_mm)
    img, _ = cv2.projectPoints(obj, rvec, tvec, K, np.zeros(5))
    return obj, img.reshape(-1, 2).astype(np.float32)


def _synthetic_rig(square_mm=25.0, baseline_mm=80.0, n_frames=12):
    cols, rows = 9, 6
    img_size = (1280, 720)
    K = np.array([[900.0, 0.0, 640.0], [0.0, 900.0, 360.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    obj_points = []
    image_points = [[], []]
    rng = np.random.default_rng(2)
    for _ in range(n_frames):
        rvec = np.array([
            rng.uniform(-0.4, 0.4),
            rng.uniform(-0.4, 0.4),
            rng.uniform(-0.2, 0.2),
        ], dtype=np.float64)
        tvec = np.array([
            rng.uniform(-30.0, 30.0),
            rng.uniform(-20.0, 20.0),
            450.0 + rng.uniform(-20.0, 20.0),
        ], dtype=np.float64)
        obj, img0 = _project_board(K, rvec, tvec, cols, rows, square_mm)
        tvec1 = tvec + np.array([baseline_mm, 0.0, 0.0])
        _, img1 = _project_board(K, rvec, tvec1, cols, rows, square_mm)
        obj_points.append(obj)
        image_points[0].append(img0)
        image_points[1].append(img1)
    mask = np.ones((2, n_frames), dtype=np.uint8)
    return obj_points, image_points, [img_size, img_size], mask, (cols, rows)


def test_run_calibrate_multiview_accepts_opencv5_inout_arrays():
    """The Python binding requires Ks, distortions, Rs and Ts; omitting them raises."""
    obj_points, image_points, sizes, mask, _pattern = _synthetic_rig()
    rms, Ks, distortions, Rs, Ts = _run_calibrate_multiview(
        obj_points, image_points, sizes, mask,
    )
    assert np.isfinite(rms)
    assert len(Ks) == 2
    assert len(distortions) == 2
    assert len(Rs) == 2
    assert len(Ts) == 2
    t1 = np.asarray(Ts[1], dtype=np.float64).reshape(3)
    assert t1[0] == pytest.approx(80.0, abs=1.0)


def test_write_outputs_accepts_rvec_extrinsics(tmp_path):
    """calibrateMultiview returns Rodrigues vectors; the rig JSON stores 3×3 rotations."""
    obj_points, image_points, sizes, mask, pattern = _synthetic_rig()
    rms, Ks, distortions, Rs, Ts = _run_calibrate_multiview(
        obj_points, image_points, sizes, mask,
    )
    _write_outputs(tmp_path, 2, pattern, sizes, mask, rms, Ks, distortions, Rs, Ts)
    rig = json.loads((tmp_path / "rig_extrinsics.json").read_text())
    R1 = np.asarray(rig["cameras"][1]["R"], dtype=np.float64)
    assert R1.shape == (3, 3)
    t1 = np.asarray(rig["cameras"][1]["t"], dtype=np.float64)
    assert t1[0] == pytest.approx(80.0, abs=1.0)
