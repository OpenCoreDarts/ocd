"""One place decides ranked eligibility and who throws first.
Both the /game/new route and the tournament runner call this; they differ only in what
they DO with the blockers (400 vs degrade-to-friendly)."""
import random

from trainer.games.match_rules import BLOCKER_MESSAGES, resolve

def ALL_IN(p):
    return True
def NONE_IN(p):
    return False


def _r(seed=0):
    return random.Random(seed)


def test_ranked_granted_when_all_conditions_hold():
    m = resolve(["ann", "bob"], 3, True, "random",
                identity_present=True, signed_in=ALL_IN, rng=_r())
    assert m.ranked is True and m.blockers == ()


def test_each_blocker_is_reported_with_its_exact_route_message():
    m = resolve(["ann", "bob"], 1, True, "random",
                identity_present=True, signed_in=ALL_IN, rng=_r())
    assert m.ranked is False and "legs" in m.blockers
    assert BLOCKER_MESSAGES["legs"] == "ranked needs first-to-2 or longer"

    m = resolve(["ann", "bob"], 3, True, "random",
                identity_present=False, signed_in=ALL_IN, rng=_r())
    assert "crypto" in m.blockers
    assert BLOCKER_MESSAGES["crypto"] == \
        "ranked needs player identities; crypto unavailable on this rig"

    m = resolve(["ann", "bob"], 3, True, "random",
                identity_present=True, signed_in=lambda p: p != "bob", rng=_r())
    assert m.blockers == ("signin:bob",)
    assert BLOCKER_MESSAGES["signin:bob"] == "ranked needs both players signed in: bob is not"


def test_off_is_coerced_to_random_only_when_ranked():
    ranked = resolve(["ann", "bob"], 3, True, "off",
                     identity_present=True, signed_in=ALL_IN, rng=_r())
    assert ranked.starter_mode == "random" and ranked.leg_starter in (0, 1)
    friendly = resolve(["ann", "bob"], 3, False, "off",
                       identity_present=True, signed_in=ALL_IN, rng=_r())
    assert friendly.starter_mode == "off" and friendly.leg_starter == 0


def test_bulloff_modes_defer_the_starter():
    for mode in ("bulloff_nearest", "bulloff_official"):
        m = resolve(["ann", "bob"], 3, False, mode,
                    identity_present=True, signed_in=ALL_IN, rng=_r())
        assert m.starter_mode == mode and m.leg_starter is None


def test_random_uses_the_injected_rng_and_can_pick_either_player():
    picks = {resolve(["ann", "bob"], 3, False, "random", identity_present=True,
                     signed_in=ALL_IN, rng=random.Random(s)).leg_starter
             for s in range(30)}
    assert picks == {0, 1}


def test_unknown_mode_falls_back_to_off_without_raising():
    m = resolve(["ann", "bob"], 3, False, "wat",
                identity_present=True, signed_in=ALL_IN, rng=_r())
    assert m.starter_mode == "off" and m.leg_starter == 0


def test_ranked_refuses_double_in_and_warmup():
    m = resolve(["ann", "bob"], 3, True, "random",
                identity_present=True, signed_in=ALL_IN, rng=_r(),
                double_in=True)
    assert m.ranked is False and "double_in" in m.blockers
    assert BLOCKER_MESSAGES["double_in"] == "ranked is straight-in for both players"

    m = resolve(["ann", "bob"], 3, True, "random",
                identity_present=True, signed_in=ALL_IN, rng=_r(),
                warmup=True)
    assert m.ranked is False and "warmup" in m.blockers
    assert BLOCKER_MESSAGES["warmup"] == "ranked matches are never a warm-up game"


def test_ranked_with_three_players_is_blocked_not_raised():
    m = resolve(["A", "B", "C"], 3, True, "off",
                identity_present=True, signed_in=ALL_IN, rng=_r(0))
    assert m.ranked is False
    assert m.blockers[0] == "players"
    assert BLOCKER_MESSAGES["players"] == "ranked is exactly 2 players"


def test_two_player_ranked_is_unchanged():
    m = resolve(["A", "B"], 3, True, "off",
                identity_present=True, signed_in=ALL_IN, rng=_r(0))
    assert m.ranked is True
    assert m.blockers == ()
    assert m.starter_mode == "random"


def test_random_starter_covers_every_seat():
    picks = {
        resolve(["A", "B", "C"], 3, False, "random",
                identity_present=True, signed_in=ALL_IN, rng=random.Random(s)).leg_starter
        for s in range(200)
    }
    assert picks == {0, 1, 2}


def test_random_starter_stream_unchanged_for_one_and_two_players():
    for players in (["A"], ["A", "B"]):
        for s in range(50):
            got = resolve(players, 3, False, "random",
                          identity_present=True, signed_in=ALL_IN,
                          rng=random.Random(s)).leg_starter
            assert got == random.Random(s).randrange(2)
