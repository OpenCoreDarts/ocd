"""another board's bug report is only worth sending if the evidence rides along.

The calibration EACCES bug (every camera dying with Permission denied) took a day to diagnose because the
evidence arrived as screenshots pasted into a chat. The feedback button now lives on the Calibrate and
Confirm-orientation screens too, and the client sends what those screens were showing — the per-camera
calibrate result, or the per-camera orientation k — next to the picture.
"""
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.central_client import NullCentral


class _RecordingSubmitter(NullCentral):
    configured = True               # stands in for a real central
    def __init__(self):
        self.feedback = []

    def post_feedback(self, payload):
        self.feedback.append(payload)

    def post_throw(self, *a, **k):
        pass

    def post_highscore(self, *a, **k):
        pass

    def post_calibration(self, *a, **k):
        pass

    def post_events(self, *a, **k):
        pass


def _client(tmp_path):
    sub = _RecordingSubmitter()
    app = create_app(out_dir=str(tmp_path), stage_dir=str(tmp_path / "stage"),
                     submitter=sub, telemetry_start=False)
    return TestClient(app), sub


def test_calibrate_context_reaches_the_feedback_payload(tmp_path):
    c, sub = _client(tmp_path)
    calib = {"status": 422,
             "cams": [{"cam": 0, "ok": False,
                       "error": "[Errno 13] Permission denied: '/opt/ocd-core/data'"},
                      {"cam": 1, "ok": True, "reproj_mm": 8.0, "wires": 20}]}

    r = c.post("/feedback", json={"text": "calibrate keeps failing",
                                  "client": {"msg": "", "calib": calib}})

    assert r.status_code == 200 and r.json()["ok"]
    assert len(sub.feedback) == 1
    got = sub.feedback[0]["context"]["client"]["calib"]
    assert got["cams"][0]["error"].startswith("[Errno 13]")   # the actual failure, not a vibe
    assert got["status"] == 422


def test_orientation_k_values_reach_the_feedback_payload(tmp_path):
    c, sub = _client(tmp_path)

    r = c.post("/feedback", json={"text": "20 is not at the top on cam2",
                                  "client": {"msg": "", "orient": {"0": 3, "1": 11, "2": 12}}})

    assert r.status_code == 200
    assert sub.feedback[0]["context"]["client"]["orient"] == {"0": 3, "1": 11, "2": 12}


def test_feedback_still_queues_when_the_screenshot_is_absent(tmp_path):
    """The picture is best-effort — rasterizing can fail. The text and the state must still go."""
    c, sub = _client(tmp_path)

    r = c.post("/feedback", json={"text": "cameras look dark", "client": {"orient": {"0": 1}}})

    assert r.status_code == 200 and r.json()["screenshot"] is False
    assert "screenshot_b64" not in sub.feedback[0]
    assert sub.feedback[0]["text"] == "cameras look dark"


def test_feedback_tells_the_truth_when_there_is_no_central(tmp_path):
    """A fresh install has no --central-url/--central-token (env.default's DT_EXTRA doesn't set them),
    so create_app falls back to the NullCentral sentinel whose post_feedback() throws the report away.
    Before this fix /feedback still answered {"ok": True, "queued": True, ...} and the UI printed
    "thanks - feedback sent" — every bug report on such a rig was silently discarded while telling the
    person it went through. The response must say so honestly instead."""
    app = create_app(out_dir=str(tmp_path), stage_dir=str(tmp_path / "stage"),
                     telemetry_start=False)   # no submitter passed -> falls back to NullCentral
    c = TestClient(app)

    r = c.post("/feedback", json={"text": "board is scoring a sector off"})

    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False
    assert body["queued"] is False
    assert body["no_central"] is True
    # the person still has something to say: the answer names a place that takes it
    assert body["report_url"] == "https://github.com/opencoredarts/ocd/discussions"


def test_feedback_on_a_refused_board_is_queued_and_says_held(tmp_path):
    """A refused or locked board keeps the report and says where it is, instead of claiming it
    was sent or blaming a missing server."""
    client, sub = _client(tmp_path)
    sub.rejected = "central already has a board named 'seat-n2' and this card has no key for it."
    got = client.post("/feedback", json={"text": "leaderboards empty"})
    assert got.status_code == 200
    body = got.json()
    assert body["ok"] is True and body["queued"] is True and "seat-n2" in body["held"]
    assert len(sub.feedback) == 1


class _Port:
    """Stands in for a bound online match (the dart-room bridge's OnlineMatch)."""
    def __init__(self, view):
        self.view = view
        self.token = "SEAT-TOKEN-SECRET"

    def live(self):
        return True

    def public_status(self):
        return dict(self.view)


def test_a_report_from_a_board_in_a_match_carries_the_match_view(tmp_path):
    """A stuck match (a bull-off waiting on a pull forever; a 501 turn that never
    reached the other board in the proof) can only be read from the board's own view of it —
    whose turn it believes it is, what it waits on, its journal position, the outbox."""
    c, sub = _client(tmp_path)
    view = {"bound": True, "match_id": "m1", "is_my_turn": False, "waiting_on": "bull_waiting",
            "last_seq": 41, "hub_status": "live", "outbox": 0,
            "bull": {"round": 1, "mine_in": True, "mine_pulled": False}}
    c.app.state.ctx.match_port = _Port(view)
    assert c.post("/feedback", json={"text": "stuck", "client": {}}).json()["ok"]
    got = sub.feedback[0]["context"]
    assert got["online"]["waiting_on"] == "bull_waiting" and got["online"]["last_seq"] == 41
    assert got["online"]["bull"]["mine_pulled"] is False
    assert "SEAT-TOKEN-SECRET" not in str(sub.feedback[0]), "a seat token rode along"


def test_a_report_with_no_match_has_no_match_view(tmp_path):
    c, sub = _client(tmp_path)
    assert c.post("/feedback", json={"text": "hi", "client": {}}).json()["ok"]
    assert "online" not in sub.feedback[0]["context"]
