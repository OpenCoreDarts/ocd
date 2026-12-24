"""The drills' own Stats packs: Treble 20, Group Builder, the checkout ladders."""
import math
from datetime import datetime

from calibration import board_model as bm
from trainer.stats import packs as P
from trainer.stats import target_miss
from trainer.stats.packs.blocks import BLOCK_KINDS
from trainer.stats.window import Slices, Unit
from trainer.stats.x01_metrics import double_number

T0 = datetime(2026, 11, 18, 12, 0).timestamp()


def _xy(number, r, off_deg=0.0):
    a = math.radians(90.0 - 18.0 * bm.SECTOR_ORDER.index(number) - off_deg)
    return r * math.cos(a), r * math.sin(a)


def _dart(number, r, off=0.0, ts=T0, ctx=None, rnd=1, **extra):
    x, y = _xy(number, r, off)
    s = bm.score_at(x, y)
    ring = "miss" if s == "MISS" else {"S": "single", "D": "double", "T": "triple"}.get(s[0], "bull")
    t = {"score": s, "ring": ring, "sector": None if s in ("MISS", "BULL", "25") else int(s[1:]),
         "x_mm": x, "y_mm": y, "proposed_x_mm": x, "proposed_y_mm": y, "corrected": 0,
         "late_add": 0, "voided": False, "round_idx": rnd, "captured_ts": ts,
         "context": dict(ctx or {})}
    t.update(extra)
    return t


def _slices(games, mode, metrics=None):
    units = [Unit(key="g%d" % i, mode=mode, variant=None, throws=list(th),
                  ended_ts=max([t["captured_ts"] for t in th] or [0.0]), complete=True,
                  metric=(metrics[i] if metrics else 1.0))
             for i, th in enumerate(games)]
    return Slices(unit="games", n=len(units), current=units, previous=[], career=units,
                  trend_ok=False, excluded_incomplete=0)


def _pack(sl, mode):
    secs = P.pack_for(mode)(sl, {"mode": mode, "variant": None, "metric_kind": None})
    for s in secs:
        assert all(b["kind"] in BLOCK_KINDS for b in s["blocks"])
    return {s["key"]: s for s in secs}


def _tiles(sec):
    return {i["label"]: i for b in sec["blocks"] if b["kind"] == "tiles" for i in b["items"]}


def _notes(sec):
    return " ".join(b["text"] for b in sec["blocks"] if b["kind"] == "note")


# --- Treble 20 ------------------------------------------------------------------------------

def _t20(hits, misses, **kw):
    ctx = {"target": 20, "target_ring": "triple"}
    return ([_dart(20, 103.0, ctx=ctx, **kw)] * hits
            + [_dart(20, 103.0, off=12.0 + 0.1 * i, ctx=ctx, **kw) for i in range(misses)])


def test_treble20_registers_its_own_pack_and_both_modes_get_targets():
    for mode in ("treble20", "treble20_until"):
        assert P.pack_for(mode) is not P.generic_pack
        assert mode in target_miss.MODES


def test_treble20_summary_keeps_the_games_score_and_adds_the_hit_rate():
    secs = _pack(_slices([_t20(3, 27), _t20(6, 24)], "treble20", [3.0, 6.0]), "treble20")
    t = _tiles(secs["summary"])
    assert t["Avg hits"]["value"] == 4.5 and t["Best"]["value"] == 6.0
    assert t["Hit %"]["value"] == 15.0
    until = _tiles(_pack(_slices([_t20(3, 27), _t20(3, 9)], "treble20_until", [30.0, 12.0]),
                         "treble20_until")["summary"])
    assert until["Avg darts"]["value"] == 21.0 and until["Best"]["value"] == 12.0  # lower better


def test_treble20_targets_card_is_one_t20_row():
    sec = _pack(_slices([_t20(3, 27)], "treble20"), "treble20")["targets"]
    rows = next(b for b in sec["blocks"] if b["kind"] == "table")["rows"]
    assert [r[0] for r in rows] == ["T20"]
    assert rows[0][2]["sub"] == "3/30"


def test_treble20_groups_against_its_own_treble_from_readings_only():
    darts = _t20(5, 20)
    tapped = [dict(d, corrected=1) for d in _t20(0, 30)]
    acc = _pack(_slices([darts + tapped], "treble20"), "treble20")["accuracy"]
    board = next(b for b in acc["blocks"] if b["kind"] == "board")
    assert [o["target_label"] for o in board["overlays"]] == ["T20"]
    assert board["aim"]["inferred"] is False
    assert "30 corrected, hand-added or restored darts count for the hit rate" in _notes(acc)
    # too few readings: no group drawn, and the note says what it needs
    acc = _pack(_slices([_t20(1, 5) + tapped], "treble20"), "treble20")["accuracy"]
    board = next(b for b in acc["blocks"] if b["kind"] == "board")
    assert board["overlays"] == [] and "needs 10 darts" in _notes(acc)


# --- Group Builder --------------------------------------------------------------------------

def _round(rnd, spread_deg, ts, **extra):
    ctx = {"target": 20, "target_ring": "segment"}
    return [_dart(20, 130.0, off=k * spread_deg, ts=ts + k, ctx=ctx, rnd=rnd, **extra) for k in range(3)]


def test_group_builder_leaves_the_no_score_game_out_of_the_score():
    games = [_round(1, 2.0, T0), _round(2, 2.0, T0 + 10), _round(3, 2.0, T0 + 20)]
    sec = _pack(_slices(games, "group_builder", [20.0, 999.0, None]), "group_builder")["summary"]
    t = _tiles(sec)
    assert t["Avg best spread"]["value"] == 20.0 and t["Best spread"]["value"] == 20.0
    assert "2 games without a full round left out of the score" in _notes(sec)


