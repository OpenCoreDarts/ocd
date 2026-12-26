"""Batch review (throw 3, then review/correct/remove, commit the visit). Flag-gated; flag off = per-dart."""
from trainer.monitor_port import MonitorBase
import glob
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.throw_source import Proposal


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class FakeModel:
    source = "model"
    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")   # S20 = 20 pts


def _cl(tmp_path, batch):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=FakeModel(), batch_review=batch)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    return cl


def test_detect_holds_without_committing(tmp_path):
    cl = _cl(tmp_path, True)
    for i in range(3):
        d = cl.post("/detect").json()
        assert d["committed"] is False and len(d["held"]) == i + 1
        assert d["throws_in_session"] == 0                 # live game untouched until commit
    assert d["preview_state"]["score"] == 60               # preview shows 3 x S20


def test_commit_applies_all_and_preserves_incremental_order(tmp_path):
    cl = _cl(tmp_path, True)
    for _ in range(3):
        cl.post("/detect")
    v = cl.post("/visit/commit").json()
    assert v["throws_in_session"] == 3 and v["state"]["score"] == 60
    prevs = [json.load(open(p))["prev_frame"]
             for p in sorted(glob.glob(str(tmp_path) + "/**/throw-*/label.json", recursive=True))]
    assert prevs == ["reference", "throw-01", "throw-02"]   # per-dart diff baseline intact


def test_review_correct_notifies_live_match_port(tmp_path, monkeypatch):
    """Hosted play: a tap on a held dart must reach the match port (hub throw_corrected)."""
    monkeypatch.setenv("DT_DART_ROOM", "0")
    from trainer.tests.test_match_port import _Port
    cl = _cl(tmp_path, True)
    p = _Port()
    cl.app.state.ctx.match_port = p
    assert cl.post("/detect").status_code == 200
    r = cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0.0, "y": 100.0}})
    assert r.status_code == 200, r.text
    corr = [c for c in p.calls if c[0] == "correct"]
    assert corr, p.calls
    assert corr[-1][1]["score"] == "T20"
    assert corr[-1][2] == 0


def test_review_add_remove_bounce_notify_live_match_port(tmp_path, monkeypatch):
    """Hosted play: every review verb is a hub event, not a local-only preview."""
    monkeypatch.setenv("DT_DART_ROOM", "0")
    from trainer.tests.test_match_port import _Port
    cl = _cl(tmp_path, True)
    p = _Port()
    cl.app.state.ctx.match_port = p
    assert cl.post("/detect").status_code == 200
    r = cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 0.0}})
    assert r.status_code == 200, r.text
    holds = [c for c in p.calls if c[0] == "hold"]
    assert holds and holds[-1][1]["score"] == "BULL"
    r = cl.post("/review/bounce", json={"idx": 0})
    assert r.status_code == 200, r.text
    corr = [c for c in p.calls if c[0] == "correct"]
    assert corr and corr[-1][1]["score"] == "MISS" and corr[-1][2] == 0
    assert corr[-1][1].get("bounce") is True, "the hub must learn it was a bounce, not a miss (v52)"
    r = cl.post("/review/remove", json={"idx": 1, "reason": "phantom"})
    assert r.status_code == 200, r.text
    rems = [c for c in p.calls if c[0] == "remove"]
    assert rems and rems[-1][1] == 1


def test_review_correct_and_remove(tmp_path):
    cl = _cl(tmp_path, True)
    cl.post("/detect")
    cl.post("/detect")
    d = cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0, "y": 0}}).json()  # -> BULL
    assert d["held"][0]["score"] == "BULL" and d["preview_state"]["score"] == 70            # 50 + 20
    d = cl.post("/review/remove", json={"idx": 1}).json()
    assert len(d["held"]) == 1
    v = cl.post("/visit/commit").json()
    assert v["throws_in_session"] == 1 and v["state"]["score"] == 50


def test_flag_off_commits_per_dart(tmp_path):
    cl = _cl(tmp_path, False)
    d = cl.post("/detect").json()
    assert d["committed"] is True and d["throws_in_session"] == 1


def test_x01_batch_subtracts_through_review(tmp_path, mk_app):
    """501 in batch: hold 3 x S20 (20) -> preview + commit subtract to 441."""
    app = mk_app(_frames,
                     throw_source=FakeModel(), batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "x01"})
    for _ in range(3):
        d = cl.post("/detect").json()
    assert d["preview_state"]["score"] == 441          # 501 - 60, before commit
    v = cl.post("/visit/commit").json()
    assert v["throws_in_session"] == 3 and v["state"]["score"] == 441


class FixedModel:
    """Proposes caller-chosen contacts, one per /detect — lets a test land specific scores."""
    source = "model"

    def __init__(self, *xys):
        self.xys = list(xys)
        self.n = 0

    def propose(self, frames, prev=None):
        xy = self.xys[min(self.n, len(self.xys) - 1)]
        self.n += 1
        return Proposal(contact_mm={"x": xy[0], "y": xy[1]}, source="model")


def _x01_client(tmp_path, xys, start):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=FixedModel(*xys), batch_review=True)
    cl = TestClient(app)
    r = cl.post("/game/new", json={"mode": "x01", "config": {"start": start}})
    assert r.status_code == 200, r.text
    return cl


T20 = (0.0, 103.0)      # treble ring, sector 20 (top) = 60 points
S20 = (0.0, 50.0)       # 20
S3 = (0.0, -50.0)       # 3 (sector 3 sits opposite the 20)


S10 = (44.93970231495834, -21.91855733945389)  # single 10


