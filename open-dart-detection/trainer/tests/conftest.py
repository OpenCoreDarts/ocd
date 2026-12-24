"""Shared app/client builders. ~30 test files each rebuilt create_app with the same
kwargs; these fixtures are that pattern, once. Tests with exotic wiring (own monitor,
submitter stubs, batch_review flags...) pass them straight through as **kw."""
import gc
import os
import sys
import weakref

# Arbitration is on by default in production; these tests pin single-estimator behaviour and
# opt in where they test it. Before any trainer import: params reads the flag once.
os.environ.setdefault("DT_GEOM_ARBITRATE", "0")
# Camera-JPEG storage is the production default since 0.11.15; these tests were written for the lossless
# picture and the jpeg3 path has its own (test_frame_store_jpeg3, test_upload_jpeg3, ...), which opt in.
os.environ.setdefault("DT_FRAME_STORE", "picture")
# Raw capture is the production default since 0.11.16; monitor tests that exercise it pass
# raw_capture=True themselves (test_monitor_raw_capture), the rest were written for decoded frames.
os.environ.setdefault("DT_RAW_CAPTURE", "0")

import pytest
from fastapi.testclient import TestClient

from trainer.monitor_port import MonitorBase

# The board UI sends application/json on every state-changing call, including one with
# no body. Tests that post the way that UI does get the same header here. A test that
# must send the bytes unchanged (the cross-site check) passes raw=True.
_MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
_orig_request = TestClient.request


def _board_request(self, method, url, **kwargs):
    if not kwargs.pop("raw", False) and str(method).upper() in _MUTATING:
        headers = kwargs.get("headers")
        if headers is None:
            items = []
        elif hasattr(headers, "items"):
            items = list(headers.items())
        else:
            items = list(headers)
        has_type = any(str(k).lower() == "content-type" for k, _v in items)
        if (not has_type and kwargs.get("files") is None and kwargs.get("data") is None
                and kwargs.get("json") is None):
            items.append(("content-type", "application/json"))
            kwargs["headers"] = items
            if kwargs.get("content") is None:
                kwargs["content"] = b"{}"
    return _orig_request(self, method, url, **kwargs)


TestClient.request = _board_request
from trainer.server import create_app
from trainer.telemetry import Telemetry


@pytest.fixture(autouse=True)
def _fast_clean_board_waits(monkeypatch):
    """Production waits up to ~4×1s for a hand to leave before baselining emptiness.
    Unit tests must not burn that wall-clock: zero the pause; keep tries≥2 so the
    no-anchor stability path still runs (two consecutive captures, no sleep)."""
    monkeypatch.setattr("trainer.params._CLEAN_BOARD_WAIT_S", 0.0)
    monkeypatch.setattr("trainer.params._CLEAN_BOARD_TRIES", 3)


def pytest_configure(config):
    config.addinivalue_line("markers", "asks_players: nobody has said yet whether their games may be sent "
                                       "or be on Global; "
                                       "without it every player has said yes")


@pytest.fixture(autouse=True)
def _players_said_yes(request, monkeypatch):
    """A board sends a player's games, and shows them on Global, only after that player said yes.
    Most tests are about what is sent, not about the question: there everyone has said yes, unless
    the test itself says no to Global."""
    if request.node.get_closest_marker("asks_players") is None:
        monkeypatch.setattr("trainer.send_consent.answer", lambda ctx, name, started_ts=None: True)
        monkeypatch.setattr("trainer.send_consent.is_seat", lambda name: False)     # they play as "player"
        monkeypatch.setattr("trainer.send_consent.shares_key", lambda ctx, npub: True)
        monkeypatch.setattr("trainer.send_consent.refused_key", lambda ctx, npub: False)
        from trainer import send_consent
        said = send_consent.global_answer
        monkeypatch.setattr("trainer.send_consent.global_answer",
                            lambda ctx, name: said(ctx, name) is not False)


def forget_finished_apps():
    """FastAPI caches every route function it has seen. A board has one app for life; here each test
    builds its own, and the cache would keep every finished one with its camera pictures."""
    for name, module in list(sys.modules.items()):
        if name.partition(".")[0] == "fastapi":
            for value in list(vars(module).values()):
                clear = getattr(value, "cache_clear", None)
                if callable(clear):
                    clear()


_started_telemetry = weakref.WeakSet()
_telemetry_start = Telemetry.start


def _tracked_start(self):
    _started_telemetry.add(self)
    return _telemetry_start(self)


Telemetry.start = _tracked_start


@pytest.fixture(autouse=True)
def _finished_apps_are_let_go():
    yield
    for telemetry in list(_started_telemetry):
        telemetry.stop()
    _started_telemetry.clear()
    forget_finished_apps()


@pytest.fixture(autouse=True, scope="module")
def _collect_after_each_file():
    yield
    gc.collect()


@pytest.fixture
def mk_app(tmp_path):
    def _mk(frames_fn=None, **kw):
        kw.setdefault("capture_fn", frames_fn or (lambda: {}))
        kw.setdefault("ts_fn", lambda: "1")
        return create_app(str(tmp_path), **kw)
    return _mk


@pytest.fixture
def mk_client(mk_app):
    def _mk(frames_fn=None, **kw):
        return TestClient(mk_app(frames_fn, **kw))
    return _mk


import socket
import threading
import time

import numpy as np
import uvicorn


