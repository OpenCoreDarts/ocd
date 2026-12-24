"""X01 pack, Scoring section: the visit-score distribution, the bands, the spread."""
from trainer.stats.packs.x01 import BANDS, x01_pack
from trainer.stats.window import Slices, Unit


def _dart(score, ring="triple", sector=20, rnd=1, ctx=None):
    return {"score": score, "ring": ring, "sector": sector, "round_idx": rnd,
            "voided": False, "bounce": False, "context": ctx or {},
            "x_mm": 0.0, "y_mm": 103.0, "captured_ts": 1.0}


def _visit(rnd, *scores, bust=False):
    out = []
    for i, s in enumerate(scores):
        ring = {"T": "triple", "D": "double", "S": "single"}.get(s[0], "miss")
        ctx = {"bust": True} if (bust and i == len(scores) - 1) else {}
        out.append(_dart(s, ring=ring, sector=int(s[1:]) if s[1:].isdigit() else 20,
                         rnd=rnd, ctx=ctx))
    return out


def _leg(key, darts, ts=1.0):
    return Unit(key=key, mode="x01", variant="501_do", throws=darts,
                ended_ts=ts, complete=True)


def _sl(cur, prev=()):
    prev = list(prev)
    return Slices(unit="legs", n=max(1, len(cur)), current=cur, previous=prev,
                  career=prev + cur, trend_ok=len(cur) >= 3 and len(prev) >= 3,
                  excluded_incomplete=0)


def _scoring(secs):
    return next(s for s in secs if s["key"] == "scoring")


def test_bands_are_the_fixed_eight_edges_shared_with_the_ui():
    assert BANDS == (0, 20, 40, 60, 80, 100, 140, 180)


def test_histogram_counts_visits_not_darts():
    darts = _visit(1, "T20", "T20", "T20") + _visit(2, "S20", "S20", "S20")
    sec = _scoring(x01_pack(_sl([_leg("a", darts)]), {}))
    hist = next(b for b in sec["blocks"] if b["kind"] == "histogram")
    counts = {b["label"]: b["count"] for b in hist["bins"]}
    assert counts["180"] == 1        # 60+60+60
    assert counts["60"] == 1         # 20+20+20 lands in the 60-79 bin
    assert sum(counts.values()) == 2


def test_a_busted_visit_contributes_nothing_to_the_distribution():
    darts = _visit(1, "T20", "T20", "T20", bust=True)
    sec = _scoring(x01_pack(_sl([_leg("a", darts)]), {}))
    hist = next(b for b in sec["blocks"] if b["kind"] == "histogram")
    assert sum(b["count"] for b in hist["bins"]) == 0


def test_bands_table_rows_are_ordered_high_to_low():
    darts = _visit(1, "T20", "T20", "T20") + _visit(2, "S20", "S20", "S20")
    sec = _scoring(x01_pack(_sl([_leg("a", darts)]), {}))
    tbl = next(b for b in sec["blocks"] if b["kind"] == "table")
    assert [r[0] for r in tbl["rows"]] == ["180", "140+", "100+", "60+", "under 40"]


def test_band_row_carries_a_delta_against_the_previous_window():
    cur = [_leg("c%d" % i, _visit(1, "T20", "T20", "T20"), ts=100.0 + i) for i in range(3)]
    prev = [_leg("p%d" % i, _visit(1, "S1", "S1", "S1"), ts=float(i)) for i in range(3)]
    tbl = next(b for b in _scoring(x01_pack(_sl(cur, prev), {}))["blocks"]
               if b["kind"] == "table")
    row180 = next(r for r in tbl["rows"] if r[0] == "180")
    assert row180[1] == 3 and row180[2] == "+3"


def test_band_deltas_are_blank_below_the_trend_floor():
    tbl = next(b for b in _scoring(x01_pack(_sl([_leg("a", _visit(1, "T20", "T20", "T20"))]), {}))["blocks"]
               if b["kind"] == "table")
    assert all(r[2] == "" for r in tbl["rows"])


def test_spread_tile_is_the_population_stdev_of_visit_totals():
    darts = (_visit(1, "T20", "T20", "T20")      # 180
             + _visit(2, "S20", "S20", "S20"))   # 60
    sec = _scoring(x01_pack(_sl([_leg("a", darts)]), {}))
    spread = next(i for b in sec["blocks"] if b["kind"] == "tiles"
                  for i in b["items"] if i["label"] == "Spread")
    assert spread["value"] == 60.0               # pstdev([180, 60])


def test_scoring_section_survives_an_empty_window():
    sec = _scoring(x01_pack(_sl([]), {}))
    hist = next(b for b in sec["blocks"] if b["kind"] == "histogram")
    assert all(b["count"] == 0 for b in hist["bins"])


def test_n_plus_rows_count_n_or_more():
    """every row whose
    label ends in + counts that score or more. The histogram above it stays one bin per visit."""
    darts = (_visit(1, "T20", "T20", "T20") + _visit(2, "T20", "T20", "S20")      # 180, 140
             + _visit(3, "T20", "S20", "S20") + _visit(4, "S20", "S20", "S20"))    # 100, 60
    sec = _scoring(x01_pack(_sl([_leg("a", darts)]), {}))
    tbl = next(b for b in sec["blocks"] if b["kind"] == "table")
    assert {r[0]: r[1] for r in tbl["rows"]} == {"180": 1, "140+": 2, "100+": 3, "60+": 4, "under 40": 0}
    hist = next(b for b in sec["blocks"] if b["kind"] == "histogram")
    assert sum(b["count"] for b in hist["bins"]) == 4


def test_band_deltas_are_blank_by_time_range():
    """a few days against a whole month — a difference of raw visit COUNTS says nothing."""
    cur = [_leg("c%d" % i, _visit(1, "T20", "T20", "T20"), ts=100.0 + i) for i in range(3)]
    prev = [_leg("p%d" % i, _visit(1, "S1", "S1", "S1"), ts=float(i)) for i in range(3)]
    sl = Slices(unit="legs", n=3, current=cur, previous=prev, career=prev + cur, trend_ok=True,
                excluded_incomplete=0, period=True)
    tbl = next(b for b in _scoring(x01_pack(sl, {}))["blocks"] if b["kind"] == "table")
    assert all(r[2] == "" for r in tbl["rows"])
