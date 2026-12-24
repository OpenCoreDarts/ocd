from trainer.games.base import Throw
from trainer.games.checkout import Checkout


def _t(score, sector, ring):
    return Throw(score, sector, ring)


def _dart_value(lbl):
    if lbl == "BULL":
        return 50
    if lbl == "25":
        return 25
    return {"S": 1, "D": 2, "T": 3}[lbl[0]] * int(lbl[1:])


def test_plan_is_the_finish_route_not_the_raw_number():
    # With no plan(), the engine fell back to the generic target and the shaded
    # slots showed "S41 S41 S41" — a dart that doesn't exist. plan() must be the real way out.
    g = Checkout(start=41)
    plan = g.plan(3)
    assert plan and plan != ["S41", "S41", "S41"]
    assert all(p in ("BULL", "25") or p[0] in "SDT" for p in plan)      # real darts only
    assert plan[-1].startswith("D") or plan[-1] == "BULL"              # ends on a double
    assert sum(_dart_value(p) for p in plan) == 41                     # provably finishes 41


def test_plan_recomputes_from_what_is_left():
    g = Checkout(start=41)
    g.apply_throw(_t("S9", 9, "single"))                                # 41 -> 32
    assert g.remaining == 32
    plan = g.plan(2)
    assert sum(_dart_value(p) for p in plan) == 32
    assert plan[-1].startswith("D") or plan[-1] == "BULL"


def test_scoreboard_big_number_counts_down_like_501():
    """(replaces "the big number is checkouts completed"): the big number is
    what is left to check out, as in 501 — 43, then 32 after S11, then 0 on D16. The game's score
    (checkouts made) is the line under it."""
    g = Checkout(start=43, rounds=5)
    sb = g.scoreboard()
    assert sb["value"] == 43 and sb["info"] == "0 made"
    g.apply_throw(_t("S11", 11, "single"))
    sb = g.scoreboard()
    assert sb["value"] == 32 and sb["info"] == "out 43 · 0 made"
    g.apply_throw(_t("D16", 16, "double"))                             # checked out
    sb = g.scoreboard()
    assert sb["value"] == 0 and sb["info"] == "next 44 · 1 made"    # until the pull
    assert sb["tone"] == "ok"
    g.new_visit()
    sb = g.scoreboard()
    assert sb["value"] == 44 and sb["info"] == "1 made"
    assert "tone" not in sb


def test_a_bust_shows_the_live_remainder_and_a_miss_what_was_left_until_the_pull():
    g = Checkout(start=43, rounds=5)
    g.apply_throw(_t("T20", 20, "triple"))                            # 43 - 60: bust
    sb = g.scoreboard()
    assert sb["value"] == -17 and sb["info"] == "next 43 · 0 made"  # live overshoot
    assert sb["tone"] == "danger"
    g.new_visit()
    for s, sec in (("S1", 1), ("S1", 1), ("S1", 1)):                 # 43 -> 40, no finish
        g.apply_throw(_t(s, sec, "single"))
    sb = g.scoreboard()
    assert sb["value"] == 40 and sb["info"] == "next 43 · 0 made"   # what was left
    assert sb["tone"] == "danger"
    g.new_visit()
    assert g.scoreboard()["value"] == 43
    assert "tone" not in g.scoreboard()


def test_the_display_changes_no_rule():
    """Display only: events, state and the score are what they were."""
    g = Checkout(start=40, rounds=5)
    evs = g.apply_throw(_t("D20", 20, "double"))
    assert [e.type for e in evs] == ["score_update", "round_complete", "target_change"]
    assert g.checkouts == 1 and g.current == 41 and g.remaining == 41 and g.state()["score"] == 41


def test_checkout_made_advances_and_busts_hold():
    g = Checkout(start=40, rounds=5)
    assert g.current_target == 40 and g.remaining == 40
    g.apply_throw(_t("D20", 20, "double"))          # 40 -> 0 on a double => made
    assert g.checkouts == 1 and g.current == 41 and g.remaining == 41
    g.apply_throw(_t("T20", 20, "triple"))          # 41 - 60 < 0 => bust, target holds
    assert g.checkouts == 1 and g.current == 41 and g.round_idx == 2
    for s in ("S1", "S1", "S1"):                     # 41 -> 38 over 3 darts, no finish
        g.apply_throw(_t(s, 1, "single"))
    assert g.checkouts == 1 and g.current == 41 and g.round_idx == 3


def test_checkout_metric_and_over():
    g = Checkout(start=40, rounds=1)
    evs = g.apply_throw(_t("D20", 20, "double"))     # make it -> only round -> over
    assert g.is_over and g.metric == 1
    assert any(e.type == "game_over" for e in evs)


# --- show the 42, not only S2·D20 ---------------------
def test_scoreboard_info_carries_the_checkout_number():
    from trainer.games.base import Throw
    g = Checkout.init({"start": 42, "rounds": 3})
    assert g.scoreboard()["value"] == 42           # at the start the big number IS the 42
    g.apply_throw(Throw("S2", 2, "single"))        # 40 left, mid-attempt
    sb = g.scoreboard()
    assert sb["value"] == 40 and sb["info"] == "out 42 · 0 made"
