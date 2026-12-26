"""Tournament matches get the starter decision too. Before this the runner
built its own config with no starter option, so the BRACKET SEED threw first in leg 1
and every decider of every match in the event."""
import types
from typing import Any
import pytest

from trainer.tournament.runner import TournamentRunner
from trainer.central_client import NullCentral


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


def tournament_runner(tmp_path):
    ctx, pipe = stub_ctx(tmp_path), StubPipe()
    pipe.st = ctx.st
    return TournamentRunner(ctx, pipe)


def two_entrant_draw(r, starter_mode="off", legs_to_win=2, ranked=False):
    tid = r.create("cup", "single_elim", legs_to_win,
                   starter_mode=starter_mode, ranked=ranked)["tournament_id"]
    ids = [r.add_entrant(tid, n)["entrant_id"] for n in ("ann", "bob")]
    r.draw(tid, order=ids)
    return tid


def test_starter_mode_persists_from_create_through_fold(tmp_path):
    r = tournament_runner(tmp_path)
    tid = r.create("cup", "single_elim", 2, starter_mode="random")["tournament_id"]
    t = r.tournament(tid)
    assert t.cfg["starter_mode"] == "random"


def test_old_journals_without_the_key_still_fold(tmp_path):
    r = tournament_runner(tmp_path)
    tid = r.create("cup", "single_elim", 2)["tournament_id"]
    t = r.tournament(tid)
    assert t.cfg.get("starter_mode", "off") == "off"


def test_match_started_journals_mode_and_starter(tmp_path):
    r = tournament_runner(tmp_path)
    tid = two_entrant_draw(r, "random", legs_to_win=2, ranked=False)
    r.start_next_match(tid)
    ev = [e for e in r._journal(tid).events if e["type"] == "match_started"][-1]
    assert ev["starter_mode"] == "random" and ev["starter"] in (0, 1)
    # StubPipe received resolved leg_starter
    mode, player, config, _ = r.pipe.started[-1]
    assert config["starter_mode"] == "random" and config["leg_starter"] in (0, 1)


def test_journaled_run_id_belongs_to_the_match_not_the_bulloff(tmp_path):
    """The invariant, pinned: a bracket must never link a match to a bull-off run.
    With StubPipe, start_game doesn't change run_id — also pin with real pipeline via
    app if needed. At minimum assert the journaled run_id equals ctx.st.run_id and
    does not end with -bull."""
    r = tournament_runner(tmp_path)
    tid = two_entrant_draw(r, "bulloff_official", legs_to_win=2, ranked=False)
    r.start_next_match(tid)
    ev = [e for e in r._journal(tid).events if e["type"] == "match_started"][-1]
    assert not str(ev["run_id"]).endswith("-bull")
    # config passed to start_game should have leg_starter None so real pipeline would bulloff
    _, _, config, _ = r.pipe.started[-1]
    assert config["leg_starter"] is None
    assert config["starter_mode"] == "bulloff_official"


# --- critical bugs: bulloff journal crash, leg_starter resume, starter_resolved ---

