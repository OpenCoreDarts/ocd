"""Lifted visit-lifecycle helpers."""
from types import SimpleNamespace
from typing import Any


def test_module_is_importable():
    from trainer.pipeline import visit as pipeline_visit  # noqa: F401


def test_held_slots_counts_bounces_except_when_the_game_rethrows():
    from trainer.pipeline.visit import held_slots

    held = [{"bounce": False}, {"bounce": True}, {"bounce": False}]
    st = SimpleNamespace(held=held, game=SimpleNamespace(bounce_rethrows=False))
    assert held_slots(st) == 3
    st.game.bounce_rethrows = True
    assert held_slots(st) == 2


def test_darts_down_is_committed_plus_held():
    from trainer.pipeline.visit import darts_down_now

    st = SimpleNamespace(throw_in_visit=1)
    st.held = [{}, {}]
    st.game = None
    assert darts_down_now(st) == 3


def test_begin_visit_does_not_advertise_a_new_rev_while_the_old_visit_is_counted(tmp_path, monkeypatch):
    """touch() used to run on line 1 while throw_in_visit was still 3. A concurrent
    /status then stored that rev, painted PULL, and never refetched — glow stayed
    yellow until dart 1."""
    from trainer.pipeline.visit import begin_visit

    monkeypatch.setattr("trainer.pipeline.visit.throw_store.new_round",
                        lambda *_a, **_k: tmp_path / "round")
    seen = []
    st = SimpleNamespace(
        throw_in_visit=3, awaiting_pull=True, game=None, empty_anchor=None,
        dirty_takeout_residuals=None, round_idx=0, session_dir=tmp_path,
        resumed_takeout=True, pending=object(), visit_frames=[1], history=[1],
        ref_frames=None, visit_cap=3,
    )

    def touch():
        seen.append(st.throw_in_visit)

    # A fake VisitHost: the slice of Pipeline begin_visit reads.
    host: Any = SimpleNamespace(
        st=st,
        ctx=SimpleNamespace(touch=touch, capture_fn=lambda: {}, monitor=None,
                            elog=lambda *_a, **_k: None, tournaments=None, match_port=None),
        flush_visit=lambda: None, handover_from_bulloff=lambda: None,
        record_highscore=lambda: None, compute_visit_cap=lambda: 3, pub_turn=lambda: None,
    )
    begin_visit(host, {}, 0.0)
    assert seen == [0], \
        "rev must bump only after throw_in_visit is 0, not on the old visit's count: %s" % seen
    assert st.throw_in_visit == 0
    assert st.awaiting_pull is False
