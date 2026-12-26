"""`/poll` rewired through the pure gate.

A verdict of DISPUTED must suppress the takeout — log it, set the prompt flag, touch NOTHING
else — and re-evaluate on the NEXT motion settle, not on a per-tick timer. An EXECUTED
takeout (TAKEOUT verdict) refreshes `empty_anchor` only when the post-state is CONFIRMED empty
against the anchor itself; a partial pull that merely moves content toward the anchor by
ratio must NOT refresh it — that is the difference between "we just proved the board is empty"
and "we think a dart left, but we can't prove the board is clear".

0.7.50 puts a FLOOR under the wait (`_DISPUTE_MAX_S`, trainer/params.py). "Only on the next
settle" is correct as a rule about what re-evaluates a dispute and wrong as a promise that the
wait ends: the field hung 2m14s on one, and because `visit_full` stays true for the
whole dispute, gate rule 4 pre-empts rule 5 for every settle in that window — the darts thrown
into it could not have been scored even if motion HAD fired. So the dispute also has to stay
VISIBLE (every /poll tick carries the flag, not just the tick that raised it) and BOUNDED (after
_DISPUTE_MAX_S of silence the next tick re-reads the board through the same gate).
"""
from trainer.monitor_port import MonitorBase
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer.monitor import board_change, board_content
from trainer.params import _DISPUTE_MAX_S
from trainer.server import create_app
from trainer.params import _EMPTY_THRESH, _THROW_THRESH, _PULL_RATIO
from trainer.throw_source import Proposal
from trainer.central_client import NullCentral


def _board(n):
    """A light board (200) with n dark dart-shaped rectangles (20) — same recipe as
    test_pull_detection.py's _board(), extended to 4 spots so a DISPUTED scenario (content
    moving AWAY from the anchor, not toward it) can be built without inventing a new pattern."""
    f = {c: np.full((720, 1280, 3), 200, np.uint8) for c in (0, 1, 2)}
    spots = [(200, 300), (500, 300), (800, 300), (1100, 300)]
    for c in (0, 1, 2):
        for i in range(n):
            x, y = spots[i]
            cv2.rectangle(f[c], (x, y), (x + 40, y + 120), (20, 20, 20), -1)
    return f


EMPTY = _board(0)


class _Sub(NullCentral):
    """Central-submitter stand-in — no real network, every call a no-op."""
    configured = True               # stands in for a real central
    def submit_throw(self, *a, **k): pass
    def post_highscore(self, *a, **k): pass
    def post_elo(self, *a, **k): pass
    def post_events(self, *a, **k): pass
    def post_feedback(self, *a, **k): pass
    def post_calibration(self, *a, **k): pass
    def post_identity_claim(self, *a, **k): pass
    def pending(self): return 0
    def get_leaderboard(self, *a, **k): return None
    def get_insights(self, *a, **k): return None
    def get_profile(self, *a, **k): return None


class _Model:
    source = "model"
    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")   # S20 — score is irrelevant here


class _Monitor(MonitorBase):
    """A single-slot fake: poll_event() is a destructive read (matches the real monitor and every
    other fake in this suite), so `/poll` sees exactly one settle per _inject_settled_event()."""
    motion = 0
    last_peak = 0

    def __init__(self):
        self._ev = None

    def poll_event(self):
        ev, self._ev = self._ev, None
        return ev

    def snapshot(self):
        return _board(0)

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}

    def suppress(self, seconds):
        pass

    def pop_flight(self):
        return None


@pytest.fixture
def client(tmp_path):
    mon = _Monitor()
    # `board["now"]` is what capture_fn() SEES — None means the default empty board, rebuilt per
    # call exactly as before. A test that needs the camera to report something else (the dispute
    # timeout re-reads the board through capture_fn, so what is standing on it decides the verdict)
    # pins it via client.board["now"].
    board = {"now": None}
    app = create_app(str(tmp_path),
                     capture_fn=lambda: (board["now"] if board["now"] is not None else _board(0)),
                     ts_fn=lambda: "1",
                     submitter=_Sub(), throw_source=_Model(), monitor=mon)
    tc = TestClient(app)
    tc.mon = mon                 # reach-through for _inject_settled_event — no server.py change needed
    tc.board = board
    return tc


