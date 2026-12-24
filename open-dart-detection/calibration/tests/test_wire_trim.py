"""Over-count trim in wire gap-filling: drop the GENUINE end of the tightest gap.

The rule was written down but the code dropped the first of the pair in both branches of an
if/else, so an (interpolated, genuine) pair lost its interpolation instead.
"""
from calibration.wires import _trim_pairs


def _evenly(n, skip=()):
    return [(i * 360.0 / n, False) for i in range(n) if i not in skip]


def test_genuine_end_goes_when_it_comes_second():
    pairs = _evenly(20)
    pairs.insert(3, (pairs[2][0] + 1.0, False))     # crowding genuine peak, second of the pair
    pairs[2] = (pairs[2][0], True)                  # ...next to an interpolated angle
    _trim_pairs(pairs, 20)
    assert len(pairs) == 20
    assert (36.0, True) in pairs, "the interpolated angle must survive"
    assert all(a != 37.0 for a, _ in pairs), "the crowding genuine peak must go"


def test_genuine_end_goes_when_it_comes_first():
    pairs = _evenly(20)
    pairs.insert(3, (pairs[2][0] + 1.0, True))
    _trim_pairs(pairs, 20)
    assert (37.0, True) in pairs and (36.0, False) not in pairs


def test_same_kind_pair_drops_the_first():
    pairs = _evenly(20)
    pairs.insert(3, (37.0, False))
    _trim_pairs(pairs, 20)
    assert (37.0, False) in pairs and (36.0, False) not in pairs


def test_at_or_under_n_is_untouched():
    pairs = _evenly(20, skip=(5,))
    before = list(pairs)
    _trim_pairs(pairs, 20)
    assert pairs == before
