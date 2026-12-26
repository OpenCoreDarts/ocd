from trainer.monitor_port import MonitorBase
import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.central_client import NullCentral


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f.copy(), 1: f.copy(), 2: f.copy()}


def _frames_dart():
    """zeros + a bright cluster -> board_change vs the empty (zeros) reference is high."""
    f = np.zeros((720, 1280, 3), np.uint8)
    f[280:440, 560:760] = 255
    return {0: f.copy(), 1: f.copy(), 2: f.copy()}


class FakeSub(NullCentral):
    configured = True               # stands in for a real central
    def __init__(self):
        self.throws = []
        self.highscores = []
        self.elos = []

    def submit_throw(self, meta, throw_dir):
        self.throws.append((meta, throw_dir))
        return {"ok": True}

    def post_highscore(self, payload):
        self.highscores.append(payload)
        return {"ok": True}

    def post_elo(self, payload):
        self.elos.append(payload)
        return {"ok": True}

    def post_identity_claim(self, *a, **k):
        return None

    def post_events(self, *a, **k):
        return None

    def get_leaderboard(self, mode, limit=20, tag=None, scope=None, since=None):
        return [{"player": "ace", "metric": 180}]

    def get_insights(self, player, mode=None):
        return {}

    def get_profile(self, player):
        return {}

    def get_elo(self, limit=20):
        return []

    def pending(self):
        return 0


def _client(tmp_path):
    c = {"n": 0}

    def ts():
        c["n"] += 1
        return str(1000 + c["n"])

    sub = FakeSub()
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=ts, submitter=sub, default_player="z")
    return TestClient(app), sub


def test_full_count_up_game_scores_and_posts_highscore(tmp_path):
    cl, sub = _client(tmp_path)
    r = cl.post("/game/new", json={"mode": "count_up", "player": "z", "config": {"rounds": 1}})
    assert r.status_code == 200 and r.json()["mode"] == "count_up"
    assert r.json()["state"]["score"] == 0 and r.json()["target"] is None

    b = cl.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}}).json()  # BULL = 50
    assert b["score"] == "BULL" and b["state"]["score"] == 50 and not b["is_over"]
    assert len(sub.throws) == 0          # buffered until visit-end, not pushed per-throw
    cl.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}})
    b3 = cl.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}}).json()
    assert b3["state"]["score"] == 150 and b3["is_over"] and b3["visit_full"]
    assert any(e["type"] == "game_over" for e in b3["events"])
    assert len(sub.highscores) == 1 and sub.highscores[0]["metric"] == 150
    # game-over flushed the set (manual source -> push all): reference + 3 throws
    assert len(sub.throws) == 4

    # game over -> further throws rejected
    assert cl.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}}).status_code == 409


def test_local_leaderboard_without_central(tmp_path):
    c = {"n": 0}

    def ts():
        c["n"] += 1
        return str(1000 + c["n"])

    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=ts, default_player="z")  # NullCentral
    cl = TestClient(app)
    assert cl.get("/leaderboard?mode=count_up").json()["entries"] == []     # empty at first
    cl.post("/game/new", json={"mode": "count_up", "player": "z", "config": {"rounds": 1}})
    for _ in range(3):                                                       # 3x BULL = 150 -> over
        cl.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}})
    lb = cl.get("/leaderboard?mode=count_up").json()["entries"]
    assert lb and lb[0]["player"] == "z" and lb[0]["metric"] == 150         # local highscore shown
    # persisted to disk so it survives a restart
    assert (tmp_path / "highscores.json").exists()


