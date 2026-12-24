"""Local highscores are data: a corrupt file must be kept aside, never silently overwritten."""
import json

from trainer.leaderboard import LocalLeaderboard


def _add(lb, player="ann", metric=60):
    lb.add({"game_mode": "x01", "player": player, "metric": metric, "run_id": player}, "2026-10-28")


def test_a_corrupt_file_is_moved_aside_not_overwritten(tmp_path, capsys):
    (tmp_path / "highscores.json").write_text('{"x01": [{"player": "old", "metr')   # truncated
    lb = LocalLeaderboard(str(tmp_path))
    _add(lb)
    aside = list(tmp_path.glob("highscores.json.corrupt-*"))
    assert len(aside) == 1 and aside[0].read_text().startswith('{"x01": [{"player": "old"')
    assert json.loads((tmp_path / "highscores.json").read_text())["x01"][0]["player"] == "ann"
    assert "kept as" in capsys.readouterr().out


def test_a_non_object_file_is_kept_aside_too(tmp_path):
    (tmp_path / "highscores.json").write_text("[1, 2, 3]")
    LocalLeaderboard(str(tmp_path))
    assert list(tmp_path.glob("highscores.json.corrupt-*"))


def test_saves_are_atomic_and_round_trip(tmp_path):
    lb = LocalLeaderboard(str(tmp_path))
    _add(lb, "ann", 60)
    _add(lb, "bob", 80)
    assert not list(tmp_path.glob("*.tmp"))
    again = LocalLeaderboard(str(tmp_path))
    assert {e["player"] for e in again._data["x01"]} == {"ann", "bob"}


def test_no_file_yet_is_quiet(tmp_path, capsys):
    LocalLeaderboard(str(tmp_path))
    assert capsys.readouterr().out == ""
