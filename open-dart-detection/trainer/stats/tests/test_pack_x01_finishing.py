"""X01 pack, Finishing section: per-double rates and checkout by band."""
from trainer.stats.packs.x01 import parse_double, x01_pack
from trainer.stats.window import Slices, Unit


def _at(target, hit, rnd=1, visit_start=40, ring=None, sector=None, score=None):
    """One dart thrown at `target` ('D16'), landing as a hit or a miss."""
    n = parse_double(target)
    if hit:
        ring, sector, score = "double", n, "D%d" % n
    else:
        ring = ring or "single"
        sector = n if sector is None else sector
        score = score or "S%d" % sector
    ctx = {"at_double": True, "double_target": target, "visit_start": visit_start}
    if hit:
        ctx["leg_won"] = True
    return {"score": score, "ring": ring, "sector": sector, "round_idx": rnd,
            "voided": False, "bounce": False, "context": ctx,
            "x_mm": 0.0, "y_mm": 100.0, "captured_ts": 1.0}


def _leg(key, darts, ts=1.0):
    return Unit(key=key, mode="x01", variant="501_do", throws=darts,
                ended_ts=ts, complete=True)


def _sl(cur, prev=()):
    prev = list(prev)
    return Slices(unit="legs", n=max(1, len(cur)), current=cur, previous=prev,
                  career=prev + cur, trend_ok=len(cur) >= 3 and len(prev) >= 3,
                  excluded_incomplete=0)


def _fin(secs):
    return next(s for s in secs if s["key"] == "finishing")


def _tbl(sec, first_col):
    return next(b for b in sec["blocks"]
                if b["kind"] == "table" and b["cols"][0] == first_col)


def test_parse_double_handles_the_bull():
    assert parse_double("D16") == 16
    assert parse_double("BULL") is None
    assert parse_double(None) is None


def test_per_double_rows_group_by_target_and_sort_by_attempts():
    darts = ([_at("D20", False), _at("D20", False), _at("D20", True)]
             + [_at("D16", True)])
    tbl = _tbl(_fin(x01_pack(_sl([_leg("a", darts)]), {})), "Double")
    assert [r[0] for r in tbl["rows"]] == ["D20", "D16"]
    assert tbl["rows"][0][1] == "1/3" and tbl["rows"][0][2] == 33.3
    assert tbl["rows"][1][1] == "1/1" and tbl["rows"][1][2] == 100.0


def test_bull_attempts_get_their_own_row():
    darts = [_at("BULL", False, ring="miss", sector=None, score="MISS")]
    tbl = _tbl(_fin(x01_pack(_sl([_leg("a", darts)]), {})), "Double")
    assert [r[0] for r in tbl["rows"]] == ["BULL"]


def test_checkout_by_band_groups_visits_by_the_score_they_faced():
    darts = ([_at("D20", True, rnd=1, visit_start=40)]
             + [_at("D8", False, rnd=2, visit_start=76),
                _at("D4", False, rnd=2, visit_start=76)])
    tbl = _tbl(_fin(x01_pack(_sl([_leg("a", darts)]), {})), "Left")
    rows = {r[0]: r for r in tbl["rows"]}
    assert rows["2-40"][1] == "1/1"
    assert rows["61-99"][1] == "0/1"


def test_a_visit_with_no_dart_at_a_double_is_not_a_checkout_attempt():
    plain = {"score": "T20", "ring": "triple", "sector": 20, "round_idx": 9,
             "voided": False, "bounce": False, "context": {"visit_start": 340},
             "x_mm": 0.0, "y_mm": 103.0, "captured_ts": 1.0}
    darts = [plain, _at("D20", True, rnd=1, visit_start=40)]
    tbl = _tbl(_fin(x01_pack(_sl([_leg("a", darts)]), {})), "Left")
    assert sum(int(r[1].split("/")[1]) for r in tbl["rows"]) == 1


def test_finishing_survives_a_window_with_no_doubles_thrown():
    plain = {"score": "T20", "ring": "triple", "sector": 20, "round_idx": 1,
             "voided": False, "bounce": False, "context": {}, "x_mm": 0.0,
             "y_mm": 103.0, "captured_ts": 1.0}
    sec = _fin(x01_pack(_sl([_leg("a", [plain])]), {}))
    assert _tbl(sec, "Double")["rows"] == []


def test_finishing_is_present_in_the_pooled_view():
    darts = [_at("D20", True)]
    secs = x01_pack(_sl([_leg("a", darts)]), {"pooled": True})
    assert any(s["key"] == "finishing" for s in secs)


def test_a_checkout_from_exactly_100_is_in_the_100_plus_band():
    """The 100+ band. 100 left used to
    land in "61-100" while "100+" started at 101."""
    darts = [_at("D20", True, rnd=1, visit_start=100)]
    tbl = _tbl(_fin(x01_pack(_sl([_leg("a", darts)]), {})), "Left")
    rows = {r[0]: r for r in tbl["rows"]}
    assert rows["100+"][1] == "1/1" and rows["61-99"][1] == "0/0"


def _plain(rnd, visit_start, score="S20", ring="single", sector=20):
    return {"score": score, "ring": ring, "sector": sector, "round_idx": rnd,
            "voided": False, "bounce": False, "context": {"visit_start": visit_start},
            "x_mm": 0.0, "y_mm": 100.0, "captured_ts": 1.0}


def _bands(darts, variant="501_do"):
    u = Unit(key="a", mode="x01", variant=variant, throws=darts, ended_ts=1.0, complete=True)
    return {r[0]: r for r in _tbl(_fin(x01_pack(_sl([u]), {})), "Left")["rows"]}


def test_a_ton_plus_visit_that_never_reached_a_double_is_a_checkout_not_taken():
    """from 100 a missed T20 is a 100+ attempt. Counting only visits with a
    dart at a double read "100+ 2/3" as a 67 % ton-plus checkout rate."""
    darts = ([_plain(1, 100)] * 3                                   # S20 S20 S20: never at a double
             + [_plain(2, 120, "T20", "triple"), _plain(2, 120, "S20"), _at("D20", True, rnd=2,
                                                                          visit_start=120)])
    rows = _bands(darts)
    assert rows["100+"][1] == "1/2" and rows["100+"][2] == 50.0


def test_bogeys_and_unfinishable_starts_are_no_checkout_visit():
    darts = [_plain(1, 169)] * 3 + [_plain(2, 159)] * 3 + [_plain(3, 171)] * 3
    assert _bands(darts)["100+"][1] == "0/0"


def test_straight_out_counts_any_score_three_darts_can_take_out():
    darts = [_plain(1, 171)] * 3 + [_plain(2, 179)] * 3        # 171 = 57+57+57; 179 is not
    rows = _bands(darts, variant="501_so")
    assert rows["100+"][1] == "0/1"
