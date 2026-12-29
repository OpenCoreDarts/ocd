"""Lifted publish/eventing helpers.

These tests import the shipped module and drive the real functions with
live session/game objects — they do not re-implement the payload or
hard-code a frozen expected dict.
"""
from typing import Any

from trainer.monitor_port import MonitorBase
from types import SimpleNamespace

import pytest

from trainer.colors import PALETTE, resolve as resolve_color


def _host(**kw) -> Any:
    """The slice of the pipeline that the stage under test reads."""
    return SimpleNamespace(**kw)


def test_pipeline_events_module_is_importable():
    from trainer.pipeline import events as pipeline_events  # noqa: F401


def test_highscore_payload_reads_live_game_fields():
    from trainer.pipeline.events import highscore_payload

    class Game:
        name = "count_up-live"
        metric = 17.25
        metric_kind = "higher_better"

        def state(self):
            return {"score": 99, "tag": "from-game"}

    g = Game()
    st = SimpleNamespace(game=g, player="Ada", run_id="run-xyz", config={"start": 301})
    p = highscore_payload(st, "rig-ann")
    assert p["player"] == st.player
    assert p["rig_id"] == "rig-ann"
    assert p["run_id"] == st.run_id
    assert p["game_mode"] == g.name
    assert p["metric"] == g.metric
    assert p["metric_kind"] == g.metric_kind
    assert p["game_config"] is st.config
    assert p["details"] == g.state()


def test_pub_turn_fires_only_on_player_change():
    from trainer.pipeline.events import pub_turn

    events = []

    def pub(ev, **data):
        events.append((ev, data))

    st = SimpleNamespace(game=None, player="Ann", pull_started_ts=None)
    host: Any = SimpleNamespace(st=st, last_turn={"player": None}, pub=pub)
    pub_turn(host)
    pub_turn(host)
    assert [e[0] for e in events] == ["turn"]
    assert events[0][1]["player"] == "Ann"
    pub_turn(host, player="Bob")
    assert [e[1]["player"] for e in events] == ["Ann", "Bob"]


def test_pub_turn_announce_false_only_baselines():
    from trainer.pipeline.events import pub_turn

    events = []
    st = SimpleNamespace(game=None, player="Ann", pull_started_ts=None)
    last = {"player": None}
    pub_turn(_host(st=st, last_turn=last, pub=lambda ev, **d: events.append(ev)),
             announce=False)
    assert events == []
    assert last["player"] == "Ann"


def test_pub_turn_force_reannounces_same_player():
    from trainer.pipeline.events import pub_turn

    events = []
    st = SimpleNamespace(game=None, player="Ann", pull_started_ts=None)
    last = {"player": "Ann"}
    pub_turn(_host(st=st, last_turn=last, pub=lambda ev, **d: events.append(ev)),
             force=True)
    assert events == ["turn"]


def test_pub_turn_prefers_display_current_over_current_player():
    from trainer.pipeline.events import pub_turn

    events = []

    class Game:
        display_current = 1
        players = ["first", "second"]
        current_player = "first"
        is_over = False

    st = SimpleNamespace(game=Game(), player="fallback", pull_started_ts=None)
    pub_turn(_host(st=st, last_turn={"player": None},
                             pub=lambda ev, **d: events.append(d["player"])))
    assert events == ["second"]


def test_publish_fills_identity_defaults_from_the_session():
    from trainer.pipeline.events import publish

    published = []

    class Bus:
        def publish(self, ev, data):
            published.append((ev, dict(data)))

    class Game:
        current_player = "Bob"
        players = ["Bob", "Ann"]

    st = SimpleNamespace(run_id="run-9", mode="x01", game=Game(), player="fallback",
                         verdict_flash_at=None, celebrate_until=None)
    ctx = SimpleNamespace(events=Bus(), roster=None)
    publish(ctx, st, "visit_full", n=3)
    ev, data = published[0]
    assert ev == "visit_full"
    assert data["n"] == 3
    assert data["run_id"] == st.run_id
    assert data["mode"] == st.mode
    assert data["player"] == Game.current_player
    assert data["player_color"] == resolve_color(None, Game.current_player, Game.players)
    assert data["player_color"] in PALETTE


def test_publish_stamps_verdict_flash_even_without_a_bus():
    from trainer.pipeline.events import publish

    st = SimpleNamespace(run_id=None, mode=None, game=None, player="X",
                         verdict_flash_at=None, celebrate_until=None)
    ctx = SimpleNamespace(events=None, roster=None)
    before = st.verdict_flash_at
    publish(ctx, st, "dart_landed", score="T20")
    assert st.verdict_flash_at is not None and st.verdict_flash_at != before


def test_publish_never_raises_when_the_bus_explodes():
    from trainer.pipeline.events import publish

    class Boom:
        def publish(self, ev, data):
            raise RuntimeError("bus down")

    st = SimpleNamespace(run_id="r", mode="m", game=None, player="X",
                         verdict_flash_at=None, celebrate_until=None)
    ctx = SimpleNamespace(events=Boom(), roster=None)
    publish(ctx, st, "throw", score="S1")  # must not raise
    assert st.verdict_flash_at is not None


