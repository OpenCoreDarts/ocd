"""Recap companion tiles for the target modes (recap-target-stats-design).

Two layers:

  * PAYLOAD — what `build_recap` puts on the card. These are the contract; the `lines`
    renderer in summary.ts is a few lines of HTML over exactly this shape.
  * CROSS-CHECK — every "was this dart on target?" predicate re-applied here is driven against
    the REAL Game object over a scripted sequence of darts, so recap and game cannot drift.
    The game says `hit` in its own score_update event; the recap has to agree, dart for dart.
"""
import pytest

from trainer.games.around_the_clock import AroundTheClock, AroundTheWorld
from trainer.games.base import Throw
from trainer.games.bermuda import Bermuda
from trainer.games.bobs_27 import Bobs27
from trainer.games.checkout import Checkout
from trainer.games.checkout_routes import CheckoutRoutes
from trainer.games.jdc import JDC
from trainer.games.shanghai import Shanghai
from trainer.stats import recap
from trainer.stats import target_metrics as tm
from trainer.stats.store import StatsStore


# --- fixtures ---------------------------------------------------------------------------------

def _seed(tmp_path, mode, throws, config=None, summary=None, metric=0.0,
          kind="higher_better", player="ann", run="r1", sub="db"):
    """One finished game with hand-built throws. `throws` are dicts:
    {score, sector, ring, ctx, round}."""
    s = StatsStore(str(tmp_path / sub))
    s.new_game(run, mode, config or {}, player, "rig", 1000.0)
    for i, t in enumerate(throws, 1):
        s.add_throw(run_id=run, round_idx=t.get("round", 1 + (i - 1) // 3),
                    dart_in_visit=1 + (i - 1) % 3, captured_ts=1000.0 + i,
                    score=t["score"], sector=t.get("sector"), ring=t["ring"],
                    x_mm=0.0, y_mm=0.0, proposed_mm=None, source="model",
                    corrected=False, late_add=False, context=t.get("ctx") or {},
                    model_version="m1")
        if t.get("voided"):
            s.void_last_throw(run)
    if summary is not None:
        s.finish_game(run, 2000.0, metric, kind, summary)
    return s


def _comps(store, run="r1", player="ann"):
    return {c["label"]: c
            for c in recap.build_recap(store, run)["by_player"][player]["companions"]}


def _labels(store, run="r1", player="ann"):
    return [c["label"] for c in recap.build_recap(store, run)["by_player"][player]["companions"]]


def _drive(game, darts):
    """Throw `darts` at the REAL game. Returns (stored-throw-shaped row, the game's own hit
    verdict) per dart — the row carries the game's own pre-apply throw_context, exactly as the
    server stamps it."""
    out = []
    for score, sector, ring in darts:
        if game.is_over:
            break
        ctx_fn = getattr(game, "throw_context", None)
        ctx = dict((ctx_fn() or {}) if ctx_fn else {})
        evs = game.apply_throw(Throw(score=score, sector=sector, ring=ring))
        hit = False
        for e in evs:
            if e.type == "score_update":
                hit = bool(e.payload.get("hit"))
                break
        out.append(({"score": score, "sector": sector, "ring": ring, "context": ctx}, hit))
    return out


# --- Around the Clock -------------------------------------------------------------------------

def test_clock_hit_pct_and_hardest(tmp_path):
    """1 cleared on dart 1, 2 on dart 3, 3 on dart 2 — six darts, three clears."""
    th = [
        {"score": "S1", "sector": 1, "ring": "single", "ctx": {"target": 1}},
        {"score": "S5", "sector": 5, "ring": "single", "ctx": {"target": 2}},
        {"score": "MISS", "sector": None, "ring": "miss", "ctx": {"target": 2}},
        {"score": "T2", "sector": 2, "ring": "triple", "ctx": {"target": 2}},
        {"score": "S7", "sector": 7, "ring": "single", "ctx": {"target": 3}},
        {"score": "D3", "sector": 3, "ring": "double", "ctx": {"target": 3}},
    ]
    c = _comps(_seed(tmp_path, "around_the_clock", th, config={"variant": "any"},
                     summary={"game": "around_the_clock"}, metric=6.0, kind="lower_better"))
    assert c["Darts"]["value"] == 6
    # every hit advances exactly once, so hits == numbers cleared
    assert c["Hit %"]["value"] == "50%" and c["Hit %"]["sub"] == "3/6"
    assert c["Hardest"]["lines"] == ["2 · 3", "3 · 2", "1 · 1"]
    # a lines tile carries no value/sub — the UI branches on that
    assert "value" not in c["Hardest"] and "sub" not in c["Hardest"]


def test_clock_doubles_variant_scores_only_the_double(tmp_path):
    th = [
        {"score": "S1", "sector": 1, "ring": "single", "ctx": {"target": 1}},
        {"score": "D1", "sector": 1, "ring": "double", "ctx": {"target": 1}},
    ]
    c = _comps(_seed(tmp_path, "around_the_clock", th, config={"variant": "doubles"},
                     summary={"game": "around_the_clock"}, metric=2.0, kind="lower_better"))
    assert c["Hit %"]["value"] == "50%" and c["Hit %"]["sub"] == "1/2"
    assert c["Hardest"]["lines"] == ["1 · 2"]
    # the same darts in the `any` variant are two hits, not one
    c2 = _comps(_seed(tmp_path, "around_the_clock", th, config={"variant": "any"},
                      summary={"game": "around_the_clock"}, metric=2.0, kind="lower_better",
                      sub="db2"))
    assert c2["Hit %"]["value"] == "100%"


def test_clock_hardest_ties_break_in_board_order(tmp_path):
    """4, 5 and 6 each ate three darts; 1, 2, 3 one each. The three-dart numbers win the tile,
    and among themselves they read in board order — never in capture order."""
    th = []
    for n in (1, 2, 3):
        th.append({"score": "S%d" % n, "sector": n, "ring": "single", "ctx": {"target": n}})
    for n in (6, 5, 4):                                  # deliberately NOT in board order
        for _ in range(2):
            th.append({"score": "MISS", "sector": None, "ring": "miss", "ctx": {"target": n}})
        th.append({"score": "S%d" % n, "sector": n, "ring": "single", "ctx": {"target": n}})
    c = _comps(_seed(tmp_path, "around_the_clock", th, config={"variant": "any"},
                     summary={"game": "around_the_clock"}, metric=12.0, kind="lower_better"))
    assert c["Hardest"]["lines"] == ["4 · 3", "5 · 3", "6 · 3"]


def test_clock_bull_sorts_last_and_reads_as_bull(tmp_path):
    th = [
        {"score": "25", "sector": None, "ring": "25", "ctx": {"target": "Bull"}},
        {"score": "S9", "sector": 9, "ring": "single", "ctx": {"target": 9}},
    ]
    c = _comps(_seed(tmp_path, "around_the_clock", th, config={"variant": "any"},
                     summary={"game": "around_the_clock"}, metric=2.0, kind="lower_better"))
    assert c["Hardest"]["lines"] == ["9 · 1", "Bull · 1"]


def test_clock_shows_no_variant_and_no_goal_tile(tmp_path):
    """Variant is not a statistic — it lives in the recap title (playedLabel). Goal was a
    caption. Both are gone; the third tile is a real result."""
    th = [{"score": "D5", "sector": 5, "ring": "double", "ctx": {"target": 5}}]
    labels = _labels(_seed(tmp_path, "around_the_clock", th, config={"variant": "doubles"},
                           summary={"game": "around_the_clock"}, metric=1.0,
                           kind="lower_better"))
    assert labels == ["Darts", "Hit %", "Hardest"]


def test_clock_empty_game_says_nothing_rather_than_zero(tmp_path):
    c = _comps(_seed(tmp_path, "around_the_clock", [], config={"variant": "any"},
                     summary={"game": "around_the_clock"}, metric=0.0, kind="lower_better"))
    assert c["Darts"]["value"] == 0
    assert c["Hit %"]["value"] == "—" and c["Hit %"]["sub"] is None
    assert c["Hardest"]["value"] == "—" and "lines" not in c["Hardest"]


def test_clock_ignores_a_voided_dart(tmp_path):
    """/undo marks a dart voided — it never happened for the score, so it is not a dart here."""
    th = [
        {"score": "MISS", "sector": None, "ring": "miss", "ctx": {"target": 1}, "voided": True},
        {"score": "S1", "sector": 1, "ring": "single", "ctx": {"target": 1}},
    ]
    c = _comps(_seed(tmp_path, "around_the_clock", th, config={"variant": "any"},
                     summary={"game": "around_the_clock"}, metric=1.0, kind="lower_better"))
    assert c["Darts"]["value"] == 1 and c["Hit %"]["sub"] == "1/1"


def test_clock_dart_with_no_stamped_target_is_not_a_hit(tmp_path):
    """Do not guess the target from round_idx — World already learned that lesson."""
    th = [{"score": "S1", "sector": 1, "ring": "single", "round": 1, "ctx": {}}]
    c = _comps(_seed(tmp_path, "around_the_clock", th, config={"variant": "any"},
                     summary={"game": "around_the_clock"}, metric=1.0, kind="lower_better"))
    assert c["Hit %"]["sub"] == "0/1"
    assert c["Hardest"]["value"] == "—"


# --- Around the World -------------------------------------------------------------------------

def test_world_best_three_replaces_best_number(tmp_path):
    th = []
    for score, sector, ring in (("T20", 20, "triple"), ("T20", 20, "triple"),
                                ("T20", 20, "triple")):                      # 20 -> 9
        th.append({"score": score, "sector": sector, "ring": ring, "ctx": {"target": 20}})
    for score, ring in (("T5", "triple"), ("T5", "triple"), ("D5", "double")):  # 5 -> 8
        th.append({"score": score, "sector": 5, "ring": ring, "ctx": {"target": 5}})
    for _ in range(3):                                                        # Bull -> 6
        th.append({"score": "BULL", "sector": None, "ring": "bull", "ctx": {"target": "Bull"}})
    for _ in range(3):                                                        # 1 -> 3
        th.append({"score": "S1", "sector": 1, "ring": "single", "ctx": {"target": 1}})
    c = _comps(_seed(tmp_path, "around_the_world", th,
                     summary={"game": "around_the_world", "score": 26}, metric=26.0))
    assert c["Best"]["lines"] == ["20 · 9", "5 · 8", "Bull · 6"]
    assert "Best number" not in c
    assert c["On target"]["value"] == "100%" and c["On target"]["sub"] == "12/12"
    assert c["Pts/number"]["value"] == 6.5                    # 26 points over 4 numbers


def test_world_with_no_darts_has_an_empty_best_tile(tmp_path):
    c = _comps(_seed(tmp_path, "around_the_world", [],
                     summary={"game": "around_the_world", "score": 0}, metric=0.0))
    assert c["Best"]["value"] == "—" and "lines" not in c["Best"]


# --- the Hit % modes --------------------------------------------------------------------------

def test_bobs_hit_pct(tmp_path):
    th = [
        {"score": "S1", "sector": 1, "ring": "single", "ctx": {"target": 1}},
        {"score": "D1", "sector": 1, "ring": "double", "ctx": {"target": 1}},
        {"score": "MISS", "sector": None, "ring": "miss", "ctx": {"target": 1}},
    ]
    c = _comps(_seed(tmp_path, "bobs_27", th, summary={"game": "bobs_27", "score": 29},
                     metric=29.0))
    assert c["Hit %"]["value"] == "33%" and c["Hit %"]["sub"] == "1/3"
    assert set(c) == {"Darts", "Hit %"}                       # no Goal, no Variant, no third tile


def test_bobs_bull_target_wants_the_inner_bull(tmp_path):
    th = [
        {"score": "25", "sector": None, "ring": "25", "ctx": {"target": "Bull"}},
        {"score": "BULL", "sector": None, "ring": "bull", "ctx": {"target": "Bull"}},
    ]
    c = _comps(_seed(tmp_path, "bobs_27", th, summary={"game": "bobs_27", "score": 77},
                     metric=77.0))
    assert c["Hit %"]["sub"] == "1/2"


def test_shanghai_hit_pct_takes_any_scoring_ring(tmp_path):
    th = [
        {"score": "S3", "sector": 3, "ring": "single", "ctx": {"target": 3}},
        {"score": "T3", "sector": 3, "ring": "triple", "ctx": {"target": 3}},
        {"score": "S19", "sector": 19, "ring": "single", "ctx": {"target": 3}},
        {"score": "MISS", "sector": None, "ring": "miss", "ctx": {"target": 3}},
    ]
    c = _comps(_seed(tmp_path, "shanghai", th, summary={"game": "shanghai", "score": 12},
                     metric=12.0))
    assert c["Hit %"]["value"] == "50%" and c["Hit %"]["sub"] == "2/4"


def test_checkout_routes_hit_pct_is_the_double_only(tmp_path):
    th = [
        {"score": "D20", "sector": 20, "ring": "double", "ctx": {"target": 20}},
        {"score": "S20", "sector": 20, "ring": "single", "ctx": {"target": 20}},
    ]
    c = _comps(_seed(tmp_path, "checkout_routes", th,
                     summary={"game": "checkout_routes", "score": 40}, metric=40.0))
    assert c["Hit %"]["sub"] == "1/2"


def test_jdc_doubles_part_wants_the_double(tmp_path):
    th = [
        {"score": "S12", "sector": 12, "ring": "single",
         "ctx": {"part": "doubles", "target": 12}},
        {"score": "D12", "sector": 12, "ring": "double",
         "ctx": {"part": "doubles", "target": 12}},
        # a shanghai part takes any scoring ring of the number
        {"score": "S12", "sector": 12, "ring": "single",
         "ctx": {"part": "shanghai_low", "target": 12}},
    ]
    c = _comps(_seed(tmp_path, "jdc", th, summary={"game": "jdc", "score": 62}, metric=62.0))
    assert c["Hit %"]["sub"] == "2/3"


def test_bulloff_hit_pct_takes_either_bull_ring(tmp_path):
    th = [
        {"score": "BULL", "sector": None, "ring": "bull", "ctx": {"bulloff": True, "round": 1}},
        {"score": "25", "sector": None, "ring": "25", "ctx": {"bulloff": True, "round": 1}},
        {"score": "S20", "sector": 20, "ring": "single", "ctx": {"bulloff": True, "round": 1}},
    ]
    c = _comps(_seed(tmp_path, "bulloff", th, summary={"game": "bulloff"}, metric=0.0))
    assert c["Hit %"]["sub"] == "2/3"


def test_bermuda_keys_on_round_target_not_round_idx(tmp_path):
    """Bermuda stamps `round_target` (the RAW sequence entry), never `target`. A dart whose only
    clue is round_idx is not a hit — guessing the target from the round is the World bug."""
    th = [
        {"score": "S12", "sector": 12, "ring": "single", "round": 12,
         "ctx": {"round_target": 12}},
        {"score": "S12", "sector": 12, "ring": "single", "round": 12, "ctx": {}},
    ]
    c = _comps(_seed(tmp_path, "bermuda", th, summary={"game": "bermuda", "score": 12},
                     metric=12.0))
    assert c["Hit %"]["value"] == "50%" and c["Hit %"]["sub"] == "1/2"


def test_bermuda_any_double_and_bull_rounds(tmp_path):
    th = [
        {"score": "D7", "sector": 7, "ring": "double", "ctx": {"round_target": "D"}},
        {"score": "T7", "sector": 7, "ring": "triple", "ctx": {"round_target": "D"}},
        {"score": "25", "sector": None, "ring": "25", "ctx": {"round_target": "Bull25"}},
        {"score": "25", "sector": None, "ring": "25", "ctx": {"round_target": "IB"}},
    ]
    c = _comps(_seed(tmp_path, "bermuda", th, summary={"game": "bermuda", "score": 39},
                     metric=39.0))
    assert c["Hit %"]["sub"] == "2/4"


# --- the checkout ladders ---------------------------------------------------------------------

def test_checkout_pct_is_finishes_over_attempts(tmp_path):
    """2 made / 5 attempts. Attempts come from the game's own per-attempt dart counter
    (darts_left == 3 is the first dart of an attempt), NOT from darts on a bed."""
    th = []
    for i in range(5):
        th.append({"score": "T20", "sector": 20, "ring": "triple", "round": i + 1,
                   "ctx": {"darts_left": 3, "remaining_before": 100}})
        th.append({"score": "S20", "sector": 20, "ring": "single", "round": i + 1,
                   "ctx": {"darts_left": 2, "remaining_before": 40}})
        th.append({"score": "D10", "sector": 10, "ring": "double", "round": i + 1,
                   "ctx": {"darts_left": 1, "remaining_before": 20,
                           "checkout_made": i < 2}})
    c = _comps(_seed(tmp_path, "checkout", th,
                     summary={"game": "checkout", "checkouts": 2, "score": 2}, metric=2.0))
    assert c["Checkout %"]["value"] == "40%" and c["Checkout %"]["sub"] == "2/5"
    assert set(c) == {"Darts", "Checkout %"}
    assert c["Darts"]["value"] == 15               # a setup treble is a dart, not a miss


def test_checkout_pct_counts_two_attempts_inside_one_visit(tmp_path):
    """A checkout landed on dart 1 hands the rest of the visit to the NEXT number — two attempts,
    one round_idx. Counting distinct round_idx would call that one attempt."""
    th = [
        {"score": "D20", "sector": 20, "ring": "double", "round": 1,
         "ctx": {"darts_left": 3, "checkout_made": True}},
        {"score": "T20", "sector": 20, "ring": "triple", "round": 1,
         "ctx": {"darts_left": 3}},
        {"score": "S1", "sector": 1, "ring": "single", "round": 1, "ctx": {"darts_left": 2}},
    ]
    c = _comps(_seed(tmp_path, "checkout", th, summary={"game": "checkout"}, metric=1.0))
    assert c["Checkout %"]["sub"] == "1/2"


def test_checkout_pct_falls_back_to_round_idx_without_darts_left(tmp_path):
    """Rows written before the context carried darts_left still get a number."""
    th = [
        {"score": "D20", "sector": 20, "ring": "double", "round": 1,
         "ctx": {"checkout_made": True}},
        {"score": "S1", "sector": 1, "ring": "single", "round": 2, "ctx": {}},
    ]
    c = _comps(_seed(tmp_path, "checkout", th, summary=None, metric=0.0))
    assert c["Checkout %"]["value"] == "50%" and c["Checkout %"]["sub"] == "1/2"


def test_checkout_pct_with_no_attempts_says_nothing(tmp_path):
    c = _comps(_seed(tmp_path, "finishing50", [],
                     summary={"game": "finishing50", "checkouts": 0}, metric=50.0))
    assert c["Checkout %"]["value"] == "—" and c["Checkout %"]["sub"] is None


def test_finishing50_uses_the_same_tile_as_checkout(tmp_path):
    th = [{"score": "D25", "sector": 25, "ring": "double", "round": 1,
           "ctx": {"darts_left": 3, "checkout_made": True}}]
    labels = _labels(_seed(tmp_path, "finishing50", th,
                           summary={"game": "finishing50", "checkouts": 1}, metric=60.0))
    assert labels == ["Darts", "Checkout %"]


# --- Count-Up / HS3 ---------------------------------------------------------------------------

def test_count_up_three_dart_avg(tmp_path):
    """180 then 60 over two visits — 240 points, 6 darts, 120.0."""
    th = [{"score": "T20", "sector": 20, "ring": "triple", "round": 1} for _ in range(3)]
    th += [{"score": "S20", "sector": 20, "ring": "single", "round": 2} for _ in range(3)]
    c = _comps(_seed(tmp_path, "count_up", th,
                     summary={"game": "count_up", "score": 240, "three_dart_avg": 120.0},
                     metric=240.0))
    assert c["3-dart avg"]["value"] == 120.0
    assert set(c) == {"Darts", "3-dart avg"}


def test_count_up_avg_falls_back_to_the_throws(tmp_path):
    th = [{"score": "T20", "sector": 20, "ring": "triple", "round": 1} for _ in range(3)]
    c = _comps(_seed(tmp_path, "count_up", th, summary={"game": "count_up", "score": 180},
                     metric=180.0))
    assert c["3-dart avg"]["value"] == 180.0


def test_count_up_with_no_darts(tmp_path):
    c = _comps(_seed(tmp_path, "count_up", [], summary={"game": "count_up", "score": 0},
                     metric=0.0))
    assert c["Darts"]["value"] == 0 and c["3-dart avg"]["value"] is None


def test_hs3_visit_avg_is_the_mean_not_the_best(tmp_path):
    """The hero is the best visit (180); the companion is the mean of the three (100.0)."""
    th: list[dict] = [{"score": "T20", "sector": 20, "ring": "triple", "round": 1} for _ in range(3)]
    th += [{"score": "S20", "sector": 20, "ring": "single", "round": 2} for _ in range(3)]
    th += [{"score": "T20", "sector": 20, "ring": "triple", "round": 3},
           {"score": "MISS", "sector": None, "ring": "miss", "round": 3},
           {"score": "MISS", "sector": None, "ring": "miss", "round": 3}]
    c = _comps(_seed(tmp_path, "hs3", th, summary={"game": "hs3", "score": 180}, metric=180.0))
    assert c["Visit avg"]["value"] == 100.0        # (180 + 60 + 60) / 3
    assert c["Visit avg"]["sub"] == "of 3"
    assert set(c) == {"Darts", "Visit avg"}


def test_hs3_with_no_darts(tmp_path):
    c = _comps(_seed(tmp_path, "hs3", [], summary={"game": "hs3", "score": 0}, metric=0.0))
    assert c["Visit avg"]["value"] == "—" and c["Visit avg"]["sub"] is None


# --- the generic tail -------------------------------------------------------------------------

def test_an_unknown_mode_gets_darts_only(tmp_path):
    """No Variant, no Goal — a future mode with no branch says the one thing that is always
    true, and the direction of the score rides on hero.lower_better."""
    th = [{"score": "T20", "sector": 20, "ring": "triple"}]
    store = _seed(tmp_path, "some_future_mode", th, config={"variant": "wild"},
                  summary={"game": "some_future_mode", "score": 60}, metric=60.0)
    blk = recap.build_recap(store, "r1")["by_player"]["ann"]
    assert [c["label"] for c in blk["companions"]] == ["Darts"]
    assert blk["hero"]["lower_better"] is False


def test_an_unknown_lower_better_mode_still_points_the_arrow(tmp_path):
    store = _seed(tmp_path, "some_future_mode", [], summary={"game": "some_future_mode"},
                  metric=12.0, kind="lower_better")
    blk = recap.build_recap(store, "r1")["by_player"]["ann"]
    assert blk["hero"]["lower_better"] is True and blk["hero"]["value"] == 12.0


# --- helpers ----------------------------------------------------------------------------------

def test_top_lines_ranks_then_breaks_ties_in_board_order():
    assert tm.top_lines({17: 11, 5: 8, "Bull": 7, 1: 2}) == ["17 · 11", "5 · 8", "Bull · 7"]
    assert tm.top_lines({"Bull": 3, 20: 3, 1: 3}) == ["1 · 3", "20 · 3", "Bull · 3"]
    assert tm.top_lines({}) == []
    assert tm.top_lines({7: 1}) == ["7 · 1"]


def test_top_lines_drops_numbers_that_scored_nothing():
    """A "best numbers" list must not name a number worth 0 — a short or bad Around the World
    game used to render `3 · 0` as its third line."""
    assert tm.top_lines({20: 6, 5: 0, 1: 0}) == ["20 · 6"]
    assert tm.top_lines({20: 0, 5: 0}) == []
    # fewer than three scoring numbers -> a shorter list, never padded with zeros
    assert tm.top_lines({20: 6, 19: 2, 3: 0, 7: 0}) == ["20 · 6", "19 · 2"]


def test_pct_tile_shape():
    assert tm.pct_tile("Hit %", 21, 47) == {"label": "Hit %", "value": "45%", "sub": "21/47"}
    assert tm.pct_tile("Hit %", 0, 0) == {"label": "Hit %", "value": "—", "sub": None}


def test_lines_tile_omits_value_when_it_has_lines():
    assert tm.lines_tile("Hardest", ["1 · 2"]) == {"label": "Hardest", "lines": ["1 · 2"]}
    assert tm.lines_tile("Hardest", []) == {"label": "Hardest", "value": "—", "sub": None}


def test_ctx_of_survives_a_raw_json_string():
    assert tm.ctx_of({"context": '{"target": 7}'}) == {"target": 7}
    assert tm.ctx_of({"context": "not json"}) == {}
    assert tm.ctx_of({}) == {}


# --- cross-check: recap predicate == the game's own verdict ------------------------------------

_MIXED = [
    ("T20", 20, "triple"), ("D20", 20, "double"), ("S20", 20, "single"),
    ("T5", 5, "triple"), ("D5", 5, "double"), ("S5", 5, "single"),
    ("T1", 1, "triple"), ("D1", 1, "double"), ("S1", 1, "single"),
    ("BULL", None, "bull"), ("25", None, "25"), ("MISS", None, "miss"),
    ("T12", 12, "triple"), ("D12", 12, "double"), ("S12", 12, "single"),
    ("T19", 19, "triple"), ("D19", 19, "double"), ("S19", 19, "single"),
]


def _long_script(n):
    return [_MIXED[i % len(_MIXED)] for i in range(n)]


@pytest.mark.parametrize("variant", ["any", "doubles", "triples"])
def test_clock_predicate_matches_the_game(variant):
    for row, hit in _drive(AroundTheClock(variant=variant), _long_script(200)):
        assert tm.clock_hit(row, variant) is hit, (variant, row)


def test_world_points_match_the_game():
    g = AroundTheWorld()
    for row, hit in _drive(g, _long_script(200)):
        assert (tm.world_points(row)[0] > 0) is hit, row


def test_bobs_predicate_matches_the_game():
    for row, hit in _drive(Bobs27(), _long_script(200)):
        assert tm.bobs_hit(row) is hit, row


def test_shanghai_predicate_matches_the_game():
    for row, hit in _drive(Shanghai(), _long_script(100)):
        assert tm.shanghai_hit(row) is hit, row


def test_routes_predicate_matches_the_game():
    for row, hit in _drive(CheckoutRoutes(), _long_script(200)):
        assert tm.routes_hit(row) is hit, row


def test_jdc_predicate_matches_the_game():
    for row, hit in _drive(JDC(), _long_script(200)):
        assert tm.jdc_hit(row) is hit, row


def test_bermuda_predicate_matches_the_game():
    for row, hit in _drive(Bermuda(), _long_script(200)):
        assert tm.bermuda_hit(row) is hit, row


def test_checkout_attempts_match_the_games_own_round_count():
    """Drive the real Checkout ladder and let it decide what an attempt is."""
    g = Checkout()
    rows = [row for row, _hit in _drive(g, _long_script(120))]
    live = [{**r, "round_idx": 0} for r in rows]         # one physical visit id: the hard case
    made, attempts = tm.checkout_made_attempts(live, None)
    assert attempts == g.round_idx + (1 if g.dart_in_visit else 0)
    assert attempts > 1                                   # and NOT the single round_idx
