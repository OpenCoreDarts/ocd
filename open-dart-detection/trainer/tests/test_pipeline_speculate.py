"""Lifted speculation helpers."""
from trainer.monitor_port import MonitorBase
from types import SimpleNamespace


def test_module_is_importable():
    from trainer.pipeline import speculate as pipeline_speculate  # noqa: F401


def test_maybe_speculate_is_a_no_op_when_disarmed():
    from trainer.pipeline.speculate import maybe_speculate

    st = SimpleNamespace(game=SimpleNamespace(is_over=False))
    maybe_speculate(SimpleNamespace(st=st, ctx=SimpleNamespace(monitor=object(), elog=lambda *a, **k: None),
                                    speculate_level=0, speculation={}, speculation_stats={}))


def test_maybe_speculate_runs_propose_once_per_key():
    from trainer.pipeline.speculate import maybe_speculate

    calls = []

    class Src:
        def propose(self, frames, prev):
            calls.append((frames, prev))
            return {"xy": 1}

    class Mon(MonitorBase):
        def spec_frames(self):
            return ({"0": "f"}, "k1")

    spec = {"key": None}
    stats = {"runs": 0}
    st = SimpleNamespace(game=SimpleNamespace(is_over=False), throw_source=Src(),
                         pending_out_of_turn=[], held=[], visit_frames=[], ref_frames={"prev": 1})
    host = SimpleNamespace(st=st, ctx=SimpleNamespace(monitor=Mon(), elog=lambda *a, **k: None),
                           speculate_level=1, speculation=spec, speculation_stats=stats)
    maybe_speculate(host)
    maybe_speculate(host)
    assert len(calls) == 1
    assert calls[0][1] == {"prev": 1}          # diffed against the visit reference (prev_frames)
    assert stats["runs"] == 1
    assert spec["key"] == "k1"
    assert spec["proposal"] == {"xy": 1}
