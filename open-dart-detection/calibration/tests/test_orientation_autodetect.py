"""Orientation autodetect core: reads -> k mapping (shared by OCR / VLM / manual) + sector annotation."""
import numpy as np

from calibration.board_model import SECTOR_ORDER
from calibration.orientation import annotate_sectors, propose_k, sector_label_points


def test_propose_k_recovers_rotation():
    for true_k in (0, 3, 7, 13, 19):
        reads = {i: SECTOR_ORDER[(i + true_k) % 20] for i in range(20)}
        k, conf = propose_k(reads)
        assert k == true_k and conf == 1.0
    # even a few correct reads pin it
    reads = {2: SECTOR_ORDER[7], 9: SECTOR_ORDER[14], 14: SECTOR_ORDER[19]}   # all = slot+5
    assert propose_k(reads)[0] == 5


def test_sector_label_points_and_annotate():
    H = np.array([[1, 0, -200], [0, 1, -200], [0, 0, 1.0]])   # mm origin -> image (200,200)
    pts = sector_label_points(H, radius_mm=150)
    assert len(pts) == 20 and all(50 <= x <= 350 and 50 <= y <= 350 for x, y in pts.values())
    out = annotate_sectors(np.zeros((400, 400, 3), np.uint8), H)
    assert out.shape == (400, 400, 3) and out.sum() > 0   # labels drawn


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
