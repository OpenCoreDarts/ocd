"""Suite-wide guard: data/calibration/ is the PINNED legacy training anchor
(calibration.frames.LEGACY_EXPECTED_ID) and must never be written by tests — the
calibration solver's orientation gauge is nondeterministic, so a rewrite can silently
rotate the legacy frame (the −54°/−144° incidents). Reads still come from the real dir;
all debug/overlay writes are redirected to the per-test tmp dir.

NOTE: this guard also hid a production bug for months — because it patches save_overlay out of
EVERY test, the real write path was never exercised, and nobody noticed the overlays were being
written into the package install tree (see test_overlay_paths.py, which restores the real one).
"""
from pathlib import Path

import cv2
import pytest

ROOT = Path(__file__).resolve().parents[2]
CERTIFIED_MANIFEST = ROOT / "data" / "certified" / "sessions.txt"
LEGACY_CAM0 = ROOT / "data" / "calibration" / "cam0" / "calibration.json"

HAVE_CERTIFIED = CERTIFIED_MANIFEST.is_file()
HAVE_LEGACY_CAL = LEGACY_CAM0.is_file()

requires_certified = pytest.mark.skipif(
    not HAVE_CERTIFIED,
    reason="certified empty-board photos (data/certified) are not in this tree",
)
requires_legacy_cal = pytest.mark.skipif(
    not HAVE_LEGACY_CAL,
    reason="pinned calibration frames (data/calibration) are not in this tree",
)


@pytest.fixture(autouse=True)
def _no_writes_to_pinned_calibration(tmp_path, monkeypatch):
    def _save(cam, name, img, is_bgr=False, root=None):
        out_dir = Path(root or tmp_path) / f"cam{cam}" / "overlays"
        out_dir.mkdir(parents=True, exist_ok=True)
        p = out_dir / f"{name}.png"
        arr = img if is_bgr else cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
        cv2.imwrite(str(p), arr)
        return p

    # rings/wires bind save_overlay at import time — patch every holder of the reference.
    monkeypatch.setattr("calibration.io_util.save_overlay", _save)
    monkeypatch.setattr("calibration.rings.save_overlay", _save)
    monkeypatch.setattr("calibration.wires.save_overlay", _save)
    yield
