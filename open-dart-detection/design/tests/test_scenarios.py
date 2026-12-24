"""Every design-harness scenario must bring /status up in a known shape (no 500)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from design.design_server import build_app
from design.scenarios import SCENARIOS, apply_scenario


EXPECTED = (
    "start",
    "x01-solo-mid",
    "x01-solo-checkout",
    "match501-2p",
    "match501-legwon",
    "match501-chalk",
    "x01-solo-long",
    "x01-3p",
    "beat-score-3p",
    "scram-2p",
    "scram-all20",
    "scram-2v2",
    "cricket-2p",
    "cricket-cutthroat",
    "clock-pressure",
    "atw-race",
    "held-review",
    "status-longest",
    "game-over",
    "online-bound",
    "online-your-turn",
    "online-their-turn",
    "online-their-check",
    "online-their-bust",
    "online-my-bust",
    "online-legs",
    "online-leg-won-review",
    "online-after-confirm",
    "online-resumed-full",
    "online-opp-offline",
    "no-model",
    "finishing50",
    "finishing50-rest",
    "finishing50-noout",
    "finishing50-settled",
    "finishing50-2p",
    "match501-sheet",
    "match501-sheet-finish",
    "x01-solo-sheet",
    "x01-3p-sheet",
    "online-sheet",
)


@pytest.fixture
def client(tmp_path):
    return TestClient(build_app(str(tmp_path)))


def _players(status: dict) -> list:
    state = status.get("state") or {}
    return list(state.get("players") or [])


def test_scenario_catalog_is_the_v1_list():
    assert tuple(SCENARIOS) == EXPECTED


@pytest.mark.parametrize("name", EXPECTED)
def test_each_scenario_paints_a_healthy_status(client, name):
    status = apply_scenario(client, name)
    assert status is not None
    assert "mode" in status
    cal = status.get("calibration") or {}
    assert cal.get("id"), "seeded calibration must be visible (red-banner gate)"
    assert cal.get("orientation_confirmed") is True

    if name == "start":
        assert status["mode"] is None
        assert status.get("state") is None
        assert status.get("is_over") is False
        return

    assert status["mode"], name
    assert client.get("/status").status_code == 200

    if name == "x01-solo-mid":
        assert status["mode"] == "x01"
        assert status["state"]["score"] < 501
        assert status["is_over"] is False
    elif name == "x01-solo-checkout":
        assert status["mode"] == "x01"
        score = status["state"]["score"]
        assert 0 < score <= 170
        assert status["is_over"] is False
    elif name == "match501-2p":
        assert status["mode"] == "match501"
        assert len(_players(status)) == 2
        assert status["is_over"] is False
    elif name == "match501-legwon":
        assert status["mode"] == "match501"
        assert status["state"]["legs"][0] >= 1 or status["state"]["legs"][1] >= 1
    elif name == "match501-sheet":
        s = status["state"]
        assert s["remaining"] == [205, 208] and s["current"] == 0, s
        assert [c["n"] for c in status["chalk"]["cols"]] == [6, 6], status["chalk"]
        assert not status.get("plan"), "both above 170: no checkout route yet"
    elif name == "match501-sheet-finish":
        s = status["state"]
        assert s["remaining"] == [120, 182] and s["current"] == 0, s
        assert status.get("plan"), "Alice on 120 must show the checkout route"
    elif name == "x01-solo-sheet":
        assert status["state"]["score"] == 205 and len(status["chalk"]["cols"]) == 1, status
    elif name == "x01-3p-sheet":
        cols = status["chalk"]["cols"]
        assert len(cols) == 3 and [c["n"] for c in cols] == [5, 5, 5], cols
    elif name == "x01-3p":
        assert status["mode"] == "x01"
        assert len(_players(status)) == 3
    elif name == "cricket-2p":
        assert status["mode"] == "cricket"
        assert status["state"].get("variant") == "score"
        assert len(_players(status)) == 2
    elif name == "cricket-cutthroat":
        assert status["mode"] == "cricket"
        assert status["state"].get("variant") == "cutthroat"
        assert len(_players(status)) == 3
    elif name == "atw-race":
        assert status["mode"] == "around_the_clock"
    elif name == "held-review":
        assert status["held"], "batch chrome needs uncommitted darts"
    elif name == "status-longest":
        assert status["held"] and status["disputed"] is True and status["anchor_suspect"] is True
    elif name == "game-over":
        assert status["is_over"] is True
    elif name == "online-bound":
        online = status.get("online") or {}
        assert online.get("bound") is True
        # paint-fidelity only — /game/new must not 409
        assert client.app.state.ctx.match_port.live() is False
    elif name == "online-sheet":
        s, online = status["state"], status.get("online") or {}
        assert online.get("bound") is True and online.get("is_my_turn") is False, online
        assert s["current"] == 1, s                       # the OTHER board is to throw
        assert [c["n"] for c in status["chalk"]["cols"]] == [7, 6], status["chalk"]
    elif name.startswith("online-"):
        online = status.get("online") or {}
        assert online.get("bound") is True and online.get("slot") == 0, online
        s = status["state"]
        if name == "online-your-turn":
            assert online["is_my_turn"] is True and status["held"], status
        elif name == "online-their-check":
            assert s["display_current"] == 1 and s["current"] == 0, s
            assert len(online["open_visit"]["darts"]) == 3
        elif name == "online-their-bust":
            assert s["remaining"] == [118, 121], s
            assert online["open_visit"]["busted"] is True
        elif name == "online-my-bust":
            assert status.get("preview_busted") is True, status
            assert s["remaining"] == [118, 106], s
        elif name == "online-legs":
            assert s["legs"] == [1, 0] and s["current"] == 1, s
        elif name == "online-leg-won-review":
            assert status["preview_state"]["legs"] == [1, 0] and s["legs"] == [0, 0], status
        elif name == "online-after-confirm":
            assert not status["held"] and s["display_current"] == 0 and s["current"] == 1, s
        elif name == "online-resumed-full":
            assert status["throw_in_visit"] == 1 and len(status["held"]) == 2, status
        elif name == "online-opp-offline":
            assert online["opponent_board"]["online"] is False
    elif name == "no-model":
        # The fresh-install regime: "no detection model yet" banner, no Detect button.
        assert status["has_model"] is False
        assert status["mode"] == "x01"
    elif name == "finishing50":
        assert status["mode"] == "finishing50"
        assert status["state"]["score"] == 50
        assert (status.get("scoreboard") or {}).get("value") == 50
        # 0.11.36 (3e75bc95): counts down like 501, the round's target under the number
        assert (status.get("scoreboard") or {}).get("info") == "out 50"
    elif name == "finishing50-rest":
        assert status["mode"] == "finishing50"
        assert status.get("held"), "S18 must sit in the board so remaining is 32"
        sb = status.get("preview_scoreboard") or {}
        assert sb.get("value") == 32, sb
        assert sb.get("info") == "out 50", sb
    elif name == "finishing50-noout":
        sb = status.get("preview_scoreboard") or {}
        assert sb.get("value") == 31 and sb.get("empty_note") == "no out", sb
    elif name == "finishing50-settled":
        sb = status.get("preview_scoreboard") or {}
        # the big number is what was left, the next under it
        assert sb.get("value") == 10 and sb.get("info") == "next 49", sb
    elif name == "finishing50-2p":
        s = status["state"]
        assert s["darts"] == [3, 0] and s["round"] == 1 and s["current"] == 1, s

    # Real boards converge to the model regime within ~15 min of first boot, so it is
    # the harness DEFAULT — every scenario except no-model paints the Detect button.
    if name != "no-model":
        assert status["has_model"] is True, (
            "%s lost the model regime — reset() must restore StubModelSource" % name)


def test_no_model_does_not_strand_the_harness_in_manual(client):
    """Switching back out of no-model must restore the model regime."""
    assert apply_scenario(client, "no-model")["has_model"] is False
    assert apply_scenario(client, "x01-solo-mid")["has_model"] is True


def test_detect_places_a_dart_in_the_model_regime(client):
    """The Detect button must DO something in the harness, not just paint: the stub
    proposes a real board-mm contact, so design iteration can exercise the flow."""
    apply_scenario(client, "x01-solo-mid")
    r = client.post("/detect")
    assert r.status_code == 200, r.text
    assert r.json().get("committed") is False          # batch review: held, not committed
    held = client.get("/status").json()["held"]
    assert held, "the stub proposed nothing — Detect painted but did nothing"


def test_switcher_routes_exist(client):
    page = client.get("/__design")
    assert page.status_code == 200
    assert "text/html" in page.headers.get("content-type", "")
    for name in EXPECTED:
        assert name in page.text

    bad = client.post("/__design/scenario/not-a-scenario")
    assert bad.status_code == 404

    r = client.post("/__design/scenario/start")
    assert r.status_code == 200
    assert r.json()["mode"] is None


def test_reset_lets_scenarios_follow_each_other(client):
    apply_scenario(client, "game-over")
    status = apply_scenario(client, "start")
    assert status["mode"] is None
    status = apply_scenario(client, "x01-3p")
    assert status["mode"] == "x01"
    assert len(_players(status)) == 3
