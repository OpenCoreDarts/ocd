"""The pipeline publishes onto the trainer event bus at its existing seams:
dart_landed at detection (incl. auto-bounce, which bypasses _hold), throw at commit,
lifecycle GameEvents forwarded, takeout / game_start / game_abandon. Asserted via
GET /events/recent — read-only, so watching can never eat a dart."""
import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.throw_source import Proposal


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class FakeModel:
    source = "model"

    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")   # S20


def _cl(tmp_path, batch=True, mode="count_up", config=None):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=FakeModel(), batch_review=batch)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": mode, "config": config or {"rounds": 3}})
    return cl


def _events(cl):
    return cl.get("/events/recent").json()["events"]


def _types(cl):
    return [e["type"] for e in _events(cl)]


def test_game_start_carries_identity(tmp_path):
    cl = _cl(tmp_path)
    evs = _events(cl)
    assert [e["type"] for e in evs] == ["board_wake", "game_start"]
    assert evs[0]["data"] == {"for": "game_new"}
    d = evs[1]["data"]
    assert d["mode"] == "count_up" and d["run_id"] and d["player"]
    assert isinstance(d["players"], list) and d["players"]
    assert d["config"] == {"rounds": 3}


def test_batch_flow_dart_landed_then_throw(tmp_path):
    cl = _cl(tmp_path, batch=True)
    for _ in range(3):
        cl.post("/detect")
    assert _types(cl) == ["board_wake", "game_start", "dart_landed", "dart_landed", "dart_landed",
                          "visit_full"]     # third held dart announces wait-for-pull
    cl.post("/visit/commit")
    types = _types(cl)
    assert types.count("throw") == 3
    assert types.count("dart_landed") == 3      # commit must NOT re-publish held darts
    assert max(i for i, t in enumerate(types) if t == "dart_landed") \
        < min(i for i, t in enumerate(types) if t == "throw")


def test_throw_payload_and_count_up_outcome(tmp_path):
    cl = _cl(tmp_path, batch=True)
    cl.post("/detect")
    cl.post("/visit/commit")
    th = [e for e in _events(cl) if e["type"] == "throw"][0]["data"]
    assert th["score"] == "S20" and th["sector"] == 20 and th["ring"] == "single"
    assert th["outcome"] == "scored"        # count_up: no target -> never hit_target
    assert th["bounce"] is False and th["target"] is None
    assert th["run_id"] and th["player"] and th["throw_in_visit"] == 1


def test_dart_landed_payload(tmp_path):
    cl = _cl(tmp_path, batch=True)
    cl.post("/detect")
    dl = [e for e in _events(cl) if e["type"] == "dart_landed"][0]["data"]
    assert dl["score"] == "S20" and dl["held_idx"] == 0
    assert dl["outcome"] == "scored" and dl["confidence"] == 1.0
    assert dl["run_id"] and dl["player"]


def test_nonbatch_dart_landed_precedes_its_throw(tmp_path):
    """Non-batch /detect commits directly — _commit's own dart_landed (landed_published
    defaults False) must fire before its throw."""
    cl = _cl(tmp_path, batch=False)
    cl.post("/detect")
    types = _types(cl)
    assert types == ["board_wake", "game_start", "dart_landed", "throw"]