@pytest.fixture
def batch_client(tmp_path):
    """Same rig in BATCH review — the shipped default on a real board, and the mode in which the
    stale-peak auto-bounce arm is reachable (`bounce` is hard-false when batch_review is off)."""
    mon = _Monitor()
    board = {"now": None}
    app = create_app(str(tmp_path),
                     capture_fn=lambda: (board["now"] if board["now"] is not None else _board(0)),
                     ts_fn=lambda: "1", submitter=_Sub(), throw_source=_Model(), monitor=mon,
                     batch_review=True)
    tc = TestClient(app)
    tc.mon = mon
    tc.board = board
    return tc


@pytest.fixture
def app_state(client):
    """The live SessionState (`st`) — reach-through via app.state.test_hooks."""
    return client.app.state.test_hooks["st"]


@pytest.fixture
def elog_events(tmp_path):
    """Live view over the decision log: re-reads events-*.jsonl on each iteration, so events
    logged by client.get(...)/post(...) calls made AFTER this fixture resolves are still visible
    (existing pattern — test_anchor_acl.py, test_event_log.py's _lines()).

    Depends on tmp_path alone — naming a client here would build a SECOND app just to satisfy the
    fixture, and reads every matching file so it works with `client` or `batch_client`."""
    import json

    class _Live:
        def __iter__(self):
            lines = []
            for p in sorted(tmp_path.glob("events-*.jsonl")):
                lines += p.read_text().splitlines()
            return iter(json.loads(l) for l in lines if l.strip())
    return _Live()


def _start_game_and_commit_three_darts(client):
    """Fill a visit the plain way (3 clean throws, ref/anchor untouched) so the dispute/refresh
    scenarios start from a known, fully-loaded visit."""
    client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    for b in (_board(1), _board(2), _board(3)):
        client.mon._ev = b
        r = client.get("/poll").json()
        assert r.get("event") is True and not r.get("takeout"), \
            "setup helper must land 3 plain throws before the dispute scenario begins"


def _inject_settled_event(client, frames):
    client.mon._ev = frames


def _frames_far_from_anchor():
    """4 blobs: visit already has 3 standing, this settle shows a 4th — content moves AWAY from
    the anchor (not toward it by ratio) and the board is nowhere near cleared. Neither a takeout
    invariant fires -> disputed (rule 4), the ghost scenario."""
    ev = _board(4)
    assert board_change(ev, EMPTY) >= _EMPTY_THRESH, \
        "fixture bug: must NOT read as cleared vs the anchor"
    assert board_change(ev, _board(3)) >= _THROW_THRESH, \
        "fixture bug: must look like something happened vs the last committed dart"
    assert board_content(ev, EMPTY) > board_content(_board(3), EMPTY), \
        "fixture bug: content must move AWAY from the anchor, not toward it"
    return ev


def _frames_matching(anchor):
    """An exact copy of the anchor's own frames -> board_change reads 0: a genuine, CONFIRMED
    empty pull (the anchor-refresh case)."""
    ev = {c: f.copy() for c, f in anchor.items()}
    assert board_change(ev, anchor) < _EMPTY_THRESH, \
        "fixture bug: must read as cleared vs the anchor"
    return ev


def _frames_partial_pull_vs(anchor):
    """Content dropped by ratio (board went from 3 darts to 1) but ONE dart still stands -> NOT
    cleared vs the anchor. Still a takeout (content moved toward the anchor by ratio), but the
    confirmed-empty refresh must not fire — emptiness was never proven."""
    ev = _board(1)
    assert board_change(ev, anchor) >= _EMPTY_THRESH, \
        "fixture bug: must NOT read as cleared vs the anchor (one dart still stands)"
    before = board_content(_board(3), anchor)
    after = board_content(ev, anchor)
    assert after < before * _PULL_RATIO, \
        "fixture bug: content must have moved toward the anchor by ratio"
    return ev