def _leave_40_batch(cl):
    """Commit one visit that leaves 40 on a 170 DO game (start=40 is rejected)."""
    for _ in range(3):
        cl.post("/detect")                               # T20 T20 S10 via FixedModel prefix
    v = cl.post("/visit/commit").json()
    assert v["state"]["score"] == 40
    assert cl.post("/visit/new").status_code == 200      # clear full visit so next detect can hold
    return cl


def test_x01_batch_bust_reverts_whole_visit(tmp_path):
    """Bust must revert the visit through the batch: 40 left, 3 x S20 -> back to 40.
    (Drive 170→40 first — short starts are rejected by /game/new.)"""
    cl = _x01_client(tmp_path, [T20, T20, S10, S20, S20, S20], start=170)
    _leave_40_batch(cl)
    for _ in range(3):
        d = cl.post("/detect").json()
    assert d["preview_state"]["score"] == 40           # preview already shows the bust-revert
    v = cl.post("/visit/commit").json()
    assert v["state"]["score"] == 40


def test_preview_flags_the_busting_dart(tmp_path):
    """40 left, dart 1 = T20 (60) -> the visit is DEAD. The engine already knew (it reverts the
    score and ignores darts 2-3), but the preview didn't say so, and the UI cheerfully invited
    'THROW DART 2' with the score unchanged at 40 — which reads as 'the 60 didn't register'."""
    cl = _x01_client(tmp_path, [T20, T20, S10, T20, S3], start=170)
    _leave_40_batch(cl)
    d = cl.post("/detect").json()
    assert d["held"][0]["score"] == "T20"
    assert d["preview_busted"] is True and d["preview_bust_idx"] == 0
    assert d["preview_state"]["score"] == 40            # bust reverts to the visit start: correct

    # a dart 2 lands in a dead visit: still held (it physically exists) but changes nothing
    d = cl.post("/detect").json()
    assert d["preview_busted"] is True and d["preview_bust_idx"] == 0   # still the FIRST dart
    assert d["preview_state"]["score"] == 40
    v = cl.post("/visit/commit").json()
    assert v["state"]["score"] == 40                    # committed game agrees with the preview


def test_correcting_a_misread_bust_revives_the_visit(tmp_path):
    """The bust must not be a hard stop: if the model MISREAD the busting dart (T20 when it really
    hit S3), fixing it in review has to bring the visit back — nothing is committed until Confirm,
    so dart 2 counts again."""
    cl = _x01_client(tmp_path, [T20, T20, S10, T20, S3], start=170)
    _leave_40_batch(cl)
    cl.post("/detect")                                   # "T20" -> bust
    cl.post("/detect")                                   # S3, dead while the visit is busted
    d = cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": S3[0], "y": S3[1]}}).json()
    assert d["preview_busted"] is False and d["preview_bust_idx"] is None
    assert d["preview_state"]["score"] == 40 - 3 - 3     # both darts count again
    v = cl.post("/visit/commit").json()
    assert v["state"]["score"] == 34                     # the revived visit is what gets committed


def test_rev_lets_a_client_that_lost_the_poll_race_catch_up(tmp_path):
    """THE two-browser bug. /poll's throw event is a DESTRUCTIVE read — the monitor pops it — so with
    the UI open on a tablet AND a laptop, whichever polls first consumes the dart and the other never
    hears about it. On the losing screen no dart appears, so you press "Detect now" and create a
    phantom. (Seen live: two client IPs, a /detect after every auto-hold.)

    Fix: every response carries `rev`. The event is a hint; rev is the truth. A client whose rev is
    behind knows its picture is stale and re-reads /status."""
    cl = _x01_client(tmp_path, [S20], start=501)
    rev0 = cl.get("/status").json()["rev"]

    # the winning client's poll holds a dart (stand-in for the monitor event it consumed)
    cl.post("/detect")
    rev1 = cl.get("/status").json()["rev"]
    assert rev1 != rev0                                  # the server moved on...

    # the LOSING client polls and is told nothing landed — but rev tells it it is behind
    d = cl.get("/poll").json()
    assert d["event"] is False and d["rev"] == rev1      # ...and every poll says so, event or not
    # ...so it re-reads and sees the dart it never received
    assert len(cl.get("/status").json()["held"]) == 1

    # and it moves for corrections made on the OTHER screen too, not just new darts
    cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0.0, "y": 0.0}})
    assert cl.get("/poll").json()["rev"] != rev1


def test_new_game_discards_darts_still_under_review(tmp_path):
    """Starting a new game abandons the old one — its unreviewed darts must NOT survive into the new
    game. They did: /game/new reset everything except st.held, so the next Confirm scored the NEW
    game with the OLD game's darts (and the plan came back a dart short, which is how this surfaced)."""
    cl = _x01_client(tmp_path, [S20], start=501)
    cl.post("/detect")
    cl.post("/detect")
    assert len(cl.get("/status").json()["held"]) == 2

    d = cl.post("/game/new", json={"mode": "around_the_clock"}).json()
    assert d["held"] == []                               # the old game's darts are gone
    assert len(d["plan"]) == 3                           # ...so a full visit is planned again
    v = cl.post("/visit/commit").json()
    assert v["throws_in_session"] == 0                   # and nothing got committed to the new game


def test_no_bust_flag_on_a_clean_visit(tmp_path):
    """The flag must stay off when nothing busts — a false BUST banner would be worse than none."""
    cl = _x01_client(tmp_path, [S20], start=501)
    for _ in range(3):
        d = cl.post("/detect").json()
    assert d["preview_busted"] is False and d["preview_bust_idx"] is None
    assert d["preview_state"]["score"] == 441