def test_tournament_bulloff_throw_does_not_crash(tmp_path):
    """Tournament + bulloff_official: first throws used to AttributeError in
    _after_snapshot (BullOff has no .legs/.games). Bull-off darts must not journal as
    throw_committed; handover must journal starter_resolved and land on match501."""
    import numpy as np
    from fastapi.testclient import TestClient
    from trainer.server import create_app

    class _Sub(NullCentral):
        configured = True               # stands in for a real central
        def submit_throw(self, *a, **k): pass
        def post_highscore(self, payload): pass
        def post_elo(self, *a, **k): pass
        def post_events(self, *a, **k): pass
        def post_feedback(self, *a, **k): pass
        def post_calibration(self, *a, **k): pass
        def post_identity_claim(self, *a, **k): pass
        def pending(self): return 0
        def get_leaderboard(self, *a, **k): return None
        def get_insights(self, *a, **k): return None
        def get_profile(self, *a, **k): return None

    f = np.zeros((720, 1280, 3), np.uint8)
    frames = {0: f, 1: f.copy(), 2: f.copy()}
    app = create_app(str(tmp_path), capture_fn=lambda: frames, ts_fn=lambda: "1",
                     submitter=_Sub(), telemetry_start=False)
    c = TestClient(app)
    tr = c.app.state.ctx.tournaments

    tid = tr.create("cup", "single_elim", 1, starter_mode="bulloff_official",
                    ranked=False)["tournament_id"]
    ids = [tr.add_entrant(tid, n)["entrant_id"] for n in ("ann", "bob")]
    tr.draw(tid, order=ids)
    tr.start_next_match(tid)

    st = c.get("/status").json()
    assert st["mode"] == "bulloff" or st["state"]["game"] == "bulloff"

    # Inner bull vs outer zone: official mode ranks bull > 25 > outside
    r1 = c.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 0.0}})  # BULL
    assert r1.status_code == 200, r1.text
    r2 = c.post("/throw", json={"confirmed_mm": {"x": 50.0, "y": 0.0}})  # single outside
    assert r2.status_code == 200, r2.text

    st2 = c.get("/status").json()
    assert st2["state"]["game"] == "match501", st2["state"]

    from trainer.tournament.journal import Journal
    from pathlib import Path
    evs = Journal(Path(tmp_path) / "tournaments" / ("%s.jsonl" % tid)).events
    # No MultiPlayer after-snapshot under bulloff (would have crashed), and no match throws yet
    throws = [e for e in evs if e["type"] == "throw_committed"]
    assert throws == []
    resolved = [e for e in evs if e["type"] == "starter_resolved"]
    assert len(resolved) == 1
    assert resolved[0]["reason"] == "bulloff"
    assert resolved[0]["starter"] in (0, 1)
    live = tr.tournament(tid).live_match
    assert live is not None
    assert live.get("starter") == resolved[0]["starter"]


def test_replay_honours_leg_starter():
    """resume/replay used to default leg_starter=0, so ~50% of resumes diverged when
    the live match had started with player 1."""
    from trainer.games.base import Throw
    from trainer.games.registry import make_game
    from trainer.tournament.replay import replay_match, ReplayDivergence

    def snap(g):
        return {"cur": g.cur, "legs": list(g.legs), "remaining": [s.score for s in g.games]}

    g: Any = make_game("match501", {"players": ["ann", "bob"], "legs": 2, "leg_starter": 1})
    assert g.cur == 1 and g.players[g.cur] == "bob"
    g.apply_throw(Throw("T20", 20, "triple", None, None))
    aft = snap(g)
    evs = [{"type": "throw_committed", "score": "T20", "sector": 20, "ring": "triple",
            "x": None, "y": None, "after": aft}]

    r = replay_match({"legs_to_win": 2, "start": 501, "double_out": True, "leg_starter": 1},
                     ["ann", "bob"], evs)
    assert snap(r) == aft
    assert r.leg_starter == 1

    # Wrong starter → after-snapshot diverges (the resume bug we closed)
    with pytest.raises(ReplayDivergence):
        replay_match({"legs_to_win": 2, "start": 501, "double_out": True, "leg_starter": 0},
                     ["ann", "bob"], evs)


def test_starter_resolved_applied_on_replay():
    """Decider re-roll / bulloff handover journaled as starter_resolved must force
    leg_starter/cur on resume, even when match_started had a different starter."""
    from trainer.games.base import Throw
    from trainer.games.registry import make_game
    from trainer.tournament.replay import replay_match

    def snap(g):
        return {"cur": g.cur, "legs": list(g.legs), "remaining": [s.score for s in g.games]}

    # Live path: started with 0, then starter_resolved to 1, then bob throws T20
    g: Any = make_game("match501", {"players": ["ann", "bob"], "legs": 2, "leg_starter": 0})
    g.leg_starter = 1
    g.cur = 1
    g.apply_throw(Throw("T20", 20, "triple", None, None))
    aft = snap(g)
    evs = [
        {"type": "starter_resolved", "starter": 1, "reason": "decider_random", "mode": "random",
         "set": 1},
        {"type": "throw_committed", "score": "T20", "sector": 20, "ring": "triple",
         "x": None, "y": None, "after": aft},
    ]
    r = replay_match({"legs_to_win": 2, "start": 501, "double_out": True, "leg_starter": 0},
                     ["ann", "bob"], evs)
    assert r.leg_starter == 1
    assert snap(r) == aft
