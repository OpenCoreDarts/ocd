"""Copy admins and settings from another board, typed.

The source is a second board in this process; the target (the browser's board) fetches from it."""
import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect

from trainer import identity
from trainer.server import create_app
from trainer.tests.test_identity_endpoints import _frames
from trainer.tests.ui.test_admin_pin import A, PIN
from trainer.tests.ui.test_admins_card import _settings
from trainer.tests.ui.test_guest_pane import _base, _http

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


@pytest.fixture
def source(tmp_path_factory):
    out = tmp_path_factory.mktemp("club-board")
    c = TestClient(create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", telemetry_start=False,
                              rig_id="club-1"))
    npub = c.post("/identity/new", json={"player": "cpowner"}).json()["npub"]
    c.post(A + "/pin", json={"npub": npub, "pin": PIN})
    h = {"X-OCD-Admin": c.post(A + "/unlock", json={"npub": npub, "pin": PIN}).json()["token"]}
    c.post(A + "/lock_on_play", json={"on": True}, headers=h)
    c.post("/settings/groups", json={"passphrase": "club night", "name": "Club"}, headers=h)
    return c, h


def test_a_copy_shows_what_will_change_before_it_applies(ui, source):
    from trainer.tests.conftest import LIVE_APPS
    src, h = source

    def fetch(url, body=None):
        import json
        payload = json.loads(body) if body else {}
        r = src.post("/" + url.split("://", 1)[1].split("/", 1)[1], json=payload)
        return r.status_code, r.content
    LIVE_APPS[_base(ui)].state.ctx.admin_copy_fetch = fetch
    code = src.post(A + "/copy", headers=h).json()
    _settings(ui)
    ui.locator("#admins-copy-from").click()
    # A LAN host:port, the only form copy/from fetches. The stub reads the path, not this host.
    ui.locator("#admins-copy-addr").fill("192.168.1.20:8788")
    raw = code["code"]
    ui.locator("#admins-copy-code").fill(raw[:4] + " " + raw[4:8] + " " + raw[8:].lower())
    ui.locator("#admins-copy-show").click()
    expect(ui.locator("#admins-copy-what")).to_have_text(
        "Owner: cpowner · Admins: cpowner · Lock on Play: on · Groups: Club · Model: stable")
    assert _http(_base(ui), A + "/state")["owner"] is None                                     # nothing yet
    ui.locator("#admins-copy-go").click()
    expect(ui.locator("#admins-msg")).to_have_text("Copied. This board has the same admins and settings now.")
    s = _http(_base(ui), A + "/state")
    assert s["owner"]["how"] == "copied" and s["protected"] is True and s["lock_on_play"] is True
    expect(ui.locator("#admins-owner")).to_have_text("Owner: cpowner")
    # the same PIN works here
    assert _http(_base(ui), A + "/unlock", {"npub": s["owner"]["npub"], "pin": PIN})["token"]
