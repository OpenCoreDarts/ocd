"""The bull-off as the PLAYER experiences it — the visit, the turn, and the handover.

Reproduced from the rig's own decision log: a bull-off with ten darts, no bull,
a coin-flip verdict, and then the 501 opened at 476.
The log's tell was the tiv sequence of one batch commit — `1, 1, 2`:

    {"score": "S12", "tiv": 1, ...} <- dart that ENDED the bull-off (the round cap, since removed)
    {"score": "S5", "tiv": 1, ...} <- tiv reset => a NEW game got this dart
    {"score": "S20", "tiv": 2, ...} <- ...and this one. 501 - 25 = 476.

Three defects, one phase:
  A. `_commit_held` iterates a local copy of `st.held`, so the handover swapping
     `st.game` mid-loop does not stop the remaining darts landing in the MATCH.
  B. A bull-off round is "both darts stay on the board ... then one
     pull" — but the visit still ran to 3, so a round straddled the pull and the
     thrower order read as gibberish at the oche.
  C. `game_start` announced `st.player`'s colour, not the colour of whoever the
     bull-off actually put at the oche (`first` is randomised), and nothing on the
     bus ever said the turn had changed — so the LEDs sat on the wrong player.
"""
import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.throw_source import Proposal
from trainer.tests.test_server_boards import _mm

BULL = {"x": 2.0, "y": 1.0}          # inner bull
WIDE = {"x": 60.0, "y": 20.0}        # nowhere near the bull


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class _Model:
    source = "model"

    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")


def _cl(tmp_path, batch=True):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=_Model(), batch_review=batch, telemetry_start=False)
    return TestClient(app)


def _start(cl, mode="bulloff_official"):
    return cl.post("/game/new", json={
        "mode": "match501", "player": "ann",
        "config": {"players": ["ann", "bob"], "legs": 2, "starter_mode": mode}})


def _hold(cl, mm):
    """Detect a dart, then place it exactly — the ordinary batch path.
    Returns the DETECT envelope (the one carrying visit_full/held_idx)."""
    r = cl.post("/detect").json()
    assert "held_idx" in r, r
    cl.post("/review/correct", json={"idx": r["held_idx"], "contact_mm": mm})
    return r


def _inject_surplus_held(cl, mm):
    """Append one extra held dart past visit_cap (bull-off is 2).

    /detect now refuses (len(held)+throw_in_visit >= visit_cap). The
    field leak was commit-time: a 3rd dart already on the card mid-handover. Inject
    the surplus into memory so the commit isolation test still covers that path.
    """
    st = cl.app.state.test_hooks["st"]
    st.held.append({
        "frames": _frames(), "proposed": mm, "confirmed": mm,
        "source": "model", "confidence": 1.0, "uncertain": False,
        "flight": None, "miss_mass": None, "no_position": False,
        "model_version": st.model_version,
    })


def _events(cl):
    return cl.get("/events/recent").json()["events"]


def _scores(state):
    """Both players' remaining, whatever wrapper match501 hands back."""
    if state.get("remaining") is not None:
        return list(state["remaining"])
    return [p.get("score", p.get("value")) for p in (state.get("per_player") or [])]


# --- A. no dart may be scored into a game the batch did not start against -------------

def test_darts_held_after_the_verdict_never_score_into_the_match(tmp_path):
    """The 501 opened at 476 because two bull-off darts landed in it."""
    cl = _cl(tmp_path)
    _start(cl)
    first = cl.get("/status").json()["state"]["current_player"]
    _hold(cl, WIDE)          # first player: outside the bull
    _hold(cl, BULL)          # second player: inner bull -> verdict, handover
    # /detect refuses past visit_cap=2; inject the surplus the old path allowed
    _inject_surplus_held(cl, _mm("T20"))
    cl.post("/visit/commit")

    v = cl.get("/status").json()
    assert v["state"]["game"] == "match501", v["state"]
    assert _scores(v["state"]) == [501, 501], (
        "a dart thrown during the bull-off scored into the match: %s" % v["state"])
    assert v["state"]["current_player"] != first          # the bull winner starts