def test_leaderboard_ranks_runs_not_players_and_carries_the_time(tmp_path):
    """The board used to collapse to one row per player (their best), so beating your OWN 2nd-best
    moved nothing and you couldn't see yourself improving. It now ranks RUNS: one player can hold
    several places, and each row says when it was set."""
    c = {"n": 0}

    def ts():
        c["n"] += 1
        return "2026-07-13T20:%02d:00" % c["n"]

    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=ts, default_player="z")
    cl = TestClient(app)

    def play(player, contact):                      # one 1-round Count-Up game = one leaderboard run
        cl.post("/game/new", json={"mode": "count_up", "player": player, "config": {"rounds": 1}})
        for _ in range(3):
            cl.post("/throw", json={"confirmed_mm": contact})

    play("z", {"x": 0, "y": 0})                     # 3x BULL   = 150
    play("z", {"x": 0, "y": 103})                   # 3x T20    = 180  (same player, better)
    play("mate", {"x": 0, "y": 50})                 # 3x S20    = 60

    lb = cl.get("/leaderboard?mode=count_up").json()["entries"]
    assert [(e["player"], e["metric"]) for e in lb] == [("z", 180), ("z", 150), ("mate", 60)]
    assert all(e.get("ts") for e in lb)             # every row knows when it happened


def test_status_with_real_submitter(tmp_path, mk_app):
    # the real central Submitter (not FakeSub) must satisfy everything _game_view calls
    from trainer.central_client import Submitter
    from trainer.outbox import Outbox
    sub = Submitter(None, Outbox(str(tmp_path)), auto_flush=False)
    app = mk_app(_frames, submitter=sub)
    cl = TestClient(app)
    assert cl.get("/status").status_code == 200            # calls submitter.pending()
    assert cl.post("/game/new", json={"mode": "count_up"}).status_code == 200


def test_throw_before_game_and_unknown_mode(tmp_path):
    cl, _ = _client(tmp_path)
    assert cl.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}}).status_code == 409
    assert cl.post("/game/new", json={"mode": "nope"}).status_code == 400


def test_undo_rewinds_game_and_deletes_throw(tmp_path):
    cl, _ = _client(tmp_path)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 2}})
    cl.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}})       # +50
    u = cl.post("/undo").json()
    assert u["state"]["score"] == 0 and u["throw_in_visit"] == 0
    assert cl.post("/undo").status_code == 409                       # nothing left

    # the throw dir was removed
    sess = next((tmp_path).glob("session-*"))
    assert not (sess / "round-0001" / "throw-01").exists()


def test_provenance_corrected_flag(tmp_path):
    cl, sub = _client(tmp_path)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    # model proposed the bull, human tapped far away -> corrected=True
    cl.post("/throw", json={"confirmed_mm": {"x": 100, "y": 0},
                            "proposed_mm": {"x": 0, "y": 0}, "source": "model"})
    cl.post("/visit/new")                # flush the set (ref + throw) to the submitter
    meta = sub.throws[-1][0]             # last pushed = the throw (reference pushed first)
    assert meta["source"] == "model" and meta["corrected"] is True
    assert meta["proposed_mm"] == {"x": 0, "y": 0}


class FakeModelSource:
    source = "model"

    def propose(self, frames, prev_frames=None):
        from trainer.throw_source import Proposal
        return Proposal(contact_mm={"x": 10.0, "y": 20.0}, source="model", confidence=0.9)


def test_detect_commits_via_model_then_correct(tmp_path):
    calls = {"n": 0}

    def cap():
        calls["n"] += 1
        return _frames()

    app = create_app(str(tmp_path), capture_fn=cap, ts_fn=lambda: "1",
                     submitter=FakeSub(), throw_source=FakeModelSource())
    cl = TestClient(app)
    assert cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}}).json()["has_model"]
    assert calls["n"] == 1                                   # reference capture

    d = cl.post("/detect").json()                            # force-detect -> auto-commits
    assert d["committed"] is True and d["contact_mm"] == {"x": 10.0, "y": 20.0}
    assert calls["n"] == 2 and d["state"]["darts_thrown"] == 1

    v = cl.post("/correct", json={"contact_mm": {"x": 0, "y": 0}}).json()   # tap-to-fix-last
    assert v["corrected"] is True and v["score"] == "BULL" and v["state"]["score"] == 50
    assert v["state"]["darts_thrown"] == 1                   # still one dart, revised


class FakeMonitor(MonitorBase):
    def __init__(self):
        self._ev = _frames()
        self.motion = 0.5

    def poll_event(self):
        ev, self._ev = self._ev, None
        return ev

    def snapshot(self):
        return _frames()

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}

    def suppress(self, seconds):
        self._ev = None


