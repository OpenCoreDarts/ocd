"""The caller turns one preview into one `call`, and the pipeline asks it at the three moments."""
import copy
import random
from types import SimpleNamespace
from typing import Any

import pytest

from trainer.games.base import Throw
from trainer.games.multiplayer import MultiPlayer
from trainer.games.registry import make_game
from trainer.games.x01 import X01
from trainer.pipeline.hold import is_success


def _host(**kw) -> Any:
    """The slice of the pipeline that the stage under test reads."""
    return SimpleNamespace(**kw)


@pytest.fixture(autouse=True)
def _stand_in_players_in_the_pack(monkeypatch):
    """The v1 pack's only name clips are real players' names; these tests use stand-ins, so the
    manifest gains them here (the shipped pack_ljspeech.txt is unchanged)."""
    from trainer.caller import phrases
    monkeypatch.setattr(phrases, "STEMS", phrases.STEMS | {"ann", "cat", "owen", "nia"})


def _throw(score: str) -> Throw:
    ring = {"S": "single", "D": "double", "T": "triple"}[score[0]]
    return Throw(score, int(score[1:]), ring)


def _preview(game, scores, *, run_id="run-1", visit_cap=3, player="ann"):
    """Apply score strings to a deepcopy the way trainer.pipeline.hold.preview does."""
    g = copy.deepcopy(game)
    bust_idx, success = None, False
    for i, score in enumerate(scores):
        if g.is_over:
            break
        for ev in g.apply_throw(_throw(score)):
            success = success or is_success(ev)
            if ev.type == "bust" and bust_idx is None:
                bust_idx = i
    return {
        "preview_state": g.state(),
        "preview_over": bool(g.is_over),
        "preview_busted": bust_idx is not None,
        "preview_bust_idx": bust_idx,
        "preview_success": success,
        "held": [{"score": score} for score in scores],
        "run_id": run_id,
        "visit_cap": visit_cap,
        "player": player,
    }


def _scores(pv):
    return [h.get("score") for h in (pv.get("held") or [])]


def _caller(tmp_path, **kw):
    from trainer.caller.caller import Caller
    from trainer.caller.settings import CallerSettings

    settings = CallerSettings(str(tmp_path))
    calls = []
    publish = kw.pop("publish", None) or (lambda payload: calls.append(dict(payload)))
    voice_ok = kw.pop("voice_ok", lambda: True)
    rng = kw.pop("rng", random.Random(0))
    online_fn = kw.pop("online", lambda: False)
    game = kw.pop("game", lambda: None)
    run_id = kw.pop("run_id", lambda: "fallback-run")
    patch = {"mode": kw.pop("mode", "both")}
    for key in ("online", "each_dart", "volume"):
        if key in kw:
            patch[key] = kw.pop(key)
    settings.update(patch)
    caller = Caller(
        settings, publish, voice_ok,
        rng=rng, online=online_fn, game=game, run_id=run_id)
    return caller, calls, settings


def _start(caller, mode="x01", extra=None, opener="ann"):
    # A resumed game stores the mode and visit without a game-on phrase, so a visit
    # assertion can count the calls that visit actually produced.
    caller.on_game_start(mode, {"resumed": True} if extra is None else extra, opener)


def _variant(clip: str, key: str) -> bool:
    return clip == key or (clip.startswith(key + "+") and clip[len(key) + 1:].isdigit())


def test_three_darts_call_the_total_once_and_a_correction_replaces_it(tmp_path):
    game = X01(start=501)
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    _start(caller)
    pv = _preview(game, ["T20", "T20", "T20"])
    caller.on_visit(pv, _scores(pv))
    assert len(calls) == 1
    assert calls[0]["clips"] == ["180"]
    assert calls[0]["reason"] == "total"
    assert calls[0]["replaces"] is None
    assert calls[0]["cid"] == 1
    assert calls[0]["visit"] == 1
    assert calls[0]["player"] == "ann"
    assert calls[0]["run_id"] == "run-1"
    assert calls[0]["sinks"] == ["tablet", "pi"]
    assert calls[0]["volume"] == 0.8
    caller.on_visit(pv, _scores(pv))
    assert len(calls) == 1
    corrected = _preview(game, ["T20", "T20", "S20"])
    caller.on_visit(corrected, _scores(corrected))
    assert len(calls) == 2
    assert calls[1]["clips"] == ["140"]
    assert calls[1]["replaces"] == calls[0]["cid"]
    assert calls[1]["reason"] == "total"
    assert calls[1]["visit"] == 1
    # The next visit (501 is not a finish, so no you-require) forgets that phrase.
    caller.on_turn("ann", False)
    assert len(calls) == 2
    again = _preview(game, ["T20", "T20", "T20"])
    caller.on_visit(again, _scores(again))
    assert calls[2]["clips"] == ["180"]
    assert calls[2]["replaces"] is None
    assert calls[2]["visit"] == 2


