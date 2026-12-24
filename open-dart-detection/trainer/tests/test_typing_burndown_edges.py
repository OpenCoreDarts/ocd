"""Edges the type-check burn-down of production trainer/ made explicit. Each was a path
the code reached with a None or an unknown value; each now behaves on purpose."""
import pytest

from trainer.tests.test_tournament_runner import StubPipe, stub_ctx
from trainer.tournament.journal import JournalCorrupt
from trainer.tournament.runner import TournamentRunner


def test_a_journal_without_its_created_event_lists_as_corrupt(tmp_path):
    """It used to fold into a nameless tournament of format None, which failed at its draw."""
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    tid = r.create("pub night", "single_elim", legs_to_win=2)["tournament_id"]
    r.dir.mkdir(parents=True, exist_ok=True)
    (r.dir / "orphan.jsonl").write_text("")
    with pytest.raises(JournalCorrupt):
        r.tournament("orphan")
    rows = {row["tournament_id"]: row for row in r.list_tournaments()}
    assert rows["orphan"].get("corrupt") is True
    assert rows[tid]["name"] == "pub night"


def test_a_stored_ring_outside_the_vocabulary_replays_as_a_miss():
    """Every game compares a ring against the Ring names only, so an unknown one already played as a
    miss; the replay now says so instead of handing a game a string it does not know."""
    from trainer.game_resume import _ring
    assert [_ring(r) for r in ("triple", "double", "single", "bull", "25", "miss")] == [
        "triple", "double", "single", "bull", "25", "miss"]
    assert _ring(None) == "miss" and _ring("") == "miss" and _ring("doubel") == "miss"


def test_burstkit_fingerprint_names_a_frame_that_does_not_decode(tmp_path):
    from trainer import burstkit
    d = tmp_path / "s" / "round-0001" / "throw-01"
    d.mkdir(parents=True)
    (d / "burst.json").write_text("{}")
    (d / "cam0-u0.jpg").write_bytes(b"not a picture")
    with pytest.raises(SystemExit, match="does not decode"):
        burstkit._main(["burstkit", "fingerprint", str(tmp_path)])
