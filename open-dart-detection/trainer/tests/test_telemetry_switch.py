"""DT_TELEMETRY turns the heartbeat and the decision-log upload off.

Unset, they run only when a central URL is configured, as they do today. The module comment
has to match the cursor: a failed post is retried, it is not dropped.
"""
from pathlib import Path

from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.tests.test_telemetry import Sub, _frames, _seed_cal


def _client(tmp_path, monkeypatch, flag):
    if flag is None:
        monkeypatch.delenv("DT_TELEMETRY", raising=False)
    else:
        monkeypatch.setenv("DT_TELEMETRY", flag)
    sub = Sub()
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub,
                     rig_id="friend-1", calibrate_out_root=cal, telemetry_start=False)
    return TestClient(app), sub


def test_dt_telemetry_zero_uploads_nothing(tmp_path, monkeypatch):
    c, sub = _client(tmp_path, monkeypatch, "0")
    t = c.app.state.ctx.telemetry
    assert t is not None
    assert c.get("/telemetry/health").status_code == 200
    c.app.state.ctx.elog("poll_throw", player="Ada")
    assert t.beat() is False
    assert t.ship_events() == 0
    assert sub.health == [] and sub.events == []


def test_telemetry_stays_on_when_the_flag_is_unset_and_a_central_is_set(tmp_path, monkeypatch):
    c, sub = _client(tmp_path, monkeypatch, None)
    t = c.app.state.ctx.telemetry
    assert t is not None
    c.app.state.ctx.elog("poll_throw", player="Ada")
    assert t.beat() is True
    assert sub.health
    assert t.ship_events() > 0
    assert sub.events and sub.events[0]["events"][0]["player"] == "Ada"


def test_the_telemetry_comment_matches_the_cursor_replay():
    import trainer.telemetry as telemetry
    src = Path(telemetry.__file__).read_text(encoding="utf-8")
    doc = telemetry.__doc__ or ""
    assert "DROPPED on failure" not in doc
    assert "life story" not in doc
    assert "replay" in doc.lower()
    assert "recent end is the useful end" not in src


def test_readme_and_install_say_what_a_central_url_sends():
    root = Path(__file__).resolve().parents[2]
    readme = (root / "README.md").read_text(encoding="utf-8")
    install = (root / "INSTALL.md").read_text(encoding="utf-8")
    for name, text in (("README", readme), ("INSTALL", install)):
        assert "DT_TELEMETRY" in text, name
        assert "DT_TELEMETRY=0" in text, name
        low = text.lower()
        assert "heartbeat" in low, name
        assert "temperature" in low, name
        assert "names only players who said yes" in " ".join(low.split()), name
        assert "its calibration" in low, name
    settings = (root / "packaging" / "ocd-core" / "env.default").read_text(encoding="utf-8")
    assert "calibration" in settings[settings.index("#DT_TELEMETRY=0") - 500:settings.index("#DT_TELEMETRY=0")]
    assert 'shows "A/B"' in readme or "shows “A/B”" in readme


def test_telemetry_health_requires_admin_pin_on_pin_board(tmp_path, monkeypatch):
    from trainer import identity
    if not identity.AVAILABLE:
        return
    c, _sub = _client(tmp_path, monkeypatch, "0")
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = c.get("/api/admin/v1/state").json()["owner"]["npub"]
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": "2580"}).status_code == 200

    blocked = c.get("/telemetry/health")
    assert blocked.status_code == 409 and blocked.json()["code"] == "admin_pin"
    assert blocked.json()["action"] == "telemetry_health"

    hosted = c.get("/telemetry/health", headers={"x-dt-source": "hosted"})
    assert hosted.status_code == 403 and hosted.json()["code"] == "at_board"

    tok = c.post("/api/admin/v1/unlock", json={"npub": owner, "pin": "2580"}).json()["token"]
    ok = c.get("/telemetry/health", headers={"X-OCD-Admin": tok})
    assert ok.status_code == 200 and ok.json()["rig_id"] == "friend-1"