def test_a_second_solo_visit_is_not_a_correction_of_the_first(tmp_path):
    """A solo pull publishes no turn. The next 180 is a new visit, not a correction."""
    game = X01(start=501)
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    _start(caller)
    pv = _preview(game, ["T20", "T20", "T20"])
    caller.on_visit(pv, _scores(pv))
    assert [c["clips"] for c in calls] == [["180"]]
    caller.open_visit("ann", False)
    caller.on_visit(pv, _scores(pv))
    assert [c["clips"] for c in calls] == [["180"], ["180"]]
    assert calls[1]["replaces"] is None
    caller.on_turn("ann", False)
    assert len(calls) == 2


def test_a_bust_on_dart_one_is_called_at_that_dart_and_not_again_at_the_pull(tmp_path):
    game = X01(start=40)
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    _start(caller)
    pv = _preview(game, ["T20"])
    assert pv["preview_busted"] is True
    caller.on_visit(pv, _scores(pv))
    assert len(calls) == 1
    assert calls[0]["clips"][0].startswith("busted")
    assert calls[0]["reason"] == "bust"
    assert calls[0]["replaces"] is None
    caller.on_visit(pv, _scores(pv))
    assert len(calls) == 1


def test_a_checkout_on_dart_two_says_game_shot_once(tmp_path):
    game = X01(start=60)
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    _start(caller)
    pv = _preview(game, ["S20", "D20"])
    assert pv["preview_over"] is True
    assert "legs" not in pv["preview_state"]
    caller.on_visit(pv, _scores(pv))
    assert len(calls) == 1
    clip = calls[0]["clips"][0]
    assert _variant(clip, "gameshot")
    assert not clip.startswith("gameshot_l")
    assert calls[0]["clips"] != ["40"]
    assert calls[0]["reason"] == "checkout"
    caller.on_visit(pv, _scores(pv))
    assert len(calls) == 1


def test_a_non_winning_leg_is_game_shot_not_the_total(tmp_path):
    game = make_game("match501", {"players": ["ann", "nia"], "legs_to_win": 2, "start": 40})
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    _start(caller, "match501")
    pv = _preview(game, ["D20"])
    assert pv["preview_over"] is False
    assert sum(pv["preview_state"]["legs"]) == 1
    caller.on_visit(pv, _scores(pv))
    assert len(calls) == 1
    assert calls[0]["clips"] == ["gameshot_l1_n"]
    assert calls[0]["reason"] == "checkout"
    assert calls[0]["clips"] != ["40"]
    caller.on_visit(pv, _scores(pv))
    assert len(calls) == 1


def test_off_emits_nothing_and_a_missing_voice_emits_nothing(tmp_path):
    game = X01(start=501)
    pv = _preview(game, ["T20", "T20", "T20"])
    quiet, calls, _ = _caller(tmp_path / "off", mode="off", game=lambda: game)
    quiet.on_game_start("x01", {}, "ann")
    quiet.on_visit(pv, _scores(pv))
    quiet.on_turn("ann", False)
    assert calls == []
    mute, calls2, _ = _caller(tmp_path / "novoice", mode="both", voice_ok=lambda: False,
                              game=lambda: game)
    mute.on_game_start("x01", {}, "ann")
    mute.on_visit(pv, _scores(pv))
    mute.on_turn("ann", False)
    assert calls2 == []


def test_online_emits_nothing_unless_enabled_then_only_pi(tmp_path):
    game = X01(start=501)
    caller, calls, settings = _caller(tmp_path, mode="both", online=lambda: True, game=lambda: game)
    _start(caller)
    pv = _preview(game, ["T20", "T20", "T20"])
    caller.on_visit(pv, _scores(pv))
    assert calls == []
    settings.update({"online": True})
    caller.on_visit(pv, _scores(pv))
    assert len(calls) == 1
    assert calls[0]["clips"] == ["180"]
    assert calls[0]["sinks"] == ["pi"]


