"""A camera whose projected RINGS are off the metal must be REJECTED — but a ring that is ON
the metal where the colour simply can't be read must be ACCEPTED.

Two real events shaped this gate:

1. A calibration shipped with cam2 at 10.14 mm whose rings were nowhere
   near the metal (triple 11/20, double 16/20). reproj alone (bar 12.0) let it through, because
   in the OLD solve reproj was the solver's own objective. So we added a ring-crossing check:
   sample both sides of each projected ring — a correct ring separates two colours ("flip"), a
   ring lost off the metal reads the same on both sides.

2. A GEOMETRICALLY EXCELLENT calibration (cam0 1.6 mm, ring visibly on
   the spider) was rejected because 3 crossings on the double read white-on-both-sides — where the
   ring crosses the printed "winmau/20" text and washed-out lower beds. There is no colour to read
   there; the ring is correct. The first gate (flips>=18, same<=1) counted "can't read here" as
   "ring is wrong" and false-rejected a good board.

The fix, and the framing ("if we detect 18/20, every kid could draw the missing 2"):
the board is a rigid known figure. A STRONG MAJORITY of clean flips plus a good junction-fit
residual already proves the ring is on the metal; the handful of crossings where the colour is
unreadable (white/black on both sides) are DRAWN by the rigid model, not independently confirmed —
so they abstain, they do not fail. Only a crossing that sits confidently INSIDE a coloured bed
(red/green on a side) is real evidence of off-metal.

Discriminator, measured on the actual frames:
    good cam0 double: flips 17, the 3 non-flips all W|W -> ON metal, accept
    disaster triple: flips 2, 18 non-flips all W/K -> OFF metal, reject
The flip COUNT separates them by a mile; the colour of the non-flips does not.
"""
import trainer.routes.calibrate as calmod
from trainer import params


def _acceptable(cam_report):
    return calmod._camera_acceptable(cam_report)


def _cam(reproj, wires=20, interp=0, triple=None, double=None, ok=True):
    """triple/double = (flips, colored_same). Non-flip crossings default to unreadable
    (white/black), i.e. colored_same=0."""
    triple = triple or (20, 0)
    double = double or (20, 0)
    return {
        "cam": 2, "ok": ok, "reproj_mm": reproj, "wires": wires, "interp": interp,
        "rings_gate": {
            "triple_outer": {"flips": triple[0], "colored_same": triple[1], "mean_score": 0.5},
            "double_outer": {"flips": double[0], "colored_same": double[1], "mean_score": 0.5},
        },
    }


def test_the_off_metal_disaster_is_rejected():
    """ann cam2 10.14 mm: triple 2 flips, double 12 — a ring lost off the metal."""
    assert _acceptable(_cam(10.1, triple=(2, 0), double=(12, 0))) is False


def test_geometrically_good_ring_with_unreadable_crossings_is_accepted():
    """Cam0: 1.6 mm, double 17 flips, 3 W|W over printed text — ON the metal."""
    assert _acceptable(_cam(1.6, triple=(19, 0), double=(17, 0))) is True
    # Cam2: double 18 flips, 2 W|W over washed beds — also on the metal.
    assert _acceptable(_cam(3.4, triple=(20, 0), double=(18, 0))) is True


def test_all_clean_still_passes():
    assert _acceptable(_cam(1.7)) is True


def test_a_ring_confidently_inside_a_colored_bed_is_rejected():
    """Even with enough flips, a couple of crossings sitting IN a red/green bed means the ring
    clipped into the double there — real off-metal, not an unreadable patch."""
    assert _acceptable(_cam(2.0, double=(17, 2))) is False


def test_too_few_flips_is_rejected_even_if_no_colored_same():
    """A ring mostly reading white/black (few flips) is not confirmed on the metal, however
    'innocent' each individual crossing looks — this is the disaster's signature."""
    assert _acceptable(_cam(2.0, triple=(12, 0))) is False


def test_existing_fit_criteria_still_apply():
    assert _acceptable(_cam(99.0)) is False                 # reproj
    assert _acceptable(_cam(2.0, wires=params._CAL_MIN_WIRES - 1)) is False
    assert _acceptable(_cam(2.0, interp=1)) is False
    assert _acceptable(_cam(2.0, ok=False)) is False


def test_missing_rings_gate_is_not_silently_accepted():
    c = _cam(2.0)
    del c["rings_gate"]
    assert _acceptable(c) is False


def test_limits_are_reported_to_the_operator():
    src = open(calmod.__file__.replace(".pyc", ".py")).read()
    assert "min_ring_flips" in src and "max_colored_same" in src