def test_the_surplus_dart_is_still_kept_as_bulloff_training_data(tmp_path):
    """Never scored is not the same as never recorded — bull-off darts are exactly
    where the radial bias hurts, so the frames/labels must survive."""
    cl = _cl(tmp_path)
    _start(cl)
    _hold(cl, WIDE)
    _hold(cl, BULL)
    _inject_surplus_held(cl, _mm("T20"))
    cl.post("/visit/commit")
    st = cl.app.state.test_hooks["st"]
    runs = [m["run_id"] for m in st.last_flushed.values()]     # handover flushes the visit
    assert runs and all(r.endswith("-bull") for r in runs), runs
    assert len(runs) == 3, "all three darts belong to the bull-off phase: %s" % runs


def test_proximity_mode_has_the_same_leak_and_the_same_fix(tmp_path):
    """`bulloff_nearest` (autodarts "Normal") shares the object, so it shared the bug —
    and hit it HARDER: nearest-dart never ties in practice, so it always resolved on
    dart 2 of the old 3-dart visit and dart 3 always landed in the match."""
    cl = _cl(tmp_path)
    _start(cl, "bulloff_nearest")
    _hold(cl, {"x": 40.0, "y": 0.0})     # far
    _hold(cl, {"x": 8.0, "y": 0.0})      # nearer — decides on dart 2, same zone as no bull
    _inject_surplus_held(cl, _mm("T20"))
    cl.post("/visit/commit")
    v = cl.get("/status").json()
    assert v["state"]["game"] == "match501"
    assert _scores(v["state"]) == [501, 501], v["state"]


def test_bulloff_detect_refuses_a_third_dart(tmp_path):
    """visit_cap=2: after both bull-off throws, Detect now is full."""
    cl = _cl(tmp_path)
    _start(cl)
    _hold(cl, WIDE)
    _hold(cl, BULL)
    r = cl.post("/detect")
    assert r.status_code == 409
    assert "visit full" in r.json()["detail"].lower()


def test_proximity_mode_is_one_dart_each_too(tmp_path):
    cl = _cl(tmp_path)
    _start(cl, "bulloff_nearest")
    assert cl.get("/status").json()["visit_cap"] == 2
    assert not _hold(cl, {"x": 40.0, "y": 0.0})["visit_full"]
    assert _hold(cl, {"x": 8.0, "y": 0.0})["visit_full"]


def test_proximity_mode_decides_on_distance_even_when_neither_hit_the_bull(tmp_path):
    """The difference between the modes, pinned: `official` would re-throw this."""
    cl = _cl(tmp_path)
    _start(cl, "bulloff_nearest")
    first = cl.get("/status").json()["state"]["current_player"]
    _hold(cl, {"x": 40.0, "y": 0.0})
    _hold(cl, {"x": 8.0, "y": 0.0})
    cl.post("/visit/commit")
    v = cl.get("/status").json()
    assert v["state"]["game"] == "match501", "nearest dart decides it in one round"
    assert v["state"]["current_player"] != first


# --- B. a bull-off round is two darts, then one pull -------------------------

def test_a_bulloff_visit_is_two_darts_not_three(tmp_path):
    cl = _cl(tmp_path)
    _start(cl)
    r1 = _hold(cl, WIDE)
    assert not r1["visit_full"], "one dart in: the round is not done"
    r2 = _hold(cl, {"x": 10.0, "y": 4.0})     # outer bull vs outside -> second wins
    assert r2["visit_full"], "both players have thrown — the round is over, pull"


def test_a_rethrow_starts_a_fresh_visit_so_a_round_never_straddles_the_pull(tmp_path):
    """Both outside the bull -> re-throw. Round 2 must begin on dart 1 of a fresh visit,
    otherwise the thrower order reads as p0,p1,p1 at the oche."""
    cl = _cl(tmp_path)
    _start(cl)
    _hold(cl, WIDE)
    r = _hold(cl, {"x": -55.0, "y": 15.0})     # also outside the bull -> tie
    assert r["visit_full"], "the round is over — the board must ask for the pull"
    cl.post("/visit/commit")
    v = cl.get("/status").json()
    assert v["state"]["game"] == "bulloff" and v["state"]["round"] == 1
    assert v["throw_in_visit"] == v["visit_cap"], "round done, visit done — one pull"
    cl.post("/visit/new")                       # the pull
    v = cl.get("/status").json()
    assert v["throw_in_visit"] == 0 and v["visit_cap"] == 2
    assert v["state"]["round"] == 2


