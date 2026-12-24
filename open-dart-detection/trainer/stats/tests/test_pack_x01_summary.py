"""X01 pack, Summary section: the four headline tiles plus the qualifier line."""
from trainer.stats.packs.x01 import _best_leg, x01_pack
from trainer.stats.window import Slices, Unit


def _dart(score, ring="triple", sector=20, rnd=1, ctx=None, x=0.0, y=103.0):
    return {"score": score, "ring": ring, "sector": sector, "round_idx": rnd,
            "voided": False, "bounce": False, "context": ctx or {},
            "x_mm": x, "y_mm": y, "captured_ts": 1.0}


def _leg(key, darts, ts=1.0):
    return Unit(key=key, mode="x01", variant="501_do", throws=darts,
                ended_ts=ts, complete=True)


def _nine_sixty(key, ts=1.0):
    """A 9-dart-ish leg: 8 x T20 + a D-something that wins it.

    The checkout sits alone in its own visit so high_finish is the real
    checkout value (40), not a visit that also contains scoring T20s.
    """
    darts = [_dart("T20", rnd=1 + i // 3) for i in range(8)]
    darts.append(_dart("D20", ring="double", sector=20, rnd=4,
                       ctx={"at_double": True, "double_target": "D20",
                            "leg_won": True, "visit_start": 40}))
    return _leg(key, darts, ts)


def _sl(cur, prev, pooled=False):
    return Slices(unit="legs", n=max(1, len(cur)), current=cur, previous=prev,
                  career=prev + cur, trend_ok=len(cur) >= 3 and len(prev) >= 3,
                  excluded_incomplete=0)


def _summary(secs):
    return next(s for s in secs if s["key"] == "summary")


def _tile(sec, label):
    for b in sec["blocks"]:
        if b["kind"] == "tiles":
            for i in b["items"]:
                if i["label"] == label:
                    return i
    return None


def test_summary_has_the_four_headline_tiles():
    secs = x01_pack(_sl([_nine_sixty("a")], []), {})
    sec = _summary(secs)
    labels = [i["label"] for b in sec["blocks"] if b["kind"] == "tiles" for i in b["items"]]
    assert labels == ["3-dart avg", "First 9", "Checkout", "Darts / leg"]


def test_three_dart_average_is_points_over_darts_times_three():
    # 8 x 60 + 40 = 520 over 9 darts -> 173.3
    sec = _summary(x01_pack(_sl([_nine_sixty("a")], []), {}))
    assert _tile(sec, "3-dart avg")["value"] == 173.3


def test_checkout_tile_carries_the_hit_and_attempt_counts():
    sec = _summary(x01_pack(_sl([_nine_sixty("a")], []), {}))
    t = _tile(sec, "Checkout")
    assert t["value"] == 100.0
    assert t["sub"] == "1 of 1"


def test_no_trend_below_the_floor():
    sec = _summary(x01_pack(_sl([_nine_sixty("a")], [_nine_sixty("p")]), {}))
    assert all(_tile(sec, lbl)["trend"] is None
               for lbl in ["3-dart avg", "First 9", "Checkout", "Darts / leg"])


def test_trend_appears_once_both_slices_clear_the_floor():
    cur = [_nine_sixty("c%d" % i, ts=100.0 + i) for i in range(3)]
    prev = [_leg("p%d" % i, [_dart("S20", ring="single")] * 9, ts=float(i)) for i in range(3)]
    sec = _summary(x01_pack(_sl(cur, prev), {}))
    t = _tile(sec, "3-dart avg")
    assert t["trend"] is not None
    assert t["trend"]["dir"] == "up"            # 173.3 vs 60.0
    assert t["career"] is not None


def test_darts_per_leg_improves_when_it_falls():
    cur = [_nine_sixty("c%d" % i, ts=100.0 + i) for i in range(3)]        # 9 darts
    win = _dart("D20", ring="double", sector=20, ctx={"at_double": True, "leg_won": True})
    prev = [_leg("p%d" % i, [_dart("T20")] * 14 + [win], ts=float(i)) for i in range(3)]  # 15 darts
    t = _tile(_summary(x01_pack(_sl(cur, prev), {})), "Darts / leg")
    assert t["value"] == 9.0
    assert t["trend"]["dir"] == "up" and t["trend"]["delta"] == -6.0


def test_pooled_view_drops_the_start_score_dependent_tiles():
    sec = _summary(x01_pack(_sl([_nine_sixty("a")], []), {"pooled": True}))
    labels = [i["label"] for b in sec["blocks"] if b["kind"] == "tiles" for i in b["items"]]
    assert labels == ["3-dart avg", "Checkout"]


def test_summary_note_reports_best_leg_high_checkout_and_busts():
    sec = _summary(x01_pack(_sl([_nine_sixty("a")], []), {}))
    text = next(b["text"] for b in sec["blocks"] if b["kind"] == "note")
    assert "9 darts" in text and "40" in text and "0 busts" in text


def test_empty_window_returns_sections_without_crashing():
    sec = _summary(x01_pack(_sl([], []), {}))
    assert _tile(sec, "3-dart avg")["value"] is None


def test_a_lost_match_leg_is_neither_best_leg_nor_in_darts_per_leg():
    # The loser's leg: 9 darts, no checkout (the opponent took it out). Complete, but not a leg won.
    lost = _leg("m#leg1", [_dart("T20", rnd=1 + i // 3) for i in range(9)], ts=1.0)
    won = _leg("m#leg2", [_dart("S20", ring="single", rnd=1 + i // 3) for i in range(11)]
               + _nine_sixty("x").throws[-1:], ts=2.0)
    assert _tile(_summary(x01_pack(_sl([lost, won], []), {})), "Darts / leg")["value"] == 12.0
    assert _best_leg([lost, won]) == 12


def test_a_bust_in_one_leg_never_zeroes_a_visit_of_another_leg():
    """Visits are known by round_idx, which repeats across games: every leg is read on its own
    (All X01 over 100 legs once read 14.9 for a 36.7 player)."""
    clean = _leg("a", [_dart("T20", rnd=1)] * 3)
    bust = _leg("b", [_dart("T20", rnd=1, ctx={"bust": True})] * 3, ts=2.0)
    secs = x01_pack(_sl([clean, bust], []), {"pooled": True})
    assert _tile(_summary(secs), "3-dart avg")["value"] == 90.0     # 180 points over 6 darts
    assert "1 bust" in next(b for b in _summary(secs)["blocks"] if b["kind"] == "note")["text"]


def test_the_high_checkout_is_one_visit_of_one_leg():
    legs = [_nine_sixty("a"), _nine_sixty("b", ts=2.0)]
    note = next(b for b in _summary(x01_pack(_sl(legs, []), {"pooled": True}))["blocks"]
                if b["kind"] == "note")["text"]
    assert "high checkout 40" in note
