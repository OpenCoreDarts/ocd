"""detect_rings on drawn boards, where the true place of every ring is known.

Nothing in these pictures is a light ring, so they also cover a board whose light is hidden from the cameras."""
import math

import cv2
import numpy as np
import pytest

from calibration import rings
from calibration.align_blueprint import align_blueprint
from calibration.board_model import DOUBLE_OUTER_MM, TRIPLE_OUTER_MM
from calibration.homography import ray_ellipse_point
from calibration.tests.synthetic_rig import Camera, pictures


def _picture(cam: Camera) -> np.ndarray:
    return cv2.cvtColor(pictures({0: cam})[0], cv2.COLOR_BGR2RGB)


def _mm(cam: Camera, ellipse: dict) -> float:
    """How far from the bull, on the board, the ellipse runs."""
    q = np.array([ray_ellipse_point(ellipse["center"], math.radians(a), ellipse) for a in range(0, 360, 10)])
    v = np.c_[q, np.ones(len(q))] @ cam.H.T
    return float(np.median(np.hypot(v[:, 0] / v[:, 2], v[:, 1] / v[:, 2])))


def _off_by(cam: Camera, H) -> float:
    """How far the solve puts the treble and the double ring from where they are, in mm. Which number is at the
    top is settled later, so a turn by whole sectors does not count."""
    t = np.radians(np.arange(0, 360, 30))
    true = np.array([(r * math.cos(a), r * math.sin(a)) for r in (TRIPLE_OUTER_MM, DOUBLE_OUTER_MM) for a in t])
    px = np.array([cam.project(x, y) for x, y in true])
    v = np.c_[px, np.ones(len(px))] @ np.asarray(H).T
    got = v[:, :2] / v[:, 2:]
    turns = [np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]]) for a in np.radians(np.arange(0, 360, 18))]
    return min(float(np.median(np.hypot(*(got @ R.T - true).T))) for R in turns)


@pytest.mark.parametrize("turn", [0, 30, 75, 120])
def test_an_ellipse_with_a_fixed_centre_lies_the_way_its_points_do(turn):
    """Long axis first and the angle that belongs to it, as cv2.fitEllipse means them."""
    a, t = np.radians(np.arange(0, 360, 3)), math.radians(turn)
    x, y = 200 * np.cos(a), 100 * np.sin(a)
    pts = np.c_[300 + x * math.cos(t) - y * math.sin(t), 300 + x * math.sin(t) + y * math.cos(t)]
    e = rings._ellipse_dict(rings._constrained_ellipse([tuple(p) for p in pts], 300, 300))
    for deg in range(0, 360, 15):
        on = ray_ellipse_point((300, 300), math.radians(deg), e)
        true = ray_ellipse_point((300, 300), math.radians(deg), {"center": (300, 300), "axes": (400, 200), "angle": turn})
        assert math.dist(on, true) < 1.0


def test_the_outermost_pixel_is_the_one_a_walk_along_the_ray_ends_on():
    rng = np.random.default_rng(4)
    mask = (cv2.GaussianBlur(rng.random((180, 320)).astype(np.float32), (9, 9), 2) > 0.53).astype(np.uint8)
    for cx, cy in ((160.3, 90.7), (4.2, 175.5), (-3.0, 60.0)):
        want = []
        for a in np.linspace(0, 2 * np.pi, 90, endpoint=False):
            last = None
            for r in range(10, 250):
                x, y = int(cx + r * np.cos(a)), int(cy + r * np.sin(a))
                if not (0 <= x < 320 and 0 <= y < 180):
                    break
                if mask[y, x]:
                    last = r
            if last and last > 30:
                want.append((cx + last * np.cos(a), cy + last * np.sin(a)))
        got = rings._outer_pts_from_centre(mask, cx, cy, n_angles=90, min_r=10, max_r=250, min_hit=30)
        assert len(got) == len(want)
        assert np.allclose(np.array(got).reshape(-1, 2), np.array(want).reshape(-1, 2))


@pytest.mark.parametrize("hw", [(720, 1280), (480, 640), (1080, 1920)])
@pytest.mark.parametrize("azimuth", [30, 150, 270])
def test_the_rings_are_found_with_no_light_ring_in_the_picture(azimuth, hw, tmp_path):
    cam = Camera(azimuth, hw=hw)
    got = rings.detect_rings(_picture(cam), cam=0, overlay_root=tmp_path)
    assert math.dist(got["bull"]["center"], cam.project(0, 0)) < 6 * hw[0] / 720
    assert abs(_mm(cam, got["triple_outer"]) - TRIPLE_OUTER_MM) < 14


@pytest.mark.parametrize("azimuth,height", [(30, 260), (150, 260), (270, 260), (30, 200), (150, 180), (270, 180)])
def test_a_board_without_a_light_ring_is_calibrated(azimuth, height, tmp_path):
    """The lower the camera, the closer the treble and the double ring are on the far side: a few pixels, which
    grow together when the colours are widened."""
    cam = Camera(azimuth, height_mm=height)
    got = align_blueprint(_picture(cam), cam=0, try_pnp=False, overlay_root=tmp_path)
    assert got["ok"], got.get("why")
    assert _off_by(cam, got["H"]) < 3.0


def test_a_ring_too_large_for_its_bull_is_not_the_treble(tmp_path):
    """The bull says how large the treble ring is: with the treble ring gone, the double and a coloured ring
    around the board are no board."""
    cam = Camera(30)
    img = _picture(cam)
    th = np.radians(np.arange(0, 360, 4))

    def band(r0, r1, colour, only=None):
        for i, t in enumerate(th):
            if only is None or i % 18 in only:
                box = [cam.project(r * math.cos(a), r * math.sin(a))
                       for r, a in ((r0, t), (r1, t), (r1, t + math.radians(4)), (r0, t + math.radians(4)))]
                cv2.fillPoly(img, [np.round(box).astype(np.int32)], colour)
    band(92, 112, (24, 22, 24))
    band(DOUBLE_OUTER_MM + 70, DOUBLE_OUTER_MM + 90, (215, 60, 50))
    band(DOUBLE_OUTER_MM + 70, DOUBLE_OUTER_MM + 90, (20, 140, 60), only=range(0, 9))
    got = rings.detect_rings(img, cam=0, overlay_root=tmp_path)
    assert got["triple_outer"] is None


@pytest.mark.parametrize("coarse", [0.0, 1.0, 3.0, 8.0])
def test_noise_is_no_board(coarse, tmp_path):
    for seed in range(3):
        img = np.random.default_rng(seed).integers(0, 256, (720, 1280, 3), dtype=np.uint8)
        if coarse:
            img = cv2.GaussianBlur(img, (0, 0), coarse)
            img = np.clip((img.astype(np.float32) - img.mean()) * 3 + 110, 0, 255).astype(np.uint8)
        assert rings.detect_rings(img, cam=0, overlay_root=tmp_path)["triple_outer"] is None


def test_a_picture_full_of_noise_does_not_keep_the_search_busy(monkeypatch, tmp_path):
    """Noise falls into thousands of patches, and every two of them could be a treble and a double ring."""
    looked_at = []
    mask_of = rings._mask_of
    monkeypatch.setattr(rings, "_mask_of", lambda labels, ids: looked_at.append(1) or mask_of(labels, ids))
    img = np.random.default_rng(1).integers(0, 256, (720, 1280, 3), dtype=np.uint8)
    assert rings.detect_rings(img, cam=0, overlay_root=tmp_path)["triple_outer"] is None
    assert len(looked_at) < 250
