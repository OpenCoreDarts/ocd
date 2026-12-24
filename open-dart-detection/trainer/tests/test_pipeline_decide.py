"""Lifted decide_once helpers."""
from types import SimpleNamespace

from trainer.pipeline.decide import remember_ui


def test_module_is_importable():
    from trainer.pipeline import decide as pipeline_decide  # noqa: F401


def test_remember_ui_stashes_events_and_hints_on_the_session():
    st = SimpleNamespace(rev=4, ui_events=None, ui_events_rev=None, ui_hints=None)
    env = remember_ui(st, {
        "events": [{"type": "bust"}],
        "score": "T20",
        "bounce_candidate": True,
        "event": True,
    })
    assert env["score"] == "T20"
    assert st.ui_events == [{"type": "bust"}]
    assert st.ui_events_rev == 4
    assert st.ui_hints["score"] == "T20"
    assert st.ui_hints["bounce_candidate"] is True
    assert remember_ui(st, None) is None
