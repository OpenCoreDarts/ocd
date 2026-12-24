"""X01 pack, Accuracy: the group against the player's OWN scoring treble, and double-miss anatomy.

The scoring treble is read from where the scoring darts landed (trainer/stats/scoring_aim.py,
scoring-aim). The game stamps T20 on every scoring dart; that record is never
rewritten, and the page never claims a number against a target the darts do not support."""
import math
import random

from calibration.board_model import score_at
from trainer.stats.packs.x01 import miss_anatomy, x01_pack
from trainer.stats.scoring_aim import MIN_DARTS, treble_centre
from trainer.stats.window import Slices, Unit

_SCORING_INTENT = {"label": "T20", "sector": 20, "ring": "triple", "source": "default"}
_ROUTE_INTENT = {"label": "D16", "sector": 16, "ring": "double", "source": "route"}
_RING = {"T": "triple", "D": "double", "S": "single"}


def _dart(x, y, ring="triple", sector=20, score="T20", intent=None, ctx=None):
    c = dict(ctx or {})
    if intent is not None:
        c["intent_rule"] = intent
    return {"score": score, "ring": ring, "sector": sector, "round_idx": 1,
            "voided": False, "bounce": False, "context": c,
            "x_mm": x, "y_mm": y, "captured_ts": 1.0,
            "proposed_x_mm": x, "proposed_y_mm": y}                 # a reading the player let stand


def _landed(x, y, intent=_SCORING_INTENT):
    """A dart scored where it landed (ring and sector from the board model)."""
    label = score_at(x, y)
    if label == "MISS":
        ring, sector = "miss", None
    elif label in ("BULL", "25"):
        ring, sector = ("bull" if label == "BULL" else "25"), None
    else:
        ring, sector = _RING[label[0]], int(label[1:])
    return _dart(round(x, 1), round(y, 1), ring=ring, sector=sector, score=label, intent=intent)


def _group(n, centre, sigma, seed):
    rnd = random.Random(seed)
    return [_landed(centre[0] + rnd.gauss(0, sigma), centre[1] + rnd.gauss(0, sigma))
            for _ in range(n)]


def _leg(key, darts, ts=1.0):
    return Unit(key=key, mode="x01", variant="501_do", throws=darts,
                ended_ts=ts, complete=True)


def _sl(cur, prev=()):
    prev = list(prev)
    return Slices(unit="legs", n=max(1, len(cur)), current=cur, previous=prev,
                  career=prev + cur, trend_ok=len(cur) >= 3 and len(prev) >= 3,
                  excluded_incomplete=0)


def _acc(secs):
    return next(s for s in secs if s["key"] == "accuracy")


def _board(sec):
    return next(b for b in sec["blocks"] if b["kind"] == "board")


def _tiles(sec):
    return [i for b in sec["blocks"] if b["kind"] == "tiles" for i in b["items"]]


def _notes(sec):
    return " ".join(b["text"] for b in sec["blocks"] if b["kind"] == "note")


def test_a_t14_thrower_is_measured_against_treble_14_not_treble_20():
    """A left-hander at T14 was told his group sits 115 mm low &
    left of the treble centre — the T20 centre."""
    sec = _acc(x01_pack(_sl([_leg("a", _group(80, treble_centre(14), 20, seed=1))]), {}))
    blk = _board(sec)
    assert blk["aim"]["status"] == "clear"
    assert [h["label"] for h in blk["aim"]["homes"]] == ["T14"]
    x, y = treble_centre(14)
    assert blk["overlay"]["target"] == {"x": x, "y": y}
    assert blk["overlay"]["target_label"] == "T14"
    assert blk["overlay"]["distance_mm"] < 15          # the group sits on its own treble
    labels = [i["label"] for i in _tiles(sec)]
    assert "Treble 14" in labels and "Treble 20" not in labels


def test_bias_is_the_signed_offset_of_the_group_centroid_from_the_home_treble():
    darts = [_landed(-6, 97) for _ in range(MIN_DARTS)]
    blk = _board(_acc(x01_pack(_sl([_leg("a", darts)]), {})))
    assert blk["overlay"]["offset"] == {"dx": -6.0, "dy": -6.0}
    assert blk["overlay"]["distance_mm"] == 8.5          # hypot(6, 6)
    assert blk["overlay"]["target"] == {"x": 0.0, "y": 103.0}
    assert blk["overlay"]["target_label"] == "T20"


def test_the_aim_says_what_it_rests_on_and_that_it_was_read():
    sec = _acc(x01_pack(_sl([_leg("a", _group(60, treble_centre(20), 15, seed=2))]), {}))
    aim = _board(sec)["aim"]
    assert aim["inferred"] is True and aim["of"] == 60
    assert 0 < aim["homes"][0]["share"] <= 1 and aim["homes"][0]["darts"] <= aim["of"]
    note = _notes(sec)
    assert "read from where your scoring darts landed" in note
    assert "treble 20" in note and "what the game said" not in note


