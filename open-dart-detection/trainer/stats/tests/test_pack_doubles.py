"""All Doubles and All X01's By setting table."""
import math

from calibration import board_model as bm
from trainer.stats import packs as P
from trainer.stats import window as w
from trainer.stats.packs.blocks import BLOCK_KINDS
from trainer.stats.window import Slices, Unit

T0 = 1_790_000_000.0


def _xy(number, r):
    a = math.radians(90.0 - 18.0 * bm.SECTOR_ORDER.index(number))
    return r * math.cos(a), r * math.sin(a)


def _at(number, made, ctx=None, r=None, **extra):
    """A dart at D<number> (25: the bull) — made lies in the bed, a miss 6 mm outside it."""
    if number == 25:
        x, y = (0.0, 3.0) if made else (0.0, 30.0)
        s = "BULL" if made else "S20"
    else:
        x, y = _xy(number, r if r is not None else (166.0 if made else 176.0))
        s = bm.score_at(x, y)
    ring = "miss" if s == "MISS" else {"S": "single", "D": "double", "T": "triple"}.get(s[0], "bull")
    t = {"score": s, "ring": ring, "sector": None if s in ("MISS", "BULL", "25") else int(s[1:]),
         "x_mm": x, "y_mm": y, "proposed_x_mm": x, "proposed_y_mm": y, "corrected": 0,
         "late_add": 0, "voided": False, "round_idx": 1, "captured_ts": T0,
         "context": dict(ctx or {})}
    t.update(extra)
    return t


def _finish(number, made, **ctx):
    dt = "BULL" if number == 25 else "D%d" % number
    return _at(number, made, {"at_double": True, "double_target": dt, "won": made, **ctx})


def _bobs(number, made):
    return _at(number, made, {"target": "Bull" if number == 25 else number, "target_ring": "double"})


def _unit(key, mode, throws, variant=None, online=False, ts=T0):
    return Unit(key=key, mode=mode, variant=variant, throws=list(throws), ended_ts=ts,
                complete=True, metric=1.0, online=online)


def _sl(units):
    return Slices(unit="games", n=len(units), current=units, previous=[], career=units,
                  trend_ok=False, excluded_incomplete=0)


def _pack(units):
    secs = P.pack_for("doubles")(_sl(units), {"mode": "doubles", "variant": None})
    for s in secs:
        assert all(b["kind"] in BLOCK_KINDS for b in s["blocks"])
    return {s["key"]: s for s in secs}


def _table(sec):
    return next(b for b in sec["blocks"] if b["kind"] == "table")


def test_all_doubles_is_offered_for_modes_that_stamp_a_double_only():
    units = [_unit("a", "x01", [_finish(16, True)], "501_do"),
             _unit("b", "x01", [], "501_so"), _unit("c", "count_up", [])]
    keys = [e["key"] for e in w.available(units)]
    assert w.POOLED_DOUBLES in keys
    assert [e["units"] for e in w.available(units) if e["key"] == w.POOLED_DOUBLES] == [1]
    assert not w.has_doubles(_unit("d", "around_the_clock", [], "any"))
    assert w.has_doubles(_unit("e", "around_the_clock", [], "doubles"))


def test_a_match_is_one_game_of_all_doubles():
    legs = [_unit("m#leg1", "match501", [_finish(16, False)], "501_do", ts=T0),
            _unit("m#leg2", "match501", [_finish(8, True)], "501_do", ts=T0 + 9)]
    sl = w.select(legs + [_unit("s", "x01", [_finish(20, True)], "501_do", ts=T0 + 20)],
                  w.POOLED_DOUBLES, 10)
    assert [u.key for u in sl.current] == ["m", "s"]
    assert len(sl.current[0].throws) == 2


def test_the_context_table_splits_the_darts_by_setting_and_names_pressure():
    units = [
        _unit("b", "bobs_27", [_bobs(16, True)] + [_bobs(16, False)] * 9),
        _unit("x", "x01", [_finish(16, False)] * 4, "501_do"),
        _unit("m", "match501", [_finish(16, True, pressure=True), _finish(16, False, pressure=False)],
              "501_do"),
        _unit("o", "match501", [_finish(8, False, pressure=True)], "501_do", online=True),
        _unit("c", "finishing50", [_at(16, True, {"at_double": True, "double_target": "D16",
                                                  "checkout_made": True})]),
    ]
    rows = {r[0]: r for r in _table(_pack(units)["context"])["rows"]}
    assert list(rows) == ["Double drills", "Checkout ladders", "Solo X01", "Match 501 · local",
                          "Match 501 · online", "Under pressure"]
    assert rows["Double drills"][1] == "10" and rows["Double drills"][2]["sub"] == "1/10"
    assert rows["Checkout ladders"][2]["sub"] == "1/1"
    assert rows["Under pressure"][2]["sub"] == "1/2"


