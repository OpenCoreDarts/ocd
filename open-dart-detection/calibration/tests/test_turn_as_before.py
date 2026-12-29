"""The turn of the board, taken over from the calibration before."""
import pytest

from calibration.frames import apply_rotation
from calibration.orientation import turn_as_before
from calibration.tests.synthetic_rig import Camera


def _cal(H, k=0, source="confirmed", **more):
    return {"homography": H.ravel().tolist(), "orientation": {"k": k, "source": source}, **more}


@pytest.mark.parametrize("before, now", [(0, 0), (3, 16), (12, 8)])
def test_the_20_stays_where_it_was(before, now):
    cam = Camera(210)
    was = _cal(apply_rotation(cam.H, (20 - before) % 20), before)
    assert turn_as_before(was, _cal(apply_rotation(cam.H, (20 - now) % 20), source="auto")) == now


@pytest.mark.parametrize("degrees, k", [(1.5, 6), (-2.5, 6), (8.0, None), (-9.0, None)])
def test_a_camera_that_went_too_far_since_then_says_nothing(degrees, k):
    """The camera swung around the board: up to a few degrees the field is still clear."""
    now = _cal(apply_rotation(Camera(210 + degrees).H, 14))
    assert turn_as_before(_cal(Camera(210).H), now) == k


@pytest.mark.parametrize("before", [
    None, {}, {"homography": [0.0] * 9, "orientation": {"k": 1, "source": "confirmed"}},
    _cal(Camera(210).H, 3, source="auto"), _cal(Camera(210).H, None)])
def test_only_a_confirmed_calibration_counts(before):
    assert turn_as_before(before, _cal(Camera(210).H)) is None
