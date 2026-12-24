"""Stage overlays must go where the CALLER says — never into the package install tree.

CALIB_OUT is derived from __file__: installed from the deb it resolves to
/opt/ocd-core/data/calibration_out, inside the read-only package tree, which is not the
rig's data dir. detect_rings()/detect_spokes() wrote there unconditionally on the FIRST line of the
solve, so on a rig whose service user cannot write /opt, every camera died before it was
calibrated:

    cam 0✗ [Errno 13] Permission denied: '/opt/ocd-core/data'

The suite never caught it because conftest's autouse guard patches save_overlay out of every
test. These tests deliberately restore the real one.
"""
import os

import pytest

import calibration.io_util as io_util
from calibration.autocalibrate import calibrate_camera_from_image
from calibration.io_util import averaged_empty_board
from calibration.tests.conftest import requires_certified

# grabbed at import, BEFORE conftest's autouse fixture patches it away
_REAL_SAVE_OVERLAY = io_util.save_overlay

pytestmark = [
    pytest.mark.skipif(os.geteuid() == 0, reason="root ignores the read-only bit"),
    requires_certified,
]


@pytest.fixture
def real_save_overlay(monkeypatch):
    """Undo conftest's guard: exercise the REAL overlay write path."""
    for holder in ("calibration.io_util", "calibration.rings", "calibration.wires"):
        monkeypatch.setattr(f"{holder}.save_overlay", _REAL_SAVE_OVERLAY)


@pytest.fixture
def readonly_install(tmp_path, monkeypatch):
    """Simulate the deb: CALIB_OUT resolves inside a package dir we cannot write."""
    install_root = tmp_path / "opt" / "ocd-core"
    install_root.mkdir(parents=True)
    install_root.chmod(0o555)
    monkeypatch.setattr(io_util, "CALIB_OUT", install_root / "data" / "calibration_out")
    return install_root


def test_overlays_follow_overlay_root_not_the_install_dir(tmp_path, real_save_overlay, readonly_install):
    """The trainer's case: calibration.json on the SD, overlays on the ramdisk."""
    out_root = tmp_path / "trainer-data" / "calibration"      # SD (writable)
    overlay_root = tmp_path / "shm" / "calib-overlays"        # ramdisk (writable)
    out_root.mkdir(parents=True)
    overlay_root.mkdir(parents=True)

    res = calibrate_camera_from_image(averaged_empty_board(0), 0,
                                      out_root=str(out_root), overlay_root=str(overlay_root))

    assert res["camera"] == 0
    assert (out_root / "cam0" / "calibration.json").exists()
    assert (overlay_root / "cam0" / "overlays" / "stage1_rings.png").exists()
    assert (overlay_root / "cam0" / "overlays" / "stage2_wires.png").exists()
    assert not (out_root / "cam0" / "overlays").exists()      # NOT next to the json
    assert not (readonly_install / "data").exists()           # NOT in the package tree


def test_overlay_root_defaults_to_out_root(tmp_path, real_save_overlay, readonly_install):
    """The offline repo tooling keeps its overlays next to the calibration it produced."""
    out_root = tmp_path / "cal"
    out_root.mkdir()

    calibrate_camera_from_image(averaged_empty_board(0), 0, out_root=str(out_root))

    assert (out_root / "cam0" / "calibration.json").exists()
    assert (out_root / "cam0" / "overlays" / "stage1_rings.png").exists()


def test_unwritable_overlay_dir_does_not_fail_the_calibration(tmp_path, real_save_overlay, readonly_install):
    """Defence in depth: an overlay is a debug artifact. When it cannot be written (read-only
    mount, full disk, a stale file in the way), the calibration itself must still land — a debug
    PNG must never be able to brick a rig's board."""
    out_root = tmp_path / "cal"
    (out_root / "cam0").mkdir(parents=True)
    (out_root / "cam0" / "overlays").write_text("not a directory")   # the dir cannot be made

    res = calibrate_camera_from_image(averaged_empty_board(0), 0, out_root=str(out_root))

    assert res["reproj_error_mm"] < 8.0
    assert len(res["homography"]) == 9
    assert (out_root / "cam0" / "calibration.json").exists()
