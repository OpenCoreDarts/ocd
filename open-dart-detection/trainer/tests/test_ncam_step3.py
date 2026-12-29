"""Step 3 from the pictures to the scored field on boards with two, four and more cameras.

The per-camera model is replaced by a stand-in that reads the dart's point off the picture difference:
these tests are about which camera goes where and who outvotes whom, not about the model's eyes."""
import math

import numpy as np
import pytest

from calibration.tests.synthetic_rig import pictures, ring
from trainer.field_mass import field_of
from trainer.pipeline.geom_arbiter import GeomArbiter
from trainer.pipeline.step3_shadow import Step3Shadow

QUARTERS = (45, 135, 225, 315)
TIPS = [(62.0, -71.0), (0.0, 103.0), (-120.0, 30.0), (104.0, 8.0), (-40.0, -92.0), (28.0, 34.0)]


class PointFinder:
    """PerCamORT's shape: (V, 11, S, S) in, one point and one certainty per view out."""
    sess = None

    def predict(self, x):
        tips, conf = [], []
        for v in x:
            ys, xs = np.nonzero(v[6:9].max(0) > 0.16)
            if len(xs) < 40:
                tips.append((80.0, 80.0))
                conf.append(0.0)
                continue
            along = xs * v[9, 0, 0] + ys * v[10, 0, 0]          # board-ward: the tip end of the dart
            far = np.argsort(along)[-6:]
            tips.append((float(np.median(xs[far])), float(np.median(ys[far]))))
            conf.append(0.9)
        return np.asarray(tips), None, np.asarray(conf)


class Refiner:
    """Three places, like the installed file. Keeps what it was fed and agrees with the point."""
    n_views = 3

    def __init__(self):
        self.fed = []

    def predict(self, inputs):
        self.fed.append(inputs)
        return {"probs": np.eye(6)[0]}


def _score(cams, tip, tmp_path, true=None, hidden=(), withheld=()):
    H = {c: cam.H for c, cam in cams.items()}
    ref = Refiner()
    s3 = Step3Shadow("live", __file__, __file__, lambda: (H, {}), lambda *a, **k: None,
                     session_factory=lambda p: PointFinder(), refiner_factory=lambda p: ref)
    s3.withheld_fn = lambda: list(withheld)
    arb = GeomArbiter(str(tmp_path), True, lambda: (H, {}, 0.0), lambda *a, **k: None, seed="s", tip_share=1.0,
                      deadline_ms=60000)
    arb.arm = "d"
    before, after = pictures(true or cams), pictures(true or cams, tips=[tip], hidden=hidden)
    served, stamp, no_position, _ = s3.score_live(after, before, arb, cal_key="k",
                                                  start_geom_fn=lambda: arb.start(after, before, cal_key="k"))
    return served, stamp, no_position, ref


@pytest.mark.parametrize("cams", [ring(90, 210), ring(90, 210, 330), ring(*QUARTERS), ring(*QUARTERS, ids=(0, 1, 3, 6)),
                                  ring(0, 72, 144, 216, 288)], ids=["two", "three", "four", "ids-with-gaps", "five"])
@pytest.mark.parametrize("tip", TIPS)
def test_a_dart_scores_where_it_sits(cams, tip, tmp_path):
    served, stamp, no_position, _ = _score(cams, tip, tmp_path)
    assert not no_position and math.hypot(served["x"] - tip[0], served["y"] - tip[1]) < 3.0, stamp["step3"]
    assert stamp["step3"]["cams"] == len(cams)


@pytest.mark.parametrize("hw", [(480, 640), (1080, 1920)])
def test_other_picture_sizes(hw, tmp_path):
    served, _, _, _ = _score(ring(*QUARTERS, hw=hw), (62.0, -71.0), tmp_path)
    assert math.hypot(served["x"] - 62.0, served["y"] + 71.0) < 5.0


@pytest.mark.parametrize("blind", range(4))
def test_one_covered_camera_changes_nothing(blind, tmp_path):
    for tip in TIPS[:3]:
        served, stamp, _, _ = _score(ring(*QUARTERS), tip, tmp_path, hidden=(blind,))
        assert math.hypot(served["x"] - tip[0], served["y"] - tip[1]) < 3.0, stamp["step3"]


@pytest.mark.parametrize("bumped", range(4))
@pytest.mark.parametrize("angle", (0, 90))
def test_one_bumped_camera_is_outvoted(bumped, angle, tmp_path):
    a = math.radians(QUARTERS[bumped] + angle)
    bent = ring(*QUARTERS, shift={bumped: (40 * math.cos(a), 40 * math.sin(a))})
    for tip in TIPS[:3]:
        served, stamp, _, _ = _score(bent, tip, tmp_path, true=ring(*QUARTERS))
        assert served is not None and math.hypot(served["x"] - tip[0], served["y"] - tip[1]) < 5.0, stamp["step3"]


def test_a_camera_known_to_have_moved_is_not_asked(tmp_path):
    bent = ring(*QUARTERS, shift={2: (40.0, 0.0)})
    served, stamp, _, ref = _score(bent, (62.0, -71.0), tmp_path, true=ring(*QUARTERS), withheld=(2,))
    assert math.hypot(served["x"] - 62.0, served["y"] + 71.0) < 3.0
    assert stamp["step3"]["withheld"] == [2] and stamp["step3"]["cams"] == 3


def test_the_refiner_gets_the_three_cameras_that_see_the_dart(tmp_path):
    _, _, _, ref = _score(ring(*QUARTERS), (62.0, -71.0), tmp_path, hidden=(1,))
    fed = ref.fed[-1]
    assert fed["img"].shape == (3, 12, 96, 96) and (fed["cam_meta"][:, 0] == 1).all()
    seen = [float(np.abs(v[0:3] - v[3:6]).max()) for v in fed["img"]]
    assert min(seen) > 0.3, "a view without the dart took a place"


def test_the_field_is_the_dart_s_field(tmp_path):
    for tip in TIPS:
        _, stamp, _, _ = _score(ring(*QUARTERS), tip, tmp_path)
        assert stamp["step3"]["step3"] == field_of(*tip), tip


# ---- the row the geometry leaves -------------------------------------------------------------------

def test_three_tight_lines_of_a_four_camera_board_are_no_answer_by_themselves():
    """The estimator decides there: two of the lines may be the same line, seen from both sides."""
    from model.geometry_tip import CamLine, GeomEstimate
    from trainer.pipeline.geom_shadow import shadow_row
    cams = [CamLine(c, 100, 0.9, None, None) for c in range(4)]
    est = GeomEstimate(np.array([1.0, 2.0]), 0.5, 3, cams=cams)
    assert not shadow_row(est, None, 0.0, 0, 1.0)["answered"]
    est.answered = True
    assert shadow_row(est, None, 0.0, 0, 1.0)["answered"]
    est.answered, est.cams = False, cams[:3]
    assert shadow_row(est, None, 0.0, 0, 1.0)["answered"], "three cameras: as before"


def test_the_arbiter_asks_every_camera_of_the_board(tmp_path):
    asked = []

    def estimate(cur, prev, Hc, Ud, cams, **kw):
        asked.append(cams)
    H = {c: cam.H for c, cam in ring(*QUARTERS).items()}
    arb = GeomArbiter(str(tmp_path), True, lambda: (H, {}, 0.0), lambda *a, **k: None, estimate_fn=estimate, seed="s")
    arb.arm = "d"
    arb.start({}, {}, cal_key="k").done.wait(5)
    assert asked == [(0, 1, 2, 3)]