def test_review_add_refuses_when_visit_is_already_full(tmp_path):
    """Field ATW + 501: ➕ on a full card INSERTED and shifted 1/2/3 → 2/3/4.

    Dart 1 was a miss-detection, 2 and 3 were right; adding the real dart 1 kept
    the phantom and committed four throws (ATW skipped a number; 501 stole a
    dart onto the opponent). Phantom the bad slot first, then ➕ — never a 4th.
    """
    cl = _cl(tmp_path, True)
    for _ in range(3):
        cl.post("/detect")
    r = cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 0.0}, "idx": 0})
    assert r.status_code == 409, r.text
    assert "full" in r.json()["detail"].lower()
    assert "phantom" in r.json()["detail"].lower()
    assert len(cl.get("/status").json()["held"]) == 3


def test_fourth_detect_does_not_grow_a_full_visit(tmp_path):
    cl = _cl(tmp_path, True)
    for _ in range(3):
        cl.post("/detect")
    r = cl.post("/detect")
    assert r.status_code == 409, r.text
    assert len(cl.get("/status").json()["held"]) == 3


def test_commit_held_drops_a_fourth_dart(tmp_path):
    """Belt: even if held is stuffed past the cap, apply only visit_cap throws."""
    cl = _cl(tmp_path, True)
    for _ in range(3):
        cl.post("/detect")
    st = cl.app.state.test_hooks["st"]
    st.held.append({"frames": None, "proposed": None, "confirmed": {"x": 0.0, "y": 0.0},
                    "source": "manual-add", "late_add": True, "bounce": False,
                    "confidence": 1.0, "flight": None})
    assert len(st.held) == 4
    v = cl.post("/visit/commit").json()
    assert v["throws_in_session"] == 3
    assert st.throw_in_visit == 3


def test_review_add_missed_dart(tmp_path):
    """A dart the monitor missed can be added at review; it commits with late_add=True
    (position from the tap; excluded from the training cache — frames conflate darts)."""
    import glob
    import json as _json
    cl = _cl(tmp_path, True)
    cl.post("/detect")                                             # 1 detected dart
    d = cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 0.0}}).json()   # + missed BULL
    assert len(d["held"]) == 2 and d["held"][1]["score"] == "BULL"
    v = cl.post("/visit/commit").json()
    assert v["throws_in_session"] == 2
    labs = [_json.load(open(p)) for p in sorted(glob.glob(str(tmp_path) + "/**/throw-*/label.json",
                                                          recursive=True))]
    assert labs[1]["late_add"] is True and "late_add" not in labs[0]


def test_visit_commit_returns_game_events(tmp_path):
    """Game events (esp. game_over) from the batched darts flow back to the UI on commit —
    otherwise the results/announcement flow never fires in batch mode."""
    cl = _cl(tmp_path, True)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})   # ends after 3 darts
    for _ in range(3):
        cl.post("/detect")
    v = cl.post("/visit/commit").json()
    types = [e["type"] for e in v["events"]]
    assert "game_over" in types and v["is_over"] is True