def test_an_unclear_aim_shows_no_number_against_a_guessed_target():
    rnd = random.Random(3)
    darts = []
    while len(darts) < 120:
        x, y = rnd.uniform(-170, 170), rnd.uniform(-170, 170)
        if math.hypot(x, y) <= 170:
            darts.append(_landed(x, y))
    sec = _acc(x01_pack(_sl([_leg("a", darts)]), {}))
    blk = _board(sec)
    assert blk["overlay"] is None and blk["aim"]["status"] == "unclear"
    assert len(blk["points"]) == 120                     # the darts are still shown
    labels = [i["label"] for i in _tiles(sec)]
    assert not any(lbl.startswith("Treble") for lbl in labels) and "Grouping" not in labels
    assert blk["aim"]["needs"].startswith("Aim not clear yet")


def test_too_few_scoring_darts_say_how_many_are_needed():
    sec = _acc(x01_pack(_sl([_leg("a", [_landed(0, 103) for _ in range(5)])]), {}))
    blk = _board(sec)
    assert blk["overlay"] is None
    assert blk["aim"]["needs"].startswith("Aim not clear yet") and str(MIN_DARTS) in blk["aim"]["needs"]


def _mixed_visits(n_visits, seed, sigma=12):
    """Two darts at T20, then the third at T19 (the 20 bed blocked) — every visit."""
    rnd = random.Random(seed)
    out = []
    for _ in range(n_visits):
        for h in (20, 20, 19):
            cx, cy = treble_centre(h)
            out.append(_landed(cx + rnd.gauss(0, sigma), cy + rnd.gauss(0, sigma)))
    return out


def test_two_homes_mixed_within_visits_get_a_tile_each_and_the_split():
    """."""
    sec = _acc(x01_pack(_sl([_leg("a", _mixed_visits(20, seed=4))]), {}))
    blk = _board(sec)
    assert [h["label"] for h in blk["aim"]["homes"]] == ["T20", "T19"]
    assert [o["target_label"] for o in blk["overlays"]] == ["T20", "T19"]
    assert blk["overlay"]["target_label"] == "T20"           # the bigger home, for old pages
    tiles = {i["label"]: i for i in _tiles(sec)}
    assert tiles["Treble 20"]["sub"].startswith("67% of scoring darts")
    assert tiles["Treble 19"]["sub"].startswith("33% of scoring darts")
    note = _notes(sec)
    assert "treble 20 (67%) and treble 19 (33%)" in note


def test_grouping_is_the_spread_around_each_darts_own_treble():
    """The combined grouping is the spread around the AIM, never around one fixed centre: two
    tight groups at T20 and T19 group tightly, though they sit 200 mm apart."""
    sec = _acc(x01_pack(_sl([_leg("a", _mixed_visits(20, seed=5, sigma=8))]), {}))
    grouping = next(i for i in _tiles(sec) if i["label"] == "Grouping")
    assert grouping["value"] < 15


def test_a_drifting_player_shows_the_windows_own_treble():
    """No setting: a player who moved from T20 to T19 sees T19 for this window, and the career
    figure is only shown for a treble the career window also reads."""
    old = [_leg("old%d" % i, _group(60, treble_centre(20), 12, seed=50 + i), ts=float(i))
           for i in range(4)]
    cur = [_leg("cur", _group(60, treble_centre(19), 12, seed=60), ts=10.0)]
    sec = _acc(x01_pack(_sl(cur, old), {}))
    assert [h["label"] for h in _board(sec)["aim"]["homes"]] == ["T19"]
    t19 = next(i for i in _tiles(sec) if i["label"] == "Treble 19")
    # the career (4 legs at T20 + this one at T19) reads both homes, so T19 has a career figure
    assert t19["career"] is not None


def test_the_rate_counts_home_trebles_over_scoring_darts_at_the_home():
    darts = [_landed(0, 103) for _ in range(20)] + [_landed(0, 80) for _ in range(20)]
    sec = _acc(x01_pack(_sl([_leg("a", darts)]), {}))
    rate = next(i for i in _tiles(sec) if i["label"] == "Treble 20")
    assert rate["value"] == 50.0


def test_a_dart_that_landed_in_t20_but_was_aimed_at_a_double_is_not_read():
    darts = _group(40, treble_centre(14), 15, seed=6) + [
        _landed(0, 103, intent=_ROUTE_INTENT) for _ in range(40)]
    blk = _board(_acc(x01_pack(_sl([_leg("a", darts)]), {})))
    assert blk["aim"]["label"] == "T14" and len(blk["points"]) == 40


def test_bounces_have_no_resting_point_and_are_skipped():
    darts = [_dart(None, None, intent=_SCORING_INTENT)] + [_landed(0, 103) for _ in range(MIN_DARTS)]
    blk = _board(_acc(x01_pack(_sl([_leg("a", darts)]), {})))
    assert len(blk["points"]) == MIN_DARTS


def test_career_compares_only_the_same_treble():
    old = [_leg("old%d" % i, _group(40, treble_centre(14), 15, seed=10 + i), ts=float(i))
           for i in range(3)]
    cur = [_leg("cur", _group(40, treble_centre(14), 15, seed=20), ts=10.0)]
    rate = next(i for i in _tiles(_acc(x01_pack(_sl(cur, old), {}))) if i["label"] == "Treble 14")
    assert rate["career"] is not None and rate["sub"] is None


