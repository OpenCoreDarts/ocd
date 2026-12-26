"""Lifted preview / hold / shadow-reconcile / commit_held."""
from types import SimpleNamespace
from typing import Any

from calibration.board_geometry import score_parts


def _host(**kw) -> Any:
    """The slice of the pipeline that the stage under test reads."""
    return SimpleNamespace(**kw)


def test_module_is_importable():
    from trainer.pipeline import hold as pipeline_hold  # noqa: F401


class _Game:
    is_over = False
    current_target = 20
    display_target = 20

    def __init__(self):
        self.applied = []

    def state(self):
        return {"remaining": 501, "applied": list(self.applied)}

    def scoreboard(self):
        return "501"

    def apply_throw(self, t):
        self.applied.append(t.score)
        return []


def test_preview_replans_from_the_preview_game_not_the_live_one():
    from trainer.pipeline.hold import preview

    g = _Game()
    st = SimpleNamespace(
        game=g,
        held=[{"confirmed": {"x": 0.0, "y": 100.0}, "proposed": {"x": 0.0, "y": 100.0},
               "source": "model"}],
    )
    plan_seen = {}

    def visit_plan(game, left):
        plan_seen["game"] = game
        plan_seen["left"] = left
        return ["D20"] * left

    def game_view():
        return {"held": [{"score": "S20"}], "plan": ["LIVE-PLAN"]}

    host: Any = SimpleNamespace(st=st, game_view=game_view, visit_plan=visit_plan,
                           frozen_visit_cap=lambda: 3)
    out = preview(host, score_parts)
    assert plan_seen["game"] is not g          # deepcopy
    assert plan_seen["left"] == 2              # cap 3 minus 1 held
    assert out["plan"] == ["D20", "D20"]
    assert out["plan"] != ["LIVE-PLAN"]
    assert out["preview_target"] == 20
    assert out["preview_busted"] is False
    assert out["held_hits"] == [None]


def test_preview_recomputes_plan_kind_when_a_miss_turns_checkout_into_setup():
    from trainer.games.x01 import X01
    from trainer.pipeline.hold import preview

    g = X01(start=170)
    # Dart 1 hits S20 -> 150 left with 2 darts -> no longer finishable -> setup leave.
    st = SimpleNamespace(
        game=g,
        held=[{"confirmed": {"x": 0.0, "y": 50.0}, "proposed": {"x": 0.0, "y": 50.0},
               "source": "model"}],
    )
    host: Any = SimpleNamespace(
        st=st,
        game_view=lambda: {"plan": ["T20", "T20", "BULL"], "plan_kind": "checkout"},
        visit_plan=lambda game, left: game.plan(left),
        visit_plan_kind=lambda game, left: game.plan_kind(left),
        frozen_visit_cap=lambda: 3,
    )
    out = preview(host, lambda x, y: ("S20", 20, "single"))
    assert out["plan_kind"] == "setup"
    assert len(out["plan"]) == 2


def test_preview_records_the_bust_index():
    from trainer.pipeline.hold import preview

    class BustEvt:
        type = "bust"
        payload = {}

    class BustGame(_Game):
        def apply_throw(self, t):
            if t.score == "T20":
                return [BustEvt()]
            return []

    st = SimpleNamespace(game=BustGame(), held=[
        {"confirmed": {"x": 0.0, "y": 99.0}, "proposed": None, "source": "model"},
        {"confirmed": {"x": 0.0, "y": 50.0}, "proposed": None, "source": "model"},
    ])
    seq = iter([("S5", 5, "single"), ("T20", 20, "triple")])

    def parts(x, y):
        return next(seq)

    out = preview(_host(st=st, game_view=lambda: {}, visit_plan=lambda g, n: [],
                                  frozen_visit_cap=lambda: 3), parts)
    assert out["preview_busted"] is True
    assert out["preview_bust_idx"] == 1


def test_hold_appends_and_keeps_proposed_when_no_position():
    from trainer.pipeline.hold import hold

    st = SimpleNamespace(held=[], takeout_snapshot="old", model_version="mv-1")
    published = []
    proposed = {"x": 1.0, "y": 2.0}
    # A fake HoldHost: the slice of Pipeline hold() reads.
    host: Any = SimpleNamespace(
        st=st,
        ctx=SimpleNamespace(touch=lambda: None, elog=lambda *a, **k: None),
        preview=lambda: {"held_hits": [None], "preview_busted": False,
                         "preview_state": {"is_over": False, "current_player": "Ada"}},
        pub=lambda ev, **d: published.append((ev, d)),
        pub_turn=lambda *a, **k: None,
        frozen_visit_cap=lambda: 3,
    )
    out = hold(
        host, {"0": "f"}, proposed, "model",
        score_parts_fn=score_parts,
        confidence=0.4, miss_mass=0.1, no_position=True,
    )
    assert st.takeout_snapshot is None
    assert st.held[0]["confirmed"] is None
    assert st.held[0]["proposed"] is proposed
    assert st.held[0]["no_position"] is True
    assert st.held[0]["model_version"] == "mv-1"
    assert published[0][0] == "dart_landed"
    assert published[0][1]["score"] == "MISS"
    assert out["held_idx"] == 0
    assert out["event"] is True


