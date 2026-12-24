"""The 501 maths, extracted from recap.py so the windowed packs can share it."""
from trainer.stats import x01_metrics as m


def _t(score, ring="triple", sector=20, round_idx=1, ctx=None, voided=False):
    return {"score": score, "ring": ring, "sector": sector, "round_idx": round_idx,
            "voided": voided, "context": ctx or {}}


def test_match_avg_counts_a_bounce_as_a_dart():
    throws = [_t("T20"), _t("T20"), _t("MISS", ring="miss")]
    assert m.match_avg(throws) == 120.0


def test_busted_visit_scores_zero_but_keeps_its_darts():
    # visit 1 busts: 3 darts, 0 points. visit 2 scores 180 over 3 darts.
    throws = [
        _t("T20", round_idx=1), _t("T20", round_idx=1),
        _t("T20", round_idx=1, ctx={"bust": True}),
        _t("T20", round_idx=2), _t("T20", round_idx=2), _t("T20", round_idx=2),
    ]
    assert m.busted_visits(m.live(throws)) == {1}
    assert m.visit_points(m.live(throws)) == 180
    assert m.match_avg(throws) == 90.0          # 180 points / 6 darts * 3
    assert m.visit_totals(m.live(throws)) == [180]


def test_checked_out_accepts_leg_won_not_only_won():
    assert m.checked_out({"won": True}) is True
    assert m.checked_out({"leg_won": True}) is True
    assert m.checked_out({}) is False


def test_checkout_pct_denominator_is_darts_at_double():
    throws = [
        _t("S16", ring="single", sector=16, ctx={"at_double": True}),
        _t("D8", ring="double", sector=8, ctx={"at_double": True, "leg_won": True}),
    ]
    assert m.checkout_pct(throws) == (50.0, 1, 2)


def test_voided_throws_are_excluded():
    throws = [_t("T20"), _t("T20", voided=True)]
    assert len(m.live(throws)) == 1
    assert m.match_avg(throws) == 180.0


def test_high_finish_is_the_whole_finishing_visit():
    throws = [
        _t("T20", round_idx=4), _t("S16", ring="single", sector=16, round_idx=4),
        _t("D10", ring="double", sector=10, round_idx=4, ctx={"leg_won": True}),
    ]
    assert m.high_finish(throws) == 96          # 60 + 16 + 20


def test_legs_of_uses_the_stamped_leg_number():
    throws = [_t("T20", ctx={"leg": 1}), _t("T20", ctx={"leg": 2})]
    legs = m.legs_of(throws)
    assert sorted(legs) == [1, 2]
    assert len(legs[1]) == 1


def test_cricket_hit_covers_bull_and_the_six_numbers():
    assert m.cricket_hit({"ring": "bull", "sector": None}) is True
    assert m.cricket_hit({"ring": "triple", "sector": 20}) is True
    assert m.cricket_hit({"ring": "single", "sector": 3}) is False


# --- leg_averages: what an X01 leaderboard row carries beside its darts (v23) ---

def _visit(scores, round_idx, bust=False):
    out = [_t(s, round_idx=round_idx) for s in scores]
    if bust:
        out[-1]["context"] = {"bust": True}
    return out


def _nine_darter():
    return (_visit(["T20", "T20", "T20"], 1) + _visit(["T20", "T20", "T20"], 2)
            + _visit(["T20", "T19", "D12"], 3))


def test_leg_averages_of_a_nine_darter():
    a = m.leg_averages(_nine_darter(), start=501)
    assert a["avg"] == 167.0                       # 501 / 9 * 3
    assert a["first9"] == 167.0
    # 501 → 321 → 141: both visits started above 170, the third started on 141.
    assert a["avg_to_170"] == 180.0


def test_avg_to_170_counts_the_visit_that_crosses_170_and_none_after():
    throws = (_visit(["S20", "S20", "S20"], 1)      # 501 → 441
              + _visit(["T20", "T20", "T20"], 2)    # 441 → 261
              + _visit(["T20", "S20", "S20"], 3)    # 261 → 161 (started above 170: counts)
              + _visit(["T20", "T17", "BULL"], 4))  # 161 → 0   (started at 161: does not)
    a = m.leg_averages(throws, start=501)
    assert a["avg_to_170"] == round((60 + 180 + 100) / 9 * 3, 1)
    assert a["avg"] == round(501 / 12 * 3, 1)
    assert a["first9"] == round((60 + 180 + 100) / 9 * 3, 1)


def test_a_busted_visit_keeps_its_darts_and_scores_nothing():
    throws = (_visit(["T20", "T20", "T20"], 1)                 # 301 → 121
              + _visit(["T20", "T20", "S5"], 2, bust=True)     # bust: 3 darts, 0 points
              + _visit(["T20", "S11", "BULL"], 3))             # 121 → 0
    a = m.leg_averages(throws, start=301)
    assert a["avg"] == round(301 / 9 * 3, 1)
    assert a["first9"] == round((180 + 0 + 121) / 9 * 3, 1)
    assert a["avg_to_170"] == 180.0                # only visit 1 started above 170


def test_a_start_at_or_under_170_has_no_avg_to_170():
    a = m.leg_averages(_visit(["T20", "T20", "BULL"], 1), start=170)
    assert a["avg"] == 170.0
    assert "avg_to_170" not in a


def test_voided_darts_are_not_darts():
    throws = _nine_darter()
    throws.insert(0, _t("S1", round_idx=1, voided=True))
    assert m.leg_averages(throws, start=501)["avg"] == 167.0


def test_no_darts_no_numbers():
    assert m.leg_averages([], start=501) == {}