def test_poll_auto_commits_then_drains(tmp_path, mk_app):
    mon = FakeMonitor()
    app = mk_app(_frames,
                     submitter=FakeSub(), throw_source=FakeModelSource(), monitor=mon)
    cl = TestClient(app)
    assert cl.get("/status").json()["auto"] is True
    cl.post("/game/new", json={"mode": "count_up"})         # ref = empty (zeros)
    mon._ev = _frames_dart()                                # a dart cluster lands -> not takeout
    d = cl.get("/poll").json()
    assert d["event"] is True and d["contact_mm"] == {"x": 10.0, "y": 20.0}
    assert d["state"]["darts_thrown"] == 1                  # auto-committed
    assert cl.get("/poll").json()["event"] is False        # event drained


def test_poll_takeout_resets_visit(tmp_path, mk_app):
    mon = FakeMonitor()
    app = mk_app(_frames,
                     submitter=FakeSub(), throw_source=FakeModelSource(), monitor=mon)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up"})         # ref = empty
    mon._ev = _frames_dart()
    assert cl.get("/poll").json()["state"]["darts_thrown"] == 1   # a dart recorded
    mon._ev = _frames()                                     # board back to empty -> takeout
    d = cl.get("/poll").json()
    assert d.get("takeout") is True and d["throw_in_visit"] == 0  # auto new visit, not recorded
    assert d["state"]["darts_thrown"] == 1                  # unchanged (takeout != throw)
    # the next visit must NOT overwrite the previous round on disk (the data-loss bug)
    mon._ev = _frames_dart()
    cl.get("/poll")
    throws = list((tmp_path).glob("session-*/round-*/throw-*/label.json"))
    assert len(throws) == 2                                 # round-0001 + round-0002 both kept


def test_poll_forced_takeout_heals_stale_reference(tmp_path, mk_app):
    # visit full (3 manual darts) + a settle that neither clears vs the anchor nor moves content
    # toward it (a fresh dart cluster, not a pull) -> disputed, NOT an auto takeout (the
    # old "forced takeout (visit full, stale ref)" wrote the anchor from a dart-laden board; that
    # blind auto re-anchor is exactly what the gate closes. A real pull still self-heals — see
    # test_poll_pull_after_two_darts_is_takeout_not_a_third — this is the ghost case, not that one.
    mon = FakeMonitor()
    app = mk_app(_frames,
                     submitter=FakeSub(), throw_source=FakeModelSource(), monitor=mon)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 2}})
    for _ in range(3):                                      # fill the visit (manual throws)
        cl.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}})
    mon._ev = _frames_dart()                                # a settle that does NOT match the ref
    d = cl.get("/poll").json()
    assert d.get("takeout") is None and d.get("disputed") is True
    assert cl.get("/status").json()["throw_in_visit"] == 3, \
        "disputed changes NEITHER baseline nor anchor — visit kept, not stuck"


def test_leaderboard_and_visit_new(tmp_path):
    cl, _ = _client(tmp_path)
    cl.post("/game/new", json={"mode": "around_the_clock", "config": {"bull_finish": False}})
    assert cl.post("/visit/new").status_code == 200
    lb = cl.get("/leaderboard", params={"mode": "count_up"}).json()
    assert lb["entries"][0]["player"] == "ace"