def test_preview_annotates_hits_and_advances_target_for_atc(tmp_path):
    """Target games in batch: held darts carry per-dart hit verdicts and the PREVIEW target advances
    (the UI highlights the preview target, and shows ✓/✗ instead of a meaningless points sum)."""
    import math
    from trainer.server import create_app as _ca
    from trainer.throw_source import Proposal

    class AimModel:
        source = "model"
        def __init__(self): self.queue = []
        def propose(self, frames, prev=None):
            return Proposal(contact_mm=self.queue.pop(0), source="model")

    m = AimModel()
    app = _ca(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", throw_source=m, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "around_the_clock"})          # target starts at 1
    a = math.radians(90 - 1 * 18)                                     # sector-1 centre, r=100 -> S1 hit
    m.queue = [{"x": 100 * math.cos(a), "y": 100 * math.sin(a)}, {"x": 0.0, "y": 50.0}]  # then S20 miss
    d1 = cl.post("/detect").json()
    assert d1["held_hits"] == [True] and d1["preview_target"] == 2   # hit 1 -> preview advances to 2
    d2 = cl.post("/detect").json()
    assert d2["held_hits"] == [True, False]                          # S20 is a miss for target 2


def test_preview_hits_none_for_point_games(tmp_path):
    """Point games (count_up): no hit verdicts -> the UI keeps the points-sum visit line."""
    cl = _cl(tmp_path, True)
    cl.post("/detect")
    d = cl.post("/detect").json()
    assert d["held_hits"] == [None, None]


def test_forced_takeout_commits_full_held_visit(tmp_path, mk_app):
    """Batch safety net: 3 held darts (throw_in_visit stays 0 in batch, so a plain throw_in_visit
    check never fires — visit_full has to also look at len(held)) + a settle that does NOT match
    the empty reference AND does not move content toward it by ratio is DISPUTED, NOT an auto
    force-commit (the old "forced takeout (visit full, stale ref)" blindly re-anchored
    from a dart-laden board; disputed changes neither the visit nor the anchor). Held stays —
    only a manual Pull (human authority) commits the held batch."""
    class OneEventMonitor(MonitorBase):
        motion = 0
        def __init__(self): self._ev = {c: np.full((720, 1280, 3), 200, np.uint8) for c in (0, 1, 2)}
        def poll_event(self):
            ev, self._ev = self._ev, None
            return ev
        def pop_flight(self): return None
        def fps(self): return {0: 30.0}
        def suppress(self, seconds): pass
        def snapshot(self): return _frames()

    app = mk_app(_frames,
                     throw_source=FakeModel(), monitor=OneEventMonitor(), batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    for _ in range(3):
        cl.post("/detect")                              # 3 held, uncommitted
    d = cl.get("/poll").json()                          # settle event, board NOT empty vs ref
    assert d.get("takeout") is None and d.get("disputed") is True
    s = cl.get("/status").json()
    assert s["throws_in_session"] == 0 and len(s["held"]) == 3, \
        "disputed must not touch the held batch — held stay, manual Pull commits"


def test_review_clear_discards_without_commit(tmp_path):
    """The clear-round escape hatch: held darts vanish, nothing is recorded, visit restarts."""
    cl = _cl(tmp_path, True)
    cl.post("/detect")
    cl.post("/detect")
    d = cl.post("/review/clear").json()
    assert d["held"] == [] and d["throws_in_session"] == 0


def test_full_visit_blip_is_ignored_but_real_pull_commits(tmp_path):
    """Field bug: with 3 held darts on the board, a motion settle that does NOT change the board
    (hand/lean blip) must be IGNORED — not force-committed as a fake pull. A real pull (board back
    to the empty reference) still commits + rolls the visit."""
    board = {"px": 100}                                    # 100 = board with darts, 0 = empty

    def cap():
        return {c: np.full((720, 1280, 3), board["px"], np.uint8) for c in (0, 1, 2)}

    class BlipMonitor(MonitorBase):
        motion = 0
        def __init__(self): self.next_ev = None
        def poll_event(self):
            ev, self.next_ev = self.next_ev, None
            return ev
        def pop_flight(self): return None
        def fps(self): return {0: 30.0}
        def suppress(self, seconds): pass
        def snapshot(self): return cap()

    mon = BlipMonitor()
    zeros = {c: np.zeros((720, 1280, 3), np.uint8) for c in (0, 1, 2)}
    app = create_app(str(tmp_path), capture_fn=lambda: (zeros if board["px"] == 0 else cap()),
                     ts_fn=lambda: "1", throw_source=FakeModel(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    board["px"] = 0
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})   # empty reference
    board["px"] = 100
    for _ in range(3):
        cl.post("/detect")                                  # 3 held; held frames = board-with-darts
    mon.next_ev = cap()                                     # blip: board unchanged (inc ~ 0)
    d = cl.get("/poll").json()
    assert d.get("takeout") is not True and d["event"] is False
    assert len(cl.get("/status").json()["held"]) == 3       # still in review
    mon.next_ev = zeros                                     # the REAL pull: board back to empty ref
    d = cl.get("/poll").json()
    assert d["takeout"] is True
    s = cl.get("/status").json()
    assert s["throws_in_session"] == 3 and s["held"] == []


def test_bounce_candidate_flagged_on_big_impact_without_board_change(tmp_path):
    """Bounce-out: motion peak >= _BOUNCE_PEAK with inc~0 is a dart that hit and fell out.

    ARMED 0.7.17 — it now RECORDS the bounce rather than only hinting at the button. It
    never false-triggered and caught every bounce but one over months of play, and it
    lands in batch review (held, not committed), so a wrong one costs one tap. A visit silently a
    dart short makes every average built on it a lie, which is what hint-only risked whenever the
    prompt was missed. DT_AUTO_BOUNCE=0 restores hint-only.
    """
    def cap():
        return {c: np.full((720, 1280, 3), 100, np.uint8) for c in (0, 1, 2)}

    class PeakMonitor(MonitorBase):
        motion = 0
        last_peak = 300
        def __init__(self): self.next_ev = None
        def poll_event(self):
            ev, self.next_ev = self.next_ev, None
            return ev
        def pop_flight(self): return None
        def fps(self): return {0: 30.0}
        def suppress(self, seconds): pass
        def snapshot(self): return cap()

    mon = PeakMonitor()
    zeros = {c: np.zeros((720, 1280, 3), np.uint8) for c in (0, 1, 2)}
    board = {"px": 0}
    app = create_app(str(tmp_path), capture_fn=lambda: (zeros if board["px"] == 0 else cap()),
                     ts_fn=lambda: "1", throw_source=FakeModel(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})   # ref = zeros
    board["px"] = 100
    cl.post("/detect")                                   # 1 held; prev frames = 100s
    mon.next_ev = cap()                                  # impact settle, board unchanged (inc~0)
    d = cl.get("/poll").json()
    assert d["bounce_candidate"] is True
    assert d.get("auto_bounce") is True, "armed: the bounce is recorded, not just hinted"
    held = d["held"]
    assert len(held) == 2, "the bounce goes ON the card — a short visit is a lying average"
    assert held[-1]["bounce"] is True, "marked a bounce, not a scored dart"
    mon.last_peak = 50                                   # small blip -> nothing at all
    mon.next_ev = cap()
    d = cl.get("/poll").json()
    assert d["bounce_candidate"] is False


def test_residual_settle_peak_does_not_hint_or_auto_bounce(tmp_path, monkeypatch):
    """After a stuck dart, residual peak ~163–166 with inc=0 is a deflection wobble.

    Gate IGNORE is correct (do not score). The advisory hint cried wolf: leaving the
    hint on so the bounce button could light is the player-visible defect. Auto stays
    behind _BOUNCE_PEAK_AUTO.
    """
    import trainer.params as params
    monkeypatch.setattr(params, "_BOUNCE_PEAK", 120)
    monkeypatch.setattr(params, "_BOUNCE_PEAK_AUTO", 250)

    def cap():
        return {c: np.full((720, 1280, 3), 100, np.uint8) for c in (0, 1, 2)}

    class PeakMonitor(MonitorBase):
        motion = 0
        last_peak = 166  # sample
        def __init__(self): self.next_ev = None
        def poll_event(self):
            ev, self.next_ev = self.next_ev, None
            return ev
        def pop_flight(self): return None
        def fps(self): return {0: 30.0}
        def suppress(self, seconds): pass
        def snapshot(self): return cap()

    mon = PeakMonitor()
    zeros = {c: np.zeros((720, 1280, 3), np.uint8) for c in (0, 1, 2)}
    board = {"px": 0}
    app = create_app(str(tmp_path), capture_fn=lambda: (zeros if board["px"] == 0 else cap()),
                     ts_fn=lambda: "1", throw_source=FakeModel(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    board["px"] = 100
    cl.post("/detect")
    mon.next_ev = cap()
    d = cl.get("/poll").json()
    assert d.get("event") is not True, "verdict path stays IGNORE — do not score the wobble"
    assert d.get("bounce_candidate") is not True, (
        "inc==0 peak~166 is deflection, not a bounce hint")
    assert d.get("auto_bounce") is not True, "must not put a phantom on the card"
    # no-event envelope omits held — /status is the card of record
    held = cl.get("/status").json()["held"]
    assert len(held) == 1, "only the real stuck dart — no auto-bounce append"
    assert held[0].get("bounce") is not True


def test_missing_dart_lands_in_the_slot_you_picked(tmp_path):
    """A dart 2 recovered AFTER dart 3 was detected must land in slot 2, not at the end.

    Appending unconditionally is what left a real visit recording darts 2 and 3 in swapped
    positions (reported from the board). Slots are the visit's order of throw; getting
    them wrong corrupts per-dart stats even when the visit total is right. ReviewBounceReq has
    carried `idx` for exactly this reason — add was the odd one out.
    """
    cl = _cl(tmp_path, True)
    cl.post("/detect")                       # slot 0
    cl.post("/detect")                       # detected next — really the THIRD dart thrown
    d = cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 0.0}, "idx": 1}).json()
    assert len(d["held"]) == 3
    assert d["held"][1]["score"] == "BULL", "the recovered dart must sit in the slot picked"
    assert d["held"][2]["score"] != "BULL", "the later dart shifts down, keeping throw order"


def test_missing_dart_without_idx_still_appends(tmp_path):
    """Back-compat: no idx (or out of range) keeps the original append behaviour."""
    cl = _cl(tmp_path, True)
    cl.post("/detect")
    d = cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 0.0}}).json()
    assert d["held"][-1]["score"] == "BULL"
    d = cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 0.0}, "idx": 99}).json()
    assert d["held"][-1]["score"] == "BULL", "out-of-range idx must append, not raise"


