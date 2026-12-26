"""Pipeline talks to MatchPort, never to live_lane."""
from typing import Any

from trainer.tests.test_match_port import _Port
from trainer.tests.test_release_cooldown import _SpyMon, _dart, _rig
from trainer.throw_source import Proposal


def test_out_of_turn_signal_goes_through_port(tmp_path):
    mon = _SpyMon()
    _cl, _st, pipe = _rig(tmp_path, mon)

    class Port(_Port):
        def allows_scoring(self):
            return False

    p = Port()
    pipe.ctx.match_port = p
    # THROW path (dart frames + peak): opponent-turn returns waiting_turn.
    mon.arm(_dart(), landed_at=7.0, peak=300)
    out = pipe.decide_once()
    assert out.get("waiting_turn") is True
    assert ("turn", "out_of_turn") in p.calls


def test_no_live_lane_import_left_in_core():
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[1]
    hits = []
    for f in root.rglob("*.py"):
        if "tests" in f.parts:
            continue
        if re.search(r"import live_lane", f.read_text()):
            hits.append(str(f.relative_to(root)))
    assert hits == [], hits


# ── a dart thrown in the opponent's pull window ──────────────────────────


def _oot_rig(tmp_path, mon, allows):
    """A rig bound to a match whose turn state the test drives."""
    _cl, st, pipe = _rig(tmp_path, mon)

    class Port(_Port):
        def allows_scoring(self):
            return allows[0]

    pipe.ctx.match_port = Port()
    return st, pipe, pipe.ctx.match_port


def test_a_dart_thrown_early_is_held_not_lost(tmp_path):
    """It used to return event=False and drop the dart on the floor."""
    mon = _SpyMon()
    allows = [False]
    st, pipe, _p = _oot_rig(tmp_path, mon, allows)

    mon.arm(_dart(), landed_at=7.0, peak=300)
    out = pipe.decide_once()
    assert out.get("waiting_turn") is True
    assert out.get("pending_early") == 1, out
    assert len(st.pending_out_of_turn) == 1
    assert st.held == [], "it must NOT score into the opponent's window"


def test_the_early_dart_counts_when_the_turn_comes_back(tmp_path):
    mon = _SpyMon()
    allows = [False]
    st, pipe, _p = _oot_rig(tmp_path, mon, allows)

    mon.arm(_dart(), landed_at=7.0, peak=300)
    pipe.decide_once()
    assert len(st.held) == 0 and len(st.pending_out_of_turn) == 1

    allows[0] = True                       # the opponent pulled
    pipe.decide_once()
    assert st.pending_out_of_turn == []
    assert len(st.held) == 1, "the parked dart should now be in the visit"
    held = st.held[0]
    assert held.get("frames") is not None, held        # a real dart, not an empty shell
    assert held.get("confirmed") or held.get("proposed"), held


def test_the_early_dart_is_the_reference_for_the_next_one(tmp_path):
    """prev_frames must see the buffer: the dart is IN the board, so the next
    proposal has to diff against a reference that contains it."""
    from trainer.pipeline import anchor as pipeline_anchor
    mon = _SpyMon()
    allows = [False]
    st, pipe, _p = _oot_rig(tmp_path, mon, allows)

    mon.arm(_dart(), landed_at=7.0, peak=300)
    pipe.decide_once()
    parked = st.pending_out_of_turn[0]["frames"]
    assert parked is not None
    assert pipeline_anchor.prev_frames(st) is parked


def test_early_darts_are_discarded_if_the_match_goes_away(tmp_path):
    """Voided/left/finished: they belong to a visit that no longer exists and must
    never fall into the next game."""
    mon = _SpyMon()
    allows = [False]
    st, pipe, _p = _oot_rig(tmp_path, mon, allows)

    mon.arm(_dart(), landed_at=7.0, peak=300)
    pipe.decide_once()
    assert len(st.pending_out_of_turn) == 1

    class Dead(_Port):
        def live(self):
            return False

    pipe.ctx.match_port = Dead()
    pipe.decide_once()
    assert st.pending_out_of_turn == []
    assert st.held == [], "a dart from a dead match must not score into the next one"
    assert st.out_of_turn_last["outcome"] == "discarded"