def test_pipeline_auto_bounce_publishes_dart_landed_bounce(tmp_path):
    """The THROW-path auto-bounce appends to st.held WITHOUT _hold — it must publish its
    own dart_landed. Harness borrowed from test_bounce_advisory."""
    from fastapi.testclient import TestClient as _TC
    from trainer.tests.test_bounce_advisory import _Mon, _Model, _blank, _dart_at

    mon = _Mon()
    mon.last_peak = 800
    app = create_app(str(tmp_path), capture_fn=_blank, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=mon, batch_review=True)
    cl = _TC(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    mon.next_ev = _dart_at(400, 360)
    assert cl.get("/poll").json().get("event") is True          # dart 1 sticks
    mon.next_ev = _dart_at(430, 360)                            # dart 2 "bounces"
    mon.last_peak = 1500
    d2 = cl.get("/poll").json()
    assert d2.get("auto_bounce") is True
    dl = [e for e in _events(cl) if e["type"] == "dart_landed"][-1]["data"]
    assert dl["outcome"] == "bounce" and dl["ring"] == "miss" and dl["sector"] is None
    assert dl["held_idx"] == 1


def test_manual_review_bounce_emits_no_dart_landed(tmp_path, monkeypatch):
    """/review/bounce with no idx is a MANUAL late_add append — not live detection.
    Contract: late additions emit no dart_landed; they still emit throw at commit."""
    cl = _cl(tmp_path, batch=True)
    cl.post("/review/bounce", json={})
    assert "dart_landed" not in _types(cl)
    cl.post("/visit/commit")
    th = [e for e in _events(cl) if e["type"] == "throw"]
    assert len(th) == 1 and th[0]["data"]["outcome"] == "bounce"
    assert _types(cl).count("dart_landed") == 0


def test_game_over_forwarded_once_score_update_never(tmp_path):
    cl = _cl(tmp_path, batch=True, mode="count_up", config={"rounds": 1})
    for _ in range(3):
        cl.post("/detect")
    cl.post("/visit/commit")
    types = _types(cl)
    assert "game_over" in types or "round_complete" in types
    assert "score_update" not in types


def test_takeout_published(tmp_path):
    cl = _cl(tmp_path, batch=True)
    pipe = cl.app.state.test_hooks["pipe"]
    pipe.do_takeout(_frames(), "test_pull", {})
    assert "takeout" in _types(cl)
    assert _events(cl)[-1]["type"] == "takeout"
    assert _events(cl)[-1]["data"]["reason"] == "test_pull"


def test_abandon_published_with_identity(tmp_path):
    cl = _cl(tmp_path, batch=True)
    pipe = cl.app.state.test_hooks["pipe"]
    pipe.abandon_game("test_void")
    ev = _events(cl)[-1]
    assert ev["type"] == "game_abandon"
    assert ev["data"]["reason"] == "test_void" and ev["data"]["run_id"]


def test_atw_batch_dart_landed_carries_the_games_hit_verdict(tmp_path):
    """ATW: preview judged dart N against the LIVE target (not
    the preview chain's), so commit flipped outcomes and the bridge flashed a burst
    of corrections after every pull. dart_landed now carries the game's own per-dart
    hit bit, and its outcome must MATCH what commit later publishes."""
    cl = _cl(tmp_path, batch=True, mode="around_the_world", config={})
    for _ in range(3):
        cl.post("/detect")            # S20 vs targets 1,2,3 — wrong segment each time
    pre = [e["data"] for e in _events(cl) if e["type"] == "dart_landed"]
    assert [d["hit"] for d in pre] == [False, False, False]
    assert [d["outcome"] for d in pre] == ["scored", "scored", "scored"]
    cl.post("/visit/commit")
    post = [e["data"] for e in _events(cl) if e["type"] == "throw"]
    assert [d["outcome"] for d in post] == [d["outcome"] for d in pre], \
        "preview and commit outcomes must agree or the bridge re-flashes on every pull"


def test_count_up_dart_landed_hit_is_none(tmp_path):
    cl = _cl(tmp_path, batch=True)
    cl.post("/detect")
    d = [e["data"] for e in _events(cl) if e["type"] == "dart_landed"][0]
    assert d["hit"] is None


def test_events_carry_player_color(tmp_path):
    """Player colour is additive, resolved, and never null on play events."""
    cl = _cl(tmp_path)
    d = _events(cl)[1]["data"]                       # game_start (direct publish, NOT _pub)
    assert d["player_color"] == "#ff5200"            # slot-0 default, nothing picked
    assert d["player_colors"] == ["#ff5200"] * len(d["players"])
    cl.post("/detect")
    landed = [e for e in _events(cl) if e["type"] == "dart_landed"][-1]
    assert landed["data"]["player_color"] == "#ff5200"


def test_picked_color_beats_slot_default_on_the_bus(tmp_path):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=FakeModel(), batch_review=True)
    cl = TestClient(app)
    cl.post("/roster/color", json={"player": "Ann", "color": "#123abc"})
    cl.post("/game/new", json={"mode": "count_up", "player": "Ann", "config": {"rounds": 3}})
    d = _events(cl)[-1]["data"]
    assert d["player_color"] == "#123abc"
    assert d["player_colors"] == ["#123abc"]


