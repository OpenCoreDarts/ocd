"""CompositeMotion warps each camera's motion-size gray into the common 448² board frame and ORs the
per-camera motion masks into one board-space composite. Reuses the model's board-frame homographies,
so a dart faint in one raw view is a clear cluster in board space (the D2 / blind-arc case B must beat
A on). These tests are hermetic: a synthetic "resize" homography makes the warp a plain resize so we
can reason about where a blob lands, plus one scale-guard test on the real calibration if present."""
import cv2
import numpy as np
import pytest

from calibration.canonical import board_mm_to_canonical_affine
from trainer.composite import CompositeMotion

SIZE, EXTENT = 448, 178.0
SRC = (320, 180)          # (w, h)
FULL = (1280, 720)


def _resize_hc(cam_scale=1.0, off=(0.0, 0.0)):
    """Hc such that CompositeMotion's internal M = S @ Hc @ U equals a chosen src->canonical map R.
    With cam_scale=1 that R fills the whole 448² board (coverage = everything); <1 leaves a hole."""
    S = board_mm_to_canonical_affine(EXTENT, SIZE)
    U = np.array([[FULL[0] / SRC[0], 0, 0], [0, FULL[1] / SRC[1], 0], [0, 0, 1]], float)
    R = np.array([[SIZE / SRC[0] * cam_scale, 0, off[0]],
                  [0, SIZE / SRC[1] * cam_scale, off[1]],
                  [0, 0, 1]], float)
    return np.linalg.inv(S) @ R @ np.linalg.inv(U)   # Hc: full-px -> board-mm


def test_combine_is_union_not_sum():
    cm = CompositeMotion({0: _resize_hc(), 1: _resize_hc(), 2: _resize_hc()})
    blob = np.zeros((SIZE, SIZE), np.uint8)
    blob[100:120, 100:120] = 1        # 400 px
    empty = np.zeros((SIZE, SIZE), np.uint8)
    assert cm.combine({0: blob, 1: empty, 2: empty}) == 400
    assert cm.combine({0: blob, 1: blob.copy(), 2: empty}) == 400              # overlap not double-counted
    other = np.zeros((SIZE, SIZE), np.uint8)
    other[200:220, 200:220] = 1      # +400 disjoint
    assert cm.combine({0: blob, 1: other, 2: empty}) == 800


def test_cam_mask_sees_a_blob_in_that_camera():
    cm = CompositeMotion({0: _resize_hc(), 1: _resize_hc(), 2: _resize_hc()})
    prev = np.zeros((SRC[1], SRC[0]), np.uint8)
    cur = prev.copy()
    cv2.rectangle(cur, (150, 80), (180, 110), 255, -1)      # a src-space blob
    m = cm.cam_mask(1, cm.warp(1, prev), cm.warp(1, cur))
    assert int(m.sum()) > 40                                                   # the warped blob survives


def test_coverage_zeros_motion_outside_the_mapped_region():
    # cam maps into only the top-left quarter of the board -> motion in the rest is off-coverage -> 0.
    cm = CompositeMotion({0: _resize_hc(cam_scale=0.5), 1: _resize_hc(cam_scale=0.5),
                          2: _resize_hc(cam_scale=0.5)})
    prev = np.zeros((SRC[1], SRC[0]), np.uint8)
    cur = prev.copy()
    cur[:] = 255                                            # whole frame lit
    m = cm.cam_mask(0, cm.warp(0, prev), cm.warp(0, cur))
    assert m[SIZE - 10, SIZE - 10] == 0                                        # far corner: uncovered


def test_coverage_indexed_by_physical_camera_not_channel_slot():
    # order != identity: coverage must key on the physical cam id, not its slot in `order`.
    cm = CompositeMotion({0: _resize_hc(), 1: _resize_hc(cam_scale=0.5), 2: _resize_hc()},
                         order=(2, 1, 0))
    assert set(cm._cov.keys()) == {0, 1, 2}
    assert cm._cov[0].sum() > cm._cov[1].sum()                                 # cam1 is the half-size one


def test_scale_guard_on_real_calibration():
    # A wrong src<->full scale factor pushes the whole warp off-board -> a big blob yields ~0. Real Hc.
    md = pytest.importorskip("model.infer")
    try:
        Hc = md.load_homographies()
    except Exception:
        pytest.skip("no calibration available")
    cm = CompositeMotion(Hc)
    prev = np.zeros((SRC[1], SRC[0]), np.uint8)
    cur = prev.copy()
    cur[40:140, 80:240] = 255                              # a large central change
    masks = {c: cm.cam_mask(c, cm.warp(c, prev), cm.warp(c, cur)) for c in (0, 1, 2)}
    assert cm.combine(masks) > 200                                            # lands ON the board
    same = {c: cm.cam_mask(c, cm.warp(c, prev), cm.warp(c, prev)) for c in (0, 1, 2)}
    assert cm.combine(same) == 0