def test_group_builder_median_round_spread_is_over_measured_three_dart_rounds():
    good = _round(1, 2.0, T0)                                  # ~9 mm
    tapped = [dict(d, corrected=1) for d in _round(2, 4.0, T0 + 10)]
    short = _round(3, 8.0, T0 + 20)[:2]                        # a bounce-out round
    secs = _pack(_slices([good + tapped + short], "group_builder", [9.0]), "group_builder")
    t = _tiles(secs["summary"])
    x0, y0 = _xy(20, 130.0)
    x2, y2 = _xy(20, 130.0, 4.0)
    assert t["Median round spread"]["value"] == round(math.hypot(x0 - x2, y0 - y2), 1)
    assert "2 rounds left out" in _notes(secs["summary"])
    assert t["In target"]["value"] == 100.0


def test_group_builder_weekly_chart_is_the_shorter_is_better_kind():
    games = [_round(r, 2.0, T0 + 60 * r) for r in range(5)]
    sec = _pack(_slices(games, "group_builder", [9.0] * 5), "group_builder")["accuracy"]
    hist = next(b for b in sec["blocks"] if b["kind"] == "histogram")
    assert hist["chart"] == "miss" and hist["bins"][-1]["count"] == 5
    assert hist["bins"][-1]["top"] is not None and hist["bins"][-1]["hollow"]


# --- the checkout ladders -------------------------------------------------------------------

def _attempt(number, left, made, rnd):
    """One attempt at `number` that reaches a double with `left` (D<left/2>), made or not."""
    ctx0 = {"checkout_number": number, "darts_left": 3, "remaining_before": number,
            "at_double": number == left, "double_target": "D%d" % (left // 2) if number == left else None}
    d1 = _dart(20, 130.0, ctx=ctx0, rnd=rnd)
    ctx = {"checkout_number": number, "darts_left": 2, "remaining_before": left,
           "at_double": True, "double_target": "BULL" if left == 50 else "D%d" % (left // 2),
           "checkout_made": made}
    n = 25 if left == 50 else left // 2
    d2 = _dart(n if n <= 20 else 20, 166.0 if made else 176.0, ctx=ctx, rnd=rnd)
    return [d1, d2]


def test_checkout_double_rate_reads_checkout_made_and_counts_the_bull_without_its_mm():
    darts = []
    for i in range(12):
        darts += _attempt(50, 32, made=i < 3, rnd=i)
    for i in range(10):
        darts += _attempt(60, 50, made=i == 0, rnd=20 + i)     # darts on 50: in the hit rate
    darts[1]["context"]["won"] = True                           # X01's flag means nothing here
    secs = _pack(_slices([darts], "finishing50", [60.0]), "finishing50")
    t = _tiles(secs["summary"])
    assert t["Double %"]["value"] == round(100 * 4 / 22, 1)
    assert t["Checkout %"]["value"] == round(100 * 4 / 22, 1)
    assert t["High checkout"]["value"] == 60
    fin = secs["finishing"]
    tables = [b for b in fin["blocks"] if b["kind"] == "table"]
    assert tables[0]["rows"][1] == ["41-60", "4/22", round(100 * 4 / 22, 1)]
    rows = {r[0]: r for r in tables[1]["rows"]}
    assert list(rows) == ["D16", "Bull"]
    assert rows["Bull"][2]["sub"] == "1/10"
    assert rows["Bull"][3] == {"v": None, "sub": None, "tone": None}   # no miss mm on 50
    assert rows["Bull"][4]["v"] is None                                  # no direction
    assert "Bull: 10 darts on 50, which can include set-up darts" in _notes(fin)
    assert "not measured" not in _notes(fin)        # a dart on 50 is not an unmeasured miss


def test_checkout_doubles_under_ten_darts_are_one_line():
    darts = []
    for i in range(3):
        darts += _attempt(41, 16, made=False, rnd=i)
    fin = _pack(_slices([darts], "checkout", [0.0]), "checkout")["finishing"]
    assert not [b for b in fin["blocks"] if b["kind"] == "table" and b["cols"][0] == "Double"]
    assert "1 other double, 3 darts" in _notes(fin)


def test_one_double_parser_and_each_caller_keeps_its_bull_policy():
    assert double_number("D16") == 16 and double_number(" d16 ") == 16 and double_number(16) == 16
    assert double_number("BULL") is None and double_number(True) is None and double_number(25) is None


def test_an_attempt_never_runs_on_into_the_next_game():
    from trainer.stats.packs.checkout import attempts
    g1 = _attempt(41, 16, made=False, rnd=1)
    g2 = [_attempt(42, 16, made=True, rnd=1)[1]]              # starts mid-attempt (darts_left 2)
    assert len(attempts(_slices([g1, g2], "checkout").current)) == 2


def test_a_bounce_out_on_50_is_counted_as_a_bounce_not_as_a_dart_on_50():
    darts = []
    for i in range(10):
        darts += _attempt(60, 50, made=False, rnd=i)
    bounced = _attempt(60, 50, made=False, rnd=50)
    bounced[1].update(bounce=1, x_mm=None, y_mm=None)
    fin = _pack(_slices([darts + bounced], "finishing50", [60.0]), "finishing50")["finishing"]
    assert "Bull: 10 darts on 50" in _notes(fin)
    assert "1 bounce-out at a double not counted" in _notes(fin)