# ── the manual doors ───────────────────────


def _client(tmp_path, allows, port_cls=None):
    """A batch-review rig with a live match port the test drives, plus its HTTP client."""
    from trainer.tests.test_release_cooldown import _rig as _r
    mon = _SpyMon()
    cl, st, pipe = _r(tmp_path, mon)

    base: Any = port_cls or _Port

    class Port(base):
        def allows_scoring(self):
            return allows[0]

    pipe.ctx.match_port = Port()
    return cl, st, pipe, pipe.ctx.match_port


def test_detect_now_off_turn_parks_the_dart_instead_of_dropping_it(tmp_path):
    """/detect used to 409 'not your turn' — the dart the player just said is
    in the board was gone, and the next proposal diffed against a board one dart short."""
    allows = [False]
    cl, st, pipe, port = _client(tmp_path, allows)
    r = cl.post("/detect")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["waiting_turn"] is True and body["parked"] is True
    assert body["pending_early"] == 1
    assert body["out_of_turn"]["outcome"] == "parked"
    assert st.held == [] and len(st.pending_out_of_turn) == 1
    assert not [c for c in port.calls if c[0] == "hold"], "nothing may reach the hub yet"
    allows[0] = True                                  # the opponent pulled
    pipe.decide_once()
    assert len(st.held) == 1 and st.pending_out_of_turn == []
    assert [c for c in port.calls if c[0] == "hold"]
    assert st.out_of_turn_last["outcome"] == "played"


def test_detect_now_on_turn_and_offline_are_unchanged(tmp_path):
    allows = [True]
    cl, st, pipe, port = _client(tmp_path, allows)
    assert cl.post("/detect").status_code == 200
    assert len(st.held) == 1 and st.pending_out_of_turn == []
    pipe.ctx.match_port = None
    assert cl.post("/detect").status_code == 200
    assert len(st.held) == 2


def test_review_verbs_that_create_a_dart_are_refused_off_turn(tmp_path):
    """💥 Bounce on the waiting board added a MISS the hub refused; the
    board then stopped following the hub and the advised pull committed it as a visit."""
    allows = [False]
    cl, st, pipe, port = _client(tmp_path, allows)
    r = cl.post("/review/bounce", json={"idx": None})
    assert r.status_code == 409 and "not your turn" in r.json()["detail"]
    r = cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 50.0}})
    assert r.status_code == 409 and "not your turn" in r.json()["detail"]
    r = cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 50.0}, "source": "manual"})
    assert r.status_code == 409
    assert st.held == [] and not [c for c in port.calls if c[0] == "hold"]
    allows[0] = True
    assert cl.post("/review/bounce", json={"idx": None}).status_code == 200
    assert cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 50.0}}).status_code == 200
    assert len(st.held) == 2


def test_review_verbs_on_a_held_dart_stay_allowed_off_turn(tmp_path):
    """Marking a dart this board ALREADY holds creates nothing — never block it."""
    allows = [True]
    cl, st, pipe, port = _client(tmp_path, allows)
    assert cl.post("/detect").status_code == 200
    allows[0] = False
    assert cl.post("/review/bounce", json={"idx": 0}).status_code == 200
    assert cl.post("/review/remove", json={"idx": 0, "reason": "phantom"}).status_code == 200


def test_review_verbs_offline_are_unaffected(tmp_path):
    from trainer.tests.test_release_cooldown import _rig as _r
    cl, st, pipe = _r(tmp_path, _SpyMon())
    assert pipe.ctx.match_port is None
    assert cl.post("/review/bounce", json={"idx": None}).status_code == 200
    assert cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 50.0}}).status_code == 200


