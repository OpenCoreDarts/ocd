"""Double-In: a dart thrown before the double that opens the player counts as thrown and scores nothing.
Every place that adds up a visit has to know it: the page, the caller, the sounds and lights, the statistics."""
import copy
from types import SimpleNamespace
from typing import Any

import pytest

from trainer.games.base import Throw, dart_points
from trainer.games.registry import make_game
from trainer.games.x01 import X01
from trainer.pipeline.hold import preview
from trainer.stats import big_scores, chalk
from trainer.stats.store import StatsStore
from trainer.stats.x01_metrics import first9, high_finish, leg_averages, match_avg, visit_points, visit_totals
from trainer.tests.test_caller import _caller, _start
from trainer.visit_band import attach_visit_band, committed_scores, held_scores

WAITING = {"needs_double_in": True}
OPENS = [("S20", WAITING), ("D20", WAITING), ("T20", {"needs_double_in": False})]


def _t(score):
    if score in ("BULL", "25"):
        return Throw(score, 25, "bull" if score == "BULL" else "25")
    return Throw(score, int(score[1:]), {"S": "single", "D": "double", "T": "triple"}[score[0]])


@pytest.mark.parametrize("score,facts,want", [
    ("T20", None, 60), ("T20", {}, 60), ("T20", WAITING, 0), ("25", WAITING, 0), ("MISS", WAITING, 0),
    ("D20", WAITING, 40), ("BULL", WAITING, 50), ("T20", {"needs_double_in": False}, 60),
])
def test_what_one_dart_is_worth(score, facts, want):
    assert dart_points(score, facts) == want


def _rows(visits, **last):
    out: list[dict[str, Any]] = []
    for r, visit in enumerate(visits, 1):
        for i, (score, ctx) in enumerate(visit, 1):
            out.append({"round_idx": r, "dart_in_visit": i, "score": score, "captured_ts": float(len(out)),
                        "context": dict(ctx)})
    out[-1]["context"].update(last)
    return out


def test_the_501_numbers_leave_the_darts_before_the_double_out():
    rows = _rows([[("T20", WAITING)] * 3, OPENS])
    assert visit_points(rows) == 100 and visit_totals(rows) == [0, 100]
    assert match_avg(rows) == 50.0 == first9(rows)
    assert leg_averages(rows, 301) == {"avg": 50.0, "first9": 50.0, "avg_to_170": 50.0}
    # 40 left, still waiting: S20 scores nothing, the D20 opens and finishes
    assert high_finish(_rows([[("S20", WAITING), ("D20", WAITING)]], won=True)) == 40


def test_three_treble_twenties_before_the_double_are_no_180():
    assert big_scores.visit_marks(_rows([[("T20", WAITING)] * 3]), "ann")[0][1] == 0
    assert big_scores.visit_marks(_rows([[("T20", {})] * 3]), "ann")[0][1] == 180


def test_the_visit_list_counts_down_from_the_double():
    rows = _rows([[("T20", WAITING)] * 3, OPENS])
    col = chalk.columns(rows, ["ann"], 301, leg=None, open_round=None)[0]
    assert [r[:3] for r in col["rows"]] == [[0, 301, 0], [100, 201, 0]]
    assert col["avg"] == 50.0 and col["rows"][0][3] == ["T20", "T20", "T20"]


def _held(game, *scores):
    pipe: Any = SimpleNamespace(
        st=SimpleNamespace(game=game, held=[{"confirmed": {"x": s, "y": 0.0}} for s in scores]),
        game_view=lambda: {"held": [{"score": s} for s in scores]}, visit_plan=lambda *_a: [],
        frozen_visit_cap=lambda: 3)
    return preview(pipe, lambda label, _y: (_t(label).score, _t(label).sector, _t(label).ring))


def test_the_page_is_told_how_many_darts_did_not_count():
    game: Any = make_game("party501", {"players": ["ann", "bob"], "double_in": [True, False]})
    pv = _held(game, "S20", "T20", "D20")
    assert pv["preview_unopened"] == 2 and held_scores(pv) == ["MISS", "MISS", "D20"]
    assert _held(game, "D20", "T20")["preview_unopened"] == 0
    opened = copy.deepcopy(game)
    for s in ("D20", "S1", "S1"):
        opened.apply_throw(_t(s))
    opened.new_visit()
    assert _held(opened, "T20", "T20")["preview_unopened"] == 0        # bob plays straight in


@pytest.mark.parametrize("scores,total", [(["T20", "T20", "T20"], "0"), (["S20", "D20", "T20"], "100")])
def test_the_caller_says_what_the_visit_scored(tmp_path, scores, total):
    game = make_game("party501", {"players": ["ann", "bob"], "double_in": True})
    caller, calls, _ = _caller(tmp_path, game=lambda: game)
    _start(caller, "party501")
    caller.on_visit(_held(game, *scores), scores)
    assert (calls[-1]["clips"], calls[-1]["reason"]) == ([total], "total")


def test_a_visit_before_the_double_has_no_band():
    game = X01(start=501, double_in=True)
    band: dict = {}
    attach_visit_band(band, held_scores(_held(game, "T20", "T20", "T20")), cap=3, busted=False, checkout=False,
                      mode="x01")
    assert band == {"visit_band": None}


def test_a_committed_visit_leaves_them_out_too():
    buf = [{"meta": {"score": "T20", "context": WAITING}}, {"meta": {"score": "D20", "context": WAITING}}]
    assert committed_scores(buf, "T20") == ["MISS", "D20", "T20"]
    assert committed_scores(buf[:1], "T20", WAITING) == ["MISS", "MISS"]


def test_the_big_visits_of_a_board_count_only_what_scored(tmp_path):
    s = StatsStore(str(tmp_path / "stats.db"))
    s.new_game("r", "x01", {"start": 501, "double_in": True}, "ann", "board-a", 1.0)
    for i in (1, 2, 3):
        s.add_throw(run_id="r", round_idx=1, dart_in_visit=i, captured_ts=1.0 + i, score="T20", sector=20,
                    ring="triple", x_mm=0.0, y_mm=103.0, proposed_mm=None, source="auto", corrected=False,
                    late_add=False, context=WAITING)
    assert not [r for r in big_scores.big_scores(s) if r["n180"]]
