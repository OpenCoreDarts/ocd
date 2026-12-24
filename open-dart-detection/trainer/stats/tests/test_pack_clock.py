"""Around the Clock on the Stats page: the best and the worst numbers ("do we
have on the stats page for Around the clock (doubles) best and worst numbers?" — "yes, build it"),
ranked on the Targets card's own darts since the Numbers table was merged into it."""
from trainer.stats import packs as P
from trainer.stats.window import Slices, Unit


def _dart(target, sector, ring, ring_wanted="double", voided=False):
    return {"score": "x", "ring": ring, "sector": sector, "round_idx": 1, "voided": voided,
            "context": {"target": target, "target_ring": ring_wanted}, "x_mm": 0.0, "y_mm": 0.0,
            "captured_ts": 1.0}


def _slices(throws, career=None, variant="doubles"):
    u = Unit(key="g1", mode="around_the_clock", variant=variant, throws=throws, ended_ts=1.0,
             complete=True, metric=float(len(throws)))
    return Slices(unit="games", n=1, current=[u], previous=[], career=career or [u], trend_ok=False,
                  excluded_incomplete=0)


def _numbers(sections):
    return next(s for s in sections if s["key"] == "numbers")


def _targets(sections):
    sec = next(s for s in sections if s["key"] == "targets")
    return {r[0]: r for b in sec["blocks"] if b["kind"] == "table" for r in b["rows"]}


def _tiles(sections):
    return {i["label"]: i for b in _numbers(sections)["blocks"] if b["kind"] == "tiles" for i in b["items"]}


DOUBLES = (
    [_dart(1, 1, "double")]                                               # D1: 1 dart
    + [_dart(2, 2, "single"), _dart(2, 15, "double"), _dart(2, 2, "double")]   # D2: 3 darts
    + [_dart(3, 3, "single")] * 4 + [_dart(3, 3, "double")]               # D3: 5 darts
    + [_dart(4, 4, "single")] * 2                                         # D4: never hit
    + [_dart("Bull", 25, "25"), _dart("Bull", 25, "bull")]                # Bull: the 25 is no hit in doubles
)


def test_clock_has_its_own_pack():
    assert P.PACKS["around_the_clock"] is not P.generic_pack


def test_the_best_and_the_worst_three_are_named_with_their_darts_per_hit():
    tiles = _tiles(P.pack_for("around_the_clock")(_slices(DOUBLES), {"variant": "doubles"}))
    assert tiles["Best"]["value"] == "D1" and tiles["Best"]["sub"] == "1 dart a hit · then Bull, D2"
    assert tiles["Worst"]["value"] == "D4"
    assert tiles["Worst"]["sub"] == "not hit in 2 darts · then D3, D2"


def test_numbers_are_one_table_the_targets_card_and_the_tiles_rank_on_its_darts():
    """No second table with its own counts and its own untested arrow."""
    sections = P.pack_for("around_the_clock")(_slices(DOUBLES), {"variant": "doubles"})
    assert not [b for b in _numbers(sections)["blocks"] if b["kind"] == "table"]
    rows = _targets(sections)
    assert [rows[k][1] for k in ("D1", "D2", "D3", "D4", "Bull")] == ["1", "3", "5", "2", "2"]


def test_a_short_window_still_crowns_the_real_best_number():
    """the better a number, the fewer darts it takes, so in a 5-game window the
    best numbers have under the 10 darts a printed hit rate needs. Ranked by exact hits over darts,
    a number hit 5 of 5 still beats one hit 5 of 10."""
    games = [Unit(key="g%d" % i, mode="around_the_clock", variant="doubles", ended_ts=float(i),
                  complete=True, metric=3.0,
                  throws=[_dart(6, 6, "double"), _dart(9, 9, "single"), _dart(9, 9, "double")])
             for i in range(5)]
    sl = Slices(unit="games", n=5, current=games, previous=[], career=games, trend_ok=False,
                excluded_incomplete=0)
    sections = P.pack_for("around_the_clock")(sl, {"variant": "doubles"})
    assert _targets(sections)["D6"][2]["v"] is None            # under 10 darts: no printed rate
    assert _tiles(sections)["Best"]["value"] == "D6"


def test_a_bounce_out_is_left_out_of_the_tiles_as_of_the_table():
    darts = [_dart(1, 1, "single"), dict(_dart(1, 1, "miss"), bounce=True), _dart(1, 1, "double")]
    sections = P.pack_for("around_the_clock")(_slices(darts), {"variant": "doubles"})
    assert _targets(sections)["D1"][1] == "2"
    assert _tiles(sections)["Best"]["sub"] == "2 darts a hit"


def test_a_voided_dart_is_left_out():
    darts = [_dart(1, 1, "single"), _dart(1, 1, "single", voided=True), _dart(1, 1, "double")]
    sections = P.pack_for("around_the_clock")(_slices(darts), {"variant": "doubles"})
    assert _targets(sections)["D1"][1] == "2"


def test_the_ring_asked_for_names_the_number_and_decides_a_hit():
    any_ring = [_dart(7, 7, "single", "segment"), _dart(7, 7, "triple", "segment"),
                _dart("Bull", 25, "25", "segment")]
    rows = _targets(P.pack_for("around_the_clock")(_slices(any_ring, variant="any"), {"variant": "any"}))
    assert (rows["7"][1], rows["7"][2]["sub"], rows["Bull"][2]["sub"]) == ("2", "2/2", "1/1")
    trebles = [_dart(7, 7, "single", "triple"), _dart(7, 7, "triple", "triple")]
    rows = _targets(P.pack_for("around_the_clock")(_slices(trebles, variant="triples"),
                                                    {"variant": "triples"}))
    assert rows["T7"][2]["sub"] == "1/2"


def test_with_no_darts_the_section_says_so_and_the_summary_stays():
    sections = P.pack_for("around_the_clock")(_slices([]), {"variant": "doubles"})
    assert [s["key"] for s in sections] == ["summary", "numbers", "targets", "accuracy"]
    assert not [b for b in _numbers(sections)["blocks"] if b["kind"] == "tiles"]
    assert any(b["kind"] == "note" for b in _numbers(sections)["blocks"])


def test_fewer_than_four_numbers_name_no_worst_twice():
    tiles = _tiles(P.pack_for("around_the_clock")(_slices([_dart(1, 1, "double")]), {"variant": "doubles"}))
    assert tiles["Best"]["value"] == "D1" and tiles["Best"]["sub"] == "1 dart a hit"
    assert "Worst" not in tiles


def test_one_point_zero_four_darts_a_hit_reads_one_dart_not_one_darts():
    from trainer.stats.packs.clock import _said
    from trainer.stats.target_miss import Tally
    assert _said((5, "double"), Tally(darts=26, hits=25)) == "D5 · 1 dart a hit"
    assert _said((5, "double"), Tally(darts=3, hits=2)) == "D5 · 1.5 darts a hit"