def test_a_remote_turn_gets_no_you_require(tmp_path):
    game = X01(start=40)
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    _start(caller)
    caller.on_turn("ann", True)
    assert calls == []
    caller.on_turn("ann", False)
    assert len(calls) == 1
    assert any(c.startswith("you_require") for c in calls[0]["clips"])
    assert "c_40" in calls[0]["clips"]
    assert calls[0]["reason"] == "turn"


def test_one_player_is_named_at_game_on_and_not_again(tmp_path):
    """"in single player calling the name makes no sense, after initial
    start". Alone: "you require 40". With a second player the name says whose turn it is."""
    solo = X01(start=40)
    caller, calls, _ = _caller(tmp_path, game=lambda: solo)
    _start(caller)
    caller.on_turn("ann", False)
    assert calls[-1]["clips"][-1] == "c_40" and "ann" not in calls[-1]["clips"]

    two = SimpleNamespace(players=["ann", "owen"], games=[X01(start=40), X01(start=32)])
    caller, calls, _ = _caller(tmp_path, game=lambda: two)
    _start(caller)
    caller.on_turn("ann", False)
    assert calls[-1]["clips"][0] == "ann" and calls[-1]["clips"][-1] == "c_40"
    assert calls[0]["replaces"] is None
    assert calls[0]["player"] == "ann"


def test_each_dart_replaces_the_total(tmp_path):
    game = X01(start=501)
    caller, calls, _ = _caller(tmp_path / "each", each_dart=True, game=lambda: game)
    _start(caller)
    pv = _preview(game, ["T20", "T20", "T20"])
    caller.on_visit(pv, _scores(pv))
    assert [c["clips"] for c in calls] == [["t20"], ["t20"], ["t20"]]
    assert all(c["reason"] == "dart" for c in calls)
    assert all(c["replaces"] is None for c in calls)
    assert "180" not in [clip for c in calls for clip in c["clips"]]
    caller.on_visit(pv, _scores(pv))
    assert len(calls) == 3

    bust_game = X01(start=40)
    bust, bust_calls, _ = _caller(tmp_path / "bust", each_dart=True, game=lambda: bust_game)
    _start(bust)
    bp = _preview(bust_game, ["T20"])
    bust.on_visit(bp, _scores(bp))
    assert [c["reason"] for c in bust_calls] == ["dart", "bust"]
    assert bust_calls[0]["clips"] == ["t20"]
    assert bust_calls[1]["clips"][0].startswith("busted")


def test_cricket_says_game_on_and_game_shot_and_nothing_for_a_visit(tmp_path):
    caller, calls, _ = _caller(tmp_path)
    caller.on_game_start("cricket", {}, None)
    assert len(calls) == 1
    assert calls[0]["clips"][0].startswith("gameon")
    assert calls[0]["reason"] == "game_start"
    game = make_game("cricket", {"players": ["ann"]})
    pv = _preview(game, ["T20", "T20", "T20"])
    assert pv["preview_over"] is False
    assert "legs" not in (pv["preview_state"] or {})
    caller.on_visit(pv, _scores(pv))
    assert len(calls) == 1
    over = dict(pv, preview_over=True)
    caller.on_visit(over, _scores(over))
    assert len(calls) == 2
    clip = calls[1]["clips"][0]
    assert _variant(clip, "gameshot")
    assert not clip.startswith("gameshot_l")
    assert not clip.isdigit()
    caller.on_turn("ann", False)
    assert len(calls) == 2


def test_a_hook_that_raises_inside_never_reaches_the_pipeline(monkeypatch, tmp_path):
    import trainer.caller.caller as caller_mod

    hit = {"n": 0}

    def boom(*a, **k):
        hit["n"] += 1
        raise RuntimeError("phrase broke")

    monkeypatch.setattr(caller_mod, "visit_phrase", boom)
    game = X01(start=501)
    caller, _, _ = _caller(tmp_path / "phrase", game=lambda: game)
    _start(caller)
    pv = _preview(game, ["T20", "T20", "T20"])
    caller.on_visit(pv, _scores(pv))
    caller.on_turn("ann", False)
    caller.on_game_start("x01", {}, "ann")
    assert hit["n"] >= 1

    def publish(_payload):
        raise RuntimeError("bus broke")

    loud, _, _ = _caller(tmp_path / "bus", publish=publish)
    loud.on_game_start("x01", {}, "ann")
    loud.on_visit(pv, _scores(pv))
    loud.on_turn("ann", False)

    def broken_game():
        raise RuntimeError("game broke")

    seated, _, _ = _caller(tmp_path / "game", game=broken_game)
    _start(seated)
    seated.on_turn("ann", False)


