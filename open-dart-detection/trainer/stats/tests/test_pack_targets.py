"""The Targets block on the Stats page of the target drills."""
import math
import random
from datetime import datetime

from calibration import board_model as bm
from trainer.stats import packs as P
from trainer.stats.packs.targets import COLS
from trainer.stats.window import Slices, Unit

WEEK = 7 * 86400.0
T0 = datetime(2026, 11, 18, 12, 0).timestamp()       # a Wednesday


def _xy(number, r, off_deg=0.0):
    a = math.radians(90.0 - 18.0 * bm.SECTOR_ORDER.index(number) - off_deg)
    return r * math.cos(a), r * math.sin(a)


def _dart(target, r, off=0.0, ts=T0, ring_wanted="double", **extra):
    x, y = _xy(target, r, off)
    s = bm.score_at(x, y)
    ring = "miss" if s == "MISS" else {"S": "single", "D": "double", "T": "triple"}[s[0]]
    t = {"score": s, "ring": ring, "sector": None if s == "MISS" else int(s[1:]), "x_mm": x, "y_mm": y,
         "proposed_x_mm": x, "proposed_y_mm": y, "corrected": 0, "late_add": 0,
         "voided": False, "round_idx": 1, "captured_ts": ts,
         "context": {"target": target, "target_ring": ring_wanted}}
    t.update(extra)
    return t


def _d16(hits, misses, ts=T0):
    return [_dart(16, 166.0, ts=ts)] * hits + [_dart(16, 173.0, ts=ts)] * misses


def _slices(current, before=(), mode="bobs_27", variant=None):
    def unit(i, throws):
        return Unit(key="g%d" % i, mode=mode, variant=variant, throws=list(throws),
                    ended_ts=max([t["captured_ts"] for t in throws] or [0.0]), complete=True, metric=1.0)
    old = [unit(i, th) for i, th in enumerate(before)]
    cur = [unit(100 + i, th) for i, th in enumerate(current)]
    return Slices(unit="games", n=len(cur), current=cur, previous=old[-len(cur):], career=old + cur,
                  trend_ok=False, excluded_incomplete=0)


def _section(sl, mode="bobs_27", variant=None):
    secs = P.pack_for(mode)(sl, {"mode": mode, "variant": variant, "metric_kind": "higher_better"})
    return next((s for s in secs if s["key"] == "targets"), None)


def _table(sec):
    return next(b for b in sec["blocks"] if b["kind"] == "table")


def _rows(sec):
    return {r[0]: r for r in _table(sec)["rows"]}


def _notes(sec):
    """Every word of the notes, the line shown and the part behind "How it is counted"."""
    return " ".join(b["text"] + " " + b.get("more", "") for b in sec["blocks"] if b["kind"] == "note")


def test_the_target_drills_have_the_block_and_no_other_mode_does():
    for mode in ("around_the_clock", "around_the_world", "jdc", "bobs_27", "checkout_routes",
                 "treble20", "treble20_until"):
        assert _section(_slices([_d16(1, 1)], mode=mode), mode) is not None, mode
    for mode in ("shanghai", "bermuda", "count_up", "x01", "hs3", "group_builder", "checkout",
                 "finishing50"):
        assert _section(_slices([_d16(1, 1)], mode=mode), mode) is None, mode


def test_one_row_per_target_with_every_figure_and_the_count_under_it():
    darts = (_d16(8, 6) + [_dart(16, 190.0)] + [_dart(16, 158.0)] * 3 + [_dart(16, 166.0, 12.0)] * 2
             + [_dart(8, 166.0)] * 2)
    sec = _section(_slices([darts]))
    t = _table(sec)
    assert t["cols"] == COLS == ["Target", "Darts", "Hit %", "vs before", "Miss", "vs before", "Misses go"]
    assert t["wide"] is True and t["widest"] == 6 and len(t["grow"]) == len(COLS)
    assert [r[0] for r in t["rows"]] == ["All", "D8", "D16"]
    assert _rows(sec)["D16"] == [
        "D16", "20",
        {"v": "40%", "sub": "8/20", "tone": None},
        {"v": None, "sub": "20 v 0", "tone": None},
        {"v": "3.5 mm", "sub": "12 measured", "tone": None},
        {"v": None, "sub": "12 v 0", "tone": None},
        {"v": "in 25% · out 58% · wrong 17%", "sub": "of 12", "tone": None},
    ]


