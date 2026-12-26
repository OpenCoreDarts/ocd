"""Runner lifecycle vs the journal — no HTTP, no cameras: a stub ctx/pipe is enough."""
import types
from typing import Any
import pytest

from trainer.tournament.runner import TournamentRunner


class StubPipe:
    def __init__(self):
        self.started = []
        self.st: Any = None
    def start_game(self, mode, player, config, elog_extra=None):
        self.started.append((mode, player, config, elog_extra))
        st = self.st
        if st is not None:               # the board now runs this game, like Pipeline.start_game
            st.game = types.SimpleNamespace()
            st.run_id = "rig-s-%d" % len(self.started)
        return {"warning": None}
    def game_view(self):
        return {}


def stub_ctx(tmp_path):
    st = types.SimpleNamespace(game=None, mode=None, finished=False, run_id="rig-s-1")
    # identity=None: nobody holds a key and there are no guests (the context's one "signed in" rule)
    return types.SimpleNamespace(out_dir=str(tmp_path), st=st, identity=None, rig_id="rig",
                                 elog=lambda *a, **k: None,
                                 player_npub=lambda name, now=None: None,
                                 player_signed_in=lambda name, now=None: False,
                                 player_guest_locked=lambda name, now=None: False,
                                 player_closed=lambda name, now=None: False)


def test_create_entrants_draw_and_fold(tmp_path):
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    tid = r.create("pub night", "single_elim", legs_to_win=2)["tournament_id"]
    ids = [r.add_entrant(tid, n)["entrant_id"] for n in ("ann", "bob", "cid")]
    r.draw(tid, order=ids)
    t = r.tournament(tid)
    assert t.format_name == "single_elim" and t.cfg["start"] == 501 and t.cfg["double_out"] is True
    assert t.engine.byes() == [("se-r1-m0", ids[0])]   # seed 1 gets the bye
    ev_types = [e["type"] for e in r._events(tid)]
    assert ev_types.count("bye_awarded") == 1
    r2 = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    t2 = r2.tournament(tid)
    assert t2.engine.state() == t.engine.state()


def test_entrant_after_draw_rejected(tmp_path):
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    tid = r.create("x", "round_robin", legs_to_win=1)["tournament_id"]
    a = r.add_entrant(tid, "ann")["entrant_id"]
    b = r.add_entrant(tid, "bob")["entrant_id"]
    r.draw(tid, order=[a, b])
    with pytest.raises(ValueError):
        r.add_entrant(tid, "late")


def test_list_orders_open_first(tmp_path):
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    r.create("open one", "round_robin", legs_to_win=1)
    rows = r.list_tournaments()
    assert rows and rows[0]["name"] == "open one" and rows[0]["completed"] is False


def test_cancel_marks_completed_and_blocks_mutations(tmp_path, monkeypatch):
    pipe = StubPipe()
    monkeypatch.setattr(pipe, "abandon_game", lambda reason="abandon": {"ok": True}, raising=False)
    r = TournamentRunner(stub_ctx(tmp_path), pipe)
    tid = r.create("leftover", "single_elim", legs_to_win=1)["tournament_id"]
    r.add_entrant(tid, "ann")
    r.cancel(tid)
    t = r.tournament(tid)
    assert t.cancelled is True and t.completed is True
    rows = r.list_tournaments()
    assert any(x["tournament_id"] == tid and x["cancelled"] for x in rows)
    with pytest.raises(ValueError, match="already finished"):
        r.add_entrant(tid, "bob")
    with pytest.raises(ValueError, match="already finished"):
        r.cancel(tid)


def _arm_live_match(r, tid, events):
    """Hand-append a match_started + the given match events, and mark the runner live —
    the minimal state check_rewind needs (its walk reads the fold's live_match events)."""
    t = r.tournament(tid)
    a, b = list(t.entrants.keys())[:2]
    mid = "%s/rr-m0" % tid
    r._journal(tid).append_all(
        [{"type": "match_started", "match_id": mid, "slot_id": "rr-m0", "run_id": "x",
          "entrants": [a, b], "players": ["ann", "bob"], "ranked": False,
          "legs_to_win": 1, "set": 1}] + events)
    r._live = {"tid": tid, "match_id": mid, "slot_id": "rr-m0", "run_id": "x",
               "players": ["ann", "bob"], "entrants": [a, b], "ranked": False,
               "legs_to_win": 1}
    return mid


def _throw(score="S20", sector=20, ring="single"):
    return {"type": "throw_committed", "set": 1, "score": score, "sector": sector,
            "ring": ring, "x": None, "y": None}


def test_check_rewind_allows_plain_flushed_throws(tmp_path):
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    tid = r.create("x", "round_robin", legs_to_win=1)["tournament_id"]
    for n in ("ann", "bob"):
        r.add_entrant(tid, n)
    r.draw(tid, order=list(r.tournament(tid).entrants.keys()))
    _arm_live_match(r, tid, [_throw(), {"type": "visit_ended", "set": 1},
                             {"type": "visit_pull", "set": 1}])
    r.check_rewind(1)                       # must not raise