def test_nonbatch_dart_landed_carries_target(tmp_path):
    cl = _cl(tmp_path, batch=False, mode="around_the_world", config={})
    cl.post("/detect")
    d = [e["data"] for e in _events(cl) if e["type"] == "dart_landed"][0]
    assert d["target"] == 1               # ATW starts at 1; S20 missed it
    assert d["outcome"] == "scored"
    cl2 = _cl(tmp_path / "b", batch=False)
    cl2.post("/detect")
    d2 = [e["data"] for e in _events(cl2) if e["type"] == "dart_landed"][0]
    assert d2["target"] is None           # count_up: no target


def _faced(data):
    keys = ("remaining_before", "at_double", "double_target", "visit_busted", "darts_left")
    return {k: data[k] for k in keys if k in data}


def _throw_at(cl, x, y):
    r = cl.post("/throw", json={"confirmed_mm": {"x": x, "y": y}, "source": "manual"})
    assert r.status_code == 200, r.text
    return r


def test_checkout_events_carry_the_double_the_dart_faced(tmp_path):
    """32 left is one double. Both the landing and the commit say so, and the
    route stays off the wire. A mode with no such context omits the fields."""
    cl = _cl(tmp_path, batch=False, mode="checkout", config={"start": 32, "rounds": 3})
    assert cl.post("/detect").status_code == 200
    evs = _events(cl)
    dl = [e["data"] for e in evs if e["type"] == "dart_landed"][0]
    th = [e["data"] for e in evs if e["type"] == "throw"][0]
    expect = {"remaining_before": 32, "at_double": True, "double_target": "D16", "darts_left": 3}
    assert _faced(dl) == expect and _faced(th) == expect
    assert "route" not in dl and "intent_rule" not in th and "visit_busted" not in dl
    plain = _cl(tmp_path / "up", batch=False)
    plain.post("/detect")
    up = [e["data"] for e in _events(plain) if e["type"] == "throw"][0]
    assert "at_double" not in up and "remaining_before" not in up


def _walk_keys(obj, found):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("remaining_before", "at_double", "double_target",
                     "visit_busted", "darts_left"):
                found.append(k)
            _walk_keys(v, found)
    elif isinstance(obj, list):
        for v in obj:
            _walk_keys(v, found)


def test_status_does_not_carry_the_pre_apply_facts(tmp_path):
    """The five fact keys ride dart_landed and throw. GET /status stays without them."""
    cl = _cl(tmp_path, batch=True, mode="checkout", config={"start": 60, "rounds": 3})
    assert cl.post("/detect").status_code == 200
    found = []
    _walk_keys(cl.get("/status").json(), found)
    assert found == []


def test_an_auto_bounce_faces_the_score_the_held_dart_left(tmp_path):
    """A bounce bypasses hold() and still publishes the facts preview stashed for it."""
    cl = _cl(tmp_path, batch=True, mode="checkout", config={"start": 60, "rounds": 3})
    assert cl.post("/detect").status_code == 200
    from trainer.pipeline.decide import _hold_auto_bounce
    _hold_auto_bounce(cl.app.state.pipe, 300, {}, "bounce", frames=_frames())
    bounce = [e["data"] for e in _events(cl) if e["type"] == "dart_landed"][-1]
    assert bounce["outcome"] == "bounce"
    assert _faced(bounce) == {"remaining_before": 40, "at_double": True,
                              "double_target": "D20", "darts_left": 2}


