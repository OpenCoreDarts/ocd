"""A dispute nobody answered is said in plain words.

The 60 s dispute probe re-read the board twelve times in a row on a board and the tablet kept the
same prompt. Once the probe has fired with no settle answering, every /poll and /status carries
`dispute_unanswered: true`, and the tablet says the way out outright. A settle that answers the
dispute (a new DISPUTED reading, a pull) starts the wait again.
"""
import json

from trainer.tests.test_multi_dart import _board
from trainer.tests.test_occlusion import _mk


def test_the_probe_marks_the_dispute_unanswered_until_a_settle_answers(tmp_path, monkeypatch):
    cl, pipe, mon, model, clock = _mk(tmp_path, monkeypatch)
    for n in (1, 2, 3):
        clock.advance(3.0)
        mon.land(_board(n))
        pipe.decide_once()
    assert len(pipe.st.held) == 3
    clock.advance(3.0)
    mon.land(_board(3, fat=True))         # the visit is full: a change that is no pull is a dispute
    out = pipe.decide_once()
    assert out["disputed"] is True and out["dispute_unanswered"] is False
    assert cl.get("/status").json()["dispute_unanswered"] is False
    clock.advance(61.0)                   # the probe re-reads the board; nothing has moved
    out = pipe.decide_once()
    assert pipe.st.disputed is True
    assert out["dispute_unanswered"] is True
    assert cl.get("/status").json()["dispute_unanswered"] is True
    rows = [json.loads(line) for p in tmp_path.glob("events-*.jsonl") for line in open(p)]
    assert any(r["type"] == "dispute_timeout" for r in rows)
    clock.advance(3.0)
    mon.land(_board(3, fat=True))         # a settle answers it: the wait starts again
    out = pipe.decide_once()
    assert out["disputed"] is True and out["dispute_unanswered"] is False
    clock.advance(3.0)
    mon.land(_board(0))                   # the pull
    pipe.decide_once()
    s = cl.get("/status").json()
    assert s["disputed"] is False and s["dispute_unanswered"] is False