def test_missing_second_of_three_inserts_at_slot_2_and_shifts_the_third(tmp_path):
    """THE field case. Throw three fast, the app misses the SECOND.

    Darts 1 and 3 get scored into slots 1 and 2, so the empty slot is 3 while the missing dart
    belongs at slot 2 — a FILLED slot holding what is really dart 3. Adding at idx=1 must INSERT
    and push the later dart down, preserving throw order.

    An earlier client build refused filled slots ("pick an empty one"), which made the button
    useless in the one case it exists for, and picking slot 2 anyway MOVED that dart instead —
    which is how a real visit ended up recording darts 2 and 3 swapped.
    """
    cl = _cl(tmp_path, True)
    cl.post("/detect")                        # really dart 1 -> slot 0
    before = cl.post("/detect").json()["held"]   # really dart 3 -> slot 1 (dart 2 was missed)
    third = before[1]["score"]
    d = cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 0.0}, "idx": 1}).json()
    held = d["held"]
    assert len(held) == 3
    assert held[1]["score"] == "BULL", "the recovered dart takes slot 2"
    assert held[2]["score"] == third, "what was in slot 2 shifts to slot 3, keeping throw order"
    assert held[0]["score"] == before[0]["score"], "dart 1 is untouched"


def test_a_hand_added_dart_marks_the_WHOLE_visit_uncertain(tmp_path):
    """Once one dart is missing, which physical dart each label belongs to is a guess — so the doubt
    is a property of the whole 3-set, not of the added dart. Every throw in the visit is stamped
    visit_uncertain, which the flywheel uses to drop the round. "a bad
    correction is worse than one visit missing"."""
    import glob
    import json as _json
    cl = _cl(tmp_path, True)
    cl.post("/detect")                                                   # a normally-detected dart
    cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 0.0}})    # ...and one the rig missed
    cl.post("/visit/commit")
    labs = [_json.load(open(p)) for p in sorted(glob.glob(str(tmp_path) + "/**/throw-*/label.json",
                                                          recursive=True))]
    assert len(labs) == 2
    assert all(l.get("visit_uncertain") is True for l in labs), \
        "the auto-detected dart in a visit that needed a hand-add is NOT clean gold"
    assert labs[1]["late_add"] is True and "late_add" not in labs[0]     # still distinguishable


def test_atw_batch_hold_preview_target_holds_until_pull(tmp_path):
    """with DT_BATCH_REVIEW the highlight jumped on the 3rd *held* dart because
    `_preview` exposed current_target (advanced on dart 3) as preview_target, and render.ts prefers
    preview_target in batch mode. display_target must stay on the visit's number until new_visit."""
    cl = _cl(tmp_path, True)
    cl.post("/game/new", json={"mode": "around_the_world"})
    for n in (1, 2, 3):
        d = cl.post("/detect").json()
        assert d["preview_target"] == 1, "jumped off 1 after held dart %d" % n
        assert d["target"] == 1
    # still held — pull has not run; live game has not seen the darts either
    assert cl.app.state.test_hooks["st"].game.current_target == 1
    assert cl.app.state.test_hooks["st"].game.display_target == 1