def test_a_failed_preview_does_not_reuse_the_previous_darts_facts(tmp_path):
    """preview() raising after dart 1 must not stamp dart 1's 60-left onto the bounce."""
    cl = _cl(tmp_path, batch=True, mode="checkout", config={"start": 60, "rounds": 3})
    assert cl.post("/detect").status_code == 200
    pipe = cl.app.state.pipe

    def boom():
        raise RuntimeError("preview failed")

    pipe.preview = boom
    from trainer.pipeline.decide import _hold_auto_bounce
    _hold_auto_bounce(pipe, 300, {}, "bounce", frames=_frames())
    bounce = [e["data"] for e in _events(cl) if e["type"] == "dart_landed"][-1]
    assert bounce["outcome"] == "bounce"
    assert _faced(bounce) == {}


def test_a_held_second_dart_faces_the_score_the_first_one_left(tmp_path):
    """Batch review has not committed dart 1, but dart 2's landing already faces 40."""
    cl = _cl(tmp_path, batch=True, mode="checkout", config={"start": 60, "rounds": 3})
    assert cl.post("/detect").status_code == 200
    assert cl.post("/detect").status_code == 200
    landed = [e["data"] for e in _events(cl) if e["type"] == "dart_landed"]
    assert _faced(landed[0]) == {"remaining_before": 60, "at_double": False,
                                 "double_target": None, "darts_left": 3}
    assert _faced(landed[1]) == {"remaining_before": 40, "at_double": True,
                                 "double_target": "D20", "darts_left": 2}
    assert cl.post("/visit/commit").status_code == 200
    thrown = [e["data"] for e in _events(cl) if e["type"] == "throw"]
    assert _faced(thrown[0]) == _faced(landed[0])
    assert _faced(thrown[1]) == _faced(landed[1])


def test_a_dart_after_a_bust_is_not_still_at_a_double(tmp_path):
    """Three D20s leave 50. The next visit's T20 busts, and the dart after it is
    not another attempt at the double."""
    cl = _cl(tmp_path, batch=False, mode="x01", config={"start": 170})
    for _ in range(3):
        _throw_at(cl, 0, 165)            # D20, D20, D20 -> 50
    _throw_at(cl, 0, 103)                # T20 busts a 50
    _throw_at(cl, 0, 50)                 # S20, visit already dead
    evs = _events(cl)
    landed = [e["data"] for e in evs if e["type"] == "dart_landed"]
    thrown = [e["data"] for e in evs if e["type"] == "throw"]
    faced = {"remaining_before": 50, "at_double": True, "double_target": "BULL",
             "visit_busted": False, "darts_left": 3}
    assert _faced(landed[-2]) == faced and _faced(thrown[-2]) == faced
    assert thrown[-2]["outcome"] == "bust"
    dead = {"remaining_before": 50, "at_double": False, "double_target": None,
            "visit_busted": True, "darts_left": 2}
    assert _faced(landed[-1]) == dead and _faced(thrown[-1]) == dead


def test_bust_flashes_at_the_dart_not_at_the_pull(tmp_path):
    """a busting dart stayed green and the red arrived only at the
    pull (commit-time correction). The preview chain knows the bust the moment the
    dart is held — dart_landed says bust, and commit then confirms silently."""
    cl = _cl(tmp_path, batch=True, mode="x01", config={"start": 170})
    for _ in range(2):                     # visits 1-2: 6x S20 -> 50 remaining
        for _ in range(3):
            cl.post("/detect")
        cl.post("/visit/commit")
        cl.post("/visit/new")              # pull darts — without this the next visit 409s
    for _ in range(3):                     # visit 3: 30, 10, then S20 vs 10 -> BUST
        cl.post("/detect")
    dl = [e["data"] for e in _events(cl) if e["type"] == "dart_landed"][-1]
    assert dl["outcome"] == "bust"
    cl.post("/visit/commit")
    th = [e["data"] for e in _events(cl)
          if e["type"] == "throw" and e["data"]["throw_in_visit"] == 3][-1]
    assert th["outcome"] == "bust"
    assert th["outcome"] == dl["outcome"], "agreement = no correction flash at the pull"


