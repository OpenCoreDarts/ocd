"""Board-camera fields on /status.

The trainer does not call dart-room. dart-room-ui pushes on/off to a loopback
route, and /status reports the configured scoring-camera paths even while those
cameras are asleep (no monitor, no open fds).
"""
from fastapi.testclient import TestClient

from trainer.server import create_app


def test_status_lists_configured_scoring_devices_with_no_monitor(tmp_path):
    paths = ["/dev/video0", "/dev/video2", "/dev/v4l/by-id/usb-scoring-video-index0"]
    app = create_app(str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1",
                     monitor=None, scoring_devices=paths)
    body = TestClient(app).get("/status").json()
    assert body["scoring_devices"] == paths
    assert body["board_camera"] == "off"


def test_status_defaults_to_the_shipped_device_paths(tmp_path):
    app = create_app(str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1")
    body = TestClient(app).get("/status").json()
    assert body["scoring_devices"] == ["/dev/video0", "/dev/video2", "/dev/video4"]


def test_board_camera_push_from_the_lan_is_refused_and_stays_off(tmp_path):
    app = create_app(str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1")
    lan = TestClient(app, client=("192.168.1.50", 50000))
    r = lan.post("/local/board-camera", json={"on": True})
    assert r.status_code == 403
    assert lan.get("/status").json()["board_camera"] == "off"


def test_loopback_push_turns_board_camera_on_until_it_is_ten_seconds_old(tmp_path, monkeypatch):
    app = create_app(str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1")
    now = {"t": 1_000.0}
    monkeypatch.setattr("trainer.routes.status.time.time", lambda: now["t"])
    local = TestClient(app, client=("127.0.0.1", 50000))
    assert local.post("/local/board-camera", json={"on": True}).status_code == 204
    assert local.get("/status").json()["board_camera"] == "on"

    now["t"] = 1_009.9
    assert local.get("/status").json()["board_camera"] == "on"
    now["t"] = 1_010.0
    assert local.get("/status").json()["board_camera"] == "off"

    v6 = TestClient(app, client=("::1", 50000))
    now["t"] = 2_000.0
    assert v6.post("/local/board-camera", json={"on": False}).status_code == 204
    assert v6.get("/status").json()["board_camera"] == "off"


def test_board_camera_push_rejects_a_body_that_is_not_on(tmp_path):
    app = create_app(str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1")
    local = TestClient(app, client=("127.0.0.1", 50000))
    assert local.post("/local/board-camera", content=b"on").status_code == 422
    assert local.post("/local/board-camera", json={"on": "yes"}).status_code == 422
    assert local.post("/local/board-camera", json={"on": True, "extra": 1}).status_code == 422
    assert local.get("/status").json()["board_camera"] == "off"
