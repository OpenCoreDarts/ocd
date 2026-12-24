"""Step 2 (multiplayer groundwork): the journal names its game mode; replay dispatches on it."""
import gzip
import json
from pathlib import Path

import pytest

from trainer.tournament.replay import UnsupportedMode, _snapshot, mode_of, replay_match

CORPUS = Path(__file__).parent / "fixtures" / "nseat" / "hub_journals.jsonl.gz"


def test_mode_absent_is_match501():
    assert mode_of({}) == "match501"
    assert mode_of({"mode": ""}) == "match501"
    assert mode_of({"mode": None}) == "match501"
    assert mode_of({"mode": " match501 "}) == "match501"


def test_replay_with_explicit_mode_equals_without():
    rows = [json.loads(line) for line in gzip.open(CORPUS, "rt", encoding="utf-8")][:5]
    assert len(rows) == 5
    for r in rows:
        plain = replay_match(r["cfg"], r["players"], r["events"])
        named = replay_match({**r["cfg"], "mode": "match501"}, r["players"], r["events"])
        assert _snapshot(plain) == _snapshot(named), r["id"]


def test_unknown_mode_raises_unsupported():
    with pytest.raises(UnsupportedMode) as ei:
        replay_match({"mode": "cricket", "legs_to_win": 1}, ["P0", "P1"], [])
    assert ei.value.mode == "cricket"
    assert "cricket" in str(ei.value)