def test_turn_is_announced_and_only_on_a_change(tmp_path):
    """`turn` is the one thing the bus never said (added 0.9.19). Everything else describes
    a dart that already landed, and under batch review the live game does not advance until
    commit — so `dart_landed` for darts 2 and 3 carried dart 1's thrower and the LED strip
    held one player's colour for a whole visit."""
    cl = _cl(tmp_path, batch=True, mode="match501",
             config={"players": ["ann", "bob"], "legs": 1, "start": 501})
    assert _types(cl) == ["board_wake", "game_start"], (
        "game_start already names the thrower — no turn should chase it")
    for _ in range(3):
        cl.post("/detect")
    cl.post("/visit/commit")
    assert not [e for e in _events(cl) if e["type"] == "turn"], (
        "the darts are still in the board — the turn has NOT passed yet")


def test_the_pull_announces_the_next_thrower(tmp_path):
    """Ordering trap: the game's new_visit() is what releases display_current onto the next
    player, and it runs INSIDE _begin_visit — after the `takeout` event. Announcing beside
    that event (the obvious spot) re-announces the player who just finished, leaving the
    strip a whole visit behind."""
    cl = _cl(tmp_path, batch=True, mode="match501",
             config={"players": ["ann", "bob"], "legs": 1, "start": 501})
    for _ in range(3):
        cl.post("/detect")
    cl.post("/visit/commit")
    cl.post("/visit/new")                      # the pull
    # Since v14 the pull-time announcement is DEFERRED by _TURN_FLIP_DELAY_S so the LED
    # flip lands inside the post-pull motion suppress (an instant flip re-lit the board
    # while the new visit's reference still showed the old lighting -> phantom dart 1,
    # turn-flip-baseline). It is still announced, and still names the
    # NEXT thrower — which is what this test has always been about.
    assert not [e for e in _events(cl) if e["type"] == "turn"], (
        "the pull-time turn must not fire instantly any more (v14)")
    import time as _t
    from trainer import params as _p
    _t.sleep(_p._TURN_FLIP_DELAY_S + 0.05)
    cl.app.state.test_hooks["pipe"].decide_once()          # the delivery clock
    turns = [e for e in _events(cl) if e["type"] == "turn"]
    assert turns, "nothing announced the turn after the deferral"
    nxt = cl.get("/status").json()["state"]["display_current_player"]
    assert turns[-1]["data"]["player"] == nxt == "bob", turns[-1]["data"]
    assert turns[-1]["data"]["player_color"], "a turn must carry the colour to repaint with"


def test_casual_race_finisher_does_not_publish_game_over_before_catch_up(tmp_path):
    """In casual 2-player x01 (`catch_up=True`), player 0
    checking out left player 1 with a catch-up visit (`st.game.is_over is False`), yet
    score.py forwarded the solo `game_over` onto the bus — sending ocd-wled into
    rainbow + whole-strip idle orange during player 1's turn."""
    cl = _cl(tmp_path, batch=True, mode="x01",
             config={"start": 60, "double_out": False, "players": ["ann", "leftie"]})
    for _ in range(3):
        cl.post("/detect")                  # 3x S20 = 60 -> ann finishes
    res = cl.post("/visit/commit").json()
    assert cl.get("/status").json()["is_over"] is False
    assert "game_over" not in _types(cl), (
        "must not publish game_over while catch-up visits remain")
    assert all(e["type"] != "game_over" for e in res.get("events", [])), (
        "must not return solo game_over to UI while catch-up visits remain")


