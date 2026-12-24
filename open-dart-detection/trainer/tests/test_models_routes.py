"""Choosing this board's model from the board itself.

Before these routes existed the only way to field-test a candidate was to scp an .onnx onto the Pi
and set DT_MODEL_PIN so the rig would stop overwriting it. The failure modes pinned here are the
ones that would send us back to that: a pane that errors when central is down, and a lock that a
dropdown can undo.
"""
import pytest

from trainer import model_sync as ms


class FakeSub:
    """A submitter that can be reachable, unreachable, or configured-but-empty."""
    def __init__(self, models=None):
        self._models = models

    def list_models(self):
        return self._models

    def __getattr__(self, _):                       # telemetry/health calls the app makes
        return lambda *a, **k: None


ROWS = [
    {"version": "20260719.1619", "stable": True, "metrics": {"exact": 0.61},
     "provenance": {"channel_order": "rig_frame_v1", "geometry": "legacy"},
     "field": {"throws": 4082, "correction_rate": 0.31}},
    {"version": "20260724.swapuni-s7", "stable": False, "metrics": {"exact": 0.66},
     "provenance": {"channel_order": "rig_frame_v1", "geometry": "blueprint"},
     "field": {"throws": 0, "correction_rate": None}},
]


@pytest.fixture(autouse=True)
def _unlocked(monkeypatch):
    monkeypatch.delenv("DT_MODEL_PIN", raising=False)


def test_defaults_to_following_stable(mk_client):
    c = mk_client(submitter=FakeSub(ROWS))
    d = c.get("/models").json()
    assert d["mode"] == "stable" and d["locked"] is False
    assert [m["version"] for m in d["registry"]] == ["20260719.1619", "20260724.swapuni-s7"]
    assert d["registry_error"] == ""


def test_pinning_a_version_persists_and_shows_up_in_status(mk_client):
    c = mk_client(submitter=FakeSub(ROWS))
    r = c.post("/models/select", json={"mode": "manual", "version": "20260724.swapuni-s7"})
    assert r.status_code == 200
    assert r.json()["mode"] == "manual" and r.json()["version"] == "20260724.swapuni-s7"
    assert c.get("/models").json()["version"] == "20260724.swapuni-s7"
    assert c.get("/status").json()["model_mode"] == "manual"

    c.post("/models/select", json={"mode": "stable"})
    assert c.get("/status").json()["model_mode"] == "stable"


def test_an_unreachable_registry_is_a_NOTE_not_an_error(mk_client):
    """Offline-first: a rig with no internet still plays, still scores, and still says what model
    it is on. An error here would put a red banner on a board that is working fine."""
    c = mk_client(submitter=FakeSub(None))
    r = c.get("/models")
    assert r.status_code == 200
    d = r.json()
    assert d["registry"] is None and d["registry_error"]
    assert d["current"]["version"] == "unknown"      # local state still reported
    assert d["mode"] == "stable"


def test_empty_registry_is_distinguishable_from_an_unreachable_one(mk_client):
    """[] means "asked, nothing published"; null means "could not ask". Collapsing them renders an
    empty picker on a merely-offline rig, which reads as "your model is gone"."""
    assert mk_client(submitter=FakeSub([])).get("/models").json()["registry"] == []


def test_a_locked_rig_refuses_to_change_and_says_why(mk_client, monkeypatch):
    """DT_MODEL_PIN is the hard lock. A field A/B must not end because someone walked up
    to the board and changed a dropdown."""
    monkeypatch.setenv("DT_MODEL_PIN", "1")
    c = mk_client(submitter=FakeSub(ROWS))

    d = c.get("/models").json()
    assert d["locked"] is True and d["mode"] == "manual"

    r = c.post("/models/select", json={"mode": "stable"})
    assert r.status_code == 409 and "DT_MODEL_PIN" in r.json()["detail"]


def test_manual_without_a_version_is_rejected_rather_than_silently_ignored(mk_client):
    c = mk_client(submitter=FakeSub(ROWS))
    r = c.post("/models/select", json={"mode": "manual"})
    assert r.status_code == 400
    assert c.get("/models").json()["mode"] == "stable"


def test_selecting_wakes_the_poller_instead_of_waiting_out_the_interval(mk_app):
    app = mk_app(submitter=FakeSub(ROWS))
    ctx = app.state.ctx
    sync = ms.ModelSync("http://central", "t", "/tmp/none.onnx",
                        on_ready=lambda *a: None, make_source=lambda p: None,
                        interval_s=900, pref=ctx.model_pref)
    ctx.model_sync = sync
    from fastapi.testclient import TestClient
    TestClient(app).post("/models/select", json={"mode": "manual", "version": "v7"})
    assert sync._wake.is_set(), "the switch would look dead for up to 15 minutes"


def test_select_returns_the_registry_so_the_ui_does_not_blank_the_picker(mk_client):
    """A SUCCESSFUL select used to answer with registry=None. The UI merges the response over its
    state, so the picker went empty and the note read "registry unreachable — keeping what is
    installed" while the download was already running."""
    c = mk_client(submitter=FakeSub(ROWS))
    r = c.post("/models/select", json={"mode": "manual", "version": "20260724.swapuni-s7"})
    assert r.status_code == 200
    d = r.json()
    assert d["registry"] is not None, "select answered with no registry — the picker will blank"
    assert [m["version"] for m in d["registry"]] == [m["version"] for m in ROWS]
    assert d["registry_error"] == ""
    assert d["mode"] == "manual" and d["version"] == "20260724.swapuni-s7"


def test_select_still_succeeds_when_the_registry_is_unreachable(mk_client):
    """Offline-first: the pref must still be written when central is down — the selection is local
    state. It just reports the registry as unavailable."""
    c = mk_client(submitter=FakeSub(None))
    r = c.post("/models/select", json={"mode": "manual", "version": "some-version"})
    assert r.status_code == 200
    assert r.json()["registry"] is None and r.json()["registry_error"]
    assert c.get("/status").json()["model_mode"] == "manual"      # the pref was still written


def test_select_rejects_a_malformed_body_with_422(mk_client):
    """A non-string version used to raise AttributeError on .strip() — a 500, not a 422."""
    c = mk_client(submitter=FakeSub(ROWS))
    assert c.post("/models/select", json={"mode": "manual", "version": {"x": 1}}).status_code == 422


def test_select_refuses_a_version_that_is_not_a_registry_id(mk_client):
    """The version is stored and later placed in a URL and a cache filename."""
    c = mk_client()
    for version in ("../x", "a/b", "%2e%2e", "%2e%2e%2fetc", "a..b", "has space", ".hidden", "trail."):
        r = c.post("/models/select", json={"mode": "manual", "version": version})
        assert r.status_code == 400, version
        body = c.get("/models").json()
        assert body["mode"] == "stable" and body["version"] == "", version
    for version in ("pcp2-20261127-v2-s3", "pcp2-20261127-v2-loro4b4-s1",
                    "wr-20261125-s1", "20260724.swapuni-s7"):
        assert c.post("/models/select", json={"mode": "manual", "version": version}).status_code == 200


def test_select_accepts_a_null_version_while_following_stable(mk_client):
    c = mk_client(submitter=FakeSub(ROWS))
    assert c.post("/models/select", json={"mode": "stable", "version": None}).status_code == 200