def test_a_cell_without_enough_darts_is_a_dash_with_its_count_never_a_zero():
    row = _rows(_section(_slices([_d16(0, 4)])))["D16"]
    assert row[1] == "4"
    assert row[2] == {"v": None, "sub": "0/4", "tone": None}
    assert row[4] == {"v": None, "sub": "4 measured", "tone": None}
    assert row[3]["v"] is None and row[5]["v"] is None and row[6]["v"] is None


def test_the_wrong_number_is_named():
    row = _rows(_section(_slices([[_dart(16, 166.0, 12.0)] * 10])))["D16"]
    assert row[6] == {"v": "in 0% · out 0% · wrong 100%", "sub": "of 10 · wrong mostly 8", "tone": None}


def test_the_arrow_compares_this_window_with_as_many_darts_thrown_just_before():
    """Ten games a side: the hit arrow tests with the game as the unit (5 games at least)."""
    def worse(ts):      # 12 of 60 in ten games
        return [_d16(1, 5, ts=ts)] * 8 + [_d16(2, 4, ts=ts)] * 2
    old = [_d16(40, 0, ts=T0 - 9 * WEEK)] + worse(T0 - WEEK)            # the 60 just before: 20 %
    row = _rows(_section(_slices([_d16(4, 2)] * 10, before=old)))["D16"]
    assert row[3] == {"v": "▲ 47", "sub": "60 v 60", "tone": "up"}
    row = _rows(_section(_slices(worse(T0), before=[_d16(4, 2, ts=T0 - WEEK)] * 10)))["D16"]
    assert row[3] == {"v": "▼ 47", "sub": "60 v 60", "tone": "down"}
    # the same 60 darts against 60 in ONE game before: one game is no evidence of a change
    row = _rows(_section(_slices([_d16(4, 2)] * 10, before=[_d16(12, 48, ts=T0 - WEEK)])))["D16"]
    assert row[3] == {"v": None, "sub": "60 v 60", "tone": None}


def test_no_arrow_on_too_few_darts_or_a_gap_chance_explains_only_the_counts():
    row = _rows(_section(_slices([_d16(29, 0)], before=[_d16(0, 60, ts=T0 - WEEK)])))["D16"]
    assert row[3] == {"v": None, "sub": "29 v 29", "tone": None}
    row = _rows(_section(_slices([_d16(24, 36)], before=[_d16(18, 42, ts=T0 - WEEK)])))["D16"]
    assert row[3] == {"v": None, "sub": "60 v 60", "tone": None}


def test_darts_left_out_are_counted_in_a_line():
    bounce = _dart(16, 100.0, bounce=1, x_mm=None, y_mm=None, ring="miss", score="MISS")
    blank = dict(_dart(16, 100.0), context={})
    no_point = _dart(16, 150.0, x_mm=None, y_mm=None)
    tapped = _dart(16, 150.0, corrected=1)
    sec = _section(_slices([_d16(1, 1) + [bounce, bounce, blank, no_point, tapped]]))
    assert _rows(sec)["D16"][1] == "4"          # one target: its row alone, no "All"
    assert _rows(sec)["D16"][4]["sub"] == "1 measured"
    assert "3 darts not counted: 2 bounce-outs, 1 without a target." in _notes(sec)
    assert "2 missed darts not measured (corrected, added by hand or without a resting point): in the hit rate, not in the mm." in _notes(sec)
    assert "not counted" not in _notes(_section(_slices([_d16(1, 1)])))


