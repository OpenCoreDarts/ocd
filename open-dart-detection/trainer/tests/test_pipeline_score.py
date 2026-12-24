"""Lifted scoring/record helpers.

Drive the shipped module from live game/session objects — no frozen expected
payloads, no re-implementation of the predicates.
"""
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from trainer import boards, params


def test_pipeline_score_module_is_importable():
    from trainer.pipeline import score as pipeline_score  # noqa: F401


def test_is_corrected_follows_tolerance_and_score_string():
    from trainer.pipeline.score import is_corrected

    proposed = {"x": 0.0, "y": 100.0}
    # same point: not a correction
    assert is_corrected(proposed, proposed) is False
    # move smaller than the live tolerance, same bed: not a correction
    tiny = {"x": 0.0, "y": 100.0 + params._ACCEPT_TOLERANCE_MM * 0.25}
    assert is_corrected(tiny, proposed) is False
    # move past the live tolerance: correction
    far = {"x": 0.0, "y": 100.0 + params._ACCEPT_TOLERANCE_MM + 1.0}
    assert is_corrected(far, proposed) is True
    # missing either side is not a correction
    assert is_corrected(None, proposed) is False
    assert is_corrected(proposed, None) is False


def test_a_dart_shown_as_a_miss_with_no_point_and_placed_on_the_board_is_a_correction():
    """Live Step 3 found no tip, kept no point (proposed None) and
    showed M; the player placed it in S18. `proposed is None` returned False before `shown_miss` was
    read, so the correction was stored as accepted."""
    from trainer.pipeline.score import is_corrected

    s18 = {"x": 73.5, "y": 117.8}
    assert is_corrected(s18, None, shown_miss=True) is True
    # placed, but still a miss (beyond the double): the player left it a miss — not a correction
    assert is_corrected({"x": 0.0, "y": -185.0}, None, shown_miss=True) is False
    # no point and NOT shown as a miss (a manual dart): nothing to measure against
    assert is_corrected(s18, None, shown_miss=False) is False
    # nothing confirmed is never a correction, shown as a miss or not
    assert is_corrected(None, None, shown_miss=True) is False


def test_throw_meta_stamps_pre_apply_target_and_omits_null_contact():
    from trainer.pipeline.score import DartFacts, throw_meta

    class Game:
        name = "around_the_clock"

    st = SimpleNamespace(
        game=Game(), session_dir=SimpleNamespace(name="sess-a"),
        round_idx=2, player="Ada", model_version="mv-1",
        origin="ui", calibration_id="cal-9",
    )
    ctx = SimpleNamespace(app_version="0.9.38")
    label = {"score": "S1", "sector": 1, "ring": "single"}
    confirmed = {"x": 80.0, "y": 10.0}
    proposed = {"x": 80.0, "y": 10.0}
    meta = throw_meta(st, ctx, "rig-z", DartFacts(
        tiv=1, label=label, confirmed=confirmed, proposed=proposed, source="model",
        player_id="Ada", target=1, context={"target": 1}, captured_ts=12.5,
        run_id="run-1", bounce=False, model_version="held-mv",
    ))
    assert meta["target"] == 1
    assert meta["run_id"] == "run-1"
    assert meta["game_mode"] == st.game.name
    assert meta["player_id"] == "Ada"
    assert meta["rig_id"] == "rig-z"
    assert meta["calibration_id"] == st.calibration_id
    assert meta["session_origin"] == st.origin
    assert meta["trainer_version"] == ctx.app_version
    assert meta["confirmed_mm"] is confirmed
    assert meta["score"] == label["score"]

    bounce_meta = throw_meta(st, ctx, "rig-z", DartFacts(
        tiv=2, label={"score": "MISS", "sector": None, "ring": "miss"},
        confirmed=None, proposed=proposed, source="model", bounce=True, run_id="run-1",
    ))
    assert "confirmed_mm" not in bounce_meta
    assert bounce_meta["bounce"] is True
    assert "bounce" in bounce_meta["tags"]


