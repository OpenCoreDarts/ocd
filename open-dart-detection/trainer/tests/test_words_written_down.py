"""I wrote them down deletes the words only for the screen that was shown them.

On a PIN board it also needs the same admin approval as showing the words. On a board with
no PIN, the display token alone is not enough: show hands this screen a secret, and done
deletes only when that secret comes back.
"""
import os

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

PIN = "2580"


def _app(out):
    return create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                      telemetry_start=False, rig_id="board-a")


def _open(tmp_path):
    c = TestClient(_app(tmp_path))
    assert c.post("/roster", json={"player": "Carla"}).status_code == 200
    return c


def _shown(c, headers=None):
    ask = c.post("/identity/backup", json={"player": "Carla"}, headers=headers or {})
    assert ask.status_code == 200, ask.text
    token = ask.json()["token"]
    show = c.post("/identity/backup/show", json={"token": token})
    assert show.status_code == 200, show.text
    return token, show.json()


def test_done_with_only_the_display_token_leaves_the_words(tmp_path):
    c = _open(tmp_path)
    words = identity.words_path(str(tmp_path), "Carla")
    token, shown = _shown(c)
    r = c.post("/identity/backup/done", json={"player": "Carla", "token": token})
    assert r.status_code == 403 and r.json()["code"] == "not_this_screen", r.text
    assert os.path.isfile(words)
    screen = shown.get("screen")
    assert isinstance(screen, str) and len(screen) >= 16
    assert screen not in _elog(c)
    ok = c.post("/identity/backup/done", json={"player": "Carla", "token": token, "screen": screen})
    assert ok.status_code == 200 and ok.json()["backed_up"] is True, ok.text
    assert not os.path.exists(words)


def test_done_on_a_pin_board_needs_an_admin(tmp_path):
    c = _open(tmp_path)
    owner = _npub_of(tmp_path, "Carla")
    # roster mints the words; claiming makes Carla the owner so her first PIN can be set
    assert c.post("/api/admin/v1/claim", json={"npub": owner}).status_code == 200
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": PIN}).status_code == 200
    h = {"X-OCD-Admin": c.post("/api/admin/v1/unlock", json={"npub": owner, "pin": PIN}).json()["token"]}
    words = identity.words_path(str(tmp_path), "Carla")
    token, shown = _shown(c, h)
    r = c.post("/identity/backup/done", json={"player": "Carla", "token": token, "screen": shown.get("screen")})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin", r.text
    assert r.json()["action"] == "identity_backup"
    assert os.path.isfile(words)
    ok = c.post("/identity/backup/done",
                json={"player": "Carla", "token": token, "screen": shown.get("screen")}, headers=h)
    assert ok.status_code == 200 and ok.json()["backed_up"] is True, ok.text
    assert not os.path.exists(words)


def _elog(c):
    try:
        return open(c.app.state.ctx.elog_path).read()
    except OSError:
        return ""
