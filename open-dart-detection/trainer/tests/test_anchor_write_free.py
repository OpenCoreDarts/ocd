"""A default-root solve must leave data/calibration/ byte-identical.

This is the exact path that dirtied the pinned anchor for months:
`align_blueprint(..., overlay_root=None)` (test_camera_overlay's seeding fixture) wrote
stage overlays through save_overlay's default root, which used to BE the anchor.
calibration/tests' conftest redirect never applied here — trainer/tests runs without it,
which is precisely why this test lives in trainer/tests. A constant-comparison test
(CALIB_OUT is not inside the anchor) cannot catch a future hardcoded
Path("data/calibration") write; hashing the tree can.
"""
import hashlib
import pathlib

import pytest

import numpy as np
from PIL import Image

ANCHOR = pathlib.Path(__file__).resolve().parents[2] / "data" / "calibration"
FIXTURE = (
    pathlib.Path(__file__).resolve().parents[2]
    / "calibration" / "testdata" / "boards" / "sample-board" / "cam0.png"
)


def _tree_digest(root: pathlib.Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*")) if p.is_file()
    }


def test_default_overlay_root_leaves_the_anchor_byte_identical():
    from calibration.align_blueprint import align_blueprint

    before = _tree_digest(ANCHOR)
    assert before, "anchor dir missing? this guard is pointless without it"

    rgb = np.asarray(Image.open(_require_board(FIXTURE)).convert("RGB"))
    bp = align_blueprint(rgb, cam=0, try_pnp=False, overlay_root=None)
    assert bp.get("ok"), "fixture board must solve — otherwise no overlay was ever written"

    assert _tree_digest(ANCHOR) == before, (
        "a default-root solve modified the pinned legacy anchor. "
        "Overlays must land in io_util.CALIB_OUT (data/calibration_out/)."
    )

def _require_board(path):
    if not pathlib.Path(path).is_file():
        pytest.skip("sample board photo is not in this tree")
    return path

