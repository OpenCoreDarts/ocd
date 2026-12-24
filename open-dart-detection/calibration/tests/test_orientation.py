import numpy as np
from calibration.board_model import SECTOR_ORDER
from calibration.orientation import best_rotation_for_reads, apply_rotation


def test_best_rotation_aligns_reads_to_canonical_sequence():
    # Simulate near-perfect reads already in canonical order but shifted by 5 slots.
    shift = 5
    reads = {(i + shift) % 20: SECTOR_ORDER[i] for i in range(20)}
    k, conf = best_rotation_for_reads(reads)
    assert k == (-shift) % 20 or k == (20 - shift) % 20
    assert conf > 0.9


def test_apply_rotation_composes_board_space_rotation():
    H = np.eye(3)
    H2 = apply_rotation(H, k=1)  # rotate board by +18 deg
    import math
    p = np.array([170.0, 0.0, 1.0])
    out = H2 @ p
    out = out[:2] / out[2]
    ang = math.degrees(math.atan2(out[1], out[0]))
    assert abs(ang - 18.0) < 1e-3 or abs(ang + 342.0) < 1e-3
