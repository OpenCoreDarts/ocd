from calibration.fusion import fuse


def test_fused_average_and_vote_agree_when_cameras_agree():
    # three cameras all put the dart at ~(0,103)mm => T20
    per_cam = [(0.0, 103.0), (1.0, 102.0), (-1.0, 104.0)]
    res = fuse(per_cam)
    assert res["per_camera"] == ["T20", "T20", "T20"]
    assert res["fused_average"] == "T20"
    assert res["majority_vote"] == "T20"


def test_majority_vote_outvotes_one_outlier():
    per_cam = [(0.0, 103.0), (0.0, 103.0), (0.0, 50.0)]  # two T20, one S20
    res = fuse(per_cam)
    assert res["majority_vote"] == "T20"


def test_none_cameras_skipped():
    res = fuse([(0.0, 103.0), None, (0.0, 103.0)])
    assert res["per_camera"][1] is None
    assert res["fused_average"] == "T20"
