"""The one visit band. Thresholds and the bust/checkout gates live
in trainer.visit_band.visit_band; these fail if either moves."""
import json
from pathlib import Path

from trainer.visit_band import band_for_scores, visit_band, visit_points

# The open helper (trainer/ui/src/matchview/visit_band.ts) reads this same table.
_CASES = Path(__file__).resolve().parents[1] / "ui" / "src" / "matchview" / "visit_band_cases.json"


def test_the_edges():
    assert visit_band(99, 3) is None
    assert visit_band(100, 3) == "100"
    assert visit_band(139, 3) == "100"
    assert visit_band(140, 3) == "140"
    assert visit_band(179, 3) == "140"
    assert visit_band(180, 3) == "180"
    assert visit_band(181, 3) is None


def test_a_visit_that_is_not_three_darts_has_no_band():
    assert visit_band(180, 2) is None
    assert visit_band(180, 1) is None
    assert visit_band(180, 4) is None


def test_a_bust_has_no_band():
    assert visit_band(180, 3, busted=True) is None
    assert visit_band(140, 3, busted=True, checkout=False) is None


def test_a_checkout_has_no_band():
    assert visit_band(180, 3, checkout=True) is None
    assert visit_band(100, 3, checkout=True, busted=False) is None


def test_a_corrected_visit_recomputes():
    assert band_for_scores(["T20", "T20", "T20"], mode="x01") == "180"
    assert band_for_scores(["T20", "T20", "S20"], mode="x01") == "140"
    assert band_for_scores(["T20", "S20", "S20"], mode="x01") == "100"
    assert band_for_scores(["T20", "T20"], mode="x01") is None
    assert band_for_scores(["T20", "T20", "T20"], busted=True, mode="x01") is None
    assert band_for_scores(["T20", "T20", "T20"], checkout=True, mode="x01") is None


def test_the_shared_table_matches():
    """The JSON fixture is the contract with the open TypeScript helper."""
    for case in json.loads(_CASES.read_text(encoding="utf-8")):
        got = visit_band(
            case["total"],
            case["darts"],
            busted=bool(case.get("busted", False)),
            checkout=bool(case.get("checkout", False)),
            points=bool(case.get("points", True)),
        )
        assert got == case["band"], case


def test_marks_and_target_games_are_not_a_visit_total():
    assert visit_points("cricket") is False
    assert visit_points("scram") is False
    assert visit_points("around_the_clock") is False
    assert visit_points("shanghai") is False
    assert visit_points("x01") is True
    assert visit_points("x01_301") is True
    assert visit_points("match501") is True
    assert visit_points("party501") is True
    assert visit_points("count_up") is True
    assert visit_band(180, 3, points=False) is None
    assert band_for_scores(["T20", "T20", "T20"], mode="cricket") is None
