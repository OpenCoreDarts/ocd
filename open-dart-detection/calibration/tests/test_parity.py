import json
from pathlib import Path

from calibration.board_model import score_at

ORACLE = Path(__file__).resolve().parents[2] / "data" / "calibration" / "score_vectors.json"


def test_score_at_matches_oracle():
    cases = json.loads(ORACLE.read_text())["cases"]
    assert len(cases) >= 20
    for c in cases:
        assert score_at(c["x"], c["y"]) == c["score"], (c["x"], c["y"])
