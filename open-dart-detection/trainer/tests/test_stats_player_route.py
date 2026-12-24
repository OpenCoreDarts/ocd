"""GET /stats/player — windowed per-mode stats from local stats.db, offline."""
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.stats.store import StatsStore


def _app(tmp_path):
    return TestClient(create_app(
        str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1", telemetry_start=False))


def _leg(store, run, player, ts, start=501, double_out=True, mode="x01"):
    store.new_game(run, mode, {"start": start, "double_out": double_out},
                   player, "rig", ts)
    for i in range(9):
        store.add_throw(run_id=run, round_idx=1 + i // 3, dart_in_visit=1 + i % 3,
                        captured_ts=ts + i, score="T20", sector=20, ring="triple",
                        x_mm=0.0, y_mm=103.0, proposed_mm=None, source="model",
                        corrected=False, late_add=False,
                        context={"intent_rule": {"label": "T20", "sector": 20,
                                                 "ring": "triple", "source": "default"}})
    store.finish_game(run, ts + 10, 9.0, "lower_better", {})


def test_unknown_player_returns_an_empty_but_valid_payload(tmp_path):
    r = _app(tmp_path).get("/stats/player?player=nobody")
    assert r.status_code == 200
    body = r.json()
    assert body["modes"] == [] and body["sections"] == []
    assert body["window"]["career"] == 0


def test_payload_carries_modes_window_and_sections(tmp_path):
    s = StatsStore(str(tmp_path))
    for i in range(4):
        _leg(s, "r%d" % i, "ann", 100.0 * (i + 1))
    s.close()
    body = _app(tmp_path).get("/stats/player?player=ann&mode=x01:501_do&window=10").json()
    assert body["display"] == "ann"
    assert body["label"] == "501 · double-out"
    assert body["window"] == {"unit": "legs", "n": 10, "current": 4, "previous": 0,
                              "career": 4, "trend_ok": False, "period": False,
                              "excluded_incomplete": 0}
    assert [s_["key"] for s_ in body["sections"]] == [
        "summary", "scoring", "finishing", "accuracy"]


def test_mode_defaults_to_the_entry_with_the_most_units(tmp_path):
    s = StatsStore(str(tmp_path))
    for i in range(3):
        _leg(s, "r%d" % i, "ann", 100.0 * (i + 1))
    s.close()
    body = _app(tmp_path).get("/stats/player?player=ann").json()
    assert body["mode"] in ("x01", "match501")
    assert body["window"]["current"] == 3


def test_pooled_entry_lists_what_it_suppressed_and_why(tmp_path):
    s = StatsStore(str(tmp_path))
    _leg(s, "r1", "ann", 100.0, start=501)
    _leg(s, "r2", "ann", 200.0, start=301)
    s.close()
    body = _app(tmp_path).get("/stats/player?player=ann&mode=x01:*").json()
    assert body["label"] == "All X01"
    assert body["window"]["career"] == 2
    stats = [row["stat"] for row in body["suppressed"]]
    assert stats == ["First 9", "Darts / leg", "Best leg"]
    assert all(row["why"] for row in body["suppressed"])
    labels = [i["label"] for s_ in body["sections"] if s_["key"] == "summary"
              for b in s_["blocks"] if b["kind"] == "tiles" for i in b["items"]]
    assert "First 9" not in labels


def test_a_named_variant_reports_nothing_suppressed(tmp_path):
    s = StatsStore(str(tmp_path))
    _leg(s, "r1", "ann", 100.0)
    s.close()
    body = _app(tmp_path).get("/stats/player?player=ann&mode=x01:501_do").json()
    assert body["suppressed"] == []


def test_window_is_clamped_to_something_sane(tmp_path):
    s = StatsStore(str(tmp_path))
    _leg(s, "r1", "ann", 100.0)
    s.close()
    c = _app(tmp_path)
    assert c.get("/stats/player?player=ann&window=0").json()["window"]["n"] == 1
    assert c.get("/stats/player?player=ann&window=99999").json()["window"]["n"] == 500


def test_incomplete_games_are_excluded_and_counted(tmp_path):
    s = StatsStore(str(tmp_path))
    _leg(s, "r1", "ann", 100.0)
    s.new_game("r2", "x01", {"start": 501, "double_out": True}, "ann", "rig", 300.0)
    s.add_throw(run_id="r2", round_idx=1, dart_in_visit=1, captured_ts=301.0,
                score="T20", sector=20, ring="triple", x_mm=0.0, y_mm=103.0,
                proposed_mm=None, source="model", corrected=False, late_add=False,
                context={})
    s.close()
    body = _app(tmp_path).get("/stats/player?player=ann&mode=x01:501_do").json()
    assert body["window"]["current"] == 1
    assert body["window"]["excluded_incomplete"] == 1


def test_every_block_kind_in_the_response_is_one_the_ui_knows(tmp_path):
    from trainer.stats.packs import BLOCK_KINDS
    s = StatsStore(str(tmp_path))
    for i in range(3):
        _leg(s, "r%d" % i, "ann", 100.0 * (i + 1))
    s.close()
    body = _app(tmp_path).get("/stats/player?player=ann").json()
    kinds = {b["kind"] for s_ in body["sections"] for b in s_["blocks"]}
    assert kinds <= BLOCK_KINDS


def test_a_time_range_cuts_the_window_and_says_so(tmp_path):
    """stats time ranges: since / prev_since are the page's period and the one before."""
    s = StatsStore(str(tmp_path))
    for i, ts in enumerate((100.0, 200.0, 300.0, 1100.0, 1200.0, 1300.0, 1400.0)):
        _leg(s, "r%d" % i, "ann", ts)
    s.close()
    cl = _app(tmp_path)
    w = cl.get("/stats/player?player=ann&mode=x01:501_do&since=1000&prev_since=0").json()["window"]
    assert (w["current"], w["previous"], w["career"], w["period"], w["trend_ok"]) == (4, 3, 7, True, True)
    w = cl.get("/stats/player?player=ann&mode=x01:501_do&since=1000&prev_since=250").json()["window"]
    assert (w["current"], w["previous"], w["trend_ok"]) == (4, 1, False)
    w = cl.get("/stats/player?player=ann&mode=x01:501_do&window=5").json()["window"]
    assert (w["current"], w["previous"], w["period"]) == (5, 2, False)


def test_a_target_drill_carries_its_targets_block_from_games_already_played(tmp_path):
    """Bob's 27 rows as the game writes them: the block is computed on read, nothing migrated."""
    from calibration.board_model import DOUBLE_OUTER_MM
    s = StatsStore(str(tmp_path))
    s.new_game("b1", "bobs_27", {}, "ann", "rig", 100.0)
    ctx = {"target": 20, "target_ring": "double", "running_score": 27, "dart_in_target": 1}
    for i in range(12):
        hit = i < 3
        s.add_throw(run_id="b1", round_idx=1 + i // 3, dart_in_visit=1 + i % 3, captured_ts=100.0 + i,
                    score="D20" if hit else "MISS", sector=20 if hit else None,
                    ring="double" if hit else "miss", x_mm=0.0,
                    y_mm=DOUBLE_OUTER_MM - 4.0 if hit else DOUBLE_OUTER_MM + 6.0,
                    proposed_mm={"x": 0.0, "y": DOUBLE_OUTER_MM - 4.0 if hit else DOUBLE_OUTER_MM + 6.0},
                    source="model", corrected=False, late_add=False, context=ctx)
    s.finish_game("b1", 200.0, 27.0, "higher_better", {})
    s.close()
    body = _app(tmp_path).get("/stats/player?player=ann&mode=bobs_27").json()
    assert [s_["key"] for s_ in body["sections"]] == ["summary", "targets", "accuracy"]
    table = next(b for b in body["sections"][1]["blocks"] if b["kind"] == "table")
    assert len(table["rows"]) == 1                       # one target: its row alone
    assert table["rows"][0] == [
        "D20", "12", {"v": "25%", "sub": "3/12", "tone": None},
        {"v": None, "sub": "12 v 0", "tone": None},
        {"v": None, "sub": "9 measured", "tone": None},
        {"v": None, "sub": "9 v 0", "tone": None},
        {"v": None, "sub": "of 9", "tone": None}]
    assert [b["chart"] for b in body["sections"][1]["blocks"] if b["kind"] == "histogram"] == ["hit", "miss"]