def test_publish_game_start_calls_the_caller_once_and_not_on_turn():
    from trainer.pipeline.events import publish, publish_game_start, pub_turn

    class Bus:
        def __init__(self):
            self.events = []

        def publish(self, ev, data):
            self.events.append((ev, dict(data)))

    class Rec:
        def __init__(self):
            self.starts = []
            self.turns = []

        def on_game_start(self, mode, extra, opener):
            self.starts.append((mode, dict(extra), opener))

        def on_turn(self, player, remote):
            self.turns.append((player, remote))

    def host_for(caller):
        st = SimpleNamespace(
            player="ann", run_id="r-1", mode="x01",
            game=SimpleNamespace(players=["ann"], current_player="ann"),
            pull_started_ts=None, verdict_flash_at=None, celebrate_until=None)
        ctx = SimpleNamespace(events=Bus(), roster=None, elog=lambda *a, **k: None)
        if caller is not None:
            ctx.caller = caller
        host: Any = SimpleNamespace(st=st, ctx=ctx, last_turn={"player": None})
        host.pub = lambda ev, **data: publish(ctx, st, ev, **data)
        host.pub_turn = lambda player=None, force=False, announce=True: pub_turn(
            host, player=player, force=force, announce=announce)
        return host

    bare = host_for(None)
    publish_game_start(bare, "x01", {"start": 501}, ["ann"])
    assert bare.ctx.events.events[0][0] == "game_start"
    assert bare.last_turn["player"] == "ann"

    rec = Rec()
    host = host_for(rec)
    publish_game_start(host, "x01", {"start": 501}, ["ann"], resumed=True)
    assert rec.starts == [("x01", {"resumed": True}, "ann")]
    assert rec.turns == []
    host.pub("turn", player="ann")
    assert rec.turns == [("ann", False)]


def test_hold_correct_and_remove_call_on_visit_once():
    from trainer.pipeline.hold import hold
    from trainer.review_ops import add, bounce, correct, remove

    seen = []

    class Rec:
        def on_visit(self, pv, scores):
            seen.append((pv.get("tag"), list(scores)))

    st = SimpleNamespace(
        held=[], takeout_snapshot=None, model_version="m",
        throw_source=SimpleNamespace(extent=178.0))
    ctx = SimpleNamespace(st=st, caller=Rec(), touch=lambda: None, elog=lambda *a, **k: None)
    pv = {"tag": "hold", "held": [{"score": "T20"}], "held_hits": [True],
          "preview_state": {}, "preview_busted": False}

    def preview():
        return pv

    host: Any = SimpleNamespace(
        st=st, ctx=ctx, preview=preview,
        pub=lambda *a, **k: None, pub_turn=lambda *a, **k: None,
        frozen_visit_cap=lambda: 3)
    hold(host, None, {"x": 0.0, "y": 0.0}, "manual",
         score_parts_fn=lambda x, y: ("T20", 20, "triple"))
    assert seen == [("hold", ["T20"])]

    st.held = [{"confirmed": {"x": 0.0, "y": 0.0}}]
    seen.clear()
    n = {"n": 0}

    def corrected():
        n["n"] += 1
        return {"tag": "correct", "held": [{"score": "S20"}]}

    out = correct(ctx, SimpleNamespace(preview=corrected), 0, {"x": 1.0, "y": 1.0})
    assert n["n"] == 1
    assert out["tag"] == "correct"
    assert seen == [("correct", ["S20"])]

    st.held = [{"confirmed": {"x": 0.0, "y": 0.0}, "confidence": 1.0,
                "proposed": {"x": 0.0, "y": 0.0}, "source": "manual"}]
    seen.clear()
    n["n"] = 0

    def removed():
        n["n"] += 1
        return {"tag": "remove", "held": []}

    out = remove(ctx, SimpleNamespace(preview=removed), 0)
    assert n["n"] == 1 and out["tag"] == "remove"
    assert seen == [("remove", [])]

    bare = SimpleNamespace(st=st, touch=lambda: None, elog=lambda *a, **k: None)
    st.held = [{"confirmed": {"x": 0.0, "y": 0.0}, "confidence": 1.0,
                "proposed": None, "source": "manual"}]
    remove(bare, SimpleNamespace(preview=lambda: {"held": []}), 0)

    ctx.batch_review = True
    ctx.signals = lambda **k: {}
    st.game = SimpleNamespace()
    st.visit_cap = 3
    st.held = [{"confirmed": {"x": 0.0, "y": 0.0}, "confidence": 1.0,
                "proposed": None, "source": "manual"}]
    seen.clear()
    n["n"] = 0

    def bounced():
        n["n"] += 1
        return {"tag": "bounce", "held": [{"score": "MISS"}]}

    out = bounce(ctx, SimpleNamespace(preview=bounced), 0)
    assert n["n"] == 1 and out["tag"] == "bounce"
    assert seen == [("bounce", ["MISS"])]

    st.held = []
    seen.clear()
    n["n"] = 0

    def bounced_new():
        n["n"] += 1
        return {"tag": "bounce-new", "held": [{"score": "MISS"}]}

    out = bounce(ctx, SimpleNamespace(preview=bounced_new))
    assert n["n"] == 1 and out["tag"] == "bounce-new"
    assert seen == [("bounce-new", ["MISS"])]

    st.held = []
    seen.clear()
    n["n"] = 0

    def added():
        n["n"] += 1
        return {"tag": "add", "held": [{"score": "S20"}]}

    out = add(ctx, SimpleNamespace(preview=added), {"x": 0.0, "y": 1.0})
    assert n["n"] == 1 and out["tag"] == "add"
    assert seen == [("add", ["S20"])]