def test_casual_multiplayer_nonbatch_and_auto_bounce_share_throw_run_id(tmp_path):
    """Non-batch direct commit (`score.py`) and auto-bounce (`decide.py`) must also carry
    the per-player `throw_run` on `dart_landed`, matching `throw`."""
    from fastapi.testclient import TestClient as _TC
    from trainer.tests.test_bounce_advisory import _Mon, _Model, _blank, _dart_at

    # Non-batch direct commit
    cl = _cl(tmp_path / "nb", batch=False, mode="x01",
             config={"start": 501, "players": ["ann", "leftie"]})
    cl.post("/detect")
    evs = _events(cl)
    dl = [e["data"] for e in evs if e["type"] == "dart_landed"][-1]
    th = [e["data"] for e in evs if e["type"] == "throw"][-1]
    assert dl["run_id"] == th["run_id"] and dl["run_id"].endswith("-p0")

    # Batch auto-bounce
    mon = _Mon()
    mon.last_peak = 800
    app = create_app(str(tmp_path / "ab"), capture_fn=_blank, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=mon, batch_review=True)
    cl2 = _TC(app)
    cl2.post("/game/new", json={"mode": "x01",
                                "config": {"start": 501, "players": ["ann", "leftie"]}})
    mon.next_ev = _dart_at(400, 360)
    assert cl2.get("/poll").json().get("event") is True
    mon.next_ev = _dart_at(430, 360)
    mon.last_peak = 1500
    assert cl2.get("/poll").json().get("auto_bounce") is True
    cl2.post("/visit/commit")
    evs2 = _events(cl2)
    dls2 = [e["data"] for e in evs2 if e["type"] == "dart_landed"]
    ths2 = [e["data"] for e in evs2 if e["type"] == "throw"]
    assert [(d["run_id"], d["throw_in_visit"], d["outcome"]) for d in dls2] == [
        (t["run_id"], t["throw_in_visit"], t["outcome"]) for t in ths2
    ]
    assert all(d["run_id"].endswith("-p0") for d in dls2)


def test_a_manual_pull_rings_the_same_takeout_as_the_automatic_one(tmp_path):
    """"Darts pulled" (POST /visit/new) commits the held visit and opens the next one. A listener
    must hear it the way it hears an automatic pull: the throws first, then `takeout`."""
    cl = _cl(tmp_path, batch=True)
    cl.post("/detect")
    cl.post("/detect")
    assert cl.post("/visit/new").status_code == 200
    types = _types(cl)
    assert types.count("takeout") == 1
    assert types.index("takeout") > max(i for i, t in enumerate(types) if t == "throw")
    take = [e["data"] for e in _events(cl) if e["type"] == "takeout"][0]
    assert take["reason"] == "manual"



class _Spots:
    """Proposes the given board spots in order, one per /detect."""
    source = "model"

    def __init__(self, spots):
        self.spots = list(spots)

    def propose(self, frames, prev=None):
        x, y = self.spots.pop(0)
        return Proposal(contact_mm={"x": float(x), "y": float(y)}, source="model")


def _held_cl(tmp_path, mode, config, spots):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                     throw_source=_Spots(spots), batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": mode, "config": config})
    return cl


def test_a_held_dart_says_what_it_did_to_the_visit(tmp_path):
    """Batch review knows at the landing what the pull will say: 60 left, S20 then D20.
    The S20 closes nothing; the D20 checks out, closes the visit and is a success."""
    cl = _held_cl(tmp_path, "checkout", {"start": 60, "rounds": 3}, [(0, 50), (0, 165)])
    cl.post("/detect")
    cl.post("/detect")
    first, second = [e["data"] for e in _events(cl) if e["type"] == "dart_landed"]
    assert (first["closes_visit"], first["preview_success"], first["preview_over"]) == (False, False, False)
    assert (second["closes_visit"], second["preview_success"]) == (True, True)
    for d in (first, second):
        assert "target" in d and "target_ring" in d


def test_landing_verdicts_stay_off_status(tmp_path):
    import json
    cl = _held_cl(tmp_path, "checkout", {"start": 40, "rounds": 3}, [(0, 165)])
    cl.post("/detect")
    body = json.dumps(cl.get("/status").json())
    for key in ("closes_visit", "remaining_before", "_bus_throw_facts"):
        assert key not in body, key


def test_a_held_dart_carries_the_target_it_faced(tmp_path):
    """Around the Clock on 1: the batch landing names target 1, like a direct commit does."""
    cl = _held_cl(tmp_path, "around_the_clock", {}, [(0, 50)])
    cl.post("/detect")
    landed = [e["data"] for e in _events(cl) if e["type"] == "dart_landed"][-1]
    direct = _cl(tmp_path / "direct", batch=False, mode="around_the_clock", config={})
    direct.post("/detect")
    dlanded = [e["data"] for e in _events(direct) if e["type"] == "dart_landed"][-1]
    assert landed["target"] == dlanded["target"]