def test_bull_on_50_counts_for_the_hit_rate_and_only_a_drill_measures_its_miss():
    x01 = _unit("x", "x01", [_finish(25, False)] * 12 + [_finish(25, True)], "501_do")
    sec = _pack([x01])["targets"]
    bull = {r[0]: r for r in _table(sec)["rows"]}["Bull"]
    assert bull[2]["sub"] == "1/13" and bull[4]["sub"] is None          # no miss measured
    assert "not measured" not in " ".join(b["text"] for b in sec["blocks"] if b["kind"] == "note")
    bobs = _unit("b", "bobs_27", [_bobs(25, False)] * 10 + [_bobs(25, True)])
    rows = {r[0]: r for r in _table(_pack([x01, bobs])["targets"])["rows"]}
    assert rows["Bull"][2]["sub"] == "2/24" and rows["Bull"][4]["sub"] == "10 measured"


def test_a_drill_dart_that_is_not_at_a_double_is_no_part_of_all_doubles():
    clock = _unit("c", "around_the_clock", [_at(5, True, {"target": 5, "target_ring": "segment"})],
                  "any")
    jdc = _unit("j", "jdc", [_at(5, True, {"target": 5, "part": "singles"}),
                             _at(16, True, {"target": 16, "part": "doubles"})])
    rows = _table(_pack([clock, jdc])["targets"])["rows"]
    assert [r[0] for r in rows] == ["D16"]


# --- All X01: By setting --------------------------------------------------------------------

def _x01_pack(units):
    return P.pack_for("x01")(_sl(units), {"pooled": True, "mode": "x01"})


def _summary_tables(secs):
    return [b for b in next(s for s in secs if s["key"] == "summary")["blocks"] if b["kind"] == "table"]


def test_by_setting_shows_only_with_legs_in_two_settings():
    solo = _unit("s", "x01", [_at(20, True, r=103.0)] * 3, "501_do")
    assert _summary_tables(_x01_pack([solo])) == []
    online = _unit("o", "match501", [_finish(16, True, pressure=True)], "501_do", online=True)
    t = _summary_tables(_x01_pack([solo, online]))[0]
    assert t["cols"] == ["Setting", "Legs", "Avg", "Checkout", "Pressure"]
    assert [r[0] for r in t["rows"]] == ["Solo 501", "Online match"]
    assert t["rows"][1][1] == "1"
    assert t["rows"][1][3] == {"v": "100.0%", "sub": "1/1", "tone": None}
    assert t["rows"][1][4] == {"v": "100.0%", "sub": "1/1", "tone": None}
    assert t["rows"][0][4] is None


def test_by_setting_has_no_pressure_column_without_pressure_darts():
    solo = _unit("s", "x01", [_at(20, True, r=103.0)] * 3, "501_do")
    local = _unit("l", "match501", [_finish(16, False)], "501_do")
    t = _summary_tables(_x01_pack([solo, local]))[0]
    assert t["cols"] == ["Setting", "Legs", "Avg", "Checkout"]
    assert [r[0] for r in t["rows"]] == ["Solo 501", "Local H2H"]


def test_by_setting_compares_501_double_out_legs_only():
    solo170 = _unit("s", "x01", [_at(20, True, r=103.0)] * 3, "170_do")
    solo = _unit("t", "x01", [_at(20, True, r=103.0)] * 3, "501_do")
    online = _unit("o", "match501", [_finish(16, True)], "501_do", online=True)
    secs = _x01_pack([solo170, online])
    assert _summary_tables(secs) == []                  # one 501 setting only
    t = _summary_tables(_x01_pack([solo170, solo, online]))[0]
    assert [r[1] for r in t["rows"]] == ["1", "1"]
    summary = next(s for s in _x01_pack([solo170, solo, online]) if s["key"] == "summary")
    assert "1 leg of another start or a straight out left out" in " ".join(
        b["text"] for b in summary["blocks"] if b["kind"] == "note")


def test_all_doubles_is_not_offered_for_a_match_select_would_not_count():
    """available() counts games as select() does: a match with an unfinished leg is no game yet."""
    legs = [_unit("m#leg1", "match501", [_finish(16, True)], "501_do"),
            Unit(key="m#leg2", mode="match501", variant="501_do", throws=[_finish(8, False)],
                 ended_ts=T0 + 9, complete=False, metric=None)]
    assert w.POOLED_DOUBLES not in [e["key"] for e in w.available(legs)]
    assert w.select(legs, w.POOLED_DOUBLES, 10).current == []
