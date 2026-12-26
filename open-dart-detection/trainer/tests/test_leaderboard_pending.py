"""the game-over leaderboard loaded before the run reached central (it arrived ~2 min later), so a
fresh 44 was missing from Global exactly when the player looked. The rig already holds its own result: scope
global/group adds recent local runs central does not have yet, ranked, marked pending."""
import json
import time

from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.tests.test_server_boards import _Sub, _frames


class _Central(_Sub):
    def __init__(self, entries):
        super().__init__()
        self.entries = entries

    def get_leaderboard(self, mode, limit=20, tag=None, scope=None, since=None):
        return list(self.entries)


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + ".000000Z"


def _app(tmp_path, central, local_rows):
    (tmp_path / "highscores.json").write_text(json.dumps({"around_the_clock": local_rows}))
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                 submitter=central, telemetry_start=False))


def _row(player, metric, t, kind="lower_better"):
    return {"player": player, "metric": metric, "ts": str(int(t)), "metric_kind": kind,
            "tags": ["variant:any"], "run_id": "r-%d" % int(t)}


def test_a_fresh_local_run_missing_on_central_is_shown_pending_and_ranked(tmp_path):
    now = time.time()
    central = _Central([{"player": "cy", "metric": 33.0, "ts": _iso(now - 9e5), "rig_id": "seat-n2"},
                        {"player": "ann", "metric": 42.0, "ts": _iso(now - 8e6), "rig_id": "seat-n1"},
                        {"player": "ann", "metric": 46.0, "ts": _iso(now - 7e6), "rig_id": "seat-n1"}])
    cl = _app(tmp_path, central, [_row("ann", 44.0, now - 60)])
    e = cl.get("/leaderboard?mode=around_the_clock&scope=global&tag=variant%3Aany").json()["entries"]
    assert [x["metric"] for x in e] == [33.0, 42.0, 44.0, 46.0]
    assert e[2]["player"] == "ann" and e[2].get("pending") is True
    assert not any(x.get("pending") for i, x in enumerate(e) if i != 2)


def test_a_run_central_already_has_is_not_doubled(tmp_path):
    now = time.time()
    central = _Central([{"player": "ann", "metric": 44.0, "ts": _iso(now - 50), "rig_id": "seat-n1"}])
    cl = _app(tmp_path, central, [_row("ann", 44.0, now - 60)])
    e = cl.get("/leaderboard?mode=around_the_clock&scope=global&tag=variant%3Aany").json()["entries"]
    assert len(e) == 1 and not e[0].get("pending")


def test_old_local_runs_are_never_merged(tmp_path):
    now = time.time()
    central = _Central([{"player": "cy", "metric": 33.0, "ts": _iso(now - 9e5), "rig_id": "seat-n2"}])
    cl = _app(tmp_path, central, [_row("ann", 30.0, now - 3600)])     # an hour old: central is the truth
    e = cl.get("/leaderboard?mode=around_the_clock&scope=global&tag=variant%3Aany").json()["entries"]
    assert [x["metric"] for x in e] == [33.0]


def test_the_tag_filter_applies_to_the_merge(tmp_path):
    now = time.time()
    central = _Central([])
    cl = _app(tmp_path, central, [_row("ann", 44.0, now - 60)])
    e = cl.get("/leaderboard?mode=around_the_clock&scope=global&tag=variant%3Adoubles").json()["entries"]
    assert e == []


# --- v23: the X01 rows carry their averages on every scope -----------------------

def _x01_row(player, metric, t, details=None):
    r = {"player": player, "metric": metric, "ts": str(int(t)), "metric_kind": "lower_better",
         "tags": [], "run_id": "x-%d" % int(t)}
    if details is not None:
        r["details"] = details
    return r


def test_the_local_board_keeps_and_lists_an_x01_rows_averages(tmp_path):
    from trainer.leaderboard import LocalLeaderboard
    lb = LocalLeaderboard(str(tmp_path))
    lb.add({"player": "ann", "game_mode": "x01", "metric": 15.0, "metric_kind": "lower_better",
            "run_id": "r1", "details": {"finish": 40, "out": "double", "avg": 100.2,
                                        "first9": 120.0, "avg_to_170": 110.5}}, "1")
    lb.add({"player": "bob", "game_mode": "x01", "metric": 18.0, "metric_kind": "lower_better",
            "run_id": "r2", "details": {"finish": 32, "out": "double"}}, "2")
    top = LocalLeaderboard(str(tmp_path)).top("x01", 10)           # from the file: it survived
    assert top[0]["details"] == {"avg": 100.2, "first9": 120.0, "avg_to_170": 110.5}
    assert "details" not in top[1]                                 # an old row: a dash, not a 0


def test_a_pending_x01_run_shows_its_averages_before_central_has_it(tmp_path):
    now = time.time()
    central = _Central([{"player": "cy", "metric": 12.0, "ts": _iso(now - 9e5), "rig_id": "seat-n2",
                         "details": {"avg": 125.3}}])
    (tmp_path / "highscores.json").write_text(json.dumps({"x01": [
        _x01_row("ann", 15.0, now - 30, {"avg": 100.2, "first9": 120.0, "avg_to_170": 110.5})]}))
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                              submitter=central, telemetry_start=False))
    rows = c.get("/leaderboard", params={"mode": "x01", "scope": "global"}).json()["entries"]
    assert [(e["player"], e.get("pending", False)) for e in rows] == [("cy", False), ("ann", True)]
    assert rows[0]["details"] == {"avg": 125.3}
    assert rows[1]["details"] == {"avg": 100.2, "first9": 120.0, "avg_to_170": 110.5}
