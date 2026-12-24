"""GET /stats/run/{run_id} — post-game recap API (local stats.db)."""
import json
import os

import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.stats import practice
from trainer.stats.store import StatsStore
from trainer.stats.tests.recap_history import build_history

GOLDEN = os.path.join(os.path.dirname(__file__), "..", "stats", "tests", "data", "recap_golden.json")


def _app(tmp_path):
    return TestClient(create_app(
        str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1", telemetry_start=False))


def test_stats_run_404_unknown(tmp_path):
    c = _app(tmp_path)
    r = c.get("/stats/run/does-not-exist")
    assert r.status_code == 404


def test_stats_run_returns_by_player(tmp_path):
    store = StatsStore(str(tmp_path))
    store.new_game("run-a", "x01", {"start": 501}, "ann", "rig", 1.0)
    store.add_throw(
        run_id="run-a", round_idx=1, dart_in_visit=1, captured_ts=2.0,
        score="T20", sector=20, ring="triple", x_mm=0.0, y_mm=103.0,
        proposed_mm={"x": 0.0, "y": 103.0}, source="model", corrected=False,
        late_add=False, context={}, model_version="m1")
    store.finish_game("run-a", 3.0, 15.0, "lower_better",
                      {"game": "x01", "darts": 15, "three_dart_avg": 100.2, "start": 501})
    store.close()

    c = _app(tmp_path)
    r = c.get("/stats/run/run-a")
    assert r.status_code == 200
    body = r.json()
    assert "by_player" in body and "players" in body
    assert "ann" in body["by_player"]
    assert body["by_player"]["ann"]["hero"]["label"] == "3-dart avg"
    # Total darts thrown rides on the hero for every mode — the x01 companion tile only shows it
    # when the leg did NOT finish on a double, so on a won leg it used to disappear entirely.
    assert body["by_player"]["ann"]["hero"]["darts"] == 1
    assert body["by_player"]["ann"]["model"]["usual"]["label"] == "right first time · your last darts"


def test_game_view_exposes_run_id_for_the_recap(mk_client):
    """showSummary resolves GET /stats/run/{run_id} from the view payload (v.run_id || s.run_id).
    Neither _game_view nor _preview carried run_id, so the recap fell back to "no run id" on
    EVERY finished game — found the night 0.5.8 shipped. _preview spreads
    _game_view, so pinning /status covers batch mode too."""
    c = mk_client()
    c.post("/game/new", json={"mode": "x01", "player": "ann"})
    body = c.get("/status").json()
    assert body.get("run_id"), "game view must expose run_id — the recap depends on it"


def test_around_the_world_recap_shows_accuracy_tiles(tmp_path):
    """Around the World is fixed at 63 darts, so the generic 'Darts 63' / 'Goal' tiles were dead.
    It gets On target / Pts-per-number / Best 3, recomputed from context.target + sector/ring."""
    store = StatsStore(str(tmp_path))
    store.new_game("atw", "around_the_world", {}, "ann", "rig", 1.0)
    # number 1: T1 (3) · S1 (1) · MISS (0)  -> 4 pts, 2 on-target
    # number 2: S2 (1) · MISS · MISS         -> 1 pt, 1 on-target
    # round_idx deliberately does NOT equal the target (mimics a 2-player game: rounds 3 and 5) —
    # the scorer must key off context.target, not round_idx.
    seq = [
        (3, 1, "T1", 1, "triple"), (3, 2, "S1", 1, "single"), (3, 3, "MISS", 5, "miss"),
        (5, 1, "S2", 2, "single"), (5, 2, "MISS", 9, "miss"), (5, 3, "MISS", 7, "miss"),
    ]
    for ri, dv, score, sector, ring in seq:
        target = 1 if ri == 3 else 2
        store.add_throw(run_id="atw", round_idx=ri, dart_in_visit=dv, captured_ts=float(ri),
                        score=score, sector=sector, ring=ring, x_mm=0.0, y_mm=0.0,
                        proposed_mm={"x": 0.0, "y": 0.0}, source="model", corrected=False,
                        late_add=False, context={"target": target}, model_version="m1")
    store.finish_game("atw", 9.0, 5.0, "higher_better",
                      {"game": "around_the_world", "score": 5})
    store.close()

    blk = _app(tmp_path).get("/stats/run/atw").json()["by_player"]["ann"]
    assert blk["hero"]["label"] == "score" and blk["hero"]["value"] == 5.0
    comps = {c["label"]: c for c in blk["companions"]}
    assert set(comps) == {"On target", "Pts/number", "Best"}
    assert comps["On target"]["value"] == "50%" and comps["On target"]["sub"] == "3/6"
    assert comps["Pts/number"]["value"] == 2.5          # 5 points over 2 numbers
    # Best 3, not a single "Best number": the whole ranking, one line each.
    assert comps["Best"]["lines"] == ["1 · 4", "2 · 1"]
    # the dead tiles are gone
    assert "Darts" not in comps and "Goal" not in comps


# --- the result first, the diagnosis after  ------------------------------

def _roles() -> dict[str, str]:
    """The golden's runs by role, not by id: the synthetic history throws at the board's plan,
    so a change to the suggestions re-deals every game and hard-coded ids rot."""
    with open(GOLDEN, encoding="utf-8") as f:
        golden = json.load(f)

    def line(r, who="ann"):
        return bool((golden[r]["by_player"].get(who) or {}).get("diagnosis"))

    def pick(pred, nth=0):
        hits = sorted((r for r in golden if pred(r)), reverse=True)
        assert len(hits) > nth, "recap golden has no run for this role"
        return hits[nth]

    def mode(r, m):
        return golden[r]["mode"] == m and "ann" in golden[r]["by_player"]
    return {
        "x01_line": pick(lambda r: mode(r, "x01") and line(r)),
        # a second x01 with a line, opened by no other test (Home's coach line)
        "x01_line_fresh": pick(lambda r: mode(r, "x01") and line(r), 1),
        "match_line": pick(lambda r: mode(r, "match501") and line(r)
                           and any(not line(r, w) for w in golden[r]["by_player"])),
        "x01_plain": pick(lambda r: mode(r, "x01") and not line(r)),
        "cricket": pick(lambda r: mode(r, "cricket")),
    }


_ROLE = _roles()
# An x01 and a match501 with a line, a match501 seat and an x01 without one, a cricket game.
_RUNS = (_ROLE["x01_line"], _ROLE["match_line"], _ROLE["x01_plain"], _ROLE["cricket"])


@pytest.fixture(scope="module")
def board(tmp_path_factory):
    """The 400-game history of the recap golden, served by the app."""
    d = str(tmp_path_factory.mktemp("board"))
    build_history(d, 400).close()
    with open(GOLDEN, encoding="utf-8") as f:
        golden = json.load(f)
    return TestClient(create_app(d, capture_fn=lambda: {}, ts_fn=lambda: "1",
                                 telemetry_start=False)), golden


def test_asked_for_later_the_result_comes_without_its_diagnosis(board):
    c, golden = board
    for run in _RUNS:
        body = c.get("/stats/run/%s?diagnosis=later" % run).json()
        for who, blk in body["by_player"].items():
            assert blk["diagnosis"] is None, (run, who)
            want = golden[run]["by_player"][who]["diagnosis"]
            assert blk["diagnosis_pending"] is (golden[run]["mode"] != "cricket"), (run, who)
            if want is not None:
                assert blk["diagnosis_pending"] is True


def test_the_diagnosis_route_returns_what_the_result_carried_inline(board):
    c, golden = board
    for run in _RUNS:
        r = c.get("/stats/diagnosis/%s" % run)
        assert r.status_code == 200, run
        got = r.json()
        assert got["run_id"] == run
        assert got["by_player"] == {who: blk["diagnosis"]
                                    for who, blk in golden[run]["by_player"].items()}, run
    assert any(golden[r]["by_player"]["ann"]["diagnosis"] for r in _RUNS)


def test_a_page_that_does_not_ask_for_later_still_gets_the_diagnosis_inline(board):
    """An older page (the hosted bundle can lag the board) never asks for `later`: it gets the
    whole result as before, with no placeholder it would not understand."""
    c, golden = board
    for run in _RUNS:
        body = c.get("/stats/run/%s" % run).json()
        for who, blk in body["by_player"].items():
            assert "diagnosis_pending" not in blk
            assert blk["diagnosis"] == golden[run]["by_player"][who]["diagnosis"], (run, who)
    part = c.get("/stats/run/%s?part=stats&diagnosis=later" % _ROLE["x01_line"]).json()   # the hosted page
    assert part["by_player"]["ann"]["diagnosis_pending"] is True
    assert "coords" not in part["by_player"]["ann"]


def test_one_players_dots_never_read_the_diagnosis(board, monkeypatch):
    """The hosted page asks each player's dots apart (`part=coords`), right after the result and
    beside the diagnosis call: they carry no line, so the board must not read 200 games for them
    (nor remember a line it did not build)."""
    from trainer.stats import diagnosis as dg

    def boom(*_a, **_k):
        raise AssertionError("the dots computed the diagnosis")
    monkeypatch.setattr(dg, "diagnose", boom)
    c, _golden = board
    before = dict(practice._diag_seen)
    r = c.get("/stats/run/%s?part=coords&player=ann" % _ROLE["match_line"])
    assert r.status_code == 200 and r.json()["coords"]
    assert practice._diag_seen == before


def test_the_diagnosis_of_an_unknown_run_is_404(board):
    c, _golden = board
    assert c.get("/stats/diagnosis/no-such-run").status_code == 404


def test_homes_coach_line_is_remembered_from_the_diagnosis_not_from_the_placeholder(board):
    """Home's practice tile reuses the line the result built (practice.remember_diagnosis). The
    quick result has no line yet: remembering its `None` would hide the coach line on Home."""
    c, golden = board
    run = _ROLE["x01_line_fresh"]
    want = golden[run]["by_player"]["ann"]["diagnosis"]
    assert want

    def seen():
        return [v[1] for k, v in practice._diag_seen.items() if k[1] == run and k[2] == "ann"]
    c.get("/stats/run/%s?diagnosis=later" % run)
    assert seen() == []
    c.get("/stats/diagnosis/%s" % run)
    assert seen() == [want]
