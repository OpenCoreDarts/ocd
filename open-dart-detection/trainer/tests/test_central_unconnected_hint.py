"""A board with a dataset address that could not sign up at start plays local-only for that run.
Until 0.11.47 the only trace was one line in the service log. The status line now says so,
below every warning that affects scoring, and never on a board that has no
dataset address at all (offline by choice: nothing to tell)."""
import os

from fastapi.testclient import TestClient

from trainer.central_client import NullCentral, Submitter
from trainer.server import create_app
from trainer.tests.test_bounce import _frames


def _status(tmp_path, sub):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub)
    return TestClient(app).get("/status").json()


def test_status_says_when_the_board_could_not_sign_up(tmp_path):
    sub = NullCentral()
    sub.unconnected = "no internet at start"
    assert _status(tmp_path, sub)["central_unconnected"] == "no internet at start"


def test_a_board_without_a_dataset_address_gets_no_hint(tmp_path):
    assert _status(tmp_path, NullCentral())["central_unconnected"] == ""
    assert NullCentral.unconnected == "" and Submitter.unconnected == ""


def test_startup_marks_a_failed_sign_up_and_only_that(tmp_path, monkeypatch):
    from trainer import __main__ as main
    from trainer import central_client as cc

    def boom(self, *a, **k):
        raise OSError("network is unreachable")
    monkeypatch.setattr(cc.CentralClient, "enroll", boom)
    status: dict = {}
    assert main._resolve_central_token(str(tmp_path), "", "https://example.invalid/dataset", "rig-x", status) == ""
    assert "unreachable" in status["unconnected"] and not status.get("locked")
    status = {}
    assert main._resolve_central_token(str(tmp_path), "", "", "rig-x", status) == ""
    assert "unconnected" not in status                       # no address: offline by choice


def test_ui_shows_the_hint_last_in_the_warning_chain():
    here = os.path.dirname(os.path.abspath(__file__))
    ts = open(os.path.join(here, "..", "ui", "src", "app", "render.ts")).read()
    assert "v.central_unconnected" in ts
    at = ts.index("v.central_unconnected")
    for earlier in ("!v.has_model", "cameraNotice(cal.camera_fit", "v.free_gb<2", "v.outbox_pending>50"):
        assert at > ts.index(earlier), "the hint is the last line: it must not hide " + earlier
    assert "datasetHintDismissed()" in ts and 'onclick="dismissDatasetHint()"' in ts, "the hint has a dismiss control"
    assert "not connected to the dataset" in ts
    html = open(os.path.join(here, "..", "static", "index.html")).read()
    assert "central_unconnected" in html, "the BUILT UI must carry it (npm run build)"
