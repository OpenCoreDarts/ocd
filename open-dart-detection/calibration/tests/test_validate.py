import numpy as np
from calibration.validate import score_anchor


def test_score_anchor_with_identity_like_calibration():
    # calibration that maps pixel == board-mm; tip at (0,103) => T20 in all cams.
    calibs = {c: {"homography": list(np.eye(3).ravel()), "orientation": {"resolved": True}}
              for c in range(3)}
    entry = {"score": "T20", "tips": [[0.0, 103.0], [0.0, 103.0], [0.0, 103.0]]}
    res = score_anchor(entry, calibs)
    assert res["expected"] == "T20"
    assert res["fusion"]["fused_average"] == "T20"
    assert res["fused_correct"] is True
