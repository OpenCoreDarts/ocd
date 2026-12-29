"""detect_rings must survive the colour bands fragmenting into arcs (recipe item [5]).

`detect_rings` groups the red/green ring pixels into connected components and takes
`largest = double, 2nd largest = triple`, then finds the bull as the small component within
80 px of that triple's centre. When a rig's lighting splits a band into arcs, the 2nd-largest
component is an arc, not the triple — its centre is offset, so the bull test fails, and the
oversized/undersized "triple" wrecks the downstream solve.

Measured on one board where calibration failed on two of three cameras:

    cam0 bull+triple+double ok -> blueprint 1.83 mm ✓
    cam1 bull = None -> "ring detection failed"
    cam2 triple oversized -> only 12/20 wires, "homography solve failed"

The other fixture boards already solve on all three cameras and
MUST keep doing so — this is a robustness fix, not a retune. The bar is the end-to-end blueprint
(the thing calibration actually runs), across every fixture board we have.
"""
import math
import pathlib

import numpy as np
import pytest
from PIL import Image

BOARDS = pathlib.Path(__file__).resolve().parents[1] / "testdata" / "boards"
RIGS = ("sample-board", "rig-c-b", "rig-c")


def _cams(setup):
    d = BOARDS / setup
    return sorted(int(f.stem[3:]) for f in d.glob("cam*.png")) if d.is_dir() else []


@pytest.mark.parametrize("setup,cam", [
    (s, c) for s in RIGS for c in (0, 1, 2)
])
def test_blueprint_solves_on_every_rig_camera(setup, cam, tmp_path):
    from calibration.align_blueprint import align_blueprint

    f = BOARDS / setup / f"cam{cam}.png"
    if not f.is_file():
        pytest.skip(f"{setup}/cam{cam} fixture absent")
    img = np.asarray(Image.open(f).convert("RGB"))
    out = align_blueprint(img, cam=cam, try_pnp=False, overlay_root=tmp_path)
    assert out["ok"], f"{setup}/cam{cam}: {out.get('why')}"
    assert out["reproj_mm"] < 8.0, f"{setup}/cam{cam}: reproj {out['reproj_mm']:.1f}mm"


@pytest.mark.parametrize("setup,cam", [
    (s, c) for s in RIGS for c in (0, 1, 2)
])
def test_rings_detected_and_triple_sized_right(setup, cam, tmp_path):
    """detect_rings must return all three rings, and the triple must be the TRIPLE:
    along each wire ray the double/triple radius ratio is fixed by the board at 170/107 = 1.59.
    A fragmented-arc 'triple' shows up here as a ratio far from 1.59."""
    from calibration.rings import detect_rings
    from calibration.wires import detect_spokes
    from calibration.homography import ray_ellipse_point
    from calibration.board_model import DOUBLE_OUTER_MM, TRIPLE_OUTER_MM

    f = BOARDS / setup / f"cam{cam}.png"
    if not f.is_file():
        pytest.skip(f"{setup}/cam{cam} fixture absent")
    img = np.asarray(Image.open(f).convert("RGB"))
    r = detect_rings(img, cam=cam, overlay_root=tmp_path)
    for k in ("bull", "triple_outer", "double_outer"):
        assert r.get(k) is not None, f"{setup}/cam{cam}: {k} not detected"

    tri = r["triple_outer"]
    bx, by = r["bull"]["center"]
    dbl_prior = {"center": tri["center"],
                 "axes": (tri["axes"][0] * DOUBLE_OUTER_MM / TRIPLE_OUTER_MM,
                          tri["axes"][1] * DOUBLE_OUTER_MM / TRIPLE_OUTER_MM),
                 "angle": tri["angle"]}
    sp = detect_spokes(img, (bx, by), dbl_prior, cam=cam,
                       triple_ellipse=tri, overlay_root=tmp_path)
    ratios = []
    for ex, ey in (sp.get("detected_endpoints") or []):
        th = math.atan2(ey - by, ex - bx)
        pt = ray_ellipse_point((bx, by), th, tri)
        if pt is None:
            continue
        r_tri = math.hypot(pt[0] - bx, pt[1] - by)
        r_dbl = math.hypot(ex - bx, ey - by)
        if r_tri > 1:
            ratios.append(r_dbl / r_tri)
    assert len(ratios) >= 6, f"{setup}/cam{cam}: only {len(ratios)} rays"
    med = float(np.median(ratios))
    assert 1.40 <= med <= 1.85, (
        f"{setup}/cam{cam}: double/triple radius {med:.2f} (want ~1.59) — "
        "detect_rings picked the wrong 'triple'"
    )


