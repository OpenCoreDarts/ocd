"""Trainer responses cannot be framed by another page."""
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.tests.test_identity_endpoints import _CentralStub, _frames


def test_trainer_responses_deny_framing(tmp_path):
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                              submitter=_CentralStub(), telemetry_start=False))
    r = c.get("/status")
    assert r.headers.get("x-frame-options") == "DENY"
    csp = r.headers.get("content-security-policy", "")
    assert "frame-ancestors" in csp
    assert "'none'" in csp