def test_a_pull_on_the_board_that_is_not_on_turn_leaves_the_match_alone(tmp_path):
    """new_visit() on the waiting board's replica cleared the opponent's
    display hold — the board believed it was on turn, its darts were refused by the hub,
    and its hub pull came back 'nothing to pull'. Parked early darts left with the pull."""
    allows = [False]
    cl, st, pipe, port = _client(tmp_path, allows)
    assert cl.post("/detect").status_code == 200
    assert len(st.pending_out_of_turn) == 1
    calls = []
    st.game.new_visit = lambda: calls.append(1)        # count_up has no pull of its own
    assert cl.post("/visit/new").status_code == 200
    assert calls == [], "the replica's turn must not move on this board's pull"
    assert ("pull",) not in port.calls, "no hub pull for a visit that is not ours"
    # The parked dart is KEPT (it was thrown; it counts) but marked
    # pulled — it is out of the board, so it is nobody's diff reference any more.
    assert len(st.pending_out_of_turn) == 1 and st.pending_out_of_turn[0]["pulled"]
    from trainer.pipeline import anchor as pipeline_anchor
    assert pipeline_anchor.prev_frames(st) is not st.pending_out_of_turn[0]["frames"]
    allows[0] = True
    assert pipe.settle_out_of_turn() == 1
    assert len(st.held) == 1 and st.held[0].get("pulled") is True
    assert pipeline_anchor.prev_frames(st) is not st.held[0]["frames"]
    assert cl.post("/visit/new").status_code == 200
    assert calls == [1] and ("pull",) in port.calls


def test_a_pull_off_turn_still_reaches_the_hub_when_the_hub_holds_our_darts(tmp_path):
    """A replica that went wrong (dart applied past a full visit) said
    "not your turn" and swallowed this board's own pull of a visit the hub had completed.
    The hub holding our darts overrides the replica."""
    allows = [False]

    class Holding(_Port):
        def holds_darts(self):
            return True
    cl, st, pipe, port = _client(tmp_path, allows, Holding)
    calls = []
    st.game.new_visit = lambda: calls.append(1)
    assert cl.post("/visit/new").status_code == 200
    assert calls == [1] and ("pull",) in port.calls


# ── the turn boundary, not the motion loop, owns parked darts ────────────


def _monitorless(tmp_path, allows):
    """A board with NO motion loop (scripted rig / Detect-now only): decide_once_body
    returns at its monitor guard, which is where the only flush used to live."""
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    from trainer.tests.test_release_cooldown import _Model, _Sub, _empty
    app = create_app(str(tmp_path), capture_fn=_empty, ts_fn=lambda: "1",
                     submitter=_Sub(), throw_source=_Model(), monitor=None,
                     batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "player": "ann", "config": {"rounds": 3}})

    class Port(_Port):
        def allows_scoring(self):
            return allows[0]
    pipe = app.state.test_hooks["pipe"]
    pipe.ctx.match_port = Port()
    return cl, app.state.test_hooks["st"], pipe, pipe.ctx.match_port


def test_parked_dart_is_played_in_at_the_turn_boundary_without_a_motion_loop(tmp_path):
    allows = [False]
    cl, st, pipe, port = _monitorless(tmp_path, allows)
    assert cl.post("/detect").json()["parked"] is True
    allows[0] = True
    assert pipe.settle_out_of_turn() == 1       # the hub poll's door
    assert len(st.held) == 1 and st.pending_out_of_turn == []
    assert st.out_of_turn_last["outcome"] == "played"
    assert [c for c in port.calls if c[0] == "hold"]


def test_settle_keeps_the_dart_parked_while_still_off_turn(tmp_path):
    allows = [False]
    cl, st, pipe, port = _monitorless(tmp_path, allows)
    cl.post("/detect")
    assert pipe.settle_out_of_turn() == 0
    assert len(st.pending_out_of_turn) == 1 and st.held == []


def test_parked_dart_from_a_finished_leg_never_counts_in_the_next(tmp_path):
    allows = [False]
    cl, st, pipe, port = _monitorless(tmp_path, allows)
    st.game.legs = [0, 0]                       # stand-in: a legged game
    cl.post("/detect")
    assert st.pending_out_of_turn[0]["leg"] == 0
    st.game.legs = [0, 1]                       # the opponent checked out
    allows[0] = True
    assert pipe.settle_out_of_turn() == 0
    assert st.pending_out_of_turn == [] and st.held == []
    assert st.out_of_turn_last["outcome"] == "leg_over"