def test_suppressed_takeout_logs_and_prompts_but_changes_nothing(client, app_state, elog_events):
    """The ghost scenario: darts down, event frames that are neither cleared nor a ratio-pull
    vs the anchor, visit full -> disputed: no takeout, no visit clear, prompt flag set
    closes the old 'forced takeout (visit full, stale ref)' auto re-anchor)."""
    _start_game_and_commit_three_darts(client)
    round_before = app_state.round_idx
    _inject_settled_event(client, frames=_frames_far_from_anchor())
    r = client.get("/poll").json()
    assert r.get("takeout") is None and r.get("disputed") is True
    assert app_state.round_idx == round_before                 # visit NOT cleared
    assert app_state.disputed is True
    sup = [e for e in elog_events if e["type"] == "takeout_suppressed"]
    assert sup and {"inc", "empty_change", "content_before", "content_after",
                    "inc_cams", "fps", "verdict"} <= set(sup[0])


def test_no_timer_retry_second_quiet_poll_logs_nothing_new(client, elog_events):
    """Re-evaluation happens on the next motion settle — a second poll with no new
    settle event must not re-run the gate, let alone log another suppression.

    The 0.7.50 escape hatch does not weaken this: it is a floor under the wait, not a per-tick
    retry, so nothing extra may happen INSIDE the deadline. Both halves are asserted."""
    _start_game_and_commit_three_darts(client)
    _inject_settled_event(client, frames=_frames_far_from_anchor())
    client.get("/poll")
    n = len([e for e in elog_events if e["type"] == "takeout_suppressed"])
    client.get("/poll")                                        # NO new settle event injected
    assert len([e for e in elog_events if e["type"] == "takeout_suppressed"]) == n
    assert not [e for e in elog_events if e["type"] == "dispute_timeout"]


def test_disputed_flag_rides_every_quiet_tick_not_just_the_one_that_raised_it(client, app_state):
    """The hang's FIRST half: the dispute went invisible.

    The prompt is not a widget — showDisputedPrompt() writes a string into #msg (render.ts), an
    element 49 other UI call sites also write to; the screenshot shows one of them ("✓
    visit committed — pull the darts", actions.ts, written the line AFTER renderView) sitting on
    top of a live dispute. The client can only re-assert the prompt from a tick that carries the
    flag, and pre-0.7.50 exactly ONE tick ever did. So every quiet tick must now report it."""
    _start_game_and_commit_three_darts(client)
    _inject_settled_event(client, frames=_frames_far_from_anchor())
    assert client.get("/poll").json().get("disputed") is True   # the tick that raised it
    assert app_state.disputed is True
    for _ in range(3):                                         # ...and every quiet tick after
        assert client.get("/poll").json().get("disputed") is True


def test_quiet_tick_reports_disputed_false_when_there_is_no_dispute(client):
    """The other direction, and the reason this is a truthful field rather than a sticky one: with
    no dispute the key is present and FALSE. poll.ts acts only on a truthy `disputed`, so a false
    one is a no-op there — this must not resurrect the regression its "no else-if clearing branch"
    comment guards against (a quiet tick clearing a prompt that is still live)."""
    _start_game_and_commit_three_darts(client)
    assert client.get("/poll").json().get("disputed") is False


def test_full_envelope_carries_disputed_through_a_post_route(client, app_state):
    """The exact field sequence: dispute -> review taps "✓ Confirm visit" -> /visit/commit.

    That commit returns a FULL _game_view() envelope and the UI feeds it straight to renderView,
    whose showDisputedPrompt(!!v.disputed) is the only thing keeping the prompt on screen. With an
    EMPTY visit (nothing held) the commit does not run _commit, so it does not clear the dispute —
    the flag is still true server-side and the envelope has to say so, or the prompt dies with the
    render that was supposed to preserve it."""
    _start_game_and_commit_three_darts(client)
    _inject_settled_event(client, frames=_frames_far_from_anchor())
    client.get("/poll")
    assert app_state.disputed is True
    v = client.post("/visit/commit").json()
    assert v["state"] is not None, "sanity: /visit/commit must return a FULL envelope, not a stub"
    assert app_state.disputed is True, "an empty commit does not resolve a dispute"
    assert v.get("disputed") is True