def test_correction_facts_are_the_vector_between_the_two_points():
    from trainer.pipeline.score import correction_facts

    old = {"x": 10.0, "y": 0.0}
    new = {"x": 16.5, "y": -3.0}
    facts = correction_facts(old, new)
    assert facts["dx_mm"] == round(new["x"] - old["x"], 2)
    assert facts["dy_mm"] == round(new["y"] - old["y"], 2)
    assert facts["from_bed"] != "" and facts["to_bed"] != ""
    assert correction_facts(None, new) == {}


def test_buffer_throw_appends_the_three_live_lists():
    from trainer.pipeline.score import buffer_throw

    st = SimpleNamespace(history=[], visit_buf=[], visit_frames=[])
    snap, frames = object(), {0: "f"}
    meta = {"corrected": False}
    buffer_throw(st, snap, 2, Path("/tmp/throw-02"), meta, frames)
    assert st.history[-1]["snap"] is snap
    assert st.history[-1]["tiv"] == 2
    assert st.visit_buf[-1]["meta"] is meta
    assert st.visit_buf[-1]["corrected"] is meta["corrected"]
    assert st.visit_frames[-1] is frames


def test_post_x01_finish_uses_the_live_board_key():
    from trainer.pipeline.score import post_x01_finish

    posted = []
    st = SimpleNamespace(config={"start": 301})
    post_x01_finish(st, "rig-z", posted.append, "Ada", 12, 40, "double", "run-9")
    assert posted[0]["game_mode"] == boards.board_key(301, "double")
    assert posted[0]["player"] == "Ada"
    assert posted[0]["metric"] == 12.0
    assert posted[0]["details"]["finish"] == 40
    # double-out with a finish also posts the highest-finish board
    assert posted[1]["game_mode"] == "x01_finish"
    assert posted[1]["metric"] == 40.0
    assert posted[1]["run_id"] == "run-9-fin"


def test_post_x01_finish_carries_the_averages_it_is_given_and_nothing_else():
    from trainer.pipeline.score import post_x01_finish

    posted = []
    st = SimpleNamespace(config={"start": 501})
    post_x01_finish(st, "rig-z", posted.append, "Ada", 15, 40, "double", "run-9",
                    averages={"avg": 100.2, "first9": 120.0, "avg_to_170": 110.5})
    assert posted[0]["details"] == {"finish": 40, "out": "double", "avg": 100.2,
                                    "first9": 120.0, "avg_to_170": 110.5}
    assert posted[1]["details"] == {"darts": 15}        # the finish board ranks the checkout


def test_x01_leg_averages_fail_closed():
    """No number is better than a wrong one: without the leg's darts the row keeps its
    old shape and the board shows a dash."""
    from trainer.pipeline.score import x01_leg_averages

    def t(score, rnd, leg=None):
        return {"score": score, "round_idx": rnd, "voided": 0,
                "context": ({} if leg is None else {"leg": leg})}

    class Stats:
        def __init__(self, rows): self.rows = rows
        def throws(self, run_id): return list(self.rows)

    class Broken:
        def throws(self, run_id): raise RuntimeError("db gone")

    nine = [t("T20", 1), t("T20", 1), t("T20", 1), t("T20", 2), t("T20", 2), t("T20", 2),
            t("T20", 3), t("T19", 3), t("D12", 3)]
    assert x01_leg_averages(Stats(nine), "r", 501, 9)["avg"] == 167.0
    assert x01_leg_averages(None, "r", 501, 9) == {}
    assert x01_leg_averages(Broken(), "r", 501, 9) == {}
    assert x01_leg_averages(Stats(nine[:-1]), "r", 501, 9) == {}     # a dart is missing
    # a match: only the leg asked for
    two = [t("D20", 1, leg=1), t("S1", 2, leg=2), t("S1", 2, leg=2), t("D19", 2, leg=2)]
    assert x01_leg_averages(Stats(two), "r", 40, 3, leg=2)["avg"] == 40.0
    assert x01_leg_averages(Stats(two), "r", 40, 1, leg=1)["avg"] == 120.0
    # a match run holds both players' darts: only the winner's count
    both = [dict(t("S1", 1, leg=1), context={"leg": 1, "thrower": "bob"}),
            dict(t("D20", 2, leg=1), context={"leg": 1, "thrower": "ann"})]
    assert x01_leg_averages(Stats(both), "r", 40, 1, leg=1, thrower="ann")["avg"] == 120.0
    assert x01_leg_averages(Stats(both), "r", 40, 1, leg=1) == {}