def test_shadow_reconcile_is_a_no_op_without_monitor_states():
    from trainer.pipeline.hold import shadow_reconcile

    st = SimpleNamespace(held=[], ref_frames={})
    shadow_reconcile(SimpleNamespace(st=st, ctx=SimpleNamespace(
        monitor=None, elog=lambda *a, **k: None)))  # must not raise


def test_commit_held_clears_held_and_stamps_visit_uncertain():
    from trainer.pipeline.hold import commit_held

    commits = []

    def _commit(frames, dart, **k):
        commits.append({**vars(dart), **k})
        return {"events": [{"type": "ok"}]}

    st = SimpleNamespace(
        held=[
            {"frames": {"0": 1}, "confirmed": {"x": 0, "y": 1}, "proposed": {"x": 0, "y": 1},
             "source": "model", "late_add": False},
            {"frames": {"0": 2}, "confirmed": {"x": 1, "y": 1}, "proposed": {"x": 1, "y": 1},
             "source": "manual-add", "late_add": True},
        ],
        game=SimpleNamespace(is_over=False, name="x01", pending_match=None),
        pending_match=None,
    )
    # name on game; pending_match on st
    st.game = SimpleNamespace(is_over=False, name="x01")
    batch = {"depth": 0, "handover": False}
    # A fake HoldHost: the slice of Pipeline commit_held() reads.
    host: Any = SimpleNamespace(
        st=st, commit_batch=batch,
        ctx=SimpleNamespace(touch=lambda: None, capture_fn=lambda: {}, tournaments=None),
        commit=_commit,
        shadow_reconcile=lambda: None,
        handover_from_bulloff=lambda: (_ for _ in ()).throw(AssertionError("no handover")),
        pub_turn=lambda *a, **k: None,
    )
    ev = commit_held(host)
    assert st.held == []
    assert len(commits) == 2
    assert commits[0]["visit_uncertain"] is True
    assert commits[1]["visit_uncertain"] is True
    assert commits[0]["landed_published"] is True
    assert ev == [{"type": "ok"}, {"type": "ok"}]
    assert batch["depth"] == 0


def _flush_host(held, capture_fn, commits):
    st = SimpleNamespace(held=held, game=SimpleNamespace(is_over=False, name="x01"),
                         pending_match=None)

    def _commit(frames, dart, **k):
        commits.append((frames, dart.source))
        return {"events": []}

    return SimpleNamespace(
        st=st, commit_batch={"depth": 0, "handover": False},
        ctx=SimpleNamespace(touch=lambda: None, capture_fn=capture_fn, tournaments=None),
        commit=_commit, shadow_reconcile=lambda: None,
        handover_from_bulloff=lambda: None, pub_turn=lambda *a, **k: None,
    )


def test_a_pull_flush_files_hand_added_darts_under_the_pulls_own_picture():
    """The pull flush photographed the board once per dart held without frames (a ➕ add, a 💥 bounce),
    ~0.5 s each on the Pi, and the new visit's motion suppress only starts AFTER the flush. A
    visit with one hand-added dart left the next visit blind for 1.5 s instead of 1.0 s; the
    first dart thrown in that extra half second was lost — and was then added by hand, which
    stretched the next pull again. The pull already holds a photograph of the board (the
    verdict frames, which also become the new visit's reference): file those."""
    from trainer.pipeline.hold import commit_held

    def capture_fn():
        raise AssertionError("the pull flush must not photograph the board again")

    pull = {0: "verdict-frames"}
    commits = []
    host = _flush_host([
        {"frames": {0: "own"}, "confirmed": {"x": 0, "y": 1}, "proposed": {"x": 0, "y": 1},
         "source": "step3", "late_add": False},
        {"frames": None, "confirmed": {"x": 1, "y": 1}, "proposed": None,
         "source": "manual-add", "late_add": True},
        {"frames": None, "confirmed": None, "proposed": None, "source": "manual-add",
         "late_add": True, "bounce": True},
    ], capture_fn, commits)
    commit_held(host, frames_at_pull=pull)
    assert commits == [({0: "own"}, "step3"), (pull, "manual-add"), (pull, "manual-add")]


def test_a_flush_without_a_pull_picture_still_photographs():
    """✓ Confirm mid-visit (no pull, darts still in the board) keeps today's capture."""
    from trainer.pipeline.hold import commit_held

    shots = []

    def capture_fn():
        shots.append(1)
        return {0: "now"}

    commits = []
    host = _flush_host([{"frames": None, "confirmed": {"x": 1, "y": 1}, "proposed": None,
                         "source": "manual-add", "late_add": True}], capture_fn, commits)
    commit_held(host)
    assert shots == [1] and commits == [({0: "now"}, "manual-add")]