def _held_preview(game, held, *, player="ann"):
    """Score a held row the way game_view does: no confirmed contact is a MISS."""
    scores = ["MISS" if h.get("confirmed") is None else h.get("label") or "T20" for h in held]
    g = copy.deepcopy(game)
    bust_idx = None
    for i, score in enumerate(scores):
        if g.is_over:
            break
        thrown = Throw("MISS", None, "miss") if score == "MISS" else _throw(score)
        for ev in g.apply_throw(thrown):
            if ev.type == "bust" and bust_idx is None:
                bust_idx = i
    return {
        "preview_state": g.state(),
        "preview_over": bool(g.is_over),
        "preview_busted": bust_idx is not None,
        "held": [{"score": score} for score in scores],
        "run_id": "run-1",
        "visit_cap": 3,
        "player": player,
    }


def test_confirm_does_not_announce_and_the_pull_names_the_next_player(tmp_path, monkeypatch):
    """Casual x01 rotates on the pull, not at confirm. you-require names the next thrower."""
    monkeypatch.setattr("trainer.pipeline.visit.throw_store.new_round",
                        lambda *_a, **_k: tmp_path / "round")
    from trainer.games.multiplayer import MultiPlayer
    from trainer.pipeline.hold import commit_held
    from trainer.pipeline.visit import begin_visit

    def board(name):
        # make_game("x01") is solo and drops the second player. Live /game/new wraps
        # two players in MultiPlayer; the sub-games are still make_game.
        game = MultiPlayer.init_from("x01", ["ann", "nia"], {"start": 40})
        caller, calls, _ = _caller(tmp_path / name, game=lambda: game)
        _start(caller, "x01")
        st = SimpleNamespace(
            held=[], game=game, player="ann", pending_match=None,
            throw_in_visit=3, awaiting_pull=True, empty_anchor=None,
            dirty_takeout_residuals=None, round_idx=0, session_dir=tmp_path,
            resumed_takeout=True, pending=None, visit_frames=[], history=[],
            ref_frames=None, visit_cap=3,
        )
        ctx = SimpleNamespace(
            touch=lambda: None, capture_fn=lambda: {}, monitor=None,
            elog=lambda *_a, **_k: None, tournaments=None, match_port=None,
            caller=caller, submitter=SimpleNamespace(relieve_ramdisk=lambda: None),
        )
        return game, calls, st, ctx

    game, calls, st, ctx = board("pull")
    commit_held(_host(
        st=st, commit_batch={"depth": 0, "handover": False}, ctx=ctx,
        commit=lambda *a, **k: {"events": []},
        shadow_reconcile=lambda: None, handover_from_bulloff=lambda: None,
        pub_turn=lambda *a, **k: None,
    ))
    assert calls == []
    assert game.current_player == "ann"
    begin_visit(_host(
        st=st, ctx=ctx, flush_visit=lambda: None, handover_from_bulloff=lambda: None,
        record_highscore=lambda: None, compute_visit_cap=lambda: 3, pub_turn=lambda: None,
    ), {}, 0.0)
    assert game.current_player == "nia"
    assert len(calls) == 1
    assert "nia" in calls[0]["clips"]
    assert "ann" not in calls[0]["clips"]
    assert any(c.startswith("you_require") for c in calls[0]["clips"])
    assert "c_40" in calls[0]["clips"]

    game2, calls2, st2, ctx2 = board("dedupe")

    def pub_turn():
        # begin_visit has already rotated. on_turn for that player, then open_visit, is one phrase.
        ctx2.caller.on_turn(game2.current_player, False)

    begin_visit(_host(
        st=st2, ctx=ctx2, flush_visit=lambda: None, handover_from_bulloff=lambda: None,
        record_highscore=lambda: None, compute_visit_cap=lambda: 3, pub_turn=pub_turn,
    ), {}, 0.0)
    assert len(calls2) == 1
    assert "nia" in calls2[0]["clips"]
    assert "ann" not in calls2[0]["clips"]


