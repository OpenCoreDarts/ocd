import numpy as np

from calibration.io_util import averaged_empty_board, load_anchors
from calibration.tests.conftest import requires_certified


@requires_certified
def test_averaged_empty_board_shape():
    img = averaged_empty_board(0)  # cam0
    assert img.shape == (720, 1280, 3)
    assert img.dtype == np.uint8


@requires_certified
def test_load_anchors_has_four_distinct_positions():
    anchors = load_anchors()
    scores = {a["score"] for a in anchors if not a["multi"]}
    assert {"T20", "D19", "BULL", "T12"}.issubset(scores)
    # each anchor carries per-camera centroids
    a0 = anchors[0]
    assert len(a0["centroids"]) == 3
