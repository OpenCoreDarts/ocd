"""GET /stats/board — board-wide aggregates from local stats.db."""
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.stats.store import StatsStore


def _app(tmp_path):
    return TestClient(create_app(
        str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1", telemetry_start=False))


def test_stats_board_empty(tmp_path):
    r = _app(tmp_path).get("/stats/board")
    assert r.status_code == 200
    body = r.json()
    assert body["totals"]["throws"] == 0
    assert body["by_mode"] == [] and body["players"] == []


def test_stats_board_returns_aggregates(tmp_path):
    store = StatsStore(str(tmp_path))
    store.new_game("run-a", "x01", {}, "ann", "rig", 1.0)
    store.add_throw(
        run_id="run-a", round_idx=1, dart_in_visit=1, captured_ts=2.0,
        score="T20", sector=20, ring="triple", x_mm=0.0, y_mm=103.0,
        proposed_mm={"x": 0.0, "y": 103.0}, source="model", corrected=False,
        late_add=False, context={}, model_version="m1")
    store.finish_game("run-a", 3.0, 15.0, "lower_better", {})
    store.close()

    body = _app(tmp_path).get("/stats/board").json()
    assert body["totals"]["games"] == 1 and body["totals"]["throws"] == 1
    assert body["by_mode"][0]["mode"] == "x01"
    assert body["by_model"][0]["model_version"] == "m1"
    assert body["by_model"][0]["acceptance"] == 1.0
    assert body["players"][0]["player"] == "ann"