def test_the_bulloff_says_why_it_is_asking_for_another_round(tmp_path):
    """A re-throw says why. Silence here is what made the phase unreadable."""
    cl = _cl(tmp_path)
    _start(cl)
    _hold(cl, WIDE)
    _hold(cl, {"x": -55.0, "y": 15.0})
    cl.post("/visit/commit")
    s = cl.get("/status").json()["state"]
    assert s.get("rethrow_reason"), "round 2 with no stated reason: %s" % s


def test_nobody_wins_the_bull_so_nobody_starts_the_match(tmp_path):
    """The was "it finished when no-one got a bull" — and it had, on a
    hidden coin flip after 5 tied rounds. There is no cap any more (matching autodarts/WDF): the bull-off keeps asking until it is won,
    and the match cannot open on luck."""
    cl = _cl(tmp_path)
    _start(cl)
    for _ in range(7):
        _hold(cl, WIDE)
        _hold(cl, {"x": -55.0, "y": 15.0})      # neither dart in the bull
        cl.post("/visit/commit")
        cl.post("/visit/new")                   # the pull between rounds
    st = cl.app.state.test_hooks["st"]
    assert st.mode == "bulloff", "a tie must never hand the match to chance"
    assert st.starter_reason is None
    assert cl.get("/status").json()["state"]["round"] == 8

    _hold(cl, BULL)                             # somebody finally wins it
    _hold(cl, WIDE)
    cl.post("/visit/commit")
    assert st.mode == "match501" and st.starter_reason == "thrown"


# --- C. whoever is at the oche owns the colour ----------------------------------------

def test_game_start_announces_the_player_the_bulloff_actually_put_at_the_oche(tmp_path):
    """`first` is randomised — announcing st.player is a coin-flip lie."""
    cl = _cl(tmp_path)
    _start(cl)
    ev = [e for e in _events(cl) if e["type"] == "game_start"][-1]
    first = cl.get("/status").json()["state"]["current_player"]
    assert ev["data"]["player"] == first, ev["data"]


def test_the_turn_change_is_announced_before_the_second_player_throws(tmp_path):
    """In batch review the live game does not advance until commit, so nothing on the
    bus ever named the second thrower — the strip held player 1's colour all visit."""
    cl = _cl(tmp_path)
    _start(cl)
    first = cl.get("/status").json()["state"]["current_player"]
    second = "bob" if first == "ann" else "ann"
    _hold(cl, WIDE)
    turns = [e for e in _events(cl) if e["type"] == "turn"]
    assert turns, "no turn event: %s" % [e["type"] for e in _events(cl)]
    assert turns[-1]["data"]["player"] == second, turns[-1]["data"]
    assert turns[-1]["data"]["player_color"]


def test_the_match_opens_on_the_bull_winners_colour_not_the_session_players(tmp_path):
    cl = _cl(tmp_path)
    _start(cl)
    first = cl.get("/status").json()["state"]["current_player"]
    _hold(cl, WIDE)
    _hold(cl, BULL)
    cl.post("/visit/commit")
    winner = cl.get("/status").json()["state"]["current_player"]
    assert winner != first
    ev = [e for e in _events(cl) if e["type"] == "game_start"][-1]
    assert ev["data"].get("after_bulloff") is True
    assert ev["data"]["player"] == winner, ev["data"]


def test_the_board_asks_for_the_pull_before_the_match_starts(tmp_path):
    """The bull-off darts are still standing when the match opens. The new game legitimately
    starts its visit at dart 1, so every count said "ready" and the board invited the next
    throw over a full board — you cannot throw, and a dart there would diff against a stale
    reference. Only the pull clears it."""
    cl = _cl(tmp_path)
    _start(cl)
    _hold(cl, WIDE)
    _hold(cl, BULL)
    cl.post("/visit/commit")
    v = cl.get("/status").json()
    assert v["state"]["game"] == "match501"
    assert v["throw_in_visit"] == 0                      # the match's visit really is fresh
    assert v["awaiting_pull"] is True, "the bull-off darts have not been pulled yet"
    cl.post("/visit/new")                                # the pull
    assert cl.get("/status").json()["awaiting_pull"] is False


def test_a_fresh_game_is_not_awaiting_a_pull(tmp_path):
    cl = _cl(tmp_path)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    assert cl.get("/status").json()["awaiting_pull"] is False
