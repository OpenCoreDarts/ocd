"""Lifted takeout helpers."""
from types import SimpleNamespace
from typing import Any


def test_module_is_importable():
    from trainer.pipeline import takeout as pipeline_takeout  # noqa: F401


def test_dispute_timeout_is_silent_when_not_disputed():
    from trainer.pipeline.takeout import dispute_timeout_frames

    st = SimpleNamespace(disputed=False, disputed_at=0.0)
    host: Any = SimpleNamespace(st=st, ctx=SimpleNamespace(capture_fn=lambda: {"0": 1},
                                                      elog=lambda *a, **k: None))
    assert dispute_timeout_frames(host) is None


def test_dispute_timeout_returns_the_fresh_capture_after_the_deadline():
    import time
    from trainer.pipeline.takeout import dispute_timeout_frames

    frames = {"0": object()}
    logs = []
    st = SimpleNamespace(disputed=True, disputed_at=time.monotonic() - 61.0)
    host: Any = SimpleNamespace(st=st, ctx=SimpleNamespace(capture_fn=lambda: frames,
                                                      elog=lambda ev, **k: logs.append(ev)))
    out = dispute_timeout_frames(host, dispute_max_s=60)
    assert out is frames
    assert "dispute_timeout" in logs
    assert st.disputed_at > time.monotonic() - 1.0   # restamped


def test_only_zero_means_that_no_wait_is_running():
    """The clock counts from the start of the computer. A wait that began a minute ago lies below
    zero on a computer that was started less than a minute ago, and still has to end."""
    from trainer.pipeline.takeout import dispute_timeout_frames

    frames = {"0": object()}

    def host(at: float) -> Any:
        return SimpleNamespace(st=SimpleNamespace(disputed=True, disputed_at=at),
                               ctx=SimpleNamespace(capture_fn=lambda: frames,
                                                   elog=lambda *a, **k: None))

    assert dispute_timeout_frames(host(0.0), dispute_max_s=0) is None
    assert dispute_timeout_frames(host(-30.0), dispute_max_s=0) is frames


def test_takeout_event_fires_after_the_new_visit_is_open():
    """The takeout SSE is the tablet's doorbell for 'ready to throw'. If it fires
    while throw_in_visit is still the old visit's 3, the first /status paints PULL
    again and the glow stays yellow until dart 1."""
    from trainer.pipeline.takeout import do_takeout

    seen = []
    st = SimpleNamespace(
        game=None, history=[], ref_frames=None, empty_anchor=None,
        held=[], round_dir=None, round_idx=0, visit_buf=[], visit_frames=[],
        throw_in_visit=3, finished=False, throws_in_session=0, run_id="r",
        dirty_takeout_residuals=[], anchor_suspect=False,
        offset_heal_pending=False, disputed=True, dispute_reads=2,
        takeout_recheck=None, last_takeout_ts=None, pull_started_ts=None,
        takeout_snapshot=None,
    )

    def pub(typ, **_kw):
        seen.append((typ, st.throw_in_visit))

    def begin_visit(_ev, _suppress, _ref_check=None):
        st.throw_in_visit = 0

    # A fake TakeoutHost: the slice of Pipeline do_takeout reads.
    host: Any = SimpleNamespace(
        st=st, ctx=SimpleNamespace(elog=lambda *_a, **_k: None),
        commit_held=lambda: [], pub=pub, takeout_stats={"n": 0}, begin_visit=begin_visit,
        request_transition_anchor=lambda *_a, **_k: None,
        game_view=lambda: {"throw_in_visit": st.throw_in_visit},
    )
    do_takeout(host, {}, "test_pull", {"empty_change": 0})
    assert ("takeout", 0) in seen, \
        "takeout SSE must fire on the NEW visit (throw_in_visit=0), not the old one"
    assert ("takeout", 3) not in seen, \
        "publishing takeout before begin_visit makes the doorbell /status still look like PULL"


def test_the_pull_hands_its_own_picture_to_the_flush():
    """The flush photographed the board per dart held
    without frames (~0.5 s each), and begin_visit's post-pull suppress only starts after it — so
    every hand-added dart stretched the next visit's blind window by half a second. do_takeout
    already holds the pull's photograph (`ev`, the new visit's reference): the flush files that."""
    from trainer.pipeline.takeout import do_takeout

    got = {}
    st = SimpleNamespace(
        game=None, history=[], ref_frames=None, empty_anchor=None,
        held=[{"frames": None}], round_dir=None, round_idx=0, visit_buf=[], visit_frames=[],
        throw_in_visit=1, finished=False, throws_in_session=0, run_id="r",
        dirty_takeout_residuals=[], anchor_suspect=False, offset_heal_pending=False,
        disputed=False, dispute_reads=0, takeout_recheck=None,
        last_takeout_ts=None, pull_started_ts=None, takeout_snapshot=None,
    )

    def commit_held(frames_at_pull=None):
        got["frames"] = frames_at_pull
        st.held = []
        return []

    ev = {0: "verdict-frames"}
    host: Any = SimpleNamespace(
        st=st, ctx=SimpleNamespace(elog=lambda *_a, **_k: None),
        commit_held=commit_held, pub=lambda *_a, **_k: None, takeout_stats={"n": 0},
        begin_visit=lambda *_a: None, request_transition_anchor=lambda *_a, **_k: None,
        game_view=lambda: {},
    )
    do_takeout(host, ev, "test_pull", {"empty_change": 0})
    assert got["frames"] is ev