def test_dispute_times_out_and_re_evaluates_the_board(client, app_state, elog_events):
    """The hang's SECOND half: the dispute never ended.

    Nothing reads `st.disputed` to decide anything, so "re-evaluate ONLY on the next settle" is an
    unbounded wait on an event the disputed state can stop producing (the incident window holds
    only near_miss lines — bursts that peaked under the trigger). After _DISPUTE_MAX_S the next
    tick stops waiting and puts the CURRENT board through the same gate: here the darts are gone,
    so it reads cleared and the takeout the dispute was suppressing finally executes."""
    _start_game_and_commit_three_darts(client)
    _inject_settled_event(client, frames=_frames_far_from_anchor())
    assert client.get("/poll").json().get("disputed") is True
    # The deadline is monotonic-based, so a test moves the CLOCK by moving the stamp: this is
    # "_DISPUTE_MAX_S + 1 seconds of silence have passed", with no sleep and no patched time.
    app_state.disputed_at = time.monotonic() - _DISPUTE_MAX_S - 1
    # the board is empty by now (the player DID pull; nothing settled loudly enough to say so)
    r = client.get("/poll").json()
    assert r.get("takeout") is True, "the dispute must resolve itself, not tick disputed forever"
    assert r.get("disputed") is False and app_state.disputed is False
    assert [e for e in elog_events if e["type"] == "dispute_timeout"], \
        "the escape hatch has to be legible in the decision log, not silent"


def test_dispute_timeout_re_arms_and_backs_off_when_the_darts_still_stand(client, app_state,
                                                                          elog_events):
    """The timeout is a re-read, not an amnesty: darts still on the board means the same verdict.

    And it must then wait out another full interval — /poll runs at 400ms, so a dispute nobody can
    resolve would otherwise snapshot the board 150 times a minute for as long as it lasts."""
    _start_game_and_commit_three_darts(client)
    _inject_settled_event(client, frames=_frames_far_from_anchor())
    client.get("/poll")
    client.board["now"] = _board(4)          # the camera still sees a full board: nothing was pulled
    app_state.disputed_at = time.monotonic() - _DISPUTE_MAX_S - 1
    r = client.get("/poll").json()
    assert r.get("takeout") is None and r.get("disputed") is True
    assert app_state.disputed is True
    n = len([e for e in elog_events if e["type"] == "dispute_timeout"])
    assert n == 1
    client.get("/poll")                       # immediately after: the deadline was re-stamped
    assert len([e for e in elog_events if e["type"] == "dispute_timeout"]) == n


def test_dispute_timeout_verdict_is_attributed_to_the_probe_not_to_a_settle(client, app_state,
                                                                            elog_events):
    """`takeout_suppressed` is a FLEET health metric (/v1/stats/detection). An unresolvable dispute
    now adds a row a minute to it, so those rows have to be separable from settle-borne ones."""
    _start_game_and_commit_three_darts(client)
    _inject_settled_event(client, frames=_frames_far_from_anchor())
    client.get("/poll")
    settle_row = [e for e in elog_events if e["type"] == "takeout_suppressed"][-1]
    assert settle_row["source"] == "settle"
    client.board["now"] = _board(4)
    app_state.disputed_at = time.monotonic() - _DISPUTE_MAX_S - 1
    client.get("/poll")
    probe_row = [e for e in elog_events if e["type"] == "takeout_suppressed"][-1]
    assert probe_row["source"] == "timeout"