def test_games_played_before_count_with_nothing_migrated():
    """Rows as the games have written them since they stamped a target: computed on read."""
    old_clock = dict(_dart(5, 166.0), context={"target": 5, "variant": "doubles"})
    sec = _section(_slices([[old_clock]], mode="around_the_clock", variant="doubles"), "around_the_clock", "doubles")
    assert _rows(sec)["D5"][2]["sub"] == "1/1"


def test_the_week_chart_has_the_hit_rate_and_the_darts_of_every_week():
    old = [_d16(10, 30, ts=T0 - 2 * WEEK), _d16(1, 4, ts=T0 - WEEK)]
    sec = _section(_slices([_d16(6, 6)], before=old))
    h = next(b for b in sec["blocks"] if b["kind"] == "histogram")
    assert h["chart"] == "hit"
    assert [(b["label"], b["count"], b["top"], b["pct"], b["hot"], b["hollow"]) for b in h["bins"]] == [
        ("2 Nov", 40, "25%", 25, True, False),
        ("9 Nov", 5, None, None, False, True),           # under 10 darts: no figure
        ("16 Nov", 12, "50%", 50, False, True),         # under 30: hollow
    ]
    assert "hollow" in h["caption"]


def test_an_empty_window_says_so():
    sec = _section(_slices([[]]))
    assert [b["kind"] for b in sec["blocks"]] == ["note"]
    assert "No darts at a target" in _notes(sec)


def test_no_copy_with_a_long_dash():
    sec = _section(_slices([_d16(8, 12) + [_dart(16, 100.0, bounce=1)]], before=[_d16(1, 1, ts=T0 - WEEK)]))
    text = _notes(sec) + " ".join(b["caption"] for b in sec["blocks"] if b["kind"] == "histogram")
    assert "—" not in text and "–" not in text


# --- the distance arrow and the weekly miss  ------------------------------

def _games(rnd, sigma, games, ts, per_game=6, target=16):
    """`games` games of `per_game` darts at a double, Gaussian scatter `sigma` mm round its middle."""
    cx, cy = _xy(target, 166.0)
    out = []
    for _ in range(games):
        game = []
        for _ in range(per_game):
            x, y = cx + rnd.gauss(0, sigma), cy + rnd.gauss(0, sigma)
            game.append(_dart(target, math.hypot(x, y), ts=ts, x_mm=x, y_mm=y, proposed_x_mm=x, proposed_y_mm=y))
        out.append(game)
    return out


def _scored(game):
    """The helper's darts sit on the centre line; these do not, so score them where they lie."""
    out = []
    for t in game:
        s = bm.score_at(t["x_mm"], t["y_mm"])
        ring = "miss" if s == "MISS" else {"S": "single", "D": "double", "T": "triple"}[s[0]]
        out.append(dict(t, score=s, ring=ring, sector=None if s == "MISS" else int(s[1:])))
    return out


def _missed(games):
    return sum(1 for g in games for t in g if t["score"] != "D16")


def test_the_miss_arrow_says_closer_or_further_in_mm_with_the_measured_misses_of_both_sides():
    rnd = random.Random(3)
    old = [_scored(g) for g in _games(rnd, 19.0, 50, T0 - WEEK)]
    new = [_scored(g) for g in _games(rnd, 11.0, 50, T0)]
    row = _rows(_section(_slices(new, before=old)))["D16"]
    assert row[5]["tone"] == "up" and row[5]["v"].startswith("▲ ") and row[5]["v"].endswith(" mm")
    assert row[5]["sub"] == "closer · %d v %d" % (_missed(new), _missed(old))
    row = _rows(_section(_slices(old, before=new)))["D16"]
    assert row[5]["tone"] == "down" and row[5]["v"].startswith("▼ ") and row[5]["sub"].startswith("further · ")


