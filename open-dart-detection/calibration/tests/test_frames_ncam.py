"""Calibration identity and geometry for boards with two, three, four or more cameras."""
import hashlib
from pathlib import Path

import numpy as np
import pytest

from calibration.frames import (LEGACY_EXPECTED_ID, calibration_id, camera_azimuth_deg, composed, has_calibration,
                                rig_homographies)
from calibration.tests.conftest import requires_legacy_cal
from calibration.tests.synthetic_rig import ring, write_calibration

ROOT = Path(__file__).resolve().parents[2]


@requires_legacy_cal
def test_the_three_camera_id_is_unchanged():
    assert calibration_id(ROOT / "data" / "calibration") == LEGACY_EXPECTED_ID
    assert calibration_id(ROOT / "data" / "calibration", cams=(0, 1, 2)) == LEGACY_EXPECTED_ID


def test_every_camera_of_the_board_is_part_of_the_id(tmp_path):
    root = write_calibration(tmp_path, ring(45, 135, 225, 315))
    raw = b"".join((tmp_path / ("cam%d" % c) / "calibration.json").read_bytes() for c in range(4))
    assert calibration_id(root, cams=(0, 1, 2, 3)) == hashlib.sha256(raw).hexdigest()[:16]
    assert calibration_id(root, cams=(3, 1, 0, 2)) == calibration_id(root, cams=(0, 1, 2, 3)), "order of naming"
    before = calibration_id(root, cams=(0, 1, 2, 3))
    write_calibration(tmp_path, {3: ring(300)[0]})
    assert calibration_id(root, cams=(0, 1, 2, 3)) != before


def test_a_leftover_fourth_camera_does_not_change_a_three_camera_board(tmp_path):
    root = write_calibration(tmp_path, ring(90, 198, 324))
    before = calibration_id(root)
    write_calibration(tmp_path, {3: ring(10)[0]})
    assert calibration_id(root) == before


def test_a_missing_camera_has_no_id(tmp_path):
    root = write_calibration(tmp_path, ring(45, 135, 225))
    with pytest.raises(FileNotFoundError):
        calibration_id(root, cams=(0, 1, 2, 3))
    with pytest.raises(ValueError):
        calibration_id(root, cams=())
    assert has_calibration(root, (0, 1, 2)) and not has_calibration(root, (0, 1, 2, 3))
    assert not has_calibration(root, ()), "a board without cameras is not calibrated"


def test_four_cameras_a_quarter_turn_apart_and_ids_with_a_gap(tmp_path):
    cams = ring(45, 135, 225, 315, ids=(0, 1, 3, 5))
    root = write_calibration(tmp_path, cams)
    for c, cam in cams.items():
        assert camera_azimuth_deg(root, c) == pytest.approx(cam.azimuth, abs=0.01)
    Hc, order, phi = rig_homographies(root, cams=(0, 1, 3, 5))
    assert set(Hc) == {0, 1, 3, 5} and sorted(order) == [0, 1, 3, 5]
    u, v = cams[3].project(30.0, -70.0)
    p = np.linalg.inv(Hc[3]) @ np.r_[np.array([[np.cos(np.radians(-phi)), -np.sin(np.radians(-phi))],
                                              [np.sin(np.radians(-phi)), np.cos(np.radians(-phi))]]) @ [30.0, -70.0], 1.0]
    assert np.allclose(p[:2] / p[2], [u, v], atol=1e-6)


def test_an_unconfirmed_fourth_camera_reads_as_not_turned(tmp_path):
    cams = ring(45, 135, 225, 315)
    root = write_calibration(tmp_path, cams, confirmed=False)
    assert np.allclose(composed(root, 3), cams[3].H)


def test_the_ring_is_a_real_camera_model():
    """The barrel of a dart lies away from the camera on the board plane, its tip does not move."""
    for cam in ring(45, 135, 225, 315).values():
        def on_board(px):
            v = cam.H @ np.r_[px, 1.0]
            return v[:2] / v[2]
        tip, back = on_board(cam.project(20, 60, 0)), on_board(cam.project(20, 60, 100))
        assert np.allclose(tip, [20, 60], atol=1e-6)
        toward = np.array([np.cos(np.radians(cam.azimuth)), np.sin(np.radians(cam.azimuth))])
        assert float((back - tip) @ toward) < -30.0
