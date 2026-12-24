"""The clock line is said only by a board that uploads.

`Board clock not synced — games stay local until time syncs.` is about the stats server: a board with
no dataset address keeps every game local anyway (says so) and, never online, never syncs its
clock — the line would sit there for good. Same shape as 's hint: never on a board that has no
dataset address at all. `/status.clock_synced` is None there, and the UI shows the line only for an
explicit False.
"""
from fastapi.testclient import TestClient

from trainer.central_client import NullCentral
from trainer.pipeline import events
from trainer.server import create_app
from trainer.tests.test_bounce import _frames


def _status(tmp_path, sub):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub)
    return TestClient(app).get("/status").json()


def _uploading() -> NullCentral:
    sub = NullCentral()
    sub.configured = True          # a board with a dataset address, as far as /status can tell
    return sub


def test_a_board_without_a_stats_server_never_says_the_clock_line(tmp_path, monkeypatch):
    monkeypatch.setattr(events, "clock_synced", lambda: False)
    assert _status(tmp_path, NullCentral())["clock_synced"] is None


def test_an_uploading_board_says_it_while_the_clock_is_not_synced(tmp_path, monkeypatch):
    monkeypatch.setattr(events, "clock_synced", lambda: False)
    assert _status(tmp_path / "off", _uploading())["clock_synced"] is False
    monkeypatch.setattr(events, "clock_synced", lambda: True)
    assert _status(tmp_path / "on", _uploading())["clock_synced"] is True