def test_dispute_timeout_cannot_create_a_dart_after_an_undo_shrinks_the_visit(client, app_state,
                                                                              elog_events):
    """/undo drops throw_in_visit 3->2 and pops st.visit_frames. Since 0.7.64 undo also
    clears st.disputed (stale-prompt fix), re-arm a dispute here so the probe path still runs:
    the next probe measures a physically unchanged board against a baseline that describes one
    fewer dart → THROW → without the probe guard the dart just deleted would be re-created.

    The probe guard must make that unreachable. Nothing about this tick may commit."""
    _start_game_and_commit_three_darts(client)
    _inject_settled_event(client, frames=_frames_far_from_anchor())
    client.get("/poll")
    client.post("/undo")
    assert app_state.throw_in_visit == 2, "premise: undo shrinks the visit"
    assert app_state.disputed is False, "0.7.64: undo clears the stale dispute flag"
    # Re-arm dispute so the timeout probe still exercises the shrink+THROW guard.
    app_state.disputed = True
    tis, tiv = app_state.throws_in_session, app_state.throw_in_visit
    # the board did not change — only our idea of it did
    client.board["now"] = _board(3)
    app_state.disputed_at = time.monotonic() - _DISPUTE_MAX_S - 1
    r = client.get("/poll").json()
    assert r.get("event") is False and r.get("contact_mm") is None, "no dart may be born here"
    assert app_state.throws_in_session == tis and app_state.throw_in_visit == tiv
    assert app_state.held == []
    sup = [e for e in elog_events if e["type"] == "dispute_probe_suppressed"]
    assert sup and sup[-1]["verdict"] == "throw" and sup[-1]["source"] == "timeout", \
        "the gate really did say THROW — the guard is what stopped it, and must say so"


def test_dispute_timeout_cannot_append_a_phantom_bounce_from_a_stale_peak(batch_client, elog_events):
    """`monitor.last_peak` is written at settle and NEVER cleared, so on
    a probe tick it is the peak of whatever burst last fired. After "✓ Confirm visit" a batch visit
    sits at held == 0 / throw_in_visit == 3 with the darts still in the board — the ordinary state
    — and an unchanged board there classifies IGNORE. With AUTO_BOUNCE on by default that is one
    phantom bounce-out per minute, forever, off a motion peak from minutes ago."""
    st = batch_client.app.state.test_hooks["st"]
    batch_client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    for b in (_board(1), _board(2), _board(3)):
        batch_client.mon._ev = b
        batch_client.get("/poll")
    batch_client.post("/visit/commit")                 # held -> committed; darts still on the board
    assert st.held == [] and st.throw_in_visit == 3
    batch_client.mon._ev = _frames_far_from_anchor()
    assert batch_client.get("/poll").json().get("disputed") is True
    batch_client.mon.last_peak = 400                   # the stale peak of that very burst
    batch_client.board["now"] = _board(3)              # board unchanged since the last dart
    st.disputed_at = time.monotonic() - _DISPUTE_MAX_S - 1
    batch_client.get("/poll")
    assert st.held == [], "a probe tick must not append a bounce-out"
    assert not [e for e in elog_events if e["type"] == "auto_bounce"]
    sup = [e for e in elog_events if e["type"] == "dispute_probe_suppressed"]
    assert sup and sup[-1]["verdict"] == "ignore"


def test_dispute_timeout_takeout_still_defers_behind_a_dirty_crosshair_edit(client, app_state,
                                                                            elog_events):
    """The docstring's "nothing bypasses the save-first gate" claim, pinned. A probe-borne TAKEOUT
    is handed to the SAME branch a settle-borne one is, so `dirty=1` must stash it in
    st.pending_takeout rather than flush the visit out from under an unsaved correction."""
    _start_game_and_commit_three_darts(client)
    _inject_settled_event(client, frames=_frames_far_from_anchor())
    client.get("/poll")
    app_state.disputed_at = time.monotonic() - _DISPUTE_MAX_S - 1
    r = client.get("/poll?dirty=1").json()             # board is empty -> TAKEOUT, but edit is open
    assert r.get("save_first") is True and r.get("takeout") is None
    assert app_state.pending_takeout is not None
    assert app_state.pending_takeout["numbers"]["source"] == "timeout", \
        "a deferred probe takeout stays attributed to the probe"
    r2 = client.get("/poll").json()                    # edit saved -> executes on the next tick
    assert r2.get("takeout") is True and app_state.disputed is False