def test_check_rewind_refuses_across_leg_won(tmp_path):
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    tid = r.create("x", "round_robin", legs_to_win=1)["tournament_id"]
    for n in ("ann", "bob"):
        r.add_entrant(tid, n)
    r.draw(tid, order=list(r.tournament(tid).entrants.keys()))
    _arm_live_match(r, tid, [_throw("D20", 20, "double"),
                             {"type": "leg_won", "set": 1, "winner": "ann"},
                             {"type": "visit_ended", "set": 1}])
    with pytest.raises(ValueError, match="void the match"):
        r.check_rewind(1)


def test_on_visit_rewound_journals_the_fact(tmp_path):
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    tid = r.create("x", "round_robin", legs_to_win=1)["tournament_id"]
    for n in ("ann", "bob"):
        r.add_entrant(tid, n)
    r.draw(tid, order=list(r.tournament(tid).entrants.keys()))
    _arm_live_match(r, tid, [_throw()])
    r.on_visit_rewound(1)
    last = r._events(tid)[-1]
    assert last["type"] == "visit_rewound" and last["n_voided"] == 1 and last["set"] == 1


def _mk3(tmp_path):
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    tid = r.create("x", "round_robin", legs_to_win=1)["tournament_id"]
    ids = [r.add_entrant(tid, n)["entrant_id"] for n in ("ann", "bob", "cid")]
    r.draw(tid, order=ids)
    return r, tid, ids


def _started(mid, ids, run="a1"):
    return {"type": "match_started", "match_id": mid, "slot_id": mid.split("/", 1)[1],
            "run_id": run, "entrants": ids[:2], "players": ["ann", "bob"],
            "ranked": False, "legs_to_win": 1, "set": 1}


def test_fold_replayed_attempt_after_void_counts(tmp_path):
    """A voided slot gets REPLAYED under the same match_id; the
    old blanket voided-id set swallowed the replayed attempt's match_won — the player won
    ann vs cora and every fold recomputation took the win back. Voiding is order-aware."""
    r, tid, ids = _mk3(tmp_path)
    mid = "%s/rr-m0" % tid
    r._journal(tid).append_all([
        _started(mid, ids, "attempt1"),
        _throw(),
        {"type": "match_voided", "match_id": mid},
        _started(mid, ids, "attempt2"),
        _throw("D20", 20, "double"),
        {"type": "match_won", "match_id": mid, "winner_entrant": ids[0], "legs": [1, 0],
         "set": 1},
    ])
    t = r.tournament(tid)
    assert t.engine.results["rr-m0"].winner == ids[0]     # the win SURVIVES the refold
    assert t.live_match is None


def test_fold_void_of_completed_match_undoes_result_and_reopens_slot(tmp_path):
    r, tid, ids = _mk3(tmp_path)
    mid = "%s/rr-m0" % tid
    r._journal(tid).append_all([
        _started(mid, ids),
        {"type": "match_won", "match_id": mid, "winner_entrant": ids[0], "legs": [1, 0],
         "set": 1},
        {"type": "match_voided", "match_id": mid},
    ])
    t = r.tournament(tid)
    assert "rr-m0" not in t.engine.results
    offered = t.engine.next_match()
    assert offered is not None and offered.slot_id == "rr-m0"


def test_fold_collects_visit_rewound_into_live_match_events(tmp_path):
    """The rewind fact must reach replay through the fold — dropping it re-creates the very
    divergence it exists to prevent."""
    r, tid, ids = _mk3(tmp_path)
    mid = "%s/rr-m0" % tid
    r._journal(tid).append_all([
        _started(mid, ids),
        _throw(), {"type": "visit_ended", "set": 1}, {"type": "visit_pull", "set": 1},
        {"type": "visit_rewound", "n_voided": 1, "match_id": mid, "set": 1},
    ])
    lm = r.tournament(tid).live_match
    assert lm is not None
    assert any(e["type"] == "visit_rewound" for e in lm["events"])


def test_a_name_already_entered_is_refused_and_old_journals_still_load(tmp_path):
    from trainer.tournament.runner import DuplicateEntrant
    r = TournamentRunner(stub_ctx(tmp_path), StubPipe())
    tid = r.create("pub night", "single_elim", legs_to_win=1)["tournament_id"]
    r.add_entrant(tid, "Dave")
    with pytest.raises(DuplicateEntrant):
        r.add_entrant(tid, " dave ")
    assert len(r.tournament(tid).entrants) == 1
    # a journal written before the check (two "Dave"s) still folds: the refusal is the command's
    r._journal(tid).append({"type": "entrant_added", "entrant_id": "e2", "name": "Dave",
                            "npub": None})
    assert len(r.tournament(tid).entrants) == 2
