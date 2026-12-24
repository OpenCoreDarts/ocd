"""The live controls land darts while a visits sheet is open."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from design.design_server import build_app
from design.scenarios import FakeOnlineBridge, apply_scenario
from typing import cast


@pytest.fixture
def client(tmp_path):
    return TestClient(build_app(str(tmp_path)))


def test_the_switcher_posts_json_the_way_the_page_does(client):
    refused = client.post("/__design/scenario/start", headers={"Content-Type": "text/plain"})
    assert refused.status_code == 415
    r = client.post("/__design/scenario/start", headers={"Content-Type": "application/json"})
    assert r.status_code == 200, r.text
    live = client.post("/__design/add-visit", params={"seat": 0, "darts": "S5,S1,S1"},
                       headers={"Content-Type": "application/json"})
    assert live.status_code in (200, 409)


def test_add_visit_lands_for_the_seat_that_is_up(client):
    apply_scenario(client, "match501-sheet")             # Alice (seat 0) up on 205
    r = client.post("/__design/add-visit", params={"seat": 0, "darts": "T20,S20,S5"})
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["state"]["remaining"] == [120, 208] and s["state"]["current"] == 1, s["state"]
    assert [c["n"] for c in s["chalk"]["cols"]] == [7, 6]   # pulled: the row is on the chalk


def test_a_seat_that_is_not_up_gets_a_409_naming_who_is(client):
    apply_scenario(client, "match501-sheet")
    r = client.post("/__design/add-visit", params={"seat": 1})
    assert r.status_code == 409 and "Alice" in r.text, r.text
    assert client.get("/status").json()["state"]["remaining"] == [205, 208]   # nothing thrown


def test_add_dart_holds_one_dart_and_crosses_into_a_finish(client):
    apply_scenario(client, "match501-sheet")
    r = client.post("/__design/add-dart", params={"seat": 0, "darts": "T20"})
    assert r.status_code == 200, r.text
    s = r.json()
    assert len(s["held"]) == 1 and s["preview_state"]["remaining"][0] == 145, s
    assert s.get("plan"), "145 left after the held dart: the route must show"


def test_a_full_unpulled_visit_is_pulled_before_the_next_seat_throws(client):
    apply_scenario(client, "match501-2p")                # Alice's visit in the board, not pulled
    r = client.post("/__design/add-visit", params={"seat": 1})
    assert r.status_code == 200, r.text
    assert r.json()["state"]["remaining"] == [321, 494]


def test_online_other_board_dart_moves_the_replica_like_the_bridge_poll(client):
    """The bridge re-installs the replica from the journal (replay_match applies every
    throw_committed row), so ONE standing dart of the other board already moves the local game."""
    apply_scenario(client, "online-sheet")               # Owen (seat 1, the other board) up
    before = client.get("/status").json()
    s = client.post("/__design/add-dart", params={"seat": 1, "darts": "S20"}).json()
    assert s["rev"] > before["rev"], "the tab refetches only on a rev bump"
    assert not s["held"] and len(s["online"]["open_visit"]["darts"]) == 1, s["online"]
    assert s["state"]["remaining"][1] == 188, s["state"]  # 208 - S20, the replica moved
    assert s["state"]["darts"] != before["state"]["darts"]
    s = client.post("/__design/add-dart", params={"seat": 1, "darts": "S5"}).json()
    assert s["state"]["remaining"][1] == 183
    # the visit lands with the pull: the standing darts lead it, the chalk gets the row
    s = client.post("/__design/add-visit", params={"seat": 1, "darts": "S1"}).json()
    assert s["state"]["remaining"][1] == 182 and s["state"]["current"] == 0, s["state"]
    assert s["chalk"]["cols"][1]["rows"][-1][:2] == [26, 182], s["chalk"]
    assert "open_visit" not in s["online"] and s["online"]["is_my_turn"] is True, s["online"]


def test_three_player_race_lands_seat_by_seat(client):
    apply_scenario(client, "x01-3p-sheet")               # Alice (seat 0) up
    assert client.post("/__design/add-visit", params={"seat": 0}).status_code == 200
    r = client.post("/__design/add-visit", params={"seat": 2})
    assert r.status_code == 409 and "Owen" in r.text, r.text
    s = client.post("/__design/add-visit", params={"seat": 1}).json()
    assert [c["n"] for c in s["chalk"]["cols"]] == [6, 6, 5], s["chalk"]


def test_fake_bridge_envelope_matches_the_online_paint_test():
    """Keep FakeOnlineBridge in sync with tests/ui/test_online_match_paint.py:_BOUND."""
    from trainer.tests.ui.test_online_match_paint import _BOUND
    bound = cast(dict, _BOUND["online"])
    fake = FakeOnlineBridge({"name": bound["name"]}).public_status()
    assert set(fake) == set(bound), set(fake) ^ set(bound)
    assert {k: fake[k] for k in bound} == bound
