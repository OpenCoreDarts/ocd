"""Best-effort writes/replays that used to be bare `except Exception: pass`: they still never raise
(the board keeps scoring) but each failure is now SAID — once per process where it can repeat."""
import os

import pytest

from trainer import game_resume
from trainer.leaderboard import LocalLeaderboard
from trainer.sampling_ab import SamplingAB


def _unwritable(tmp_path):
    d = tmp_path / "ro"
    d.mkdir()
    os.chmod(d, 0o500)
    return d


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_leaderboard_save_failure_is_reported_once(tmp_path, capsys):
    lb = LocalLeaderboard(str(_unwritable(tmp_path)))
    for i in range(2):
        lb.add({"game_mode": "count_up", "metric": 100 + i, "player": "p", "run_id": "r%d" % i}, "t")
    assert capsys.readouterr().out.count("could not save") == 1
    assert len(lb._data["count_up"]) == 2          # still served from memory


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_sampling_ab_evidence_append_failure_is_reported_once(tmp_path, capsys):
    ab = SamplingAB(str(tmp_path), enabled=True)
    ab.evidence_path = str(_unwritable(tmp_path) / "sub" / "events.jsonl")
    ab.append_evidence({"type": "commit"})
    ab.append_evidence({"type": "commit"})
    assert capsys.readouterr().out.count("could not append evidence") == 1


def test_sampling_ab_harvest_refuses_when_existing_evidence_is_unreadable(tmp_path, capsys):
    """Dedup needs the existing lines; harvesting blind would double-count the window."""
    ab = SamplingAB(str(tmp_path), enabled=True)
    os.makedirs(ab.evidence_path)                   # exists, but cannot be read as a file
    src = tmp_path / "live"
    src.mkdir()
    (src / "events-1.jsonl").write_text('{"type": "commit", "ts": 1}\n')
    assert ab.harvest(str(src)) == 0
    assert "skipping harvest" in capsys.readouterr().out


class _Stats:
    def __init__(self):
        self.finished = []

    def active_games(self):
        return [{"run_id": "run-1", "mode": "no-such-mode", "config": {}, "player": "p",
                 "started_ts": 1.0}]

    def throws_for_runs(self, rids):
        return [{"run_id": "run-1", "score": "S20"}]


def test_unreplayable_game_is_reported_once_and_not_offered(capsys, monkeypatch):
    monkeypatch.setattr(game_resume, "_WARNED", set())
    assert game_resume.find_resumable(_Stats()) is None
    assert game_resume.find_resumable(_Stats()) is None
    out = capsys.readouterr().out
    assert out.count("could not replay run-1") == 1
