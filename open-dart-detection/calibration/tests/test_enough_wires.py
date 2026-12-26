"""How many wires a camera must see. 18 of 20 are enough. 16 and 17 count only when everything else that can be
measured in the picture agrees: both rings and the colour change across the wires.

Missing wires leave the solve free to slip. The rings alone cannot tell: a fit that is 7.5 mm off can still draw both
rings on the metal all the way round. The colours to the left and right of each wire can."""
import copy
from pathlib import Path

import numpy as np
import pytest

from calibration.wire_color_check import enough_wires, wire_color_flips
from model import constants

BOARDS = Path(__file__).resolve().parents[1] / "testdata" / "boards"
RINGS = {"triple_outer": {"flips": 20, "same": 0, "colored_same": 0, "mean_score": 0.5},
         "double_outer": {"flips": 19, "same": 0, "colored_same": 0, "mean_score": 0.5}}
COLORS = {"triple": 19, "double": 20}


def _with(d, value, *path):
    d = copy.deepcopy(d)
    at = d
    for k in path[:-1]:
        at = at[k]
    at[path[-1]] = value
    return d


@pytest.mark.parametrize("wires", [16, 17])
def test_a_camera_with_16_or_17_wires_counts_when_rings_and_colours_agree(wires):
    assert enough_wires(wires, RINGS, COLORS)


@pytest.mark.parametrize("wires", [18, 19, 20])
def test_from_18_wires_on_nothing_else_is_asked_here(wires):
    assert enough_wires(wires, None, None)


@pytest.mark.parametrize("wires", [0, 12, 15])
def test_below_16_nothing_makes_up_for_the_missing_wires(wires):
    assert not enough_wires(wires, RINGS, COLORS)


@pytest.mark.parametrize("rings, colors", [
    (_with(RINGS, 18, "triple_outer", "flips"), COLORS),
    (_with(RINGS, 18, "double_outer", "flips"), COLORS),
    (_with(RINGS, 1, "triple_outer", "colored_same"), COLORS),
    (_with(RINGS, 1, "double_outer", "colored_same"), COLORS),
    (RINGS, _with(COLORS, 18, "triple")),
    (RINGS, _with(COLORS, 18, "double")),
])
def test_one_weak_sign_is_enough_to_refuse(rings, colors):
    assert not enough_wires(17, rings, colors)


@pytest.mark.parametrize("rings, colors", [
    (None, COLORS), ({}, COLORS), (RINGS, None), (RINGS, {}),
    (RINGS, {"triple": 20}), (RINGS, {"double": 20}), (RINGS, {"triple": 20, "double": None}),
    ({"triple_outer": RINGS["triple_outer"]}, COLORS),
    (_with(RINGS, None, "triple_outer", "flips"), COLORS),
    (_with(RINGS, None, "double_outer", "colored_same"), COLORS),
])
def test_what_was_not_measured_never_counts_as_agreeing(rings, colors):
    assert not enough_wires(17, rings, colors)


def test_the_limits_are_the_shared_ones():
    d = enough_wires.__kwdefaults__
    assert d == {"min_wires": constants.CAL_MIN_WIRES, "min_confirmed": constants.CAL_MIN_WIRES_CONFIRMED,
                 "confirm_flips": constants.CAL_CONFIRM_FLIPS}
    assert (constants.CAL_MIN_WIRES, constants.CAL_MIN_WIRES_CONFIRMED, constants.CAL_CONFIRM_FLIPS) == (18, 16, 19)


def test_the_colour_changes_are_read_off_the_audit():
    audit = {"triple": {"flips": 17, "same": 2}, "double": {"flips": 20}, "single": {"flips": 11}}
    assert wire_color_flips(audit) == {"triple": 17, "double": 20}
    assert wire_color_flips({}) == {"triple": 0, "double": 0}


def _solve_without(monkeypatch, tmp_path, board, cam, hidden):
    """A real board picture, solved as if some of its wires had not been found."""
    from PIL import Image

    import calibration.align_blueprint as ab
    from calibration.autocalibrate import calibrate_camera_from_image
    path = next(BOARDS.glob(board)) / cam
    find = ab._wire_angles_from_spokes
    monkeypatch.setattr(ab, "_wire_angles_from_spokes",
                        lambda *a, **k: [x for i, x in enumerate(find(*a, **k)) if i not in hidden])
    return calibrate_camera_from_image(np.asarray(Image.open(path).convert("RGB")), 0, out_root=tmp_path)


def test_a_good_solve_with_16_wires_counts(monkeypatch, tmp_path):
    res = _solve_without(monkeypatch, tmp_path, "rig-c", "cam2.png", (0, 5, 10, 15))
    assert res["wires"]["n_detected"] == 16
    assert enough_wires(16, res["rings_gate"], res["wire_colors"])


def test_a_solve_that_slipped_is_refused_although_its_rings_are_perfect(monkeypatch, tmp_path):
    res = _solve_without(monkeypatch, tmp_path, "rig-n?-*", "cam1.png", (0, 7, 13))
    assert res["wires"]["n_detected"] == 16
    assert {k: v["flips"] for k, v in res["rings_gate"].items()} == {"triple_outer": 20, "double_outer": 20}
    assert not enough_wires(16, res["rings_gate"], res["wire_colors"])


def test_only_the_wires_the_solve_used_are_counted(monkeypatch, tmp_path):
    """A wire that meets no ring gives no point: counted all the same, a solve on 17 wires passed as one on 18."""
    import calibration.align_blueprint as ab
    real = ab._anchors_from_wires_and_ellipses
    monkeypatch.setattr(ab, "_anchors_from_wires_and_ellipses",
                        lambda *a: tuple(p[2:] for p in real(*a)))
    res = _solve_without(monkeypatch, tmp_path, "rig-c", "cam2.png", ())
    assert res["wires"]["n_detected"] == 18
