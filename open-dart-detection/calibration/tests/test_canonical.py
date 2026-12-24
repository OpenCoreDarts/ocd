import cv2
import numpy as np

from calibration.canonical import board_mm_to_canonical_affine, warp_camera_to_canonical


def test_affine_maps_centre_and_extents():
    S = board_mm_to_canonical_affine(extent_mm=200.0, size_px=800)

    def m(x, y):
        q = S @ np.array([x, y, 1.0])
        return q[:2] / q[2]

    assert np.allclose(m(0.0, 0.0), [400.0, 400.0])
    assert np.allclose(m(200.0, 0.0), [800.0, 400.0])
    assert np.allclose(m(0.0, 200.0), [400.0, 0.0])     # y up -> v = 0 at top
    assert np.allclose(m(0.0, -200.0), [400.0, 800.0])


def test_warp_places_known_board_point():
    A = np.array([[2.0, 0.1, 640.0],
                  [0.05, 1.9, 360.0],
                  [0.0, 0.0, 1.0]])
    H = np.linalg.inv(A)                                 # pixel -> board-mm
    bx, by = 50.0, -25.0
    q = A @ np.array([bx, by, 1.0])
    cam_px = q[:2] / q[2]

    frame = np.zeros((720, 1280), dtype=np.uint8)
    cv2.circle(frame, (int(round(cam_px[0])), int(round(cam_px[1]))), 4, 255, -1)

    canon = warp_camera_to_canonical(frame, H, extent_mm=200.0, size_px=800)

    S = board_mm_to_canonical_affine(200.0, 800)
    cq = S @ np.array([bx, by, 1.0])
    expected_px = cq[:2] / cq[2]

    ys, xs = np.where(canon > 128)
    assert len(xs) > 0
    centroid = np.array([xs.mean(), ys.mean()])
    assert float(np.linalg.norm(centroid - expected_px)) < 5.0


def test_warp_handles_rgb_frame():
    # production frames are 3-channel (cv2.imread BGR); warp must preserve shape.
    H = np.linalg.inv(np.array([[2.0, 0.1, 640.0],
                                [0.05, 1.9, 360.0],
                                [0.0, 0.0, 1.0]]))
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    canon = warp_camera_to_canonical(frame, H, extent_mm=200.0, size_px=800)
    assert canon.shape == (800, 800, 3)