def test_a_bounce_replaces_the_total_and_an_added_dart_speaks_it(tmp_path):
    from trainer.review_ops import add, bounce

    game = X01(start=501)
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    _start(caller)

    def dart(label):
        return {"confirmed": {"x": 0.0, "y": 0.0}, "proposed": {"x": 0.0, "y": 0.0},
                "source": "manual", "confidence": 1.0, "label": label}

    st = SimpleNamespace(held=[dart("T20"), dart("T20"), dart("T20")], game=game, visit_cap=3)
    ctx = SimpleNamespace(
        st=st, caller=caller, batch_review=True,
        touch=lambda: None, elog=lambda *a, **k: None, signals=lambda **k: {})

    def preview():
        return _held_preview(game, st.held)

    queued = preview()
    caller.on_visit(queued, [h["score"] for h in queued["held"]])
    assert calls[0]["clips"] == ["180"]
    out = bounce(ctx, SimpleNamespace(preview=preview), 2)
    assert out["held"][2]["score"] == "MISS"
    assert [h["score"] for h in out["held"]] == ["T20", "T20", "MISS"]
    assert len(calls) == 2
    assert calls[1]["clips"] == ["120"]
    assert calls[1]["replaces"] == calls[0]["cid"]
    assert calls[1]["reason"] == "total"

    game2 = X01(start=501)
    caller2, calls2, _ = _caller(tmp_path / "add", game=lambda: game2)
    _start(caller2)
    st2 = SimpleNamespace(held=[dart("T20"), dart("T20")], game=game2, visit_cap=3)
    ctx2 = SimpleNamespace(
        st=st2, caller=caller2, batch_review=True,
        touch=lambda: None, elog=lambda *a, **k: None, signals=lambda **k: {})
    out = add(ctx2, SimpleNamespace(preview=lambda: _held_preview(game2, st2.held)),
              {"x": 1.0, "y": 1.0})
    assert [h["score"] for h in out["held"]] == ["T20", "T20", "T20"]
    assert [c["clips"] for c in calls2] == [["180"]]
    assert calls2[0]["reason"] == "total"


def test_auto_bounce_tells_the_caller_and_keeps_the_takeout(tmp_path):
    from trainer.pipeline.decide import _hold_auto_bounce

    seen = []
    snap = {"kept": True}

    class Rec:
        def on_visit(self, pv, scores):
            seen.append(list(scores))

    st = SimpleNamespace(held=[], takeout_snapshot=snap)
    pipe: Any = SimpleNamespace(
        st=st,
        ctx=SimpleNamespace(caller=Rec(), touch=lambda: None, elog=lambda *a, **k: None),
        pub=lambda *a, **k: None,
        frozen_visit_cap=lambda: 3,
        preview=lambda: {"held": [{"score": "MISS"}]},
        game_view=lambda: {},
    )
    _hold_auto_bounce(pipe, 10, {}, "auto bounce")
    assert st.takeout_snapshot is snap
    assert seen == [["MISS"]]
    _hold_auto_bounce(_host(
        st=st, ctx=SimpleNamespace(touch=lambda: None, elog=lambda *a, **k: None),
        pub=lambda *a, **k: None, frozen_visit_cap=lambda: 3, game_view=lambda: {},
    ), 10, {}, "auto bounce")
    assert st.takeout_snapshot is snap
    assert seen == [["MISS"]]


