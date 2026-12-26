"""v15 — a pinned model must be SERVING before the game opens.

The player pinned `20260818.1232-ep200` from Settings→Model and started a
game. The swap is idle-only, so the game opened on the OLD model, ran its whole 130-dart
course on it, and the hot-swap landed *after* the last dart — the player believed they were
field-testing the new model and were not. The only signal was the pane's `pending` string,
which reads like "downloading", not like "you are playing the old one".

game_new is the idle boundary, so the wait belongs exactly there. Bounded on purpose: an
offline board (the standing offline-first rule) must still start games instantly, so a version
that already failed its wait is never waited on again, and the game always starts either way —
with a warning naming what is actually serving.
"""
import time
import types
from types import SimpleNamespace
from typing import Any


from trainer import params
from trainer.model_pref import MANUAL


class _Ctx:
    """Minimal stand-in exposing only what await_pinned_model touches."""

    def __init__(self, serving, pinned=None, swap_after=None):
        from trainer.context import TrainerContext
        self.await_pinned_model: Any = types.MethodType(TrainerContext.await_pinned_model, self)
        self.st = SimpleNamespace(model_version=serving,
                                  pending_source=None, pending_version=None)
        self.model_pref: Any = SimpleNamespace(mode=MANUAL, version=pinned) if pinned else None
        self.model_sync = None
        self._swap_after = swap_after
        self._t0 = time.time()
        self.swaps = 0

    def maybe_swap_model(self):
        self.swaps += 1
        if self._swap_after is not None and time.time() - self._t0 >= self._swap_after:
            self.st.model_version = self.model_pref.version


def test_no_wait_when_the_pin_is_already_serving():
    ctx = _Ctx(serving="v-pinned", pinned="v-pinned")
    t0 = time.time()
    assert ctx.await_pinned_model() is None
    assert time.time() - t0 < 0.05, "the common path must not cost a game start anything"


def test_no_wait_without_a_manual_pin():
    ctx = _Ctx(serving="v-stable")
    ctx.model_pref = SimpleNamespace(mode="stable", version="")
    assert ctx.await_pinned_model() is None


def test_waits_and_reports_the_swap():
    ctx = _Ctx(serving="v-old", pinned="v-new", swap_after=0.2)
    out = ctx.await_pinned_model(timeout_s=3.0)
    assert out is not None
    assert out["outcome"] == "swapped"
    assert out["pinned"] == out["serving"] == "v-new"
    assert 0.15 <= out["waited_s"] <= 3.0
    assert ctx.swaps > 1, "it must keep trying, not check once"


def test_times_out_and_names_what_is_actually_serving():
    """The game MUST still start — a board whose central is unreachable cannot be held
    hostage by a pin (offline-first)."""
    ctx = _Ctx(serving="v-old", pinned="v-never-arrives")
    out = ctx.await_pinned_model(timeout_s=0.3)
    assert out is not None
    assert out["outcome"] == "timeout"
    assert out["serving"] == "v-old" and out["pinned"] == "v-never-arrives"
    assert out["waited_s"] >= 0.3


def test_a_failed_version_is_never_waited_on_twice():
    """Otherwise every game start on an offline board pays the full budget forever."""
    ctx = _Ctx(serving="v-old", pinned="v-never-arrives")
    first = ctx.await_pinned_model(timeout_s=0.3)
    assert first is not None
    assert first["outcome"] == "timeout"
    t0 = time.time()
    second = ctx.await_pinned_model(timeout_s=0.3)
    assert second is not None
    assert second["outcome"] == "skipped"
    assert time.time() - t0 < 0.05, "the second start must not pay the budget again"


def test_a_new_pin_after_a_failure_is_waited_on_again():
    ctx = _Ctx(serving="v-old", pinned="v-never-arrives")
    ctx.await_pinned_model(timeout_s=0.2)
    ctx.model_pref.version = "v-second-choice"       # review picks a different one
    ctx.st.model_version = "v-old"
    out = ctx.await_pinned_model(timeout_s=0.2)
    assert out is not None
    assert out["outcome"] == "timeout" and out["pinned"] == "v-second-choice"


def test_it_wakes_the_downloader_instead_of_waiting_out_the_poll():
    woken = []
    ctx = _Ctx(serving="v-old", pinned="v-new")
    ctx.model_sync = SimpleNamespace(wake=lambda: woken.append(1))
    ctx.await_pinned_model(timeout_s=0.2)
    assert woken == [1], "a pin must kick the sync, not sit through its interval"


def test_gate_budget_default_is_sane():
    """Long enough for the measured ~1s download, short enough that a dead central costs
    one noticeable pause and never a hang."""
    assert 2.0 <= params._MODEL_GATE_S <= 20.0


# --- the game start actually surfaces it ------------------------------------------


def test_game_new_warns_when_the_pin_did_not_apply(tmp_path, monkeypatch):
    """The whole point: the answer must be ON SCREEN, not only in a log."""
    import json
    from trainer.tests.test_events_pipeline import _cl
    cl = _cl(tmp_path, batch=True)
    pipe = cl.app.state.test_hooks["pipe"]
    ctx = pipe.ctx
    ctx.model_pref.mode, ctx.model_pref.version = MANUAL, "v-never-arrives"
    monkeypatch.setattr(params, "_MODEL_GATE_S", 0.2, raising=False)

    r = cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    assert r.status_code == 200
    assert "not applied" in (r.json().get("warning") or ""), r.json()

    rows = []
    for f in tmp_path.glob("events-*.jsonl"):
        rows += [json.loads(l) for l in f.read_text().splitlines()]
    gate = [x for x in rows if x["type"] == "model_pin_gate"]
    assert gate and gate[-1]["outcome"] == "timeout"
    assert gate[-1]["pinned"] == "v-never-arrives"


def test_game_new_is_silent_when_no_pin_is_set(tmp_path):
    from trainer.tests.test_events_pipeline import _cl
    cl = _cl(tmp_path, batch=True)
    r = cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    assert r.status_code == 200
    assert not (r.json().get("warning") or "").endswith("not applied")
