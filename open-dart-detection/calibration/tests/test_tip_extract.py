from calibration.tip_extract import extract_tip, build_validation_tips
from calibration.io_util import load_anchors
from calibration.tests.conftest import requires_certified


@requires_certified
def test_extract_tip_returns_point_in_frame():
    a = next(x for x in load_anchors() if x["score"] == "BULL")
    pt = extract_tip(a["dir"], 0, a["session"])
    assert pt is None or (0 <= pt[0] < 1280 and 0 <= pt[1] < 720)


@requires_certified
def test_build_validation_tips_has_entries():
    tips = build_validation_tips()
    assert len(tips) >= 4
    assert all(len(e["tips"]) == 3 for e in tips)


@requires_certified
def test_dart_blob_returns_points_and_frame():
    from calibration.tip_extract import dart_blob

    a = next(x for x in load_anchors() if x["score"] == "BULL")
    res = dart_blob(a["dir"], 0, a["session"])
    assert res is not None
    pts, rgb = res
    assert pts.ndim == 2 and pts.shape[1] == 2 and len(pts) >= 5
    assert rgb.shape == (720, 1280, 3)
    # (x, y) pixel coordinates inside the frame
    assert pts[:, 0].max() < 1280 and pts[:, 1].max() < 720


def test_dart_blob_missing_files_returns_none():
    from calibration.tip_extract import dart_blob

    assert dart_blob("/nonexistent/dir", 0, "capture-s1c57") is None


@requires_certified
def test_build_validation_tips_includes_lines():
    tips = build_validation_tips()
    for e in tips:
        assert "lines" in e and len(e["lines"]) == 3
        for ln in e["lines"]:
            if ln is None:
                continue
            assert set(ln) == {"point", "dir", "confidence"}
            assert 0.0 <= ln["confidence"] <= 1.0