def test_post_shanghai_only_boards_a_win():
    from trainer.pipeline.score import post_shanghai

    posted = []
    st = SimpleNamespace(config={})

    class Sub:
        won = False
        darts_thrown = 3
        score = 6

        def state(self):
            return {"round": 1}

    assert post_shanghai(st, "rig-z", posted.append, "Ada", Sub(), "run-1") is False
    assert posted == []
    Sub.won = True
    assert post_shanghai(st, "rig-z", posted.append, "Ada", Sub(), "run-1") is True
    assert posted[0]["game_mode"] == "shanghai_hit"
    assert posted[0]["metric"] == float(Sub.darts_thrown)


def test_record_highscore_skips_a_bulloff():
    from trainer.pipeline.score import record_highscore

    posted = []

    class Bull:
        name = "bulloff"

    st = SimpleNamespace(game=Bull(), run_id="r", player="Ada", config={})
    record_highscore(SimpleNamespace(st=st, ctx=SimpleNamespace(
        rig_id="rig-z", identity=None, post_board=posted.append, stats_safe=lambda fn: fn(),
        stats=None, submitter=None)))
    assert posted == []


def test_persist_throw_frames_writes_through_real_storage(tmp_path):
    from trainer.pipeline import score as pipeline_score

    rd = tmp_path / "round-01"
    rd.mkdir()
    frames = {0: np.zeros((8, 8, 3), np.uint8),
              1: np.zeros((8, 8, 3), np.uint8),
              2: np.zeros((8, 8, 3), np.uint8)}
    st = SimpleNamespace(throw_source=SimpleNamespace(conf_threshold=0.0, miss_threshold=0.0))
    contact = {"x": 1.0, "y": 2.0}
    facts = pipeline_score.DartFacts(tiv=1, label={}, confirmed=contact, proposed=contact,
                                     source="model")
    pipeline_score.persist_throw_frames(
        st, rd, facts, frames, "reference", False,
        ts_fn=lambda: "ts-1", async_save=False,
    )
    written = list(rd.rglob("label.json"))
    assert written, "save_throw must write a label under the round dir"
    import json
    lab = json.loads(written[0].read_text())
    assert lab["contact_mm"] == contact
    assert lab["dart_index"] == 1


def test_a_failed_throw_save_reaches_the_decision_log(tmp_path, monkeypatch):
    """A failed save is a lost training throw; stdout alone is invisible on another board's rig."""
    import numpy as np
    from trainer.pipeline import score as pipeline_score

    def boom(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(pipeline_score.throw_store, "save_throw", boom)
    logged = []
    st = SimpleNamespace(throw_source=SimpleNamespace(conf_threshold=0.0, miss_threshold=0.0))
    facts = pipeline_score.DartFacts(tiv=2, label={}, confirmed={"x": 0.0, "y": 0.0},
                                     proposed=None, source="model")
    pipeline_score.persist_throw_frames(
        st, tmp_path, facts, {0: np.zeros((8, 8, 3), np.uint8)}, None, False,
        async_save=False, elog=lambda ev, **k: logged.append((ev, k)))
    assert logged and logged[0][0] == "error" and logged[0][1]["where"] == "save_throw"
    assert logged[0][1]["dart"] == 2 and "No space left" in logged[0][1]["err"]
