"""Method-selection tests for the hybrid (line | point) scorer on real data."""
import pytest

from calibration.tip_extract import build_validation_tips
from calibration.triangulate import TriangulationScorer
from calibration.tests.conftest import requires_certified

pytestmark = requires_certified


@pytest.fixture(scope="module")
def entries():
    return build_validation_tips()


@pytest.fixture(scope="module")
def scorer(entries):
    return TriangulationScorer(tips=entries)


def test_point_method_when_no_lines(entries, scorer):
    e = entries[0]
    res = scorer.score_anchor(e["tips"])
    assert res["method"] == "point"


def test_point_method_when_lines_low_confidence(entries, scorer):
    e = entries[0]
    lines = [
        None if ln is None else {**ln, "confidence": 0.0}
        for ln in e["lines"]
    ]
    res = scorer.score_anchor(e["tips"], lines)
    assert res["method"] == "point"


def test_line_method_used_for_confident_lines(entries, scorer):
    """At least one anchor must take the line path with real confidences."""
    methods = {
        (e["id"], e["session"]): scorer.score_anchor(e["tips"], e["lines"])["method"]
        for e in entries
    }
    assert "line" in methods.values(), f"no anchor used the line method: {methods}"


def test_line_result_has_contract_fields(entries, scorer):
    for e in entries:
        res = scorer.score_anchor(e["tips"], e["lines"])
        assert set(res) >= {"point_3d", "score", "spread_mm", "n_pairs", "method"}


def test_malformed_confident_line_degrades_to_point(entries, scorer):
    """A degenerate dir with high confidence must not crash the scorer."""
    e = entries[0]
    lines = [
        {"point": [640.0, 360.0], "dir": [0.0, 0.0], "confidence": 1.0},
        None,
        None,
    ]
    res = scorer.score_anchor(e["tips"], lines)
    assert res["method"] == "point"
