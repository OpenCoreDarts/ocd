"""What a PIN leaves open, and what it closes.

Every POST, PUT, PATCH and DELETE of the real app sits in exactly one table.
A new route fails this test until it is classified. A gated route answers
409 admin_pin on a PIN board without a token, or is listed as reaching the
gate only after a check a plain request cannot pass. An open group needs its
phrase in SECURITY.md, so the document cannot drift from the code.
"""
import inspect
import re

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

A = "/api/admin/v1"
PIN = "2580"
_MUTATING = {"POST", "PUT", "PATCH", "DELETE"}

# Routes that ask for an admin's PIN on a PIN board.
GATED = {
    ("POST", "/backup"),
    ("POST", "/backup/export"),          # only when keys is true; the proof sends that
    ("POST", "/backup/import"),
    ("POST", "/calibrate"),
    ("POST", "/calibrate/drift"),
    ("POST", "/calibrate/verify"),
    ("POST", "/calibrate/orientation"),
    ("POST", "/calibrate/orientation/autodetect"),
    ("POST", "/caller/settings"),        # only when pi_user is present
    ("POST", "/feedback"),
    ("POST", "/feedback/mic/start"),
    ("POST", "/feedback/mic/stop"),
    ("POST", "/feedback/mic/discard"),
    ("POST", "/feedback/{ref}/note"),
    ("POST", "/guest/household/approve"),
    ("POST", "/guest/end"),              # only a household pass
    ("POST", "/settings/replace-key"),
    ("POST", "/settings/groups"),
    ("POST", "/settings/groups/remove"),
    ("POST", "/settings/photos"),
    ("POST", "/identity/backup"),
    ("POST", "/identity/backup/done"),
    ("POST", "/identity/new"),
    ("POST", "/identity/approve"),
    ("POST", "/identity/import"),
    ("POST", "/identity/scan"),
    ("POST", "/identity/scan-text"),
    ("POST", "/identity/forget"),
    ("POST", "/identity/free"),
    ("POST", "/identity/rename"),
    ("POST", "/identity/archive/export"),  # only with a passphrase
    ("POST", "/identity/archive/import"),
    ("POST", "/identity/archive/key"),
    ("POST", "/models/select"),
    ("POST", A + "/pin"),                # once the board already has a PIN
    ("POST", A + "/pin/reset"),
    ("POST", A + "/admins/add"),
    ("POST", A + "/admins/remove"),
    ("POST", A + "/owner"),
    ("POST", A + "/protection/off"),
    ("POST", A + "/lock_on_play"),
    ("POST", A + "/claim"),
    ("POST", A + "/copy"),
    ("POST", A + "/copy/from"),
    ("POST", A + "/copy/apply"),
    ("POST", A + "/power-check"),
    ("POST", A + "/power-pin"),
    ("POST", "/api/control/v1/unlink"),  # without the controller token
}

# A plain request cannot reach the gate: another check answers first.
# The handler source must still name the gate.
STATIC = {
    ("POST", "/guest/household/approve"),  # host key of the screen that opened the slot
    ("POST", "/guest/end"),                # household pass looked up first
    ("POST", "/identity/free"),            # the name must already be closed
    ("POST", "/identity/scan"),            # the photo is decoded before the import gate
    ("POST", A + "/power-check"),          # loopback only
    ("POST", A + "/power-pin"),            # loopback only
}