def _edits(cl):
    return [e["data"] for e in _events(cl) if e["type"] == "visit_edited"]


def test_every_review_edit_publishes_the_whole_card(tmp_path):
    """A correction, a phantom removed, a bounce, a dart added, a missed-board dart and a clear
    each publish one visit_edited carrying the card as it now stands."""
    cl = _held_cl(tmp_path, "x01", {"start": 501}, [(0, 50), (0, 50)])
    cl.post("/detect")
    cl.post("/detect")                                      # S20, S20 held
    assert cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0, "y": 103}}).status_code == 200
    e = _edits(cl)[-1]
    assert (e["action"], e["idx"]) == ("correct", 0)
    assert [r["score"] for r in e["held"]] == ["T20", "S20"]
    assert e["held"][0]["remaining_before"] == 501 and e["held"][1]["remaining_before"] == 441
    assert e["held"][0]["x_mm"] == 0 and e["held"][0]["y_mm"] == 103
    assert cl.post("/review/remove", json={"idx": 1, "reason": "phantom"}).status_code == 200
    e = _edits(cl)[-1]
    assert (e["action"], e["idx"], [r["score"] for r in e["held"]]) == ("remove", 1, ["T20"])
    assert cl.post("/review/add", json={"contact_mm": {"x": 0, "y": 165}, "idx": 0}).status_code == 200
    e = _edits(cl)[-1]
    assert (e["action"], e["idx"], [r["score"] for r in e["held"]]) == ("add", 0, ["D20", "T20"])
    assert cl.post("/review/bounce", json={"idx": 0}).status_code == 200
    e = _edits(cl)[-1]
    assert (e["action"], e["idx"]) == ("bounce", 0)
    assert e["held"][0]["outcome"] == "bounce" and e["held"][0]["x_mm"] is None
    assert cl.post("/review/missed", json={}).status_code == 200
    e = _edits(cl)[-1]
    assert (e["action"], e["idx"], len(e["held"])) == ("missed", 2, 3)
    assert e["held"][2]["outcome"] == "miss"
    assert cl.post("/review/clear").status_code == 200
    e = _edits(cl)[-1]
    assert (e["action"], e["held"]) == ("clear", [])
    assert [x["action"] for x in _edits(cl)] == ["correct", "remove", "add", "bounce", "missed", "clear"]


def test_a_refused_edit_publishes_nothing(tmp_path):
    cl = _held_cl(tmp_path, "x01", {"start": 501}, [(0, 50)])
    cl.post("/detect")
    assert cl.post("/review/remove", json={"idx": 5}).status_code == 409
    assert _edits(cl) == []


def test_visit_edited_is_a_whitelist_not_the_preview(tmp_path):
    cl = _held_cl(tmp_path, "x01", {"start": 501}, [(0, 50)])
    cl.post("/detect")
    cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0, "y": 52}})
    e = _edits(cl)[-1]
    assert set(e) - {"run_id", "mode", "player", "player_color"} == {
        "action", "idx", "held", "preview_busted", "preview_visit_closed", "preview_success",
        "preview_over", "visit_band"}
    for key in ("frames", "proposed_mm", "confidence", "source", "preview_scoreboard", "plan"):
        assert key not in e and key not in e["held"][0], key


def test_party_moments_reach_the_bus(tmp_path):
    """Beat the Score: the first visit sets the bar, and that moment is on /events now."""
    cl = _cl(tmp_path, batch=False, mode="beat_score", config={"players": ["ann", "cat"], "lives": 3})
    for _ in range(3):
        assert cl.post("/throw", json={"confirmed_mm": {"x": 0, "y": 103}, "source": "manual"}).status_code == 200
    bars = [e["data"] for e in _events(cl) if e["type"] == "bar_set"]
    assert bars and bars[0]["player"] == "ann" and bars[0]["bar"] == 180


