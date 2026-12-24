"""Double-outer wire∩metal junction detector vs the aligntest manual ground truth.

A manual click fit proved that 7-9 clicks on
radial-wire ∩ ring-metal junctions give a free ellipse with ~0.3 px mean residual,
and that the projected double outer then sits on the metal spider. The automated
colour-band proxy was ~40 px fat on the major axis — right recipe, wrong points.

These tests hold the detector to the manual bar on the exact frame the clicks were
made on (testdata/boards/sample-board/cam0.png is byte-identical to the aligntest
source). Ground truth below is the 7-point manual fit, RAW pixel space:

    center (603, 439), semi-axes 339 x 190, rotation -2.2 deg, bull ~ (604, 499)

ORACLE SCOPE on this frame: the manual clicks covered only
the TOP ARC (the aligntest example screenshots show all dots between roughly
-160 deg and -20 deg of image angle from the bull — the recipe's own "click where
fields are largest" hint). Zoomed pixel inspection shows the manual ellipse's
EXTRAPOLATION at the far sides and bottom sits 2-3 px outside the visible blade
cross (in the black surround at the bottom). So:

  * primary bar — sub-pixel-class agreement on the clicked arc, where the
    manual ellipse is real measurement;
  * secondary bar — loose full-curve sanity, which still catches the failure
    classes that mattered (colour-band proxy: ~14 px mean, +40 px major axis;
    mid-single placement: 20+ px).
"""
import math
import pathlib

import numpy as np
import pytest
from PIL import Image

FRAME = (
    pathlib.Path(__file__).resolve().parents[1]
    / "testdata" / "boards" / "sample-board" / "cam0.png"
)

# Manual aligntest fit (7 junction clicks, mean residual 0.30 px).
GT_CENTER = (603.0, 439.0)
GT_SEMI = (339.0, 190.0)      # semi-major, semi-minor
GT_ROT_DEG = -2.2             # major axis direction from +x
GT_BULL = (604.0, 499.0)
# Image angles (deg, from the bull) the manual clicks actually covered.
CLICK_ARC = (-160.0, -15.0)


def _sample_gt(n: int) -> np.ndarray:
    """Points on the manual ellipse: c + a*cos(t)*u + b*sin(t)*v."""
    phi = math.radians(GT_ROT_DEG)
    u = np.array([math.cos(phi), math.sin(phi)])
    v = np.array([-math.sin(phi), math.cos(phi)])
    t = np.linspace(0.0, 2.0 * math.pi, n, endpoint=False)
    return (
        np.asarray(GT_CENTER)
        + GT_SEMI[0] * np.cos(t)[:, None] * u
        + GT_SEMI[1] * np.sin(t)[:, None] * v
    )


def _sample_cv2(ell: dict, n: int) -> np.ndarray:
    """Points on a cv2-convention ellipse dict {'center','axes'(full),'angle'}."""
    cx, cy = ell["center"]
    a, b = ell["axes"][0] / 2.0, ell["axes"][1] / 2.0
    phi = math.radians(ell["angle"])
    u = np.array([math.cos(phi), math.sin(phi)])
    v = np.array([-math.sin(phi), math.cos(phi)])
    t = np.linspace(0.0, 2.0 * math.pi, n, endpoint=False)
    return (
        np.array([cx, cy])
        + a * np.cos(t)[:, None] * u
        + b * np.sin(t)[:, None] * v
    )


def _curve_distance(ell: dict, arc_deg=None) -> tuple[float, float]:
    """Mean/max distance from the detected ellipse curve to the manual curve.

    arc_deg=(lo, hi) restricts the detected samples to image angles from the
    bull inside that range (the region the manual clicks measured).
    """
    from scipy.spatial import cKDTree

    gt = _sample_gt(4096)
    det = _sample_cv2(ell, 720)
    if arc_deg is not None:
        ang = np.degrees(np.arctan2(det[:, 1] - GT_BULL[1], det[:, 0] - GT_BULL[0]))
        det = det[(ang >= arc_deg[0]) & (ang <= arc_deg[1])]
        assert len(det) > 50, "arc filter left too few samples"
    d, _ = cKDTree(gt).query(det)
    return float(np.mean(d)), float(np.max(d))


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    from calibration.junctions import double_outer_from_frame

    img = np.asarray(Image.open(_require_board(FRAME)).convert("RGB"))
    overlay_root = tmp_path_factory.mktemp("overlays")  # never the pinned data dir
    return double_outer_from_frame(img, cam=0, overlay_root=overlay_root)