def test_match501_full_match_posts_elo(tmp_path):
    # Ranked first-to-2 end-to-end through the server -> Elo only when ranked=True.
    # start=40 keeps the drive short; the Elo payload reports the start actually played.
    # Ranked coerces starter_mode off → random — drive whoever actually starts.
    cl, sub = _client(tmp_path)
    from trainer.tests.test_identity_endpoints import tapped
    for p in ("A", "B"):
        assert tapped(cl, cl.post("/identity/new", json={"player": p})).status_code == 200
    r = cl.post("/game/new", json={"mode": "match501",
                                   "config": {"players": ["A", "B"], "legs": 2,
                                              "ranked": True, "start": 40}})
    assert r.status_code == 200
    players = ["A", "B"]
    # Top-level status.player is the session owner, not the thrower; use state.
    starter = cl.get("/status").json()["state"]["current_player"]
    assert starter in players
    other = players[1 - players.index(starter)]
    # Leg 1: starter checkouts on D20
    d = cl.post("/throw", json={"confirmed_mm": {"x": 0, "y": 166}}).json()
    assert d["score"] == "D20"
    assert any(e["type"] == "leg_complete" for e in d["events"])
    assert sub.elos == []
    # Leg 2: other starts (leg_starter alternates); 3x S1 (safe under DO) then starter D20
    # S1 ≈ (24.4, 54.8) — any non-checkout that cannot bust from 40
    s1 = {"x": 24.404198584548013, "y": 54.812727458556054}
    for _ in range(3):
        cl.post("/throw", json={"confirmed_mm": s1})
    d2 = cl.post("/throw", json={"confirmed_mm": {"x": 0, "y": 166}}).json()
    assert any(e["type"] == "game_over" for e in d2["events"])
    assert d2["state"]["winner"] == starter
    assert sub.elos and sub.elos[-1]["winner"] == starter and sub.elos[-1]["loser"] == other
    assert sub.elos[-1]["legs_to_win"] == 2 and sub.elos[-1]["start"] == 40
    # legs is slot-order (players list), not throw-order
    expected_legs = [2, 0] if starter == "A" else [0, 2]
    assert sub.elos[-1]["legs"] == expected_legs


def test_insights_profile_elo_endpoints(tmp_path):
    cl, _ = _client(tmp_path)
    assert cl.get("/insights", params={"player": "z"}).status_code == 200
    assert cl.get("/profile", params={"player": "z"}).status_code == 200
    assert cl.get("/elo").status_code == 200


def test_correcting_the_last_dart_after_game_over_updates_the_score_not_duplicates_it(tmp_path):
    """Seen live: three identical Shanghai scores 25ms apart on the leaderboard.

    /correct rewinds the game to before the last dart and re-applies it — and it RESETS st.finished,
    so the game "finishes" again and posts another highscore. Every correction to the final dart made
    another row. The old per-player dedup hid it; ranking runs exposed it.

    A correction can legitimately CHANGE the final score, so the fix is not "post once" — it's
    "update this run" (run_id)."""
    c = {"n": 0}

    def ts():
        c["n"] += 1
        return "2026-07-14T00:%02d:00" % c["n"]

    sub = FakeSub()
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=ts, submitter=sub, default_player="z")
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "player": "z", "config": {"rounds": 1}})
    for _ in range(3):                                   # 3x BULL = 150 -> game over
        cl.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}})

    hs = [p for p in sub.highscores]
    assert len(hs) == 1 and hs[0]["metric"] == 150
    run = hs[0]["run_id"]
    assert run                                            # the run is identified

    # now correct that last dart (what the UI invites you to do on the game-over screen)
    cl.post("/correct", json={"contact_mm": {"x": 0, "y": 50}})   # BULL -> S20: 150 -> 120
    assert len(sub.highscores) == 2                        # posted again...
    assert sub.highscores[1]["run_id"] == run              # ...but as the SAME run (central upserts)
    assert sub.highscores[1]["metric"] == 120              # ...with the corrected score

    # ...and the LOCAL board (used when no central is configured) replaces the run too, rather than
    # stacking a second row. (/leaderboard here would return FakeSub's central board, so check the
    # local one on its own rig.)
    app2 = create_app(str(tmp_path / "local"), capture_fn=_frames, ts_fn=ts, default_player="z")
    cl2 = TestClient(app2)                                 # NullCentral -> local board
    cl2.post("/game/new", json={"mode": "count_up", "player": "z", "config": {"rounds": 1}})
    for _ in range(3):
        cl2.post("/throw", json={"confirmed_mm": {"x": 0, "y": 0}})      # 150
    cl2.post("/correct", json={"contact_mm": {"x": 0, "y": 50}})         # -> 120
    lb = cl2.get("/leaderboard?mode=count_up").json()["entries"]
    assert [e["metric"] for e in lb] == [120]             # ONE row, updated — not two