def test_every_forwarded_type_is_documented():
    import pathlib
    from trainer.events import FORWARDED_GAME_EVENTS
    doc = (pathlib.Path(__file__).resolve().parents[2] / "docs" / "EVENTS_API.md").read_text()
    for t in FORWARDED_GAME_EVENTS:
        assert "| `%s`" % t in doc or " `%s` " % t in doc, t


def test_events_docs_state_the_subscriber_caps():
    import pathlib
    from trainer.events import LOOPBACK_RESERVED, MAX_SUBSCRIBERS, MAX_SUBSCRIBERS_PER_CLIENT
    root = pathlib.Path(__file__).resolve().parents[2] / "docs"
    lan = MAX_SUBSCRIBERS - LOOPBACK_RESERVED
    for name in ("EVENTS_API.md", "BUILD_ON_THE_BOARD.md"):
        doc = (root / name).read_text()
        assert str(MAX_SUBSCRIBERS) in doc, name
        assert str(MAX_SUBSCRIBERS_PER_CLIENT) in doc, name
        assert str(lan) in doc, name
        assert "9th" not in doc, name


def _data(cl, ev_type):
    return [e["data"] for e in _events(cl) if e["type"] == ev_type]


def test_the_closing_event_carries_visit_band(tmp_path):
    """The dart that fills the visit carries visit_band, and so do the bust and the checkout.

    A 180 is "180". A bust whose darts add to 180 is null, on the throw and on `bust`.
    A straight-out 170 is a checkout, so null, on the throw and on `game_over`. Cricket marks
    are not a visit total. A correction recomputes the band from the card as it stands.
    """
    cl = _cl(tmp_path, batch=False, mode="x01", config={"start": 501})
    _throw_at(cl, 0, 103)
    _throw_at(cl, 0, 103)
    _throw_at(cl, 0, 103)
    throws = _data(cl, "throw")
    assert "visit_band" not in throws[0] and "visit_band" not in throws[1]
    assert throws[2]["visit_band"] == "180"
    landed = _data(cl, "dart_landed")
    assert "visit_band" not in landed[0] and landed[2]["visit_band"] == "180"

    bust = _cl(tmp_path / "bust", batch=False, mode="x01", config={"start": 170})
    _throw_at(bust, 0, 103)          # T20: 170 → 110
    _throw_at(bust, 0, 103)          # T20: 110 → 50
    _throw_at(bust, 0, 103)          # T20: below 0 → bust. Face value 180, which is a band.
    assert _data(bust, "throw")[2]["visit_band"] is None
    assert _data(bust, "bust")[-1]["visit_band"] is None

    out = _cl(tmp_path / "out", batch=False, mode="x01",
              config={"start": 170, "double_out": False})
    _throw_at(out, 0, 103)           # T20: 170 → 110
    _throw_at(out, 0, 103)           # T20: 110 → 50
    _throw_at(out, 0, 0)             # bull: 0, straight out. Face value 170, which is a band.
    assert _data(out, "throw")[2]["visit_band"] is None
    assert _data(out, "game_over")[-1]["visit_band"] is None
    assert _data(out, "bust") == []

    marks = _cl(tmp_path / "marks", batch=False, mode="cricket", config={})
    _throw_at(marks, 0, 103)
    _throw_at(marks, 0, 103)
    _throw_at(marks, 0, 103)
    assert _data(marks, "throw")[2]["visit_band"] is None

    card = _held_cl(tmp_path / "card", "x01", {"start": 501}, [(0, 50), (0, 50), (0, 50)])
    card.post("/detect")
    card.post("/detect")
    card.post("/detect")
    bands = []
    for i in range(3):
        assert card.post("/review/correct",
                         json={"idx": i, "contact_mm": {"x": 0, "y": 103}}).status_code == 200
        bands.append(_edits(card)[-1]["visit_band"])
    assert bands == ["100", "140", "180"]
    assert card.post("/review/correct",
                     json={"idx": 2, "contact_mm": {"x": 0, "y": 50}}).status_code == 200
    assert _edits(card)[-1]["visit_band"] == "140"
