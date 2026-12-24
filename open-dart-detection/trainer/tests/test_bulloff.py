"""The bull-off: one dart each, closest/best zone starts.
Pure — it consumes Throws like every other game, which is exactly why manual correction
works on a bull-off dart identically to a scoring dart."""
from trainer.games.base import Throw
from trainer.games.bulloff import BullOff

INNER = Throw("BULL", 20, "bull", 2.0, 1.0)        # r ~2.2mm
OUTER = Throw("25", 20, "25", 10.0, 4.0)           # r ~10.8mm
OUTER_FAR = Throw("25", 20, "25", 14.0, 4.0)       # r ~14.6mm — same ZONE, further out
WIDE = Throw("S20", 20, "single", 60.0, 20.0)
BOUNCE = Throw("MISS", None, "miss", None, None)


def _g(mode, first=0):
    return BullOff.init({"players": ["ann", "bob"], "mode": mode, "first": first})


def test_official_inner_bull_beats_outer():
    g = _g("bulloff_official")
    g.apply_throw(INNER)
    g.apply_throw(OUTER)
    assert g.is_over and g.winner_idx == 0


def test_official_outer_beats_outside_the_bull():
    g = _g("bulloff_official")
    g.apply_throw(WIDE)
    g.apply_throw(OUTER)
    assert g.is_over and g.winner_idx == 1


def test_official_same_zone_rethrows_with_reversed_order():
    """PDC: equal zone -> throw again, and the order reverses."""
    g = _g("bulloff_official", first=0)
    g.apply_throw(OUTER)
    g.apply_throw(OUTER_FAR)      # both outer bull
    assert not g.is_over
    assert g.rounds == 2 and g.current_player == "bob"  # order reversed
    g.apply_throw(INNER)
    g.apply_throw(WIDE)           # bob inner, ann outside
    assert g.is_over and g.winner_idx == 1


def test_nearest_compares_distance_not_zone():
    """Same zone is decisive here — that is the whole difference from official."""
    g = _g("bulloff_nearest")
    g.apply_throw(OUTER)
    g.apply_throw(OUTER_FAR)
    assert g.is_over and g.winner_idx == 0


def test_bounce_is_rethrown_by_the_same_player_same_round():
    g = _g("bulloff_official", first=0)
    g.apply_throw(BOUNCE)
    assert g.current_player == "ann" and g.rounds == 1     # same player, same round
    g.apply_throw(INNER)
    g.apply_throw(WIDE)
    assert g.is_over and g.winner_idx == 0


def test_a_tie_rethrows_forever_and_is_never_decided_by_chance():
    """No round cap (matching autodarts/WDF). The old 5-round
    fallback to random fired in ORDINARY play — two players missing the bull five rounds
    running is a normal evening — and handed a match to a coin flip nobody was told about.
    A bull-off waits on people, not on the system: it cannot wedge."""
    g = _g("bulloff_official")
    for _ in range(25):
        g.apply_throw(OUTER)
        g.apply_throw(OUTER_FAR)     # always the same zone
        assert not g.is_over
    assert g.rounds == 26 and g.winner_idx is None
    g.apply_throw(INNER)
    g.apply_throw(WIDE)              # somebody finally wins it
    assert g.is_over and g.state()["reason"] == "thrown"


def test_game_over_event_carries_the_winner():
    g = _g("bulloff_official")
    g.apply_throw(INNER)
    events = g.apply_throw(WIDE)
    over = [e for e in events if e.type == "game_over"]
    assert over and over[0].payload["winner_idx"] == 0


def test_bulloff_is_not_a_pickable_mode(tmp_path):
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    c = TestClient(create_app(str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1",
                              telemetry_start=False))
    assert "bulloff" not in c.get("/games").json()["modes"]


# --- bulloff_closest: the online rule  ---------------------------------
# Under the zones rule a bull-off can spend several rounds with both darts outside the bull.
# Closest to the centre wins; only darts we cannot tell apart throw again.