def _strip_led_ring(img: np.ndarray, H: np.ndarray, bg=(20, 20, 22), r_mm: float = 195.0) -> np.ndarray:
    """Replace pixels beyond `r_mm` on the board plane so no LED ring is visible in frame."""
    h, w = img.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    pts = np.stack([xx, yy, np.ones_like(xx)], axis=-1).reshape(-1, 3).astype(np.float64)
    mm = pts @ H.T
    mm = mm[:, :2] / mm[:, 2:3]
    inside = np.hypot(mm[:, 0], mm[:, 1]).reshape(h, w) <= r_mm
    out = img.copy()
    out[~inside] = bg
    return out


@pytest.mark.parametrize("setup,cam", [
    ("rig-c", 0), ("rig-c", 1), ("rig-c", 2),
    ("rig-c-b", 0), ("rig-c-b", 2),
])
def test_rings_survive_no_led_ring_bright_wall_red_surround_and_warm_light(setup, cam, tmp_path):
    """A well-baffled camera setup has no visible LED ring — detect_rings must still locate
    (bull, triple, double) with a dark surround, dim exposure, bright wall, red surround, or warm light."""
    import cv2
    from calibration.align_blueprint import align_blueprint
    from calibration.rings import detect_rings

    f = BOARDS / setup / f"cam{cam}.png"
    if not f.is_file():
        pytest.skip(f"{setup}/cam{cam} fixture absent")
    img = np.asarray(Image.open(f).convert("RGB"))
    bp0 = align_blueprint(img, cam=cam, try_pnp=False, overlay_root=tmp_path)
    assert bp0["ok"]

    no_led = _strip_led_ring(img, bp0["H"], bg=(18, 18, 20))
    dim_no_led = np.clip(no_led.astype(np.float32) * 0.72, 0, 255).astype(np.uint8)
    bright_wall = dim_no_led.copy()
    bright_wall[:, :220] = (245, 245, 245)
    warm = np.clip(img.astype(np.float32) * np.array([1.15, 1.0, 0.60], np.float32), 0, 255).astype(np.uint8)
    small = cv2.resize(no_led, (640, 360), interpolation=cv2.INTER_AREA)

    for label, variant in (("no_led", no_led), ("dim_no_led", dim_no_led),
                           ("bright_wall", bright_wall), ("warm", warm), ("640x360", small)):
        r = detect_rings(variant, cam=cam, overlay_root=tmp_path)
        for k in ("bull", "triple_outer", "double_outer"):
            assert r.get(k) is not None, f"{setup}/cam{cam} [{label}]: {k} missing"


def test_detect_rings_fails_closed_on_non_boards(tmp_path):
    """Blank, bright, noisy, or striped frames must never produce false-positive rings or crash."""
    from calibration.rings import detect_rings

    rng = np.random.default_rng(7)
    stripes = np.tile(np.array([[[200, 20, 20]] * 40 + [[20, 180, 20]] * 40], np.uint8), (720, 16, 1))
    one_white_px = np.zeros((720, 1280, 3), np.uint8)
    one_white_px[10, 10] = (255, 255, 255)   # used to crash with ZeroDivisionError on m00 == 0
    for name, im in (("black", np.zeros((720, 1280, 3), np.uint8)),
                     ("white", np.full((720, 1280, 3), 255, np.uint8)),
                     ("one_white_px", one_white_px),
                     ("noise", rng.integers(0, 256, (720, 1280, 3), dtype=np.uint8)),
                     ("stripes", stripes)):
        r = detect_rings(im, cam=0, overlay_root=tmp_path)
        assert r["bull"] is None and r["triple_outer"] is None, f"false positive on {name}: {r}"