def test_parked_dart_is_discarded_when_the_game_ends_even_without_a_motion_loop(tmp_path):
    allows = [False]
    cl, st, pipe, port = _monitorless(tmp_path, allows)
    cl.post("/detect")
    port._live = False                          # match released
    pipe.decide_once()
    assert st.pending_out_of_turn == [] and st.held == []
    assert st.out_of_turn_last["outcome"] == "discarded"


def test_the_decide_tick_settles_too_on_a_monitorless_board(tmp_path):
    allows = [False]
    cl, st, pipe, port = _monitorless(tmp_path, allows)
    cl.post("/detect")
    allows[0] = True
    pipe.decide_once()                          # used to return at the monitor guard first
    assert len(st.held) == 1 and st.pending_out_of_turn == []


class _TurnSignalBoom(_Port):
    """A port whose turn signal raises — the plugin must never cost the dart."""
    def allows_scoring(self):
        return False

    def on_turn_signal(self, kind):
        raise RuntimeError("lane down")


def test_a_failing_turn_signal_is_logged_and_the_dart_still_parks(tmp_path):
    """The out-of-turn signal goes through notify_match_port like every other port call:
    it used to be hand-rolled with a bare `except: pass` at three sites, so a broken lane
    left no trace at all. Now the dart still parks, and the failure is a decision-log row."""
    from trainer.tests.test_release_cooldown import _lines
    mon = _SpyMon()
    _cl, st, pipe = _rig(tmp_path, mon)
    pipe.ctx.match_port = _TurnSignalBoom()
    mon.arm(_dart(), landed_at=7.0, peak=300)
    out = pipe.decide_once()
    assert out.get("waiting_turn") is True and len(st.pending_out_of_turn) == 1
    errs = [e for e in _lines(tmp_path)
            if e["type"] == "error" and e.get("where") == "match_port_turn_signal"]
    assert errs and "lane down" in errs[0]["err"]


def test_detect_now_with_a_failing_turn_signal_still_parks(tmp_path):
    from trainer.tests.test_release_cooldown import _lines
    cl, st, pipe, _port = _client(tmp_path, [False], port_cls=_TurnSignalBoom)
    r = cl.post("/detect")
    assert r.status_code == 200 and r.json()["parked"] is True
    assert [e for e in _lines(tmp_path) if e.get("where") == "match_port_turn_signal"]


def test_notify_match_port_uses_the_port_it_is_handed():
    """port= skips the second live() look (the hub poll may flip it between the two)."""
    from types import SimpleNamespace
    from trainer.online_match_port import notify_match_port
    calls = []

    class P:
        def live(self):
            raise AssertionError("live() must not be asked again")

        def on_turn_signal(self, kind):
            calls.append(kind)
    notify_match_port(SimpleNamespace(match_port=P(), elog=None), "w", "on_turn_signal",
                      "out_of_turn", port=P())
    assert calls == ["out_of_turn"]


def test_an_early_dart_with_a_vague_tip_is_not_parked(tmp_path, monkeypatch):
    """Twice, a detection at confidence 0.05 — the opponent's
    takeout seen by one camera — was parked as an early dart and flushed into the next visit
    as S8 / S7. Every real hold that night was >= 0.17. A parked dart needs a clear tip
    (params.OOT_MIN_CONF); a no-position proposal is never parked."""
    from trainer.tests.test_release_cooldown import _Model

    class Vague(_Model):
        def __init__(self, conf, npos=False):
            super().__init__()
            self.conf, self.npos = conf, npos

        def propose(self, frames, prev=None):
            return Proposal(contact_mm=self.contact, source="model", confidence=self.conf,
                            no_position=self.npos)

    for conf, npos in ((0.05, False), (0.9, True)):
        mon = _SpyMon()
        allows = [False]
        st, pipe, _p = _oot_rig(tmp_path / ("%s-%s" % (conf, npos)), mon, allows)
        st.throw_source = Vague(conf, npos)
        mon.arm(_dart(), landed_at=7.0, peak=300)
        out = pipe.decide_once()
        assert out.get("waiting_turn") is True
        assert st.pending_out_of_turn == [], (conf, npos)
        assert st.out_of_turn_last["outcome"] == "uncertain", st.out_of_turn_last
        kinds = [e[0] for e in pipe.ctx.elog.calls] if hasattr(pipe.ctx.elog, "calls") else []
        if kinds:
            assert "out_of_turn_uncertain" in kinds

    # a clear tip is still parked and played in when the turn comes back
    mon = _SpyMon()
    allows = [False]
    st, pipe, _p = _oot_rig(tmp_path / "clear", mon, allows)
    st.throw_source = Vague(0.6)
    mon.arm(_dart(), landed_at=7.0, peak=300)
    pipe.decide_once()
    assert len(st.pending_out_of_turn) == 1
    allows[0] = True
    pipe.decide_once()
    assert len(st.held) == 1 and st.pending_out_of_turn == []