def test_visit_commit_previews_the_post_boundary_atw_target(tmp_path):
    """ATW's displayed target holds at the visit's number until the PULL (new_visit) — but the
    manual Confirm button (/visit/commit) never calls new_visit on THIS path, only auto-takeout
    does. (One documented exception, not exercised here: a commit that re-affirms
    a visit brought back by /visit/resume on a provably empty board IS the takeout finishing, so it
    does cross the boundary — routes/review.py `_end_resumed_visit`, and visit_commit's docstring.
    The assertion below is still exactly right for the ordinary, non-resumed path.) Without a
    `preview_target` in the response, render.ts's batch fallback fell back to `target` (unmoved)
    and the highlight snapped back to the OLD number until the next pull. Players reported
    that the manual verify button sets the highlight back; pulling darts is different.
    /visit/commit must preview what new_visit WILL do, on a throwaway copy, without applying it."""
    cl = _cl(tmp_path, True)
    cl.post("/game/new", json={"mode": "around_the_world"})
    for _ in range(3):
        cl.post("/detect")
    v = cl.post("/visit/commit").json()
    assert v["preview_target"] == 2          # ATW visit 1 committed -> next visit targets 2
    assert v["target"] == 1                  # the LIVE game hasn't crossed the boundary (pull does that)


def test_visit_commit_preview_target_none_when_the_committed_visit_ends_the_game(tmp_path):
    """Guard: a committed visit that ends the game (is_over) must not preview a target past the
    end — `new_visit` on a copy of a finished game has nothing left to advance to."""
    cl = _cl(tmp_path, True)
    cl.post("/game/new", json={"mode": "around_the_world", "config": {"bull_finish": False}})
    st = cl.app.state.test_hooks["st"]
    st.game.idx = 19                          # last target (20) — this visit ends the game
    for _ in range(3):
        cl.post("/detect")
    v = cl.post("/visit/commit").json()
    assert v["is_over"] is True               # sanity: the committed visit did end the game
    assert v["preview_target"] is None


def test_a_clean_visit_is_not_marked_uncertain(tmp_path):
    """The flag must be rare and meaningful — a normal visit carries no doubt."""
    import glob
    import json as _json
    cl = _cl(tmp_path, True)
    cl.post("/detect")
    cl.post("/visit/commit")
    labs = [_json.load(open(p)) for p in glob.glob(str(tmp_path) + "/**/throw-*/label.json",
                                                   recursive=True)]
    assert labs and all("visit_uncertain" not in l for l in labs)


def test_status_never_shows_the_score_from_before_the_visit_during_a_pull(tmp_path):
    """(Bob's 27, Bermuda, solo ATC): after the pull the score flicked back to its
    value before the visit, then to the right one. commit_held empties `held` first and commits the
    darts one by one (a capture each on the Pi); a /status read in between saw neither the held
    darts nor the committed ones. /status must wait for the scoring lock."""
    import threading
    import time
    cl = _cl(tmp_path, True)
    for _ in range(3):
        cl.post("/detect")
    def shown():                                       # what the screen reads in batch mode
        v = cl.get("/status").json()
        return (v.get("preview_state") or v["state"])["score"]
    assert shown() == 60
    hooks = cl.app.state.test_hooks
    st, pipe = hooks["st"], hooks["pipe"]
    real_commit = pipe.commit

    def slow_commit(*a, **k):
        time.sleep(0.15)                               # a capture per dart on the Pi
        return real_commit(*a, **k)
    pipe.commit = slow_commit

    def pull():
        with st.scoring_lock:
            pipe.commit_held()
    t = threading.Thread(target=pull)
    seen = []
    t.start()
    while t.is_alive():
        seen.append(shown())
    t.join()
    seen.append(shown())
    assert set(seen) == {60}, seen


D20 = (0.0, 166.0)      # double ring, sector 20 = 40 points


def test_after_the_checkout_dart_the_visit_takes_no_more_darts(tmp_path):
    """(online): after a two-dart checkout the player's hand reaching for the darts
    was held as a third dart, offered to the hub ("not your turn") and committed into the next leg.
    A won leg or a finished game ends the visit: nothing after that dart is a dart of it."""
    cl = _x01_client(tmp_path, [T20, T20, S10, S20, S20, S20], start=170)
    _leave_40_batch(cl)
    cl.app.state.test_hooks["st"].throw_source = FixedModel(D20, S20)        # D20 checks out 40
    d = cl.post("/detect").json()
    assert d["preview_over"] is True and d["preview_visit_closed"] is True and d["preview_closed_idx"] == 0
    d = cl.post("/detect").json()                       # the hand after the checkout
    assert d.get("committed") is False or d.get("visit_full") is True
    status = cl.get("/status").json()
    assert len(status["held"]) == 1                      # still only the checkout dart


def test_a_bust_does_not_end_the_visit_for_the_remaining_darts(tmp_path):
    """Offline x01 players throw their remaining darts after a bust,
    and those are recorded as before."""
    cl = _x01_client(tmp_path, [T20, T20, S10, T20, S3], start=170)
    _leave_40_batch(cl)
    d = cl.post("/detect").json()
    assert d["preview_busted"] is True and d["preview_visit_closed"] is False
    cl.post("/detect")
    assert len(cl.get("/status").json()["held"]) == 2