def test_a_resumed_match_does_not_call_the_legs_it_already_has(tmp_path):
    board = SimpleNamespace(legs=[2, 2])
    caller, calls, _ = _caller(tmp_path, game=lambda: board)
    caller.on_game_start("match501", {"resumed": True}, "ann")
    assert calls == []
    pv = {
        "preview_state": {"legs": [2, 2]},
        "preview_over": False,
        "preview_busted": False,
        "held": [{"score": "S20"}],
        "run_id": "run-1",
        "visit_cap": 3,
        "player": "ann",
    }
    caller.on_visit(pv, ["S20"])
    assert calls == []
    # The next leg is new. Sum 4 → 5 is a game shot, not a total.
    later = dict(pv, preview_state={"legs": [3, 2]})
    caller.on_visit(later, ["S20"])
    assert [c["clips"] for c in calls] == [["gameshot_l5_n"]]


def test_darts_after_a_leg_winning_dart_keep_the_game_shot(tmp_path):
    game = make_game("match501", {"players": ["ann", "nia"], "legs_to_win": 2, "start": 40})
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    _start(caller, "match501")
    first = _preview(game, ["D20"])
    caller.on_visit(first, _scores(first))
    assert [c["clips"] for c in calls] == [["gameshot_l1_n"]]
    more = _preview(game, ["D20", "S20", "S5"])
    assert more["preview_over"] is False
    assert more["preview_state"]["legs"] == [1, 0]
    caller.on_visit(more, _scores(more))
    assert len(calls) == 1


def test_a_vanished_total_clears_the_queued_call(tmp_path):
    game = X01(start=501)
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    _start(caller)
    pv = _preview(game, ["T20", "T20", "T20"])
    caller.on_visit(pv, _scores(pv))
    assert calls[0]["clips"] == ["180"]
    short = _preview(game, ["T20", "T20"])
    caller.on_visit(short, _scores(short))
    assert len(calls) == 2
    assert calls[1]["clips"] == []
    assert calls[1]["replaces"] == calls[0]["cid"]
    caller.on_visit(short, _scores(short))
    assert len(calls) == 2


def test_a_bust_corrected_away_clears_the_queued_bust(tmp_path):
    game = X01(start=40)
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    _start(caller)
    pv = _preview(game, ["T20"])
    caller.on_visit(pv, _scores(pv))
    assert calls[0]["clips"][0].startswith("busted")
    fixed = _preview(game, ["S20"])
    assert fixed["preview_busted"] is False
    caller.on_visit(fixed, _scores(fixed))
    assert len(calls) == 2
    assert calls[1]["clips"] == []
    assert calls[1]["replaces"] == calls[0]["cid"]


def test_removing_a_middle_dart_does_not_speak_the_one_that_slides_down(tmp_path):
    game = X01(start=501)
    caller, calls, _ = _caller(tmp_path, each_dart=True, game=lambda: game)
    _start(caller)
    pv = _preview(game, ["T20", "S20", "D16"])
    caller.on_visit(pv, _scores(pv))
    assert [c["clips"] for c in calls] == [["t20"], ["20"], ["d16"]]
    s20 = calls[1]["cid"]
    short = _preview(game, ["T20", "D16"])
    caller.on_visit(short, _scores(short))
    assert len(calls) == 4
    assert calls[3]["clips"] == []
    assert calls[3]["replaces"] == s20
    assert ["d16"] not in [c["clips"] for c in calls[3:]]


# ── a finished game calls no "you require"  ─────────────────────────────
# After a tournament final the pull published a `turn` for the player who would have been next —
# the loser, still on 4 — and the caller told him "you require 4" over the winner's screen. The
# pull's own open_visit was already guarded by the pipeline; the `turn` event was not.

class _OverMatch:
    """Two seats, the match decided: the next seat still has a score left."""
    is_over = True
    players = ["ann", "leftie"]

    def __init__(self):
        self.games = [X01(start=4), X01(start=40)]


def test_a_turn_after_the_game_is_over_calls_nothing(tmp_path):
    game = _OverMatch()
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    _start(caller)
    caller.on_turn("ann", False)
    caller.open_visit("ann", False)
    assert calls == []


def test_a_turn_after_the_game_is_over_keeps_the_queued_game_shot(tmp_path):
    game = _OverMatch()
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    _start(caller)
    caller._visit_canon = "gameshot"              # what the finishing visit left to be said
    caller.on_turn("ann", False)
    assert caller._visit_canon == "gameshot"