# ── the flush's two live bugs ─────────────


def test_an_early_bounce_out_is_played_in_as_a_bounce(tmp_path, monkeypatch):
    """A bounce-out on the opponent's turn was parked with no position, and the flush handed
    that to hold(), which read the missing point (TypeError) after appending a half dart. It
    plays in as the in-turn auto bounce does: a sector-less MISS, never trained on, and the
    hub is told it was a bounce."""
    import trainer.params as params
    from trainer.tests.test_release_cooldown import _empty
    monkeypatch.setattr(params, "_BOUNCE_PEAK", 1)
    monkeypatch.setattr(params, "_BOUNCE_PEAK_AUTO", 1)
    mon = _SpyMon()
    allows = [False]
    st, pipe, port = _oot_rig(tmp_path, mon, allows)

    mon.arm(_empty(), landed_at=7.0, peak=300)       # an impact, and the board did not change
    out = pipe.decide_once()
    assert out.get("waiting_turn") is True and len(st.pending_out_of_turn) == 1, out
    assert st.pending_out_of_turn[0]["bounce"] is True
    assert st.pending_out_of_turn[0]["frames"] is not None, "the settled board, as in turn"

    allows[0] = True
    assert pipe.settle_out_of_turn() == 1
    assert st.pending_out_of_turn == [] and len(st.held) == 1
    h = st.held[0]
    assert h.get("bounce") is True and h.get("late_add") is True, h
    assert h.get("confirmed") is None and h.get("source") == "auto-bounce", h
    told = [c for c in port.calls if c[0] == "hold"]
    assert told and told[-1][1].get("bounce") is True, port.calls


def test_a_parked_dart_the_closed_visit_refuses_is_not_counted(tmp_path):
    """Dart 1 checks out, so hold() refuses dart 2 (visit_closed). The flush used to ignore
    that: it counted dart 2 as played and moved dart 2's `pulled` onto the checkout dart."""
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    from trainer.tests.test_batch_review import BULL, S20, FixedModel, _frames
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=FixedModel(BULL, S20), batch_review=True)
    cl = TestClient(app)
    assert cl.post("/game/new", json={"mode": "finishing50", "config": {}}).status_code == 200
    allows = [False]

    class Port(_Port):
        def allows_scoring(self):
            return allows[0]
    pipe, st = app.state.test_hooks["pipe"], app.state.test_hooks["st"]
    pipe.ctx.match_port = Port()

    assert cl.post("/detect").json()["parked"] is True      # the bull: 50 out
    assert cl.post("/detect").json()["parked"] is True      # the hand reaching for the darts
    assert len(st.pending_out_of_turn) == 2
    st.pending_out_of_turn[1]["pulled"] = True

    allows[0] = True
    assert pipe.settle_out_of_turn() == 1, "only the checkout dart was played"
    assert len(st.held) == 1 and st.pending_out_of_turn == []
    assert not st.held[0].get("pulled"), "dart 2's pull is not dart 1's"
    assert st.out_of_turn_last["outcome"] == "played" and st.out_of_turn_last.get("n") in (1, None)
