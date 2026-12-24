"""data/calibration/ is the frozen legacy anchor; data/calibration_out/ is solver scratch.

The two roles shared one path (CALIB_OUT): the solver's DEFAULT output
landed on the pinned anchor, so any test or tooling run dirtied the tracked overlays,
and a default `python3 -m calibration.autocalibrate` rewrote the pin jsons themselves
(the −54°/−144° orientation incidents). These tests pin the split and the write-refuse
so the conflation cannot return.
"""
import os

import numpy as np
import pytest

import calibration.io_util as io_util
from calibration.io_util import CALIB_OUT, LEGACY_ANCHOR_DIR

# grabbed at import, BEFORE conftest's autouse fixture patches it away
_REAL_SAVE_OVERLAY = io_util.save_overlay


def test_scratch_is_not_the_anchor():
    out = CALIB_OUT.resolve()
    anchor = LEGACY_ANCHOR_DIR.resolve()
    assert out != anchor
    assert anchor not in out.parents
    # and the anchor is still where the pin, model.data and the docs expect it
    assert anchor.name == "calibration" and anchor.parent.name == "data"


def test_gitignore_keeps_scratch_untracked():
    """Deleting the ignore line while CALIB_OUT still points there would re-arm the footgun."""
    gi = (io_util.ROOT / ".gitignore").read_text()
    assert "data/calibration_out" in gi


def test_save_overlay_refuses_the_anchor(tmp_path, monkeypatch):
    img = np.zeros((8, 8, 3), np.uint8)
    with pytest.raises(RuntimeError, match="pinned legacy anchor"):
        _REAL_SAVE_OVERLAY(0, "stage1_rings", img, root=LEGACY_ANCHOR_DIR)
    # a subdir of the anchor is refused too
    with pytest.raises(RuntimeError, match="pinned legacy anchor"):
        _REAL_SAVE_OVERLAY(1, "x", img, root=LEGACY_ANCHOR_DIR / "cam1")
    # scratch and arbitrary dirs still work
    p = _REAL_SAVE_OVERLAY(0, "ok", img, root=tmp_path)
    assert p is not None and p.exists()


def test_autocalibrate_refuses_the_anchor_before_solving():
    from calibration.autocalibrate import calibrate_camera_from_image
    img = np.zeros((720, 1280, 3), np.uint8)   # refuse fires before any detection runs
    with pytest.raises(RuntimeError, match="pinned legacy anchor"):
        calibrate_camera_from_image(img, 0, out_root=str(LEGACY_ANCHOR_DIR))


def test_env_flag_is_the_only_door(tmp_path, monkeypatch):
    """DT_REWRITE_LEGACY_ANCHOR=1 exists for the deliberate promote-a-new-anchor copy."""
    fake_anchor = tmp_path / "anchor"
    fake_anchor.mkdir()
    monkeypatch.setattr(io_util, "LEGACY_ANCHOR_DIR", fake_anchor)
    img = np.zeros((8, 8, 3), np.uint8)
    with pytest.raises(RuntimeError, match="pinned legacy anchor"):
        _REAL_SAVE_OVERLAY(0, "n", img, root=fake_anchor)
    monkeypatch.setenv("DT_REWRITE_LEGACY_ANCHOR", "1")
    p = _REAL_SAVE_OVERLAY(0, "n", img, root=fake_anchor)
    assert p is not None and p.exists()
    assert os.environ.get("DT_REWRITE_LEGACY_ANCHOR") == "1"   # explicit, ugly, on purpose