def _blank_frames():
    """Three black 720p frames — the same shape the rig's cameras deliver."""
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f.copy(), 1: f.copy(), 2: f.copy()}


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class StubMonitor(MonitorBase):
    """Production-faithful stand-in for CameraMonitor — NOT a MagicMock. A MonitorPort
    (trainer.monitor_port): MonitorBase supplies the inert rest of the interface.

    Production always has a monitor when --model-weights is set (__main__.py constructs
    CameraMonitor), so has_auto = monitor is not None is True on the rig and the UI sets
    AUTO=true from /status.auto. Without a monitor the 400 ms poller never runs and the
    suite would characterize a configuration that never ships.

    Explicit methods only: every value returned must be JSON-safe. MagicMock auto-attributes
    are not serializable and /status (and /poll) will 500 if they leak into responses.

    poll_event always returns None so darts are injected via HTTP (/review/add etc.), not
    by the auto-detect path inventing throws from blank frames.
    """
    motion = 0
    last_peak = 0

    def poll_event(self):
        return None

    def snapshot(self):
        return _blank_frames()

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}

    def suppress(self, seconds):
        pass

    def reset_peak(self):
        pass

    def reset_states(self):
        pass

    def states(self):
        return []

    def latest(self, c=0):
        # Match the real CameraMonitor contract: a {c: BGR} dict, not a bare frame.
        f = _blank_frames().get(c)
        return {c: f} if f is not None else {}

    def signals(self, emitted):
        return {"motion_a": 0, "motion_b": 0, "peak_a": 0, "peak_b": 0,
                "thresh_a": 0, "thresh_b": 0, "driver": "stub"}

    def set_composite(self, Hc, order=(0, 1, 2)):
        pass

    def pop_flight(self):
        return None

    def start(self):
        pass

    def stop(self):
        pass

    def debug_jpeg(self):
        return None

    def calibration_frames(self, n=30, period_s=0.05):
        return _blank_frames()


@pytest.fixture
def live_server(tmp_path):
    """A REAL uvicorn on a free port — Playwright cannot drive TestClient.

    Data dir is tmp_path, so every test starts from an empty rig: no calibration,
    no games, no players.

    Matches production visit chrome:
      - batch_review=True  (DT_BATCH_REVIEW=1: slots, bounce, phantom, /review/*)
      - StubMonitor        (AUTO=true; poller runs; /poll rev-resync works)
      - telemetry_start=False (quiet tests)
    """
    yield from _serve(create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1",
                                 monitor=StubMonitor(),
                                 batch_review=True, telemetry_start=False))


@pytest.fixture
def live_server_manual(tmp_path):
    """live_server in MANUAL correction mode: no monitor (so /status.auto is false and the
    UI runs AUTO=false) and no batch review. A board tap then only places the marker and
    previews its score in the visit total; Save commits it. This is the rig shape without
    --model-weights."""
    yield from _serve(create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1",
                                 monitor=None,
                                 batch_review=False, telemetry_start=False))


@pytest.fixture
def live_server_auto(tmp_path):
    """live_server in AUTO-COMMIT mode: the poller runs (StubMonitor, AUTO=true) but there is no
    batch review, so every dart commits at once and reaches the tab through /poll + /status."""
    yield from _serve(create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1",
                                 monitor=StubMonitor(),
                                 batch_review=False, telemetry_start=False))


@pytest.fixture
def live_server_attached(tmp_path):
    """live_server with a stats server set. The stand-in is `_Sub`: configured, answers nothing.

    The default live_server is detached (NullCentral), and then hides Restore. Player ID
    tests about an attached board (/) use this instead. Telemetry is built because
    a server is set, and not started."""
    from trainer.tests.test_server_boards import _Sub
    yield from _serve(create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1",
                                 monitor=StubMonitor(), submitter=_Sub(),
                                 batch_review=True, telemetry_start=False))


# base URL -> the app a live server runs, for tests that set the board up in-process (the server
# runs in this process): e.g. trainer.tests.ui.test_setup_roster._ensure_plain_players.
LIVE_APPS: dict = {}


def _serve(app):
    """Run `app` on a real uvicorn on a free port; yield its base URL, then shut it down."""
    port = _free_port()
    LIVE_APPS["http://127.0.0.1:%d" % port] = app
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):                      # up to 10 s for startup
        if server.started:
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("uvicorn did not start")
    yield "http://127.0.0.1:%d" % port
    server.should_exit = True
    # Every UI test's page holds an open GET /events (EventSource, poll.ts) whose
    # handler is parked in asyncio.to_thread(bus.wait, ..., 15s) — a worker thread
    # blocked on a threading.Condition. asyncio cannot cancel a task that is inside
    # an already-running executor call, so without this, should_exit's task.cancel()
    # is a no-op and the handler only unblocks when that 15s heartbeat elapses on its
    # own — measured: every UI test's teardown then burns the full 5s join below.
    #
    # By fixture teardown order the Playwright page/context (`ui`'s `page` dependency)
    # closes before this fixture runs, so publishing a throwaway event wakes bus.wait()
    # immediately; the generator's next write lands on the now-dead connection, the
    # handler exits, and should_exit's own shutdown (already in flight) completes in a
    # fraction of a second. But context.close() returning doesn't guarantee the socket
    # is torn down at the OS level yet (observed once in 9 runs) — a publish that races
    # ahead of that just gets written successfully and the handler goes back to sleep
    # for another 15s. Poll-publish for up to 2s so a late socket teardown still gets
    # caught by the next wake-up instead of falling through to the join timeout.
    events = app.state.test_hooks["events"]
    deadline = time.monotonic() + 2.0
    while thread.is_alive() and time.monotonic() < deadline:
        events.publish("test_teardown", {})
        thread.join(timeout=0.05)
    thread.join(timeout=5)
