"""The board asks central for one player's match average and puts it on /profile."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from trainer.central_client import CentralClient, NullCentral, Submitter
from trainer.identity import AVAILABLE, central_key
from trainer.outbox import Outbox
from trainer.server import create_app
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not AVAILABLE, reason="crypto libraries not installed")

KEY = central_key("npub1ann")
OTHER = central_key("npub1bob")
ROW = {"avg_x100": 5235, "legs": 30, "min_legs": 10, "ranked": True,
       "player_key": KEY, "player": "Ann", "darts": 90, "points": 1570, "ts": None}


class _Resp:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http %s" % self.status_code)


_UNSET = object()


class _Client:
    """Records every ask. Caps are held; nothing waits on the network."""

    def __init__(self, *, caps=True, body=_UNSET, fail=None, profile=None):
        self.caps = caps
        self.body = body if body is not _UNSET else {
            "algo": "ppr30", "min_legs": 10,
            "ranked": [dict(ROW)], "provisional": [],
        }
        self.fail = fail
        self.profile = profile if profile is not None else {"xp": 3, "level": 1, "streak": 0}
        self.asked = []
        self.profile_asked = []

    def known_capability(self, name):
        if self.caps is None:
            return None
        return bool(self.caps) and name == "plane_a_v2"

    def has_capability(self, name):
        raise AssertionError("match average must not wait for caps")

    def get_profile(self, player, player_key=None):
        self.profile_asked.append({"player": player, "player_key": player_key})
        if self.fail == "profile":
            raise RuntimeError("profile down")
        return dict(self.profile)

    def get_match_average(self, player_key):
        self.asked.append(player_key)
        if self.fail == "timeout":
            raise TimeoutError("slow")
        if self.fail == 404:
            raise RuntimeError("missing")
        if self.fail == 500:
            raise RuntimeError("boom")
        return self.body


def _sub(tmp_path, client, *, key=KEY):
    s = Submitter(client, Outbox(str(tmp_path)), auto_flush=False)
    s.identity_of = lambda name: "npub1ann" if (name or "").strip().lower() == "ann" and key else ""
    if key and key != KEY:
        s.identity_of = lambda name: ""
    return s


def _app(tmp_path, sub):
    held = getattr(sub, "identity_of", None)
    client = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                   submitter=sub, telemetry_start=False))
    if held is not None:
        client.app.state.ctx.submitter.identity_of = held
    return client


def test_the_request_asks_ppr30_by_player_key_only(monkeypatch):
    seen = {}

    def get(url, params=None, headers=None, timeout=None):
        seen["url"] = url
        seen["params"] = dict(params or {})
        return _Resp(200, {"algo": "ppr30", "min_legs": 10, "ranked": [], "provisional": []})

    import httpx
    monkeypatch.setattr(httpx, "get", get)
    CentralClient("https://example.test/dataset", "tok").get_match_average(KEY)
    assert seen["url"] == "https://example.test/dataset/v1/match-3da"
    assert seen["params"] == {"algo": "ppr30", "player_key": KEY}


def test_no_request_without_a_key(tmp_path):
    client = _Client()
    s = Submitter(client, Outbox(str(tmp_path)), auto_flush=False)
    s.identity_of = lambda name: ""
    assert s.get_match_average("Ann") is None
    assert client.asked == []
    bare = Submitter(_Client(), Outbox(str(tmp_path / "bare")), auto_flush=False)
    assert bare.get_match_average("Ann") is None


def test_no_request_without_the_capability(tmp_path):
    client = _Client(caps=False)
    s = _sub(tmp_path, client)
    assert s.get_match_average("Ann") is None
    assert client.asked == []
    unknown = _Client(caps=None)
    s2 = _sub(tmp_path / "unk", unknown)
    assert s2.get_match_average("Ann") is None
    assert unknown.asked == []


def test_a_detached_board_asks_nothing(tmp_path):
    body = _app(tmp_path, NullCentral()).get("/profile", params={"player": "Ann"}).json()
    assert body == {"offline": True}


def test_a_404_a_500_a_timeout_and_a_malformed_body_give_no_field(tmp_path):
    for fail in (404, 500, "timeout"):
        client = _Client(fail=fail)
        s = _sub(tmp_path / str(fail), client)
        assert s.get_match_average("Ann") is None
    for body in (None, [], "nope", {"ranked": "x"}, {"min_legs": 10},
                 {"min_legs": 10, "ranked": [{"player_key": KEY}], "provisional": []}):
        client = _Client(body=body)
        s = _sub(tmp_path / ("m%s" % id(body)), client)
        assert s.get_match_average("Ann") is None


def test_a_row_of_another_key_is_not_used(tmp_path):
    other = dict(ROW, player_key=OTHER, avg_x100=9999)
    client = _Client(body={"algo": "ppr30", "min_legs": 10,
                           "ranked": [other], "provisional": []})
    s = _sub(tmp_path, client)
    assert s.get_match_average("Ann") is None


def test_ranked_is_taken_before_provisional(tmp_path):
    ranked = dict(ROW, avg_x100=5235, legs=30)
    provisional = dict(ROW, avg_x100=4100, legs=6)
    client = _Client(body={"algo": "ppr30", "min_legs": 10,
                           "ranked": [ranked], "provisional": [provisional]})
    s = _sub(tmp_path, client)
    got = s.get_match_average("Ann")
    assert got == {"avg_x100": 5235, "legs": 30, "min_legs": 10, "ranked": True}
    only = _Client(body={"algo": "ppr30", "min_legs": 10,
                         "ranked": [], "provisional": [provisional]})
    s2 = _sub(tmp_path / "prov", only)
    assert s2.get_match_average("Ann") == {
        "avg_x100": 4100, "legs": 6, "min_legs": 10, "ranked": False}


def test_profile_body_is_unchanged_when_there_is_no_value(tmp_path):
    client = _Client(body={"algo": "ppr30", "min_legs": 10, "ranked": [], "provisional": []})
    s = _sub(tmp_path, client)
    body = _app(tmp_path, s).get("/profile", params={"player": "Ann"}).json()
    assert body == {"xp": 3, "level": 1, "streak": 0}
    assert "match_average" not in body


def test_profile_carries_the_average_when_there_is_one(tmp_path):
    s = _sub(tmp_path, _Client())
    body = _app(tmp_path, s).get("/profile", params={"player": "Ann"}).json()
    assert body["xp"] == 3
    assert body["match_average"] == {
        "avg_x100": 5235, "legs": 30, "min_legs": 10, "ranked": True}


def test_a_failed_profile_asks_nothing_more(tmp_path):
    client = _Client(fail="profile")
    s = _sub(tmp_path, client)
    body = _app(tmp_path, s).get("/profile", params={"player": "Ann"}).json()
    assert body == {}
    assert client.asked == []
    assert client.profile_asked


def test_a_double_without_the_method_still_answers_profile(tmp_path):
    class _Old:
        configured = True

        def attach_stats(self, stats):
            return None

        def get_profile(self, player):
            return {"xp": 1, "level": 1, "streak": 0}

    body = _app(tmp_path, _Old()).get("/profile", params={"player": "Ann"}).json()
    assert body == {"xp": 1, "level": 1, "streak": 0}


def test_the_asked_key_is_the_one_profile_already_sends(tmp_path):
    client = _Client()
    s = _sub(tmp_path, client)
    s.get_match_average("Ann")
    assert client.asked == [central_key("npub1ann")]
