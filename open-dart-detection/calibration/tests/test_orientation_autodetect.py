"""Orientation from read numbers: which turn fits what was read, slot by slot."""
from calibration.board_model import SECTOR_ORDER
from calibration.orientation import propose_k


def test_propose_k_recovers_rotation():
    for true_k in (0, 3, 7, 13, 19):
        reads = {i: SECTOR_ORDER[(i + true_k) % 20] for i in range(20)}
        k, conf = propose_k(reads)
        assert k == true_k and conf == 1.0
    # even a few correct reads pin it
    reads = {2: SECTOR_ORDER[7], 9: SECTOR_ORDER[14], 14: SECTOR_ORDER[19]}   # all = slot+5
    assert propose_k(reads)[0] == 5


def test_number_crops_montage_shape():
    """The per-crop montage utility builds a labelled 5x4 montage without crashing (kept as a tool;
    not wired into the autodetect — see docs/CALIBRATION_ORIENTATION.md for why)."""
    import numpy as np
    from calibration.orientation import number_crops_montage
    frame = np.zeros((720, 1280, 3), np.uint8)
    H = np.eye(3)
    m = number_crops_montage(frame, H)
    assert m.ndim == 3 and m.shape[2] == 3
    assert m.shape[0] == 4 * (150 + 24 + 8) and m.shape[1] == 5 * (104 + 2 * 8)