def test_the_same_seat_in_a_running_match_still_hears_its_number(tmp_path):
    game = _OverMatch()
    game.is_over = False
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    _start(caller)
    caller.on_turn("ann", False)
    assert len(calls) == 1 and any(c.startswith("you_require") for c in calls[0]["clips"])


# --- Party 501 -------------------------------------------------------------------------------
FIVE = ["ann", "owen", "cat", "nia", "zoe"]


def _party(tmp_path, **left):
    game: Any = make_game("party501", {"players": FIVE})
    for name, score in left.items():
        game.games[FIVE.index(name)].score = score
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    _start(caller, "party501")
    return game, caller, calls


def test_party_501_calls_every_players_visit_total(tmp_path):
    game, caller, calls = _party(tmp_path)
    for scores, total in ((["T20", "T20", "T20"], "180"), (["S20", "S5", "S1"], "26")):
        player = game.current_player
        pv = _preview(game, scores, player=player)
        caller.on_visit(pv, _scores(pv))
        assert (calls[-1]["clips"], calls[-1]["reason"], calls[-1]["player"]) == ([total], "total", player)
        for score in scores:
            game.apply_throw(_throw(score))
        game.new_visit()
        caller.open_visit(game.current_player, False)
    assert len(calls) == 2


def test_party_501_says_a_bust_and_the_winning_dart(tmp_path):
    game, caller, calls = _party(tmp_path, ann=40)
    bust = _preview(game, ["T20"], player="ann")
    caller.on_visit(bust, _scores(bust))
    assert calls[-1]["reason"] == "bust" and _variant(calls[-1]["clips"][0], "busted")
    won = _preview(game, ["D20"], player="ann")
    caller.on_visit(won, _scores(won))
    assert calls[-1]["reason"] == "checkout" and _variant(calls[-1]["clips"][0], "gameshot")


def _say(caller, game, scores, player):
    pv = _preview(game, scores, player=player)
    caller.on_visit(pv, _scores(pv))


@pytest.mark.parametrize("mode", ["party501", "x01"])
def test_a_checkout_is_called_while_the_catch_up_round_goes_on(tmp_path, mode):
    two = {"players": FIVE[:2], "start": 501, "catch_up": True}
    game: Any = (make_game(mode, two) if mode == "party501" else MultiPlayer("x01", FIVE[:2], two))
    game.games[0].score = game.games[1].score = 40
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    _start(caller, mode)
    _say(caller, game, ["D20"], "ann")
    assert calls[-1]["reason"] == "checkout" and _variant(calls[-1]["clips"][0], "gameshot")
    game.apply_throw(_throw("D20"))
    game.new_visit()
    caller.open_visit(game.current_player, False)
    # the last player misses: their score, never "game shot"
    _say(caller, game, ["S1", "S1", "S1"], "owen")
    assert (calls[-1]["clips"], calls[-1]["reason"]) == (["3"], "total")
    _say(caller, game, ["T20"], "owen")
    assert calls[-1]["reason"] == "bust" and len(calls[-1]["clips"]) == 1


def test_party_501_names_the_next_player_and_what_they_need_also_after_a_skip(tmp_path):
    game, caller, calls = _party(tmp_path, owen=40, cat=32)
    game.new_visit()
    caller.open_visit(game.current_player, False)
    assert calls[-1]["clips"][0] == "owen" and calls[-1]["clips"][-1] == "c_40"
    game.skip_turn()
    caller.on_turn(game.current_player, False)
    assert calls[-1]["clips"][0] == "cat" and calls[-1]["clips"][-1] == "c_32"


def test_every_game_of_501_is_called_and_has_its_big_visits():
    """A new game built on X01 is silent until somebody adds it here: this finds it."""
    from trainer.caller.caller import _SCORING
    from trainer.games.registry import modes
    from trainer.visit_band import visit_points

    def seated(mode):
        for n in (2, 3, 1):                            # Killer wants three
            try:
                return make_game(mode, {"players": FIVE[:n]})
            except ValueError:
                pass
        raise AssertionError("no game of %s" % mode)

    def of_501(mode):
        game = seated(mode)
        return any(type(g) is X01 for g in (game, *(getattr(game, "games", None) or ())))

    found = {m for m in modes() if of_501(m)}
    assert {"x01", "party501"} <= found
    assert found - _SCORING == set()
    assert {m for m in found if not visit_points(m)} == set()