NEAR = Throw("S13", 13, "single", 26.9, 6.2)        # r ~27.6 mm
FAR = Throw("S8", 8, "single", -68.5, -13.4)        # r ~69.8 mm
NEAR_TWIN = Throw("S6", 6, "single", 28.5, 0.0)     # r 28.5 mm — 0.9 mm from NEAR


def test_closest_decides_two_darts_outside_the_bull_by_distance():
    g = _g("bulloff_closest")
    g.apply_throw(FAR)
    g.apply_throw(NEAR)
    assert g.is_over and g.winner_idx == 1 and g.rounds == 1


def test_closest_a_better_zone_wins_whatever_the_millimetres_say():
    # 25 ring at 14.6 mm against an inner bull: the zone is a fact on the board.
    g = _g("bulloff_closest")
    g.apply_throw(OUTER_FAR)
    g.apply_throw(INNER)
    assert g.is_over and g.winner_idx == 1
    # an outer bull beats a single that the measurement puts 1 mm away from it
    g = _g("bulloff_closest")
    g.apply_throw(Throw("S20", 20, "single", 16.5, 0.0))
    g.apply_throw(Throw("25", 20, "25", 15.6, 0.0))
    assert g.is_over and g.winner_idx == 1


def test_closest_same_zone_within_the_tie_window_throws_again_and_says_why():
    from trainer.games.bulloff import CLOSEST_TIE_MM
    assert CLOSEST_TIE_MM == 6.0
    g = _g("bulloff_closest")
    g.apply_throw(NEAR)
    g.apply_throw(NEAR_TWIN)
    assert not g.is_over and g.rounds == 2
    assert g.rethrow_reason.startswith("the darts are too close to call (28 mm and 28 mm)")
    # 10.8 against 14.6 mm in the outer bull: 3.8 mm apart, inside the window — again
    g.apply_throw(OUTER)
    g.apply_throw(OUTER_FAR)
    assert not g.is_over and g.rounds == 3
    g.apply_throw(NEAR)
    g.apply_throw(FAR)                # 42 mm apart
    assert g.is_over and g.winner_idx == 0                 # round 3: ann throws first again


def test_closest_the_tie_window_is_the_callers_to_set():
    """Each distance is measured by that player's own board; how far two boards disagree is
    the hub's to judge (match_service.BULL_TIE_MM), not a constant of the rules."""
    wide = BullOff.init({"players": ["ann", "bob"], "mode": "bulloff_closest", "tie_mm": 20})
    wide.apply_throw(Throw("S20", 20, "single", 0.0, 40.0))
    wide.apply_throw(Throw("S3", 3, "single", 0.0, -55.0))
    assert not wide.is_over                                # 15 mm apart, window 20
    none = BullOff(["ann", "bob"], mode="bulloff_closest", tie_mm=0)
    none.apply_throw(NEAR)
    none.apply_throw(NEAR_TWIN)
    assert none.is_over and none.winner_idx == 0           # 0.9 mm decides it


def test_closest_two_inner_bulls_throw_again():
    # The inner bull is 6.35 mm in radius: two darts in it are never 6 mm apart in distance.
    g = _g("bulloff_closest")
    g.apply_throw(Throw("BULL", 20, "bull", 5.5, 0.0))
    g.apply_throw(Throw("BULL", 20, "bull", 0.5, 0.0))
    assert not g.is_over and g.rounds == 2


def test_closest_a_dart_without_a_position_cannot_be_compared_in_its_zone():
    # a hand-entered score has a sector and no position: same zone -> again, other zone -> decided
    typed = Throw("S20", 20, "single", None, None)
    g = _g("bulloff_closest")
    g.apply_throw(typed)
    g.apply_throw(NEAR)
    assert not g.is_over and g.rounds == 2
    assert g.rethrow_reason.startswith("one dart has no measured position")
    g = _g("bulloff_closest")
    g.apply_throw(typed)
    g.apply_throw(OUTER)
    assert g.is_over and g.winner_idx == 1
