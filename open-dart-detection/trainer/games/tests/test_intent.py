"""Rule-layer 501 intent — deterministic from game state, stamped at capture, immutable.

at_double uses the industry-standard definition (remaining directly finishable with one double:
2..40 even, or 50) so checkout % stays comparable with Autodarts/DartConnect. The plausibility
layer (Phase 2) may reattribute the AIM of a dart, but never this denominator."""
from trainer.games.intent import at_double, double_target, intent_rule, parse_label


def test_at_double_is_the_standard_set():
    assert all(at_double(n) for n in (2, 4, 16, 32, 40, 50))
    assert not any(at_double(n) for n in (1, 3, 39, 41, 42, 48, 51, 60, 0, -2))
    # 42..48 even are NOT one-double finishes (no D21..D24); only 50 above 40 is (bull)


def test_double_target():
    assert double_target(32) == "D16"
    assert double_target(40) == "D20"
    assert double_target(50) == "BULL"
    assert double_target(41) is None


def test_parse_label():
    assert parse_label("T20") == {"label": "T20", "sector": 20, "ring": "triple"}
    assert parse_label("D16") == {"label": "D16", "sector": 16, "ring": "double"}
    assert parse_label("S5") == {"label": "S5", "sector": 5, "ring": "single"}
    assert parse_label("BULL") == {"label": "BULL", "sector": None, "ring": "bull"}
    assert parse_label("25") == {"label": "25", "sector": None, "ring": "25"}


def test_intent_on_a_finish_comes_from_the_route():
    assert intent_rule(32, 3) == {"label": "D16", "sector": 16, "ring": "double",
                                  "source": "route"}
    assert intent_rule(170, 3) == {"label": "T20", "sector": 20, "ring": "triple",
                                   "source": "route"}
    assert intent_rule(50, 3) == {"label": "BULL", "sector": None, "ring": "bull",
                                  "source": "route"}


def test_intent_in_the_scoring_phase_defaults_to_t20():
    assert intent_rule(501, 3) == {"label": "T20", "sector": 20, "ring": "triple",
                                   "source": "default"}


def test_intent_on_a_leave_follows_the_slots_but_is_marked_as_a_leave():
    """Can't finish this visit → slots show a leave; intent follows the slots (v26).

    The aimed-at dart still comes from the slots — that part is unchanged. What the row also
    carries now is WHICH kind of suggestion produced it: `route` keeps its original meaning (a
    dart along a real checkout) and `leave` is its own value. Without that, rows written before
    and after the checkout-style build silently change regime while looking identical — the same
    trap as the PRE/POST-0.4.18 `corrected` flag. Old data is {route, default}; new is
    {route, leave, default}.
    """
    from trainer.games.finish import visit_suggestion

    r = intent_rule(75, 1, style="d16")
    assert r and r["source"] == "leave"
    assert r["label"] == visit_suggestion(75, 1, style="d16")[0]      # still follows the slots

    r169 = intent_rule(169, 1)
    assert r169 and r169["source"] == "leave"
    assert r169["label"] == visit_suggestion(169, 1)[0]


def test_intent_on_a_real_checkout_is_still_source_route():
    """`route` must keep meaning what it meant before, or old rows are not comparable."""
    r = intent_rule(100, 3)
    assert r and r["source"] == "route" and r["label"] == "T20"


def test_intent_follows_checkout_style():
    d20 = intent_rule(62, 3, style="d20")
    aggressive = intent_rule(62, 3, style="aggressive")
    assert d20 is not None and d20["label"] == "T10"
    assert aggressive is not None and aggressive["label"] == "D11"


def test_intent_without_double_out_never_routes():
    # checkout_route assumes double-out; a straight-out game gets the scoring default
    straight = intent_rule(32, 3, double_out=False)
    assert straight is not None and straight["source"] == "default"


def test_unfinishable_remaining_has_no_intent():
    assert intent_rule(1, 3) is None
    assert intent_rule(0, 3) is None