def test_a_one_camera_settle_without_new_content_is_no_dart():
    """A one-camera settle (inc 103/0/0, peak 109, content -72) with two darts in — the second
    dart sagging — was held as a third dart and the real one was never looked for."""
    from trainer.pipeline.decide import phantom_one_cam
    assert phantom_one_cam({0: 103, 1: 0, 2: 0}, 109, -72, 2) is True
    assert phantom_one_cam({0: 103, 1: 0, 2: 0}, 109, -72, 0) is False      # the first dart of a visit
    assert phantom_one_cam({0: 103, 1: 45, 2: 0}, 109, -72, 2) is False     # two cameras saw it
    assert phantom_one_cam({0: 103, 1: 0, 2: 0}, 400, -72, 2) is False      # a real impact
    assert phantom_one_cam({0: 103, 1: 0, 2: 0}, 109, 80, 2) is False       # new content: a dart
    assert phantom_one_cam({0: 565, 1: 0, 2: 0}, 181, -343, 2) is False     # an accepted dart


# -- the checkout family: an attempt that is finished or bust ends the visit
#    (finishing 50: a player would expect that to be a new visit with pull in between) ------

BULL = (0.0, 0.0)
OFF_BOARD = (0.0, 300.0)


def _mode_client(tmp_path, mode, config, *xys):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=FixedModel(*xys), batch_review=True)
    cl = TestClient(app)
    r = cl.post("/game/new", json={"mode": mode, "config": config})
    assert r.status_code == 200, r.text
    return cl


def test_finishing50_bull_on_dart_one_closes_the_visit(tmp_path):
    """The field case: 50 out with the bull on dart 1. Darts 2 and 3 used to be scored on the 60
    attempt before any pull, and the shaded route offered S20 · D20 for it."""
    cl = _mode_client(tmp_path, "finishing50", {}, BULL, S20, S20)
    d = cl.post("/detect").json()
    assert d["preview_visit_closed"] is True and d["preview_closed_idx"] == 0
    assert d["plan"] == [] and d["plan_kind"] is None
    cl.post("/detect")                                   # the hand reaching for the darts
    assert len(cl.get("/status").json()["held"]) == 1


# -- the success moment: the game's own verdict, derived once in hold.preview --

def test_a_checkout_is_a_success_moment(tmp_path):
    cl = _mode_client(tmp_path, "finishing50", {}, BULL, S20)
    assert cl.post("/detect").json()["preview_success"] is True


def test_an_x01_checkout_is_a_success_moment(tmp_path):
    cl = _x01_client(tmp_path, [T20, T20, S10, S20, S20, S20], start=170)
    _leave_40_batch(cl)
    cl.app.state.test_hooks["st"].throw_source = FixedModel(D20)
    assert cl.post("/detect").json()["preview_success"] is True


def test_a_bust_or_a_dart_on_the_way_is_not_a_success_moment(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    cl = _mode_client(tmp_path / "a", "finishing50", {}, T20)
    assert cl.post("/detect").json()["preview_success"] is False          # bust
    cl2 = _mode_client(tmp_path / "b", "finishing50", {}, S20, S3)
    assert cl2.post("/detect").json()["preview_success"] is False         # a dart on the way
    assert cl2.post("/detect").json()["preview_success"] is False


def test_success_is_the_games_own_verdict():
    from trainer.games.base import GameEvent
    from trainer.pipeline.hold import is_success
    # a third-dart miss that ends the game by its rounds is not a success
    assert not any(is_success(e) for e in (GameEvent("round_complete", {"made": False}),
                                           GameEvent("game_over", {"reason": "rounds"}),
                                           GameEvent("bust", {"score": 40})))
    assert is_success(GameEvent("round_complete", {"made": True}))
    assert is_success(GameEvent("leg_complete", {"winner": "a"}))
    assert is_success(GameEvent("game_over", {"won": True}))
    assert is_success(GameEvent("game_over", {"winner": "a"}))


def test_auto_commit_stamps_the_success_on_the_event_itself(tmp_path):
    """Auto-commit (no batch review) has no preview: the committed events carry the same verdict
    (hold.is_success, the one derivation site) as `success`, beside type/payload — never inside
    the payload, which is published as it is. The UI pulses on that stamp."""
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=FixedModel(OFF_BOARD, BULL), batch_review=False)
    cl = TestClient(app)
    assert cl.post("/game/new", json={"mode": "finishing50", "config": {}}).status_code == 200
    d1 = cl.post("/detect").json()                       # a miss: a dart on the way
    assert d1["events"] and not any(e.get("success") for e in d1["events"])
    d2 = cl.post("/detect").json()                       # the bull: 50 out
    ok = [e for e in d2["events"] if e.get("success")]
    assert ok and all(e["success"] is True for e in ok)
    assert all("success" not in e["payload"] for e in d2["events"])


def test_checkout121_bull_on_dart_one_closes_the_visit(tmp_path):
    cl = _mode_client(tmp_path, "checkout", {"start": 50}, BULL, S20)
    d = cl.post("/detect").json()
    assert d["preview_visit_closed"] is True
    assert d["plan"] == []


def test_finishing50_a_bust_closes_the_visit(tmp_path):
    """Data quality (review ruling): darts after a bust in the checkout family would be scored on
    the NEXT attempt's number before the pull — wrong labels. The visit ends; x01 is unchanged."""
    cl = _mode_client(tmp_path, "finishing50", {}, T20, S20)
    d = cl.post("/detect").json()
    assert d["preview_busted"] is True and d["preview_visit_closed"] is True
    cl.post("/detect")
    assert len(cl.get("/status").json()["held"]) == 1


