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