def test_game_view_exposes_run_id_plan_and_held_from_its_inputs():
    from trainer.pipeline.events import game_view

    class Game:
        current_target = "20"
        target_ring = "double"
        display_target = "20"
        is_over = False

        def state(self):
            return {"remaining": 301}

        def scoreboard(self):
            return "301"

    held = [{"confirmed": {"x": 0.0, "y": 170.0}, "proposed": {"x": 0.0, "y": 170.0},
             "source": "model", "confidence": 0.9, "bounce": False,
             "no_position": False, "uncertain": False}]
    st = SimpleNamespace(
        rev=7, session_dir=SimpleNamespace(name="sess-1"), run_id="run-abc",
        round_idx=1,
        mode="x01", player="Ada", game=Game(), held=held, visit_cap=3,
        throw_in_visit=1, throws_in_session=4, disputed=False,
        anchor_suspect=False, takeout_snapshot=None, model_version="v-test",
        calibration_id="cal-1", drift=None, awaiting_pull=False,
        starter_reason="coin", starter_by="Ada",
        throw_source=SimpleNamespace(source="model", channel_order="rig_frame_v1"),
        board_notice=None, drift_monitor=None, board_judge=SimpleNamespace(stats={}),
    )
    plan_seen = {}

    def visit_plan(g, left):
        plan_seen["g"] = g
        plan_seen["left"] = left
        return ["D20"] * left

    def visit_cap():
        return 3

    def score_parts(x, y):
        return ("D20", 20, "double")

    class Sub:
        def pending(self):
            return 2

        def oldest_age_s(self):
            return 1.5

        rejected = ""

    class Mon(MonitorBase):
        def fps(self):
            return {0: 29.9}

        def camera_health(self):
            return {"0": {"status": "ok"}}

        def settle_stats(self):
            return {"last_tick_age_s": 0.04}

    class Pref:
        mode = "stable"

    ctx = SimpleNamespace(
        model_pref=Pref(), tournaments=None, match_port=None, stats=None,
        board_pair=None, board_channel=None,
        batch_review=True, submitter=Sub(), out_dir="/tmp", monitor=Mon(), has_auto=True,
        cams=(0, 1, 2),
    )
    # The Pipeline is the host in production; game_view reads only this slice of it.
    host: Any = SimpleNamespace(
        st=st, ctx=ctx, visit_plan=visit_plan, frozen_visit_cap=visit_cap,
        speculation_stats={"runs": 3}, takeout_stats={"n": 1},
        orientation_unconfirmed=lambda: [2],
        camera_status=lambda: {"camera_state": "on", "camera_idle_s": 0.0, "camera_sleep_in_s": None},
        geom_shadow=SimpleNamespace(stats={"enabled": True, "n": 4}),
        geom_arbiter=SimpleNamespace(stats={}),
        chalk_cache=SimpleNamespace(get=lambda game, stats, run_id, round_idx: None),
    )
    out = game_view(host, score_parts=score_parts)
    assert out["run_id"] == st.run_id
    assert out["session"] == st.session_dir.name
    assert out["rev"] == st.rev
    assert plan_seen["g"] is st.game
    assert plan_seen["left"] == visit_cap() - len(held)
    assert out["plan"] == ["D20"] * plan_seen["left"]
    assert out["visit_cap"] == 3
    assert out["scoreboard"] == st.game.scoreboard()
    assert out["state"] == st.game.state()
    assert out["starter_reason"] == st.starter_reason
    assert out["outbox_pending"] == 2
    assert out["outbox_oldest_s"] == 1.5
    assert out["fps"] == {0: 29.9}
    assert out["cameras"] == {"0": {"status": "ok"}}
    assert out["camera_state"] == "on"           # camera standby rides beside the per-camera dict
    assert out["settle"]["last_tick_age_s"] == pytest.approx(0.04)
    assert out["speculate"] == {"runs": 3}
    assert out["geom_shadow"] == {"enabled": True, "n": 4}
    assert out["takeouts"] == {"n": 1}
    assert out["calibration"]["id"] == st.calibration_id
    assert out["calibration"]["orientation_unconfirmed_cams"] == [2]
    assert out["calibration"]["orientation_confirmed"] is False
    assert out["held"][0]["score"] == "D20"
    assert out["held"][0]["sector"] == 20
    assert out["held"][0]["ring"] == "double"
    assert out["held"][0]["source"] == "model"
    assert out["auto"] is True
    assert out["batch"] is True
    assert out["model_mode"] == "stable"
    assert out["online"] == {"bound": False}
    assert out["board_pair"]["paired"] is False
    assert out["board_channel"]["enabled"] is False



