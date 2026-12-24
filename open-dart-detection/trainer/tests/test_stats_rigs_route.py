"""GET /stats/rigs on the board: central's /v1/stats/rigs for this board, from local stats.db.
Same query, same shape, with or without a central."""
import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.stats import detection, detection_local
from trainer.tests.test_bounce import _frames
from trainer.tests.test_removed_dart_record import _Walk


def _cl(tmp_path, **kw):
    kw.setdefault("capture_fn", _frames)
    return TestClient(create_app(str(tmp_path), ts_fn=lambda: "1", throw_source=_Walk(),
                                 batch_review=True, telemetry_start=False, rig_id="rig-7", **kw))


def _evening(cl):
    """Three detected darts: one kept, one moved to another field, one removed as a phantom;
    then one the player had to add."""
    assert cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 5}}).status_code == 200
    for _ in range(3):
        assert cl.post("/detect").status_code == 200
    assert cl.post("/review/correct", json={"idx": 1, "contact_mm": {"x": 60.0, "y": 60.0}}).status_code == 200
    assert cl.post("/review/remove", json={"idx": 2, "reason": "phantom"}).status_code == 200
    assert cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 70.0}}).status_code == 200
    assert cl.post("/visit/commit").status_code == 200
    assert cl.post("/visit/new").status_code == 200


def test_an_empty_board_answers_with_no_rigs(tmp_path):
    r = _cl(tmp_path).get("/stats/rigs")
    assert r.status_code == 200
    assert r.json() == {"rigs": [], "basis": detection_local.BASIS_LABEL, "source": "local",
                        "own_rig_id": "rig-7",
                        "correction_streak": {"state": "empty", "darts": None, "last_ts": None,
                                              "kind": None, "detail": None}}


def test_a_board_with_no_central_counts_its_own_detection(tmp_path):
    cl = _cl(tmp_path)
    assert cl.app.state.ctx.submitter.configured is False
    _evening(cl)
    body = cl.get("/stats/rigs").json()
    assert body["source"] == "local" and body["own_rig_id"] == "rig-7"
    (rig,) = body["rigs"]
    assert rig["rig_id"] == "rig-7"
    # `acceptance` is "left alone": the dart the player had to type in counts as accepted there,
    # the phantom not at all. That is why `detection` exists beside it.
    assert (rig["throws"], rig["accepted"], rig["corrected"]) == (3, 2, 1)
    assert rig["acceptance"] == pytest.approx(2 / 3)
    assert rig["corrected_segment"] == 1
    d = rig["detection"]
    assert (d["detected"], d["detected_ok"], d["detected_corrected"]) == (2, 1, 1)
    assert (d["added_by_player"], d["phantoms"], d["unstamped"]) == (1, 1, 0)
    assert (d["numerator"], d["denominator"]) == (1, 4)
    assert d["detection_acceptance"] == pytest.approx(0.25)


def test_the_keys_are_centrals_per_rig_keys(tmp_path):
    cl = _cl(tmp_path)
    _evening(cl)
    (rig,) = cl.get("/stats/rigs").json()["rigs"]
    assert list(rig) == ["rig_id", *detection_local.FIELD_KEYS, "detection"]
    assert list(rig["detection"]) == ["detection_acceptance", "numerator", "denominator", *detection.COUNT_KEYS]


def test_from_and_to_are_inclusive_bounds_read_as_central_reads_them(tmp_path):
    cl = _cl(tmp_path)
    _evening(cl)
    (rig,) = cl.get("/stats/rigs").json()["rigs"]
    first, last = rig["first_ts"], rig["last_ts"]
    assert cl.get("/stats/rigs", params={"from": first, "to": last + 60}).json()["rigs"][0]["throws"] == 3
    assert cl.get("/stats/rigs", params={"from": last + 3600}).json()["rigs"] == []
    assert cl.get("/stats/rigs", params={"to": first - 3600}).json()["rigs"] == []
    iso = "2020-01-01T00:00:00Z"
    assert cl.get("/stats/rigs", params={"from": iso}).json()["rigs"][0]["throws"] == 3
    assert cl.get("/stats/rigs", params={"to": iso}).json()["rigs"] == []
    assert cl.get("/stats/rigs", params={"from": "nan"}).json()["rigs"][0]["throws"] == 3, "non-finite = unbounded"
    assert cl.get("/stats/rigs", params={"from": "last tuesday"}).status_code == 400
    # central ignores `since` without a word; so does the board, on purpose
    assert cl.get("/stats/rigs", params={"since": last + 3600}).json()["rigs"][0]["throws"] == 3


def test_no_stats_store_is_a_503(tmp_path, monkeypatch):
    import trainer.server as server

    def broken(out_dir):
        raise OSError("read-only file system")
    monkeypatch.setattr(server, "StatsStore", broken)
    r = _cl(tmp_path).get("/stats/rigs")
    assert r.status_code == 503


def test_the_streak_rides_on_stats_rigs_and_the_detection_object_is_unchanged(tmp_path):
    """One corrected dart, then one left as scored. The streak is beside the rigs, and the
    per-rig detection object keeps central's keys."""
    clock = {"t": 1_700_000_000.0}

    def ts():
        clock["t"] += 30
        return str(clock["t"])

    cl = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=ts, throw_source=_Walk(),
                               batch_review=True, telemetry_start=False, rig_id="rig-7"))
    assert cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 5}}).status_code == 200
    assert cl.post("/detect").status_code == 200
    assert cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 60.0, "y": 60.0}}).status_code == 200
    assert cl.post("/visit/commit").status_code == 200
    assert cl.post("/visit/new").status_code == 200
    assert cl.post("/detect").status_code == 200
    assert cl.post("/visit/commit").status_code == 200
    body = cl.get("/stats/rigs").json()
    streak = body["correction_streak"]
    assert streak["state"] == "clean_run"
    assert streak["darts"] == 1
    assert streak["kind"] == "wrong_placement"
    assert streak["detail"] == "segment"
    assert streak["last_ts"] is not None
    (rig,) = body["rigs"]
    assert list(rig) == ["rig_id", *detection_local.FIELD_KEYS, "detection"]
    assert list(rig["detection"]) == ["detection_acceptance", "numerator", "denominator", *detection.COUNT_KEYS]