def test_a_career_at_another_treble_is_named_not_compared():
    old = [_leg("old%d" % i, _group(60, treble_centre(20), 15, seed=30 + i), ts=float(i))
           for i in range(4)]
    cur = [_leg("cur", _group(40, treble_centre(14), 15, seed=40), ts=10.0)]
    rate = next(i for i in _tiles(_acc(x01_pack(_sl(cur, old), {}))) if i["label"] == "Treble 14")
    assert rate["career"] is None and rate["sub"] == "career: aim T20"


def test_miss_anatomy_splits_thin_wide_and_off():
    at = {"at_double": True, "double_target": "D20"}
    darts = [
        _dart(0, 80, ring="single", sector=20, score="S20", ctx=at),    # thin
        _dart(30, 90, ring="single", sector=5, score="S5", ctx=at),     # wide
        _dart(200, 10, ring="miss", sector=None, score="MISS", ctx=at), # off
        _dart(0, 100, ring="double", sector=20, score="D20",
              ctx={**at, "leg_won": True}),                             # a HIT, not a miss
    ]
    rows = miss_anatomy([_leg("a", darts)])
    assert rows == [["D20", 1, 1, 1]]        # target, thin, wide, off


def test_miss_anatomy_is_unaffected_by_the_scoring_treble():
    at = {"at_double": True, "double_target": "D16"}
    misses = [_dart(0, -100, ring="single", sector=3, score="S3", ctx=at)]
    darts = _group(60, treble_centre(14), 15, seed=7) + misses
    sec = _acc(x01_pack(_sl([_leg("a", darts)]), {}))
    table = next(b for b in sec["blocks"] if b["kind"] == "table")
    assert table["rows"] == [["D16", 0, 1, 0]]


def test_bull_attempts_are_left_out_of_the_anatomy():
    at = {"at_double": True, "double_target": "BULL"}
    darts = [_dart(0, 20, ring="25", sector=None, score="25", ctx=at)]
    assert miss_anatomy([_leg("a", darts)]) == []


def test_accuracy_survives_a_window_with_no_scoring_darts():
    darts = [_dart(0, 100, ring="double", sector=16, score="D16", intent=_ROUTE_INTENT)]
    blk = _board(_acc(x01_pack(_sl([_leg("a", darts)]), {})))
    assert blk["points"] == [] and blk["overlay"] is None


def test_with_two_homes_the_share_is_of_all_scoring_darts_wild_ones_included():
    """"% of scoring darts" was computed over the attributed darts only. 60 darts
    at T20 / T19 plus 6 wild ones far from both: each share is of all 66."""
    wild = [_landed(-160.0, 20.0) for _ in range(6)]              # out by the 11/8, far from both
    sec = _acc(x01_pack(_sl([_leg("a", _mixed_visits(20, seed=4) + wild)]), {}))
    blk = _board(sec)
    assert [h["label"] for h in blk["aim"]["homes"]] == ["T20", "T19"] and blk["aim"]["wild"] == 6
    tiles = {i["label"]: i for i in _tiles(sec)}
    assert tiles["Treble 20"]["sub"].startswith("61% of scoring darts")          # 40 / 66
    assert tiles["Treble 19"]["sub"].startswith("30% of scoring darts")          # 20 / 66
    assert "treble 20 (61%) and treble 19 (30%)" in _notes(sec)


def test_a_tap_counts_for_the_hit_rate_but_never_for_the_mm():
    """The Targets rule (target_miss.measured) on X01 too: a corrected dart's point is where a
    finger landed on the screen. A group on the treble plus a run of corrected darts tapped 20 mm
    low must still read as on the treble, and the note says what was left out."""
    good = [_landed(0, 103) for _ in range(MIN_DARTS)]
    taps = [dict(_landed(0, 83), corrected=True) for _ in range(MIN_DARTS)]
    sec = _acc(x01_pack(_sl([_leg("a", good + taps)]), {}))
    blk = _board(sec)
    assert blk["overlay"]["offset"] == {"dx": 0.0, "dy": 0.0}
    assert "%d corrected, hand-added or restored darts count for the hit rate, not for the mm" % MIN_DARTS \
        in _notes(sec)
    t20 = next(i for i in _tiles(sec) if i["label"] == "Treble 20")
    assert t20["value"] == 50.0                       # the taps still count as darts at T20


def test_one_measured_dart_among_taps_gets_no_mm():
    """A clear aim from taps plus a single camera reading: no centroid, no 0.0 mm grouping."""
    taps = [dict(_landed(0, 103), corrected=True) for _ in range(MIN_DARTS)]
    sec = _acc(x01_pack(_sl([_leg("a", taps + [_landed(3, 100)])]), {}))
    assert _board(sec)["overlay"] is None and _board(sec)["overlays"] == []
    assert next(i for i in _tiles(sec) if i["label"] == "Grouping")["value"] is None