def test_finishing50_a_three_dart_miss_is_not_a_closed_visit_before_dart_three(tmp_path):
    cl = _mode_client(tmp_path, "finishing50", {}, S20, S3)
    d = cl.post("/detect").json()
    assert d["preview_visit_closed"] is False
    cl.post("/detect")
    assert len(cl.get("/status").json()["held"]) == 2


def test_finishing50_rig_sequence_spends_only_the_finished_attempt(tmp_path):
    """The rig's visit: BULL then two more darts, committed at the pull. Those two darts used to
    be the 60 attempt (59, round 3); now the 60 attempt is still to come."""
    cl = _mode_client(tmp_path, "finishing50", {}, BULL, S20, OFF_BOARD)
    for _ in range(3):
        cl.post("/detect")
    cl.post("/visit/commit")
    cl.post("/visit/new")
    s = cl.get("/status").json()["state"]
    assert s["checkout"] == 60 and s["round"] == 2


def test_match501_after_a_leg_won_on_dart_one_no_setup_route_is_shaded(tmp_path):
    """The next leg's setup route used to paint the empty slots after a checkout on dart 1/2."""
    cl = _mode_client(tmp_path, "match501", {"players": ["ann", "bob"], "legs": 2, "start": 170},
                      T20, T20, S10, S20, S20, S20, D20)
    for _ in range(3):
        cl.post("/detect")                               # ann: 170 -> 40
    cl.post("/visit/commit")
    cl.post("/visit/new")
    for _ in range(3):
        cl.post("/detect")                               # bob: 3 x S20
    cl.post("/visit/commit")
    cl.post("/visit/new")
    cl.app.state.test_hooks["st"].throw_source = FixedModel(D20)
    d = cl.post("/detect").json()                        # ann checks out 40 on dart 1: leg won
    assert d["preview_visit_closed"] is True
    assert d["plan"] == [] and d["plan_kind"] is None


def test_pass_the_board_checkout121_closes_the_visit_too(tmp_path):
    """Two players wrap the games in MultiPlayer; the attempt still ends the visit."""
    cl = _mode_client(tmp_path, "checkout", {"players": ["ann", "bob"], "start": 50}, BULL, S20)
    d = cl.post("/detect").json()
    assert d["preview_state"].get("multiplayer"), d["preview_state"]
    assert d["preview_visit_closed"] is True and d["plan"] == []
    cl.post("/detect")
    assert len(cl.get("/status").json()["held"]) == 1


@pytest.mark.parametrize("route", ["/visit/commit", "/visit/new"])
def test_status_never_shows_a_half_committed_visit_during_confirm_or_manual_pull(tmp_path, route):
    """CI (test_bounce_choice, `throw_in_visit` 1 for a two-dart visit): ✓ Confirm
    (POST /visit/commit) and the manual pull (POST /visit/new) ran commit_held WITHOUT the scoring
    lock, so the earlier fix above covered the automatic pull only. commit_held empties `held`,
    bumps `rev` (which sends every tablet to /status) and then commits dart by dart; a /status
    read in between showed a visit with some of its darts counted and the rest gone, and no later
    `rev` took a second screen off that view. Both routes must hold the scoring lock."""
    import threading
    import time
    cl = _cl(tmp_path, True)
    for _ in range(3):
        cl.post("/detect")

    def shown():                                       # what the screen reads in batch mode
        v = cl.get("/status").json()
        return (v.get("preview_state") or v["state"])["score"], v["throw_in_visit"], len(v["held"])
    assert shown() == (60, 0, 3)
    pipe = cl.app.state.test_hooks["pipe"]
    real_commit = pipe.commit

    def slow_commit(*a, **k):
        time.sleep(0.15)                               # a capture per dart on the Pi
        return real_commit(*a, **k)
    pipe.commit = slow_commit
    done = {}
    t = threading.Thread(target=lambda: done.update(r=cl.post(route)))
    seen = []
    t.start()
    while t.is_alive():
        seen.append(shown())
    t.join()
    assert done["r"].status_code == 200, done["r"].text
    # the visit as it stood, then the visit committed (the manual pull also opens the next one)
    after = (60, 3, 0) if route == "/visit/commit" else (60, 0, 0)
    assert shown() == after
    assert set(seen) <= {(60, 0, 3), after}, sorted(set(seen))


def _pull_captures(tmp_path, hand_added: bool) -> int:
    shots = []

    def capture():
        shots.append(1)
        return _frames()

    app = create_app(str(tmp_path), capture_fn=capture, ts_fn=lambda: "1",
                     throw_source=FakeModel(), batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    assert cl.post("/detect").status_code == 200
    if hand_added:
        r = cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 0.0}})
        assert r.status_code == 200, r.text
    before = len(shots)
    assert cl.post("/visit/new").status_code == 200
    return len(shots) - before


def test_manual_pull_files_a_hand_added_dart_under_its_own_snapshot(tmp_path):
    """A fast session: every dart held without frames cost the pull one
    more photograph (~0.5 s on the Pi) before the new visit's suppress was armed — the next
    visit's first dart then fell into the longer blind window. The manual Pull already took its
    snapshot; a hand-added dart must not add a capture to the pull."""
    plain = _pull_captures(tmp_path / "plain", hand_added=False)
    added = _pull_captures(tmp_path / "added", hand_added=True)
    assert added == plain
