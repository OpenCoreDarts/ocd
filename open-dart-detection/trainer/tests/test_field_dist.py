"""Distance from a board point to a field, as the wire-refiner distance shadow uses it."""
import math

from calibration.board_model import SECTOR_ORDER
from trainer.field_mass import FIELD_NAMES, field_of


def _fid(name):
    return FIELD_NAMES.index(name)


def test_a_point_inside_the_target_field_is_distance_zero():
    from trainer.field_dist import dist_to_field
    # Treble 20 centre: 20 sits at +90 deg, the treble ring is 99-107 mm.
    assert field_of(0.0, 103.0) == _fid("T20")
    assert dist_to_field(0.0, 103.0, _fid("T20")) == 0.0


def test_case_two_step3_point_to_treble_one_is_about_34_5_mm():
    from trainer.field_dist import dist_to_field
    x, y = -13.68, 121.91
    assert field_of(x, y) == _fid("SO20")
    d = dist_to_field(x, y, _fid("T1"))
    assert abs(d - 34.5) < 0.05


def test_case_one_outer_single_20_to_outer_single_5_is_about_10_mm():
    from trainer.field_dist import dist_to_field
    x, y = -7.76, 113.21
    assert field_of(x, y) == _fid("SO20")
    d = dist_to_field(x, y, _fid("SO5"))
    assert abs(d - 10.0) < 0.05


def test_a_point_half_a_millimetre_across_the_20_1_wire_is_half_a_millimetre_from_single_20():
    from trainer.field_dist import dist_to_field
    # 20/1 wire sits at 81 deg. A point in outer-single 1 whose perpendicular gap to that
    # wire is 0.5 mm, inside the outer-single ring so the nearest point of SO20 is on the wire.
    r = 130.0
    wire = math.radians(90.0 - 18.0 * SECTOR_ORDER.index(20) - 9.0)
    ang = wire - math.asin(0.5 / r)
    x, y = r * math.cos(ang), r * math.sin(ang)
    assert field_of(x, y) == _fid("SO1")
    d = dist_to_field(x, y, _fid("SO20"))
    assert abs(d - 0.5) < 1e-6
