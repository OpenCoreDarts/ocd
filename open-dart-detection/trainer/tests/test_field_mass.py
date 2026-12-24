"""The rig reads the segment from the model's heatmap: one numpy matrix per calibration folds the
rig-frame map into the 83 board fields, and a dot is snapped into the field the head names.
Torch is available to the TESTS (to pin the rig copy against model.seg_board); trainer code never
imports it."""
import math

import numpy as np
import pytest

from trainer.field_mass import (FIELD_NAMES, MISS_FIELD, N_FIELDS, build_field_matrix, field_of,
                                read_fields, snap_into_field)

T20 = 22 + 19
SO20 = 42 + 19
D1 = 62 + 0


def test_vocabulary_matches_the_training_side():
    from model.seg_board import MISS_ID, N_CLASSES, VOCAB
    assert N_FIELDS == N_CLASSES and MISS_FIELD == MISS_ID
    assert list(FIELD_NAMES) == list(VOCAB)


def test_field_of_matches_seg_board_vocab():
    import torch
    from model.seg_board import board_field_ids
    rng = np.random.default_rng(1)
    r = rng.uniform(0, 230, 4000)
    a = rng.uniform(-math.pi, math.pi, 4000)
    x, y = r * np.cos(a), r * np.sin(a)
    want = board_field_ids(torch.from_numpy(x), torch.from_numpy(y)).numpy()
    got = np.array([field_of(float(xi), float(yi)) for xi, yi in zip(x, y)])
    assert (got == want).all()


def test_field_matrix_matches_training_matrix_at_phi_zero():
    from model.seg_board import build_board_soft_M
    M = build_field_matrix(56, 200.0, 0.0, k=8)
    assert M.shape == (56 * 56, N_FIELDS) and M.dtype == np.float32
    assert np.allclose(M.sum(1), 1.0, atol=1e-5)
    # Subsamples on the diagonal x == y < 0 sit exactly on the 7/16 wire (225 degrees, a rounding
    # tie at sector index 12.5); torch's float32 grid and numpy's float64 one break the tie
    # differently in a few cells (three on one machine, four on the CI runner: the tie falls with
    # the platform's libm). Nothing off that diagonal may differ.
    d = np.abs(M - build_board_soft_M(56, 200.0, K=8).numpy())
    bad = np.where(d.max(1) > 1e-6)[0]
    assert len(bad) <= 8, bad
    for c in bad:
        row, col = divmod(int(c), 56)
        assert row + col == 55 and col < 28, "only diagonal cells on the 7/16 wire may differ"


def _delta(G, E, x_mm, y_mm):
    p = np.zeros((G, G), np.float32)
    col = int((x_mm + E) / (2 * E) * G)
    row = int((E - y_mm) / (2 * E) * G)
    p[row, col] = 1.0
    return p


@pytest.mark.parametrize("phi", [8.494, 25.979, 57.828])
def test_delta_heatmap_reads_true_field_through_phi(phi):
    """A delta at the RIG-frame image of a board point reads the board point's field."""
    from calibration.frames import rotate_points
    G, E = 56, 200.0
    M = build_field_matrix(G, E, phi)
    rng = np.random.default_rng(int(phi * 10))
    checked = 0
    for _ in range(400):
        r, t = rng.uniform(60, 165), rng.uniform(-math.pi, math.pi)
        xb, yb = r * math.cos(t), r * math.sin(t)
        near = any(abs(r - w) < 10 for w in (6.35, 15.9, 99, 107, 162, 170))
        ang = (90 - math.degrees(t)) / 18
        near |= (0.5 - abs(ang - round(ang))) * 18 * math.radians(1) * r < 10
        if near:
            continue
        xr, yr = rotate_points(np.array([[xb, yb]]), -phi)[0]          # board -> rig
        got = read_fields(_delta(G, E, xr, yr), M)
        assert got["field"] == field_of(xb, yb), (phi, xb, yb, got)
        checked += 1
    assert checked > 20


def test_read_fields_returns_top_two_and_masses():
    G, E = 56, 200.0
    M = build_field_matrix(G, E, 0.0)
    p = 0.7 * _delta(G, E, 0.0, 103.0) + 0.3 * _delta(G, E, 0.0, 130.0)      # T20 and SO20
    out = read_fields(p, M)
    assert out["field"] == T20 and out["name"] == "T20"
    assert out["second"] == SO20
    assert 0.6 < out["mass"] <= 0.75 and 0.25 <= out["second_mass"] < 0.4
    assert isinstance(out["mass"], float)


def test_snap_leaves_inside_points_alone():
    assert snap_into_field({"x": 3.0, "y": 130.0}, SO20) == {"x": 3.0, "y": 130.0}


def test_snap_moves_outer_single_into_treble_by_radius_only():
    pt = snap_into_field({"x": 0.0, "y": 110.0}, T20)
    assert pt["x"] == pytest.approx(0.0, abs=1e-9)
    assert pt["y"] == pytest.approx(106.5)
    assert field_of(pt["x"], pt["y"]) == T20


def test_snap_to_miss_lands_at_170_5():
    pt = snap_into_field({"x": 0.0, "y": 160.0}, MISS_FIELD)
    assert math.hypot(pt["x"], pt["y"]) == pytest.approx(170.5)
    assert field_of(pt["x"], pt["y"]) == MISS_FIELD
    far = snap_into_field({"x": 0.0, "y": 190.0}, MISS_FIELD)
    assert far == {"x": 0.0, "y": 190.0}


def test_snap_across_sectors_rotates_to_the_wedge_edge():
    pt = snap_into_field({"x": 0.0, "y": 130.0}, D1)                        # 90 deg, SO20 -> D1 (centre 72)
    assert math.degrees(math.atan2(pt["y"], pt["x"])) == pytest.approx(80.5)
    assert math.hypot(pt["x"], pt["y"]) == pytest.approx(162.5)
    assert field_of(pt["x"], pt["y"]) == D1


def test_snap_into_the_bull():
    pt = snap_into_field({"x": 0.0, "y": 20.0}, 0)
    assert math.hypot(pt["x"], pt["y"]) == pytest.approx(6.35 - 0.5)
    assert field_of(pt["x"], pt["y"]) == 0
