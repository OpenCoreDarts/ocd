# trainer/tests/test_status_envelope_golden.py
"""Golden /status envelope. `plugins` is the one allowed addition vs the 0.9.82 wire.
`geom_shadow` (0.9.105, DT_GEOM_SHADOW counters) is IN the fixture: the key is
always present; since 0.9.108 the flag defaults ON (rung L2), so the fixture carries enabled:true with
every counter at zero — the shape a fresh rig reports before its first throw.
`geom_arb` (the field A/B, DT_GEOM_ARBITRATE) is IN the fixture too, always present,
default OFF: enabled:false, no arm, every counter zero; `vision` (the game's image reading) is
null before the first game.

`leg_starter` (who threw first in the current leg) is IN the fixture, always
present: null outside a legged match.
`chalk` (the x01 chalkboard, trainer/stats/chalk.py) is IN the fixture, always present: null
with no x01 game on the board.
`plan_kind` ('checkout' | 'setup' | null) is IN the fixture, always present: null with no plan.
`wire_refiner` (the second look at the field, DT_WIRE_REFINER) is IN the fixture, always
present: shadow by default, no model loaded and every counter zero before the first dart.
`step3` (TipNet v2 step 3, DT_STEP3, live by default) is IN the fixture, always present: live by
default, no model loaded and every counter zero before the first dart.
`pull_owed` (a reverted visit confirmed on a board that does not read empty, online revert pull) is IN the fixture, always present: false.
`central_unconnected` (a failed dataset sign-up, 0.11.47) is IN the fixture, always
present: "" on a board that is connected or has no dataset address.
`clock_synced` (the board clock) is IN the fixture, always present: true on a
board whose clock is synced.
`multi_dart_hint` (two darts in one detection of this visit) is IN the fixture, always
present: false with no flagged dart held.
`calibration.camera_fit` (the moved-camera check, 0.11.45; severe keys later) is IN the fixture, always present: enabled,
no calibration, nothing judged yet, nothing moved.
`calibration.agreement` (the cross-camera drift monitor, on by default from 0.11.82) is IN the fixture:
enabled, no throw observed yet, nothing flagged. It was null while the monitor was opt-in.
`camera_state` / `camera_idle_s` / `camera_sleep_in_s` (camera standby, 0.11.74) are IN the fixture,
always present: "on", the idle seconds, and null while the standby timer is off (the default).
`dispute_unanswered` (the dispute probe fired with no settle answering) is
IN the fixture, always present: false with no dispute.
`scoring_devices` / `board_camera` (Pi board camera) are IN the fixture, always
present: the shipped camera paths, and `off` until a fresh loopback push says on.
`saved` (the darts of this visit on a board without the visit review) is IN the fixture,
always present: empty with the review on, and before the first dart.
`pause_detection` / `detection_pause` (pause detection, trainer/pipeline/pause.py) are IN
the fixture, always present: true (the board has the route), and null while detection runs.
`board_wake` (the board announces its pictures, so a light may rest between games) is IN the
fixture, always present: true.
`camera_ids` (the cameras this board scores with) is IN the fixture, always present: 0, 1, 2 on a
board that names no others.

Core tests run without the dart-room plugin. 0.9.82 had that integration on by
DEFAULT_HUB_URL; without the plugin the envelope keeps the same keys and the
alias `integrations.dart_room` is False. Plugin-on parity lives with the online plugin.
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from trainer import plugins as plugins_mod

FIX = Path(__file__).resolve().parent / "fixtures" / "status_0982.json"

# Values that jitter across captures / machines. `plugins` is NOT stripped here —
# the parity test pops it as the one allowed addition.
_DROP = frozenset({
    "rev", "version", "fps", "temps", "free_gb", "last_client_contact_age_s", "camera_idle_s",
})


def _stable(d):
    if isinstance(d, dict):
        return {
            k: _stable(v) for k, v in d.items()
            if k not in _DROP and not str(k).startswith("uptime")
        }
    if isinstance(d, list):
        return [_stable(x) for x in d]
    return d


@pytest.fixture
def client_without_plugin(mk_client, monkeypatch):
    monkeypatch.delenv("DT_PLUGINS", raising=False)
    monkeypatch.delenv("DT_HUB_URL", raising=False)
    monkeypatch.setattr(plugins_mod, "_entry_points", lambda: [])
    return mk_client()


@pytest.fixture
def client_with_named_plugin(mk_client, monkeypatch):
    """A plugin named dart_room (the /status alias key) without the real adapter."""
    mod: Any = types.ModuleType("fake_on_plugin")
    mod.register = lambda a, c, p: None
    monkeypatch.setitem(sys.modules, "fake_on_plugin", mod)
    monkeypatch.setenv("DT_PLUGINS", "dart_room=fake_on_plugin:register")
    monkeypatch.setattr(plugins_mod, "_entry_points", lambda: [])
    return mk_client()


def test_status_envelope_parity(client_without_plugin):
    got = _stable(client_without_plugin.get("/status").json())
    want = _stable(json.loads(FIX.read_text()))
    got.pop("plugins")                     # the ONE allowed addition
    want["integrations"] = {"dart_room": False}
    want["board_channel"] = {"enabled": False, "connected": False}
    assert got == want


def test_plugins_key_absent_plugin(client_without_plugin):
    j = client_without_plugin.get("/status").json()
    assert j["plugins"] == {} and j["integrations"] == {"dart_room": False}
    assert j["online"] == {"bound": False}
    assert j["board_pair"] == {"paired": False, "status": None}
    assert j["board_channel"] == {"enabled": False, "connected": False}


def test_plugins_dart_room_true_when_registered(client_with_named_plugin):
    j = client_with_named_plugin.get("/status").json()
    assert j["plugins"] == {"dart_room": True}
    assert j["integrations"]["dart_room"] is True


def test_plugins_dart_room_false_when_self_disabled(mk_client, monkeypatch):
    mod: Any = types.ModuleType("fake_off_plugin")
    mod.register = lambda a, c, p: False
    monkeypatch.setitem(sys.modules, "fake_off_plugin", mod)
    monkeypatch.setenv("DT_PLUGINS", "dart_room=fake_off_plugin:register")
    monkeypatch.setattr(plugins_mod, "_entry_points", lambda: [])
    j = mk_client().get("/status").json()
    assert j["plugins"] == {"dart_room": False}
    assert j["integrations"]["dart_room"] is False
    assert j["online"] == {"bound": False}