# What a PIN leaves open, grouped. Each group has a phrase SECURITY.md must contain.
OPEN = {
    ("POST", "/detect"): "playing",
    ("POST", "/game/new"): "playing",
    ("POST", "/game/skip"): "playing",
    ("POST", "/game/skip/undo"): "playing",
    ("POST", "/game/sit-out"): "playing",
    ("POST", "/game/join"): "playing",
    ("POST", "/game/settle"): "playing",
    ("POST", "/game/resume"): "playing",
    ("POST", "/game/abandon"): "playing",
    ("POST", "/visit/new"): "playing",
    ("POST", "/visit/resume"): "playing",
    ("POST", "/visit/commit"): "playing",
    ("POST", "/throw"): "playing",
    ("POST", "/correct"): "playing",
    ("POST", "/undo"): "playing",
    ("POST", "/review/correct"): "playing",
    ("POST", "/review/remove"): "playing",
    ("POST", "/review/bounce"): "playing",
    ("POST", "/review/missed"): "playing",
    ("POST", "/review/add"): "playing",
    ("POST", "/review/clear"): "playing",
    ("POST", "/tournament/new"): "playing",
    ("POST", "/tournament/preview"): "playing",
    ("POST", "/tournament/{tid}/entrant"): "playing",
    ("POST", "/tournament/{tid}/draw"): "playing",
    ("POST", "/tournament/{tid}/playoffs"): "playing",
    ("POST", "/tournament/{tid}/playoffs/preview"): "playing",
    ("POST", "/tournament/{tid}/finals"): "playing",
    ("POST", "/tournament/{tid}/finals/preview"): "playing",
    ("POST", "/tournament/{tid}/match/start"): "playing",
    ("POST", "/tournament/{tid}/match/void"): "playing",
    ("POST", "/tournament/{tid}/cancel"): "playing",
    ("POST", "/tournament/{tid}/retire"): "playing",
    ("POST", "/tournament/{tid}/away"): "playing",
    ("POST", "/tournament/{tid}/match/resume"): "playing",
    ("POST", "/detection/pause"): "playing",
    ("POST", "/detection/resume"): "playing",
    ("POST", "/perf/client"): "playing",
    ("POST", "/perf/reset"): "playing",
    ("POST", "/client/resume"): "playing",
    ("POST", "/client/shown"): "playing",
    ("POST", "/roster"): "a player's own things",
    ("POST", "/roster/remove"): "a player's own things",
    ("POST", "/roster/color"): "a player's own things",
    ("POST", "/roster/checkout"): "a player's own things",
    ("POST", "/roster/correction"): "a player's own things",
    ("POST", "/roster/global"): "a player's own things",
    ("POST", "/roster/stats"): "a player's own things",
    ("POST", "/roster/sharing"): "a player's own things",
    ("POST", "/roster/groups"): "a player's own things",
    ("POST", "/roster/groups/remove"): "a player's own things",
    ("POST", "/caller/callouts"): "a player's own things",
    ("POST", "/caller/callouts/remove"): "a player's own things",
    ("POST", "/caller/callouts/recorder"): "a player's own things",
    ("POST", "/caller/callouts/take"): "a player's own things",
    ("POST", "/identity/restore"): "a player's own things",
    ("POST", "/api/guest/v1/accept"): "guest passes",
    ("POST", "/api/guest/v1/end"): "guest passes",
    ("POST", "/guest/open"): "guest passes",
    ("POST", "/guest/answer-scan"): "guest passes",
    ("POST", "/guest/answer-text"): "guest passes",
    ("POST", "/guest/confirm"): "guest passes",
    ("POST", "/guest/cancel"): "guest passes",
    ("POST", "/guest/rescan-dismiss"): "guest passes",
    ("POST", "/cameras/sleep"): "camera standby",
    ("POST", "/cameras/wake"): "camera standby",
    ("POST", "/api/control/v1/link"): "first controller link",
    ("POST", "/backup/nudge"): "one-time hints",
    ("POST", "/identity/nudge"): "one-time hints",
    ("POST", "/identity/backup/show"): "one-time hints",
    ("POST", A + "/dismiss"): "one-time hints",
    ("POST", A + "/unlock"): "one-time hints",
    ("POST", A + "/lock"): "one-time hints",
    ("POST", A + "/copy/{code}"): "one-time hints",
    ("POST", A + "/copy/begin"): "one-time hints",
    ("POST", "/caller/pi-status"): "camera standby",
    ("POST", "/local/board-camera"): "camera standby",
}

# Mixed routes sit in GATED. The open variant is still named in SECURITY.md.
MIXED_OPEN_PHRASE = {
    ("POST", "/backup/export"): "plain backup",
    ("POST", "/caller/settings"): "caller playback",
    ("POST", "/guest/end"): "guest passes",
    ("POST", "/identity/archive/export"): "a player's own things",
    ("POST", "/api/control/v1/unlink"): "first controller link",
}

GROUP_PHRASE = {
    "playing": "playing",
    "a player's own things": "a player's own things",
    "guest passes": "guest passes",
    "camera standby": "camera standby",
    "caller playback": "caller playback",
    "first controller link": "first controller link",
    "one-time hints": "one-time hints",
}

