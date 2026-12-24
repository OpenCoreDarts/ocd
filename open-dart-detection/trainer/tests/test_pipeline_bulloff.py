"""Lifted bull-off / decider helpers."""
from pathlib import Path
from types import SimpleNamespace


def test_module_is_importable():
    from trainer.pipeline import bulloff as pipeline_bulloff  # noqa: F401


def test_journal_starter_resolved_is_noop_outside_a_tournament():
    from trainer.pipeline.bulloff import journal_starter_resolved

    class Tr:
        def live(self):
            return None

        def on_starter_resolved(self, *a, **k):
            raise AssertionError("must not journal when no live tournament")

    ctx = SimpleNamespace(tournaments=Tr())
    journal_starter_resolved(ctx, lambda **k: None, 1, reason="bulloff", mode="bulloff")


def test_journal_starter_resolved_forwards_the_live_pick():
    from trainer.pipeline.bulloff import journal_starter_resolved

    seen = {}

    class Tr:
        def live(self):
            return {"id": "m1"}

        def on_starter_resolved(self, pick, reason, mode):
            seen["pick"] = pick
            seen["reason"] = reason
            seen["mode"] = mode

    ctx = SimpleNamespace(tournaments=Tr())
    journal_starter_resolved(ctx, lambda **k: None, 1, reason="decider_random", mode="random")
    assert seen["pick"] == 1
    assert seen["reason"] == "decider_random"
    assert seen["mode"] == "random"


def test_flush_visit_empty_buf_does_nothing(tmp_path):
    from trainer.pipeline.bulloff import flush_visit

    class Sub:
        def submit_throw(self, meta, td):
            raise AssertionError("empty visit must not submit")

    st = SimpleNamespace(visit_buf=[], last_flushed=None)
    flush_visit(st, "rig-z", Sub())
    assert st.visit_buf == []
    assert st.last_flushed is None


def test_flush_visit_submits_reference_then_each_throw(tmp_path):
    from trainer.pipeline.bulloff import flush_visit

    rd = tmp_path / "round-03"
    rd.mkdir()
    submitted = []

    class Sub:
        def submit_throw(self, meta, td):
            submitted.append((meta["ring"] if "ring" in meta else meta.get("score"), td))

    t1 = rd / "throw-01"
    t2 = rd / "throw-02"
    st = SimpleNamespace(
        visit_buf=[
            {"td": str(t1), "meta": {"score": "S20", "corrected": False}},
            {"td": str(t2), "meta": {"score": "D16", "corrected": True}},
        ],
        session_dir=SimpleNamespace(name="sess-1"),
        player="Ada",
        mode="x01",
        calibration_id="cal-1",
        last_flushed=None,
    )
    flush_visit(st, "rig-z", Sub())
    assert st.visit_buf == []
    assert st.last_flushed[str(t1)]["score"] == "S20"
    assert st.last_flushed[str(t2)]["corrected"] is True
    assert submitted[0][0] == "reference"
    assert Path(submitted[0][1]) == rd / "reference"
    assert submitted[1][1] == str(t1)
    assert submitted[2][1] == str(t2)


def test_handle_decider_off_leaves_the_game_alone():
    from trainer.pipeline.bulloff import handle_decider

    class G:
        leg_starter = 0
        cur = 0
        players = ["a", "b"]
        legs = [2, 2]

    st = SimpleNamespace(config={"starter_mode": "off"}, game=G(), mode="match501")
    handle_decider(SimpleNamespace(st=st, ctx=SimpleNamespace(
        events=None, roster=None, tournaments=None, elog=lambda *a, **k: None)))
    assert st.game.leg_starter == 0 and st.game.cur == 0
    assert st.mode == "match501"


def test_handle_decider_random_writes_the_pick_onto_the_live_game():
    from trainer.pipeline.bulloff import handle_decider

    class G:
        leg_starter = 0
        cur = 0
        players = ["a", "b"]
        legs = [2, 2]

    st = SimpleNamespace(config={"starter_mode": "random"}, game=G(), mode="match501")
    picks = []

    class Tournaments:                      # the journal handle_decider writes the pick to
        def live(self):
            return {"match": 1}

        def on_starter_resolved(self, pick, *, reason, mode):
            picks.append((pick, reason, mode))

    handle_decider(SimpleNamespace(st=st, ctx=SimpleNamespace(
        events=None, roster=None, tournaments=Tournaments(), elog=lambda *a, **k: None)))
    assert st.game.leg_starter in (0, 1)
    assert st.game.cur == st.game.leg_starter
    assert st.config["decider_starter"] == st.game.leg_starter
    assert picks and picks[0][1] == "decider_random"
    assert picks[0][0] == st.game.leg_starter


def test_handle_decider_random_persists_decider_starter_in_stats_db(tmp_path):
    """F-B5: handle_decider persists the rolled deciding-leg starter into games.config."""
    import time
    from trainer.pipeline.bulloff import handle_decider
    from trainer.stats.store import StatsStore

    store = StatsStore(str(tmp_path))
    run_id = "decider-pin-run"
    store.new_game(run_id, "match501", {"players": ["a", "b"], "legs": 2, "starter_mode": "random",
                                        "leg_starter": 0, "start": 501}, "a", "rig-test", time.time())

    class G:
        leg_starter = 0
        cur = 0
        players = ["a", "b"]
        legs = [1, 1]

    st = SimpleNamespace(config={"starter_mode": "random", "leg_starter": 0}, game=G(),
                         mode="match501", run_id=run_id)
    handle_decider(SimpleNamespace(st=st, ctx=SimpleNamespace(
        events=None, roster=None, tournaments=None, stats=store,
        stats_safe=lambda fn: fn(), elog=lambda *a, **k: None)))

    pick = st.game.leg_starter
    assert pick in (0, 1)
    assert st.config["decider_starter"] == pick
    rows = [g for g in store.games() if g["run_id"] == run_id]
    assert rows and rows[0]["config"].get("decider_starter") == pick, rows
    store.close()
