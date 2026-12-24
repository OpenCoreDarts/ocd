"""A finished test app must leave memory: the suite builds thousands of them in one process."""
import gc
import threading
import time
import weakref

from trainer.telemetry import Telemetry
from trainer.tests.conftest import forget_finished_apps


def _alive(ref, seconds=2.0):
    end = time.time() + seconds
    while time.time() < end:
        forget_finished_apps()
        gc.collect()
        if ref() is None:
            return False
        time.sleep(0.05)
    return True


def test_an_app_is_released_when_nobody_uses_it(mk_app):
    app = mk_app()
    ref = weakref.ref(app.state.pipe)
    del app
    assert not _alive(ref)


def test_an_app_that_answered_a_request_is_released(mk_client):
    client = mk_client()
    assert client.get("/status").status_code == 200
    ref = weakref.ref(client.app.state.pipe)
    del client
    assert not _alive(ref)


def test_stopped_telemetry_ends_before_its_first_report(monkeypatch):
    beats = []
    telemetry = Telemetry.__new__(Telemetry)
    telemetry.uploads = True
    telemetry._stop = threading.Event()
    monkeypatch.setattr(telemetry, "beat", lambda: beats.append(1))
    telemetry.stop()
    telemetry.start()
    time.sleep(0.2)
    assert beats == []
