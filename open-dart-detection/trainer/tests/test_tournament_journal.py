import json
import pytest

from trainer.tournament.journal import Journal, JournalCorrupt, load_events


def test_append_assigns_seq_and_survives_reopen(tmp_path):
    p = tmp_path / "t.jsonl"
    j = Journal(p)
    j.append({"type": "created", "name": "pub night"})
    j.append_all([{"type": "entrant_added", "entrant_id": "e1"},
                  {"type": "entrant_added", "entrant_id": "e2"}])
    assert [e["seq"] for e in j.events] == [0, 1, 2]
    j2 = Journal(p)
    assert j2.events == j.events
    j2.append({"type": "draw"})
    assert j2.events[-1]["seq"] == 3


def test_truncated_tail_is_dropped(tmp_path):
    p = tmp_path / "t.jsonl"
    Journal(p).append_all([{"type": "created"}, {"type": "draw"}])
    with open(p, "a") as f:
        f.write('{"type": "match_st')
    evs = load_events(p)
    assert [e["type"] for e in evs] == ["created", "draw"]
    j = Journal(p)
    j.append({"type": "match_started"})
    assert [e["seq"] for e in j.events] == [0, 1, 2]


def test_corrupt_middle_raises(tmp_path):
    p = tmp_path / "t.jsonl"
    lines = [json.dumps({"seq": 0, "type": "created"}), "NOT JSON",
             json.dumps({"seq": 2, "type": "draw"})]
    p.write_text("\n".join(lines) + "\n")
    with pytest.raises(JournalCorrupt) as ei:
        load_events(p)
    assert ei.value.line_no == 2


def test_append_failure_propagates(tmp_path, monkeypatch):
    j = Journal(tmp_path / "t.jsonl")
    import trainer.tournament.journal as jmod
    monkeypatch.setattr(jmod.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        j.append({"type": "created"})
    assert j.events == []