# Bodies that pass validation, and the gated variant of a mixed route.
BODIES = {
    ("POST", "/backup"): {"dir": "", "daily": False},
    ("POST", "/backup/export"): {"keys": True},
    ("POST", "/backup/import"): {"name": "trainer-backup-20000101-000000.tar"},
    ("POST", "/calibrate"): {},
    ("POST", "/calibrate/drift"): {},
    ("POST", "/calibrate/verify"): {},
    ("POST", "/calibrate/orientation"): {"cams": {"0": 0}},
    ("POST", "/calibrate/orientation/autodetect"): {},
    ("POST", "/caller/settings"): {"pi_user": "opendarts"},
    ("POST", "/feedback"): {"text": "the board missed a dart"},
    ("POST", "/feedback/mic/start"): {},
    ("POST", "/feedback/mic/stop"): {},
    ("POST", "/feedback/mic/discard"): {},
    ("POST", "/feedback/{ref}/note"): {"text": "note"},
    ("POST", "/settings/replace-key"): {},
    ("POST", "/settings/groups"): {"passphrase": "club night", "name": "Club"},
    ("POST", "/settings/groups/remove"): {"hash": "abc"},
    ("POST", "/settings/photos"): {"send_dart_photos": False},
    ("POST", "/identity/backup"): {"player": "kiddo"},
    ("POST", "/identity/backup/done"): {"player": "kiddo", "token": "x"},
    ("POST", "/identity/new"): {"player": "tester2"},
    ("POST", "/identity/approve"): {"pending_id": "none"},
    ("POST", "/identity/import"): {"player": "tester2", "words": "abandon " * 11 + "about"},
    ("POST", "/identity/scan"): {"player": "tester2"},
    ("POST", "/identity/scan-text"): {"player": "tester2", "text": "abandon " * 11 + "about"},
    ("POST", "/identity/forget"): {"player": "tester"},
    ("POST", "/identity/rename"): {"player": "tester", "new_name": "testerx"},
    ("POST", "/identity/archive/export"): {"player": "tester", "passphrase": "long-enough-phrase"},
    ("POST", "/identity/archive/key"): {"player": "tester"},
    ("POST", "/models/select"): {"mode": "stable"},
    ("POST", A + "/pin"): {"npub": "x", "pin": "2580"},
    ("POST", A + "/pin/reset"): {"npub": "x", "pin": "2580"},
    ("POST", A + "/admins/add"): {"npub": "x"},
    ("POST", A + "/admins/remove"): {"npub": "x"},
    ("POST", A + "/owner"): {"npub": "x"},
    ("POST", A + "/protection/off"): {},
    ("POST", A + "/lock_on_play"): {"on": True},
    ("POST", A + "/claim"): {"npub": "x"},
    ("POST", A + "/copy"): {},
    ("POST", A + "/copy/from"): {"address": "192.168.0.10:8788", "code": "ABCDEFGHJKMN"},
    ("POST", A + "/copy/apply"): {"preview_id": "x"},
    ("POST", "/api/control/v1/unlink"): {},
}


def _fill(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "x", path)


def _mutating(app):
    found = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in sorted(set(route.methods or ()) & _MUTATING):
            found.append((method, route.path))
    return found


def _handler_source(app, method, path) -> str:
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path == path and method in (route.methods or ()):
            return inspect.getsource(route.endpoint)
    return ""


@pytest.fixture
def board(tmp_path):
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                              submitter=_ClaimSub(), telemetry_start=False, rig_id="seat-n1"))
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = _npub_of(tmp_path, "tester")
    assert c.post(A + "/pin", json={"npub": owner, "pin": PIN}).status_code == 200
    # a board-made ID still keeps its 12 words, so the backup ask can reach the gate
    assert c.post("/roster", json={"player": "kiddo"}).status_code == 200
    return c, owner


def test_every_mutating_route_is_gated_or_open(board):
    c, _owner = board
    routes = set(_mutating(c.app))
    classified = set(GATED) | set(OPEN)
    missing = sorted(routes - classified)
    extra = sorted(classified - routes)
    both = sorted(set(GATED) & set(OPEN))
    assert not missing, missing
    assert not extra, extra
    assert not both, both


def test_every_gated_route_asks_for_the_pin_or_reaches_the_gate(board):
    c, owner = board
    # pin bodies need the real owner npub
    bodies = dict(BODIES)
    bodies[("POST", A + "/pin")] = {"npub": owner, "pin": "1470"}
    bodies[("POST", A + "/pin/reset")] = {"npub": owner, "pin": "1470"}
    bodies[("POST", A + "/admins/add")] = {"npub": owner}
    bodies[("POST", A + "/admins/remove")] = {"npub": owner}
    bodies[("POST", A + "/owner")] = {"npub": owner}
    static_proved = []
    for method, path in sorted(GATED):
        if (method, path) in STATIC:
            src = _handler_source(c.app, method, path)
            assert any(name in src for name in (
                "require_admin", "check_pin_any", "_admin_or_resident", "_import_secret",
            )), (path, src[:200])
            static_proved.append(path)
            continue
        url = _fill(path)
        if path == "/identity/archive/import":
            r = c.post(url, content=b"x", headers={
                "Content-Type": "application/octet-stream",
                "X-OCD-Player": "tester",
                "X-OCD-Passphrase": "long-enough-phrase",
            })
        else:
            r = c.request(method, url, json=bodies.get((method, path), {}))
        assert r.status_code == 409, (path, r.status_code, r.text[:240])
        body = r.json()
        code = body.get("code") if isinstance(body, dict) else None
        assert code == "admin_pin", (path, body)
    assert static_proved


def test_every_open_group_has_a_sentence_in_security_md():
    from pathlib import Path

    from trainer.tests._paths import exported_or_private

    here = Path(__file__).resolve()
    # The published tree keeps this file at the repository root.
    doc = exported_or_private(here.parents[2] / "SECURITY.md", here.parents[3] / "SECURITY.md")
    text = doc.read_text()
    missing = []
    for group in sorted(set(OPEN.values())):
        phrase = GROUP_PHRASE[group]
        if phrase not in text:
            missing.append(phrase)
    for phrase in sorted(set(MIXED_OPEN_PHRASE.values())):
        if phrase not in text:
            missing.append(phrase)
    assert "camera pictures" in text
    assert "GET /api/admin/v1/state" in text
    assert "changing routes" in text
    assert not missing, missing