def test_a_dropped_event_is_logged_not_silent():
    from trainer.pipeline.events import publish

    class Boom:
        def publish(self, ev, data):
            raise RuntimeError("bus down")

    logs = []
    st = SimpleNamespace(run_id="r", mode="m", game=None, player="X",
                         verdict_flash_at=None, celebrate_until=None)
    ctx = SimpleNamespace(events=Boom(), roster=None,
                          elog=lambda ev, **k: logs.append((ev, k)))
    publish(ctx, st, "turn", player="X")                 # still must not raise
    assert logs and logs[0][0] == "error" and logs[0][1]["where"] == "event_publish"
    assert logs[0][1]["event"] == "turn"


def _game_start_host(events, logs, turns, published):
    st = SimpleNamespace(player="ann", run_id="r-1", mode="x01",
                         game=SimpleNamespace(players=["ann", "bob"], current_player="bob"))
    return SimpleNamespace(
        st=st, last_turn={"player": None},
        ctx=SimpleNamespace(events=events, roster=None,
                            elog=lambda ev, **k: logs.append((ev, k))),
        pub=lambda ev, **d: published.append((ev, d)),
        pub_turn=lambda player=None, force=False, announce=True: turns.append(
            (player, force, announce)))


def test_game_start_payload_error_never_swallows_the_turn_baseline(monkeypatch):
    """Bug (pre-builder): game_start was hand-built inside a bare `try/except: pass` that
    also held pub_turn — any payload error (here: the colour resolver) silently skipped
    the turn re-baseline, so the next pub_turn deduped against the PREVIOUS game's thrower
    and the opening `turn` announcement could be dropped. Now: logged, and pub_turn runs."""
    import trainer.pipeline.events as ev

    def boom(*a, **k):
        raise RuntimeError("palette exploded")
    monkeypatch.setattr(ev, "resolve_color", boom)
    logs, turns, published = [], [], []
    host = _game_start_host(object(), logs, turns, published)
    ev.publish_game_start(host, "x01", {"start": 501}, ["ann"])
    assert published == []                                  # the payload never built
    assert turns == [("bob", True, False)]                  # ...but the thrower is baselined
    assert logs and logs[0][1]["where"] == "game_start_publish"


def test_game_start_payload_is_the_one_shape():
    from trainer.pipeline.events import publish_game_start
    logs, turns, published = [], [], []
    host = _game_start_host(object(), logs, turns, published)
    publish_game_start(host, "bulloff", {"players": ["ann", "bob"]}, ["ann"],
                       pending_mode="match501")
    (ev_type, data), = published
    assert ev_type == "game_start"
    assert list(data) == ["run_id", "mode", "player", "players", "player_color",
                          "player_colors", "config", "pending_mode"]
    assert data["player"] == "bob" and data["players"] == ["ann", "bob"]
    assert data["player_colors"] == [resolve_color(None, p, ["ann", "bob"]) for p in ["ann", "bob"]]
    assert turns == [("bob", True, False)] and logs == []


def test_start_game_baselines_the_turn_even_when_game_start_cannot_be_built(mk_client, monkeypatch):
    """The same bug end-to-end on a real app: /game/new with a broken colour resolver must
    still leave the Pipeline's turn dedup on the opening thrower."""
    import trainer.pipeline.events as ev
    cl = mk_client(telemetry_start=False)
    monkeypatch.setattr(ev, "resolve_color", lambda *a, **k: 1 / 0)
    r = cl.post("/game/new", json={"mode": "x01", "player": "ann"})
    assert r.status_code == 200
    assert cl.app.state.test_hooks["pipe"].last_turn["player"] == "ann"


def test_a_turn_published_while_the_hub_holds_the_throw_elsewhere_says_remote():
    """the LED strip stayed ready-green while the opponent threw. Online,
    `turn` carries `remote` (the coming throw is on the other board); a local game's turn
    carries no such key, so nothing changes for consumers that never saw it."""
    from trainer.pipeline.events import publish

    published = []

    class Bus:
        def publish(self, ev, data):
            published.append((ev, dict(data)))

    class Game:
        current_player = "Bob"
        players = ["Ann", "Bob"]

    class Port:
        def __init__(self, mine):
            self.mine = mine

        def live(self):
            return True

        def allows_scoring(self):
            return self.mine

    st = SimpleNamespace(run_id="online-m1", mode="match501", game=Game(), player="Ann",
                         verdict_flash_at=None, celebrate_until=None)
    publish(SimpleNamespace(events=Bus(), roster=None, match_port=Port(False)), st, "turn", player="Bob")
    assert published[-1][1]["remote"] is True
    publish(SimpleNamespace(events=Bus(), roster=None, match_port=Port(True)), st, "turn", player="Ann")
    assert published[-1][1]["remote"] is False
    publish(SimpleNamespace(events=Bus(), roster=None), st, "turn", player="Bob")      # local game
    assert "remote" not in published[-1][1]
    publish(SimpleNamespace(events=Bus(), roster=None, match_port=Port(False)), st, "visit_full", n=3)
    assert "remote" not in published[-1][1]                                            # only `turn`
