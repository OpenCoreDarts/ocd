"""Board-space composite of all cameras — fix B (shadow).

Warp each camera's motion-size gray into the common 448² board frame (reusing the model's board-frame
homographies), take each camera's frame-to-frame motion mask THERE, and OR the masks: a dart moving in
ANY view lights up the composite. This is the board-space twin of the per-camera MAX trigger (fix A);
it exists because a dart in cam0's steep-angle blind arc (D2 / doubles 15->7) is faint in cam0's raw
frame but a clear cluster once warped.

Pure and camera-fixed: the remap maps are precomputed once (and rebuilt on recalibration). Board frame
ONLY (never rig frame) — motion needs spatial co-registration, not the model's channel convention.
"""
import cv2
import numpy as np

from calibration.canonical import board_mm_to_canonical_affine


def _build_remap(Minv, size):
    """Precompute (map_x, map_y) for cv2.remap: for each destination (board) pixel, the source
    (motion-frame) pixel it samples. Minv maps canonical/board px -> source px."""
    ys, xs = np.mgrid[0:size, 0:size].astype(np.float64)
    grid = np.stack([xs, ys, np.ones_like(xs)], axis=-1)      # (size, size, 3)
    src = grid @ np.asarray(Minv, float).T
    w = src[..., 2]
    map_x = (src[..., 0] / w).astype(np.float32)
    map_y = (src[..., 1] / w).astype(np.float32)
    return map_x, map_y


class CompositeMotion:
    def __init__(self, Hc, order=(0, 1, 2), size_px=448, extent_mm=178.0,
                 src_size=(320, 180), full_size=(1280, 720), pixel_delta=25, kernel=None):
        self.size_px = size_px
        self.pixel_delta = pixel_delta
        self.kernel = kernel if kernel is not None else cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        S = board_mm_to_canonical_affine(extent_mm, size_px)          # board-mm -> canonical px
        # motion frames are src_size, not full-res; bake the upscale into the map so a wrong factor
        # can't silently pass (the scale-guard test catches it).
        U = np.array([[full_size[0] / src_size[0], 0, 0],
                      [0, full_size[1] / src_size[1], 0],
                      [0, 0, 1]], float)                              # src px -> full px
        self._maps, self._cov = {}, {}
        white = np.full((src_size[1], src_size[0]), 255, np.uint8)
        for c in order:                                              # key by PHYSICAL cam
            M = S @ (np.asarray(Hc[c], float) @ U)                   # src px -> canonical px
            maps = _build_remap(np.linalg.inv(M), size_px)
            self._maps[c] = maps
            self._cov[c] = (cv2.remap(white, maps[0], maps[1], cv2.INTER_NEAREST) > 0).astype(np.uint8)

    def warp(self, cam, gray_src):
        mx, my = self._maps[cam]
        return cv2.remap(gray_src, mx, my, cv2.INTER_LINEAR)

    def cam_mask(self, cam, prev_w, cur_w):
        from trainer.monitor import motion_pixels                    # lazy: avoid import cycle
        _, mask = motion_pixels(prev_w, cur_w, self.pixel_delta, self.kernel)
        return mask & self._cov[cam]

    def combine(self, masks):
        present = [m for m in masks.values() if m is not None]
        if not present:
            return 0
        u = present[0].copy()
        for m in present[1:]:
            np.maximum(u, m, out=u)
        return int(u.sum())