def test_without_enough_games_the_miss_arrow_is_a_dash_with_the_two_counts():
    rnd = random.Random(3)
    old = [_scored(g) for g in _games(rnd, 19.0, 4, T0 - WEEK, per_game=75)]     # 4 games a side
    new = [_scored(g) for g in _games(rnd, 11.0, 4, T0, per_game=75)]
    row = _rows(_section(_slices(new, before=old)))["D16"]
    assert row[5]["v"] is None and row[5]["tone"] is None
    assert row[5]["sub"] == "%d v %d" % (_missed(new), _missed(old)) and _missed(new) >= 30


def test_the_week_chart_of_the_miss_has_the_median_and_the_measured_misses_of_every_week():
    old = [[_dart(16, 176.0, ts=T0 - 2 * WEEK)] * 30 + [_dart(16, 166.0, ts=T0 - 2 * WEEK)] * 9,
           [_dart(16, 190.0, ts=T0 - WEEK, corrected=1)] * 12 + [_dart(16, 171.0, ts=T0 - WEEK)] * 4]
    sec = _section(_slices([[_dart(16, 173.0)] * 12], before=old))
    charts = [b for b in sec["blocks"] if b["kind"] == "histogram"]
    assert [c["chart"] for c in charts] == ["hit", "miss"]
    assert [(b["label"], b["count"], b["top"], b["pct"], b["hot"], b["hollow"]) for b in charts[1]["bins"]] == [
        ("2 Nov", 30, "6.0", 6.0, True, False),
        ("9 Nov", 4, None, None, False, True),            # 12 corrected misses are not measured
        ("16 Nov", 12, "3.0", 3.0, False, True),          # under 30 measured misses: hollow
    ]
    assert "measured misses" in charts[1]["caption"] and "mm" in charts[1]["caption"]


def test_the_note_says_what_the_miss_arrow_is_tested_on():
    text = _notes(_section(_slices([_d16(8, 12)])))
    assert "30 measured misses" in text and "5 games" in text and "2 mm" in text
    assert "30 darts and 5 games on each side" in text and "the game as the unit" in text
    assert "new calibration" in text


def test_the_all_row_is_tested_on_its_own_and_the_targets_share_the_cut(monkeypatch):
    """Coach the All row (the player's progress) was Bonferroni-corrected with
    every target row, so 21 rows it is not cut its power ~10x. It is now one test at the full cut;
    the target rows share the cut among themselves."""
    from trainer.stats import target_miss as tm
    seen = {"hit": [], "mm": []}
    real_trend, real_dist = tm.trend, tm.dist_trend
    monkeypatch.setattr(tm, "trend", lambda a, b, t: (seen["hit"].append(t), real_trend(a, b, t))[1])
    monkeypatch.setattr(tm, "dist_trend", lambda a, b, t: (seen["mm"].append(t), real_dist(a, b, t))[1])
    games = [[_dart(n, (150.0, 166.0, 180.0)[k % 3] + k % 4, ts=T0 + g) for n in (16, 8, 4) for k in range(12)]
             for g in range(12)]
    _section(_slices(games[6:], games[:6]))
    for kind in ("hit", "mm"):
        assert seen[kind][0] == 1, kind                  # the All row
        assert set(seen[kind][1:]) == {3}, kind          # three targets, each testable


def test_the_footnote_is_two_short_lines_and_the_method_is_one_tap_away():
    """Read from the oche, 3 m from the tablet (~180 words of fine print under
    the table). The shown line stays short; the full method is the note's `more`."""
    sec = _section(_slices([_d16(8, 12)]))
    foot = [b for b in sec["blocks"] if b["kind"] == "note" and b.get("more")]
    assert len(foot) == 1
    assert len(foot[0]["text"].split()) <= 40
    assert "the game as the unit" in foot[0]["more"] and "tested on its own" in foot[0]["more"]


def test_one_target_in_the_window_is_one_row_not_all_and_itself():
    rows = _rows(_section(_slices([_d16(4, 6)])))
    assert list(rows) == ["D16"]
