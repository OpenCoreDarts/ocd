"""Shared idle_boundary + in-process bounce_session (A/B arm switches)."""
import itertools

import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


def _app(tmp_path):
    counter = itertools.count()
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames,
                              ts_fn=lambda: "t%d" % next(counter), telemetry_start=False))
    return c, c.app.state.ctx


def test_bounce_mints_new_session_and_resets(tmp_path):
    c, ctx = _app(tmp_path)
    st = ctx.st
    old = st.session_dir
    st.round_idx, st.throws_in_session = 4, 11
    st.history.append({"snap": 1})
    st.visit_buf.append({"x": 1})
    st.run_id = "r-old"
    ctx.bounce_session()
    assert st.session_dir != old and st.session_dir.is_dir()
    assert st.round_idx == 0 and st.throws_in_session == 0
    assert st.history == [] and st.visit_buf == [] and st.run_id == ""
    assert st.game is None and st.finished is False


def test_bounce_same_ts_still_unique(tmp_path):
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames,
                              ts_fn=lambda: "same", telemetry_start=False))
    ctx = c.app.state.ctx
    first = ctx.st.session_dir
    ctx.bounce_session()
    second = ctx.st.session_dir
    ctx.bounce_session()
    assert len({first, second, ctx.st.session_dir}) == 3


def test_idle_boundary_gates(tmp_path):
    c, ctx = _app(tmp_path)
    st = ctx.st
    assert ctx.idle_boundary() is True
    st.history.append({"snap": 1})
    assert ctx.idle_boundary() is False
    st.history.clear()
    st.disputed = True
    assert ctx.idle_boundary() is False
    st.disputed = False

    class _Game:
        is_over = False
    st.game = _Game()
    assert ctx.idle_boundary() is False
    st.game.is_over = True
    assert ctx.idle_boundary() is True
