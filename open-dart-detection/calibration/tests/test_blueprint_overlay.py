"""Calibrate must render the SOLVED board, not just its intermediates.

the calibrate page was still showing the old detector pictures.

It was not a rendering bug: `/calibrate` only ever offered `stage1_rings`
(detect_rings' blobs) and `stage2_wires` (wire peaks). Those are inputs to the solve. The thing
that shows whether the calibration is actually GOOD — the rigid model projected back through the
solved H, rings landing on the metal — was drawn nowhere. So the page showed old-detector pictures
while the new solver ran underneath, and a bad camera looked no different from a good one.
"""
import pathlib

import pytest

import numpy as np
from PIL import Image

FRAME = (
    pathlib.Path(__file__).resolve().parents[1]
    / "testdata" / "boards" / "sample-board" / "cam0.png"
)


def test_calibrate_writes_a_projected_model_overlay(tmp_path):
    from calibration.autocalibrate import calibrate_camera_from_image

    img = np.asarray(Image.open(_require_board(FRAME)).convert("RGB"))
    calibrate_camera_from_image(img, 0, out_root=tmp_path / "cal",
                                overlay_root=tmp_path / "ovl")
    p = tmp_path / "ovl" / "cam0" / "overlays" / "stage3_blueprint.png"
    assert p.is_file(), "no projected-model overlay was written"
    out = np.asarray(Image.open(p).convert("RGB"))
    assert out.shape == img.shape


def test_overlay_actually_draws_the_model(tmp_path):
    """It must differ from the source frame in the coloured ink the model is drawn with."""
    from calibration.autocalibrate import calibrate_camera_from_image

    img = np.asarray(Image.open(_require_board(FRAME)).convert("RGB"))
    calibrate_camera_from_image(img, 0, out_root=tmp_path / "cal",
                                overlay_root=tmp_path / "ovl")
    out = np.asarray(Image.open(
        tmp_path / "ovl" / "cam0" / "overlays" / "stage3_blueprint.png").convert("RGB")).astype(int)
    # saturated cyan/yellow/green ink that is not present in a dim board photo
    ink = ((out.max(axis=2) - out.min(axis=2)) > 120) & (out.max(axis=2) > 200)
    assert ink.sum() > 2000, f"only {int(ink.sum())} ink pixels — the model was not drawn"


def test_route_serves_and_lists_the_new_overlay():
    import trainer.routes.calibrate as calmod
    src = open(calmod.__file__.replace(".pyc", ".py")).read()
    assert '"stage3_blueprint"' in src, "the route must whitelist the blueprint overlay"
    i = src.index('"overlays": [n for n in (')
    listed = src[i:i + 160]
    assert "stage3_blueprint" in listed, "the blueprint overlay must be offered to the pane"
    assert listed.index("stage3_blueprint") < listed.index("stage2_wires"), (
        "the solved view is the headline picture — it must come before the intermediates"
    )

def _require_board(path):
    if not pathlib.Path(path).is_file():
        pytest.skip("sample board photo is not in this tree")
    return path