def test_dispute_timeout_with_no_frames_does_not_execute_a_takeout(client, app_state, elog_events):
    """An empty snapshot is not evidence of an empty board: board_change({}, anchor) is 0, which
    reads as "cleared" and would fire a takeout on no evidence at all (the same trap review.py's
    _end_resumed_visit documents). The probe must decline, not guess."""
    _start_game_and_commit_three_darts(client)
    _inject_settled_event(client, frames=_frames_far_from_anchor())
    client.get("/poll")
    client.board["now"] = {}                           # every camera failed to hand back a frame
    app_state.disputed_at = time.monotonic() - _DISPUTE_MAX_S - 1
    r = client.get("/poll").json()
    assert r.get("takeout") is None and r.get("disputed") is True
    assert app_state.disputed is True
    row = [e for e in elog_events if e["type"] == "dispute_timeout"][-1]
    assert row["reason"] == "no frames"


def test_confirmed_takeout_refreshes_anchor(client, app_state):
    """A takeout whose post-state matches the anchor refreshes it (drift absorption)."""
    _start_game_and_commit_three_darts(client)
    old_anchor = app_state.empty_anchor
    # A player walks to the board before pulling, so the last dart's LED verdict flash (~1.5s,
    # full-bright white since 0.9.22) is long out by the settle. This test throws and pulls in
    # the same millisecond, which would put the pull INSIDE the flash — and the anchor guard
    # correctly refuses a frame lit by it. Put the flash where a real pull finds it: over.
    app_state.verdict_flash_at -= 10.0
    _inject_settled_event(client, frames=_frames_matching(old_anchor))     # true pull to empty
    r = client.get("/poll").json()
    assert r.get("takeout") is True
    assert app_state.empty_anchor is not old_anchor            # confirmed-empty refresh fired


def test_a_pull_found_by_the_dispute_probe_refreshes_the_anchor_too(client, app_state):
    """The probe reads the board because nothing settled; when it finds the board empty, its
    picture is as good a new reference as a settled one. Without the refresh the drift that
    caused the dispute would stay in the anchor and dispute the next pull as well."""
    _start_game_and_commit_three_darts(client)
    old_anchor = app_state.empty_anchor
    _inject_settled_event(client, frames=_frames_far_from_anchor())
    client.get("/poll")
    assert app_state.disputed is True and app_state.empty_anchor is old_anchor
    app_state.verdict_flash_at -= 10.0                 # the last dart's light is long out
    client.board["now"] = _frames_matching(old_anchor)
    app_state.disputed_at = time.monotonic() - _DISPUTE_MAX_S - 1
    assert client.get("/poll").json().get("takeout") is True
    assert app_state.empty_anchor is not old_anchor


def test_partial_pull_takeout_does_not_refresh_anchor(client, app_state):
    """A takeout that only PROVES a pull happened (content moved toward the
    anchor by ratio), without proving the board is actually clear, must leave the anchor alone.

    Since the pull-confirmation wait, a not-confirmed-empty verdict no
    longer executes on its own tick — it waits for a confirming look (test_takeout_confirm.py).
    Here the dart REALLY still stands, so the wait resolves at the timeout; the anchor must still hold."""
    _start_game_and_commit_three_darts(client)
    old_anchor = app_state.empty_anchor
    # content drops by ratio but board is NOT empty vs anchor
    _inject_settled_event(client, frames=_frames_partial_pull_vs(old_anchor))
    r = client.get("/poll").json()
    assert r.get("event") is False and r.get("confirming") is True   # dirty verdict: waits first
    client.board["now"] = _board(1)                # the re-read agrees: one dart still standing
    app_state.takeout_confirm["t"] -= 60.0         # age past the confirm ceiling
    r = client.get("/poll").json()
    assert r.get("takeout") is True
    assert app_state.empty_anchor is old_anchor                # anchor untouched (not confirmed)


def test_manual_pull_clears_disputed(client, app_state):
    """Human authority: tapping Pull resolves a stuck dispute unconditionally, same tap
    that heals a stale anchor."""
    _start_game_and_commit_three_darts(client)
    _inject_settled_event(client, frames=_frames_far_from_anchor())
    client.get("/poll")
    assert app_state.disputed is True
    client.post("/visit/new")
    assert app_state.disputed is False
