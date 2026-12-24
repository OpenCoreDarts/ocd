"""The board's "180s" leaderboard (180s leaderboards): one row per player,
counted from this board's own darts, board scope only."""
import numpy as np
from fastapi.testclient import TestClient

from trainer.central_client import NullCentral
from trainer.server import create_app

T180 = ("T20", "T20", "T20")
T140 = ("T20", "T20", "S20")
RING = {"T": "triple", "S": "single"}


def _blank():
    return {c: np.zeros((720, 1280, 3), np.uint8) for c in (0, 1, 2)}


def _app(tmp_path):
    app = create_app(str(tmp_path), capture_fn=_blank, ts_fn=lambda: "1",
                     submitter=NullCentral(), batch_review=True)
    return TestClient(app), app.state.ctx.stats


def _visit(store, run, rnd, scores, ts):
    for i, sc in enumerate(scores):
        store.add_throw(run, rnd, i + 1, ts + i, sc, int(sc[1:]), RING[sc[0]], 0.0, 0.0,
                        None, "model", False, False, {})


def _seed(store):
    store.new_game("x1", "x01", {}, "ann", "rig", 1.0)
    _visit(store, "x1", 1, T180, 100.0)
    _visit(store, "x1", 2, T140, 200.0)
    store.new_game("x2", "x01", {}, "bob", "rig", 1.0)
    _visit(store, "x2", 1, T140, 900.0)


def test_one_row_per_player_with_180s_and_140_plus(tmp_path):
    cl, store = _app(tmp_path)
    _seed(store)
    d = cl.get("/leaderboard?mode=x01_180&scope=board").json()
    assert [(e["player"], e["metric"], e["details"]["n140"]) for e in d["entries"]] == [
        ("ann", 1, 2), ("bob", 0, 1)]
    assert d["entries"][0]["metric_kind"] == "higher_better" and d["entries"][0]["ts"] == 202.0


def test_the_window_is_applied_by_the_board(tmp_path):
    cl, store = _app(tmp_path)
    _seed(store)
    d = cl.get("/leaderboard?mode=x01_180&scope=board&since=500").json()
    assert [(e["player"], e["metric"], e["details"]["n140"]) for e in d["entries"]] == [("bob", 0, 1)]


class _Central(NullCentral):
    """Central's 180s count (180s Group and Global): records what it was asked."""
    configured = True

    def __init__(self, rows=None):
        super().__init__()
        self.asked = []
        self.rows = rows if rows is not None else [
            {"player": "cara", "metric": 3, "ts": "2026-11-24T19:00:00Z", "details": {"n140": 9}}]

    def get_leaderboard(self, mode, limit=20, tag=None, scope=None, since=None):
        self.asked.append({"mode": mode, "tag": tag, "scope": scope, "since": since})
        return self.rows


def _central_app(tmp_path, central):
    app = create_app(str(tmp_path), capture_fn=_blank, ts_fn=lambda: "1", rig_id="rig-z",
                     submitter=central, batch_review=True)
    return TestClient(app), app.state.ctx


def test_global_180s_come_from_central_with_the_window(tmp_path):
    central = _Central()
    cl, _ = _central_app(tmp_path, central)
    d = cl.get("/leaderboard?mode=x01_180&scope=global&since=500").json()
    assert central.asked == [{"mode": "x01_180", "tag": None, "scope": "global", "since": 500.0}]
    assert [(e["player"], e["metric"], e["details"]["n140"]) for e in d["entries"]] == [("cara", 3, 9)]
    assert not d.get("board_only")


def test_group_180s_ask_central_for_the_group(tmp_path):
    central = _Central()
    cl, ctx = _central_app(tmp_path, central)
    ctx.groups.add("pub")
    h = ctx.groups.list()[0]["hash"]
    d = cl.get("/leaderboard?mode=x01_180&scope=group").json()
    assert central.asked[-1]["tag"] == "group:%s" % h and central.asked[-1]["scope"] == "group"
    assert d["entries"][0]["player"] == "cara"


def test_without_central_the_180s_tabs_say_offline(tmp_path):
    cl, _ = _app(tmp_path)
    d = cl.get("/leaderboard?mode=x01_180&scope=global").json()
    assert d["entries"] == [] and d["offline"] is True


def test_many_games_are_read_in_parts(tmp_path, monkeypatch):
    """One SQL variable per run: past the engine's limit the read failed and the list said
    "no scores yet". The runs are read in parts."""
    from trainer.stats import big_scores as bs
    cl, store = _app(tmp_path)
    for i in range(30):
        store.new_game("x%d" % i, "x01", {}, "ann", "rig", 1.0)
        _visit(store, "x%d" % i, 1, T180, 100.0 + i)
    monkeypatch.setattr(bs, "RUNS_PER_READ", 7)
    d = cl.get("/leaderboard?mode=x01_180&scope=board").json()
    assert d["entries"][0]["metric"] == 30