def test_detects_enough_junctions(result):
    assert result["ok"], result.get("why")
    assert result["n"] >= 6, f"only {result['n']} junctions accepted"


def test_junction_fit_residual_subpixel_class(result):
    assert result["ok"], result.get("why")
    assert result["residual_mean"] <= 1.5, (
        f"junction ellipse residual {result['residual_mean']:.2f} px — "
        "manual bar is ~0.3 px; >1.5 px means the wrong point class again"
    )


def test_junction_ellipse_matches_clicked_arc(result):
    """Primary bar: where the manual ellipse is real measurement (top arc)."""
    assert result["ok"], result.get("why")
    mean_d, max_d = _curve_distance(result["ellipse"], arc_deg=CLICK_ARC)
    assert mean_d <= 1.5, (
        f"mean distance to the manual ellipse on the clicked arc {mean_d:.2f} px "
        "(bar 1.5) — wrong point class again?"
    )
    assert max_d <= 3.5, f"max distance on the clicked arc {max_d:.2f} px (bar 3.5)"


def test_align_blueprint_uses_junction_ellipse(tmp_path):
    """The blueprint H-solve must anchor the double on the junction ellipse,
    not the colour-band proxy (which was ~40 px fat on the major axis)."""
    from calibration.align_blueprint import align_blueprint

    img = np.asarray(Image.open(_require_board(FRAME)).convert("RGB"))
    out = align_blueprint(img, cam=0, try_pnp=False, overlay_root=tmp_path)
    assert out["ok"], out.get("why")
    assert out["double_source"] == "junctions", out.get("double_source")
    assert out["n_junctions"] >= 6


@pytest.mark.parametrize("setup,cam", [
    (s, c) for s in ("sample-board", "certified-s4f33",
                     "certified-s7096", "certified-s30af")
    for c in (0, 1, 2)
])
def test_projected_rings_land_on_metal_every_fixture(setup, cam, tmp_path):
    """The blueprint's rings must separate two colours at EVERY wire crossing.

    This is the instrument the headline colour score hides: a ring sitting inside a
    bed reads 'same'. The blueprint is 20/20 on both rings for all
    12 fixtures (480/480), while the shipped colour-refine path averages 5.9 and 9.4.
    """
    from calibration.align_blueprint import align_blueprint
    from calibration.wire_color_check import check_homography_colors

    f = FRAME.parent.parent / setup / f"cam{cam}.png"
    if not f.is_file():
        pytest.skip(f"fixture {setup}/cam{cam} absent")
    img = np.asarray(Image.open(f).convert("RGB"))
    out = align_blueprint(img, cam=cam, try_pnp=False, overlay_root=tmp_path)
    assert out["ok"], out.get("why")
    rep = check_homography_colors(out["work_image"], out["H"])
    for ring in ("triple_outer", "double_outer"):
        r = rep["rings"][ring]
        # Allow one soft crossing (oblique blade / lighting); old path was ~10/20 same.
        assert r["same"] <= 1 and r["flips"] >= 18, (
            f"{setup}/cam{cam} {ring}: {r['same']} of {r['n']} crossings sit INSIDE a bed "
            f"(flips={r['flips']}, score {r['mean_score']:.2f}) — the ring left the metal"
        )


def test_junction_ellipse_full_curve_sane(result):
    """Secondary bar vs the manual EXTRAPOLATION (sides/bottom are ±2-3 px
    soft, see module docstring) — catches the old failure classes outright."""
    assert result["ok"], result.get("why")
    mean_d, max_d = _curve_distance(result["ellipse"])
    assert mean_d <= 4.0, (
        f"full-curve mean distance {mean_d:.2f} px (bar 4.0) — the colour-band "
        "proxy was ~14 px mean / +40 px major axis"
    )
    assert max_d <= 8.0, f"full-curve max distance {max_d:.2f} px (bar 8.0)"

def _require_board(path):
    if not pathlib.Path(path).is_file():
        pytest.skip("sample board photo is not in this tree")
    return path

