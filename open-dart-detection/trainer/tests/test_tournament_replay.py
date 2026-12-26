from typing import Any

import pytest

from trainer.games.registry import make_game
from trainer.games.base import Throw
from trainer.tournament.replay import effective_throws, replay_match, ReplayDivergence

CFG = {"legs_to_win": 2, "start": 501, "double_out": True}


def T(score, sector, ring):
    return {"type": "throw_committed", "set": 1, "score": score, "sector": sector,
            "ring": ring, "x": None, "y": None}


def after(g):
    return {"cur": g.cur, "legs": list(g.legs), "remaining": [s.score for s in g.games]}


def live_and_events(throw_specs):
    g: Any = make_game("match501", {"players": ["A", "B"], "legs": 2})
    evs = []
    for spec in throw_specs:
        if spec == "PULL":
            g.new_visit()
            evs.append({"type": "visit_pull"})
            continue
        if spec == "VISIT_END":
            g.commit_visit_end()
            evs.append({"type": "visit_ended"})
            continue
        score, sector, ring = spec
        g.apply_throw(Throw(score, sector, ring))
        e = T(score, sector, ring)
        e["after"] = after(g)
        evs.append(e)
    return g, evs


def test_replay_equals_live_including_bust_and_short_visit():
    g, evs = live_and_events([
        ("T20", 20, "triple"), ("T20", 20, "triple"), ("T20", 20, "triple"),
        ("S1", 1, "single"), "VISIT_END",
        ("T20", 20, "triple"), ("T20", 20, "triple"), ("T20", 20, "triple"),
    ])
    r = replay_match(CFG, ["A", "B"], evs)
    assert after(r) == after(g)


def test_correct_then_continue_visit_replays():
    import copy
    g: Any = make_game("match501", {"players": ["A", "B"], "legs": 2})
    evs = []
    snap = copy.deepcopy(g)
    g.apply_throw(Throw("T20", 20, "triple"))
    e = T("T20", 20, "triple")
    e["after"] = after(g)
    evs.append(e)
    g = copy.deepcopy(snap)
    g.apply_throw(Throw("S20", 20, "single"))
    evs.append({"type": "throw_corrected", "score": "S20", "sector": 20, "ring": "single",
                "x": None, "y": None, "after": after(g)})
    for spec in [("S19", 19, "single"), ("S3", 3, "single")]:
        g.apply_throw(Throw(*spec))
        e2 = T(*spec)
        e2["after"] = after(g)
        evs.append(e2)
    r = replay_match(CFG, ["A", "B"], evs)
    assert after(r) == after(g)


def test_effective_sequence_correct_and_void():
    evs = [T("S20", 20, "single"), T("S5", 5, "single"),
           {"type": "throw_corrected", "score": "T5", "sector": 5, "ring": "triple",
            "x": None, "y": None},
           T("S1", 1, "single"),
           {"type": "throw_voided"}]
    eff = effective_throws(evs)
    assert [e["score"] for e in eff] == ["S20", "T5"]


def test_effective_throws_visit_idx_amends_that_dart_not_only_the_last():
    evs = [T("S2", 2, "single"), T("D9", 9, "double"),
           {"type": "throw_corrected", "score": "T2", "sector": 2, "ring": "triple",
            "visit_idx": 0, "x": None, "y": None},
           {"type": "throw_corrected", "score": "S9", "sector": 9, "ring": "single",
            "visit_idx": 1, "x": None, "y": None}]
    eff = effective_throws(evs)
    assert [e["score"] for e in eff] == ["T2", "S9"]


def test_effective_throws_visit_idx_voids_that_dart_not_only_the_last():
    evs = [T("S20", 20, "single"), T("S1", 1, "single"),
           {"type": "throw_voided", "visit_idx": 0}]
    eff = effective_throws(evs)
    assert [e["score"] for e in eff] == ["S1"]


def test_void_first_of_two_replays_without_divergence():
    """Voiding dart 1 of 2 leaves dart 2's stored `after` stale — rewrite it."""
    g: Any = make_game("match501", {"players": ["A", "B"], "legs": 2})
    evs = []
    g.apply_throw(Throw("S20", 20, "single"))
    e0 = T("S20", 20, "single")
    e0["after"] = after(g)
    evs.append(e0)
    g.apply_throw(Throw("S1", 1, "single"))
    e1 = T("S1", 1, "single")
    e1["after"] = after(g)
    evs.append(e1)
    g2: Any = make_game("match501", {"players": ["A", "B"], "legs": 2})
    g2.apply_throw(Throw("S1", 1, "single"))
    evs.append({"type": "throw_voided", "visit_idx": 0, "after": after(g2)})
    r = replay_match(CFG, ["A", "B"], evs)
    assert after(r)["remaining"] == [500, 501]


def test_correcting_the_last_dart_keeps_earlier_afters_verifiable():
    """A correction nulls only the `after` of darts AT/AFTER the amended slot.
    Nulling dart 1's after on a dart-3 correction switched divergence detection
    off for the whole visit."""
    _g, evs = live_and_events([("S20", 20, "single"), ("S5", 5, "single"), ("S1", 1, "single")])
    g2: Any = make_game("match501", {"players": ["A", "B"], "legs": 2})
    for sc, sec, rg in (("S20", 20, "single"), ("S5", 5, "single"), ("T1", 1, "triple")):
        g2.apply_throw(Throw(sc, sec, rg))
    evs.append({"type": "throw_corrected", "score": "T1", "sector": 1, "ring": "triple",
                "visit_idx": 2, "x": None, "y": None, "after": after(g2)})
    eff = effective_throws(evs)
    assert eff[0]["after"] is not None and eff[1]["after"] is not None
    assert eff[2]["after"]["remaining"] == [473, 501]
    assert after(replay_match(CFG, ["A", "B"], evs))["remaining"] == [473, 501]
    evs[0]["after"]["remaining"] = [999, 501]        # dart 1 is still checked
    with pytest.raises(ReplayDivergence):
        replay_match(CFG, ["A", "B"], evs)


def test_correcting_a_middle_dart_nulls_only_later_afters():
    _g, evs = live_and_events([("S20", 20, "single"), ("S5", 5, "single"), ("S1", 1, "single")])
    g2: Any = make_game("match501", {"players": ["A", "B"], "legs": 2})
    for sc, sec, rg in (("S20", 20, "single"), ("T5", 5, "triple"), ("S1", 1, "single")):
        g2.apply_throw(Throw(sc, sec, rg))
    evs.append({"type": "throw_corrected", "score": "T5", "sector": 5, "ring": "triple",
                "visit_idx": 1, "x": None, "y": None, "after": after(g2)})
    eff = effective_throws(evs)
    assert eff[0]["after"] is not None
    assert eff[1]["after"] is None
    assert eff[2]["after"]["remaining"] == [465, 501]
    assert after(replay_match(CFG, ["A", "B"], evs))["remaining"] == [465, 501]


def test_divergence_is_loud():
    _g, evs = live_and_events([("T20", 20, "triple")])
    evs[0]["after"]["remaining"] = [999, 501]
    with pytest.raises(ReplayDivergence) as ei:
        replay_match(CFG, ["A", "B"], evs)
    assert ei.value.expected["remaining"] == [999, 501]


def test_full_leg_checkout_replays():
    g: Any = make_game("match501", {"players": ["A", "B"], "legs": 1, "start": 170})
    evs = []
    darts: list[Any] = [("T20", 20, "triple"), ("T20", 20, "triple"), ("BULL", None, "bull")]
    for score, sector, ring in darts:
        g.apply_throw(Throw(score, sector, ring))
        e = T(score, sector, ring)
        e["after"] = after(g)
        evs.append(e)
    r = replay_match({"legs_to_win": 1, "start": 170, "double_out": True}, ["A", "B"], evs)
    assert r.is_over and r.result == ("A", "B")


def test_takeout_rewind_replays_like_live():
    """A takeout flushed S18 (+ its visit_ended/visit_pull turn
    machinery), the player used takeout-undo (/visit/resume), threw on, and the visit later
    re-committed S18/MISS/S5. Without a journaled rewind fact the S18 exists twice and replay
    diverges (it did, blocking resume). visit_rewound erases the takeout's
    output; replay must equal a live game that never saw the flushed S18."""
    live: Any = make_game("match501", {"players": ["A", "B"], "legs": 2})
    evs = []
    for spec in [("S5", 5, "single"), ("S5", 5, "single"), ("S20", 20, "single")]:
        live.apply_throw(Throw(*spec))
        e = T(*spec)
        e["after"] = after(live)
        evs.append(e)
    live.commit_visit_end()
    evs.append({"type": "visit_ended"})
    live.new_visit()
    evs.append({"type": "visit_pull"})
    # the takeout's flush-commit + machinery — journaled live, then rewound (live game object
    # never keeps this state: the undo restored the pre-takeout snapshot)
    evs.append({"type": "throw_committed", "set": 1, "score": "S18", "sector": 18,
                "ring": "single", "x": None, "y": None})
    evs.append({"type": "visit_ended"})
    evs.append({"type": "visit_pull"})
    evs.append({"type": "visit_rewound", "n_voided": 1})
    # play continues from the restored card; the eventual commit re-records all three
    for spec in [("S18", 18, "single"), ("MISS", 1, "miss"), ("S5", 5, "single")]:
        live.apply_throw(Throw(*spec))
        e = T(*spec)
        e["after"] = after(live)
        evs.append(e)
    live.commit_visit_end()
    evs.append({"type": "visit_ended"})
    r = replay_match(CFG, ["A", "B"], evs)
    assert after(r) == after(live)


def test_rewind_with_zero_flushed_erases_only_trailing_boundaries():
    """A takeout that flushed nothing still journals its visit_ended/visit_pull; undoing it
    must erase exactly that pair — and not eat into the previous intact visit."""
    live: Any = make_game("match501", {"players": ["A", "B"], "legs": 2})
    evs = []
    for spec in [("S20", 20, "single"), ("S20", 20, "single"), ("S20", 20, "single")]:
        live.apply_throw(Throw(*spec))
        e = T(*spec)
        e["after"] = after(live)
        evs.append(e)
    live.commit_visit_end()
    evs.append({"type": "visit_ended"})
    live.new_visit()
    evs.append({"type": "visit_pull"})
    live.apply_throw(Throw("S1", 1, "single"))
    e = T("S1", 1, "single")
    e["after"] = after(live)
    evs.append(e)
    # phantom takeout machinery, then its undo
    evs.append({"type": "visit_ended"})
    evs.append({"type": "visit_pull"})
    evs.append({"type": "visit_rewound", "n_voided": 0})
    live.apply_throw(Throw("S2", 2, "single"))
    e = T("S2", 2, "single")
    e["after"] = after(live)
    evs.append(e)
    r = replay_match(CFG, ["A", "B"], evs)
    assert after(r) == after(live)


# ── a dart recovered LATE keeps its slot ───────────────────────────────────
#
# `/review/add idx=N` inserts locally at slot N; the hub journal is append-only, so the
# row arrives at the tail carrying `visit_idx`. Everything below asserts the two agree.
# Old journals have no `visit_idx` at all — every test ABOVE this line is the backward
# compatibility proof, and `test_insert_without_visit_idx_still_appends` pins it directly.


def _game(start=501, legs=2):
    return make_game("match501", {"players": ["A", "B"], "legs": legs, "start": start})


def _insert(spec, visit_idx, effective_specs, start=501, legs=2):
    """The row the hub journals for a late dart (match_service._insert_throw): the slot it
    belongs at, plus the snapshot of the visit after EVERY dart replays in that order."""
    g = _game(start, legs)
    for s in effective_specs:
        g.apply_throw(Throw(*s))
    e = T(*spec)
    e["visit_idx"] = visit_idx
    e["after"] = after(g)
    return e


def test_insert_at_slot_0_of_a_two_dart_visit():
    """The field case: dart 1 recovered after darts 2 and 3 were detected.
    The hub used to journal [T20, T20, D12] where the board said [D12, T20, T20]."""
    _g, evs = live_and_events([("T20", 20, "triple"), ("T20", 20, "triple")])
    order = [("D12", 12, "double"), ("T20", 20, "triple"), ("T20", 20, "triple")]
    evs.append(_insert(("D12", 12, "double"), 0, order))
    eff = effective_throws(evs)
    assert [e["score"] for e in eff] == ["D12", "T20", "T20"]
    # the visit's snapshot rides to its LAST dart; the ones it invalidated are nulled
    assert eff[0]["after"] is None and eff[1]["after"] is None
    assert eff[2]["after"]["remaining"] == [357, 501]
    assert after(replay_match(CFG, ["A", "B"], evs))["remaining"] == [357, 501]


def test_insert_without_visit_idx_still_appends():
    """Backward compatibility: an untagged throw lands where it always did — the tail."""
    _g, evs = live_and_events([("T20", 20, "triple"), ("T20", 20, "triple")])
    g = _game()
    for s in [("T20", 20, "triple"), ("T20", 20, "triple"), ("D12", 12, "double")]:
        g.apply_throw(Throw(*s))
    e = T("D12", 12, "double")
    e["after"] = after(g)
    evs.append(e)
    assert [x["score"] for x in effective_throws(evs)] == ["T20", "T20", "D12"]
    assert after(replay_match(CFG, ["A", "B"], evs))["remaining"] == [357, 501]


def test_insert_past_the_tail_is_an_append_not_a_hole():
    _g, evs = live_and_events([("T20", 20, "triple")])
    evs.append(_insert(("S5", 5, "single"), 7, [("T20", 20, "triple"), ("S5", 5, "single")]))
    assert [x["score"] for x in effective_throws(evs)] == ["T20", "S5"]
    assert after(replay_match(CFG, ["A", "B"], evs))["remaining"] == [436, 501]


def test_insert_can_bust_the_visit():
    """Order is the whole story here: [S10, T20] scores 10 then busts on the T20 and
    reverts to 50; [T20, S10] busts on dart ONE and the S10 is a dead dart. Both leave
    50 on the board, but only the second is what the player actually threw."""
    g = _game(start=50)
    g.apply_throw(Throw("S10", 10, "single"))
    e = T("S10", 10, "single")
    e["after"] = after(g)
    evs = [e]
    evs.append(_insert(("T20", 20, "triple"), 0,
                       [("T20", 20, "triple"), ("S10", 10, "single")], start=50))
    eff = effective_throws(evs)
    assert [x["score"] for x in eff] == ["T20", "S10"]
    live = _game(start=50)
    for s in [("T20", 20, "triple"), ("S10", 10, "single")]:
        live.apply_throw(Throw(*s))
    r = replay_match({"legs_to_win": 2, "start": 50, "double_out": True}, ["A", "B"], evs)
    assert after(r) == after(live)
    assert after(r)["remaining"][0] == 50          # busted back to the visit start


def test_insert_can_complete_the_leg():
    """100 left, D20 journaled (60 to go). The recovered T20 goes BEFORE it — and now the
    D20 is a checkout. The leg lands in replay because the whole visit is re-applied."""
    g = _game(start=100)
    g.apply_throw(Throw("D20", 20, "double"))
    e = T("D20", 20, "double")
    e["after"] = after(g)
    evs = [e]
    evs.append(_insert(("T20", 20, "triple"), 0,
                       [("T20", 20, "triple"), ("D20", 20, "double")], start=100))
    assert [x["score"] for x in effective_throws(evs)] == ["T20", "D20"]
    live = _game(start=100)
    for s in [("T20", 20, "triple"), ("D20", 20, "double")]:
        live.apply_throw(Throw(*s))
    r = replay_match({"legs_to_win": 2, "start": 100, "double_out": True}, ["A", "B"], evs)
    assert list(r.legs) == [1, 0]
    assert after(r) == after(live)


def test_correction_after_an_insert_addresses_the_effective_slot():
    """`visit_idx` means the same thing on every verb: the slot in the visit as THROWN.
    A correction landing after an insert must not address the pre-insert order — that is
    the shift `_amend_pos` would silently make if the fold appended."""
    _g, evs = live_and_events([("T20", 20, "triple"), ("T20", 20, "triple")])
    order = [("D12", 12, "double"), ("T20", 20, "triple"), ("T20", 20, "triple")]
    evs.append(_insert(("D12", 12, "double"), 0, order))
    g2 = _game()
    for s in [("S12", 12, "single"), ("T20", 20, "triple"), ("T20", 20, "triple")]:
        g2.apply_throw(Throw(*s))
    evs.append({"type": "throw_corrected", "score": "S12", "sector": 12, "ring": "single",
                "visit_idx": 0, "x": None, "y": None, "after": after(g2)})
    eff = effective_throws(evs)
    assert [x["score"] for x in eff] == ["S12", "T20", "T20"]
    assert after(replay_match(CFG, ["A", "B"], evs))["remaining"] == [369, 501]


def test_void_after_an_insert_addresses_the_effective_slot():
    _g, evs = live_and_events([("T20", 20, "triple"), ("S5", 5, "single")])
    order = [("D12", 12, "double"), ("T20", 20, "triple"), ("S5", 5, "single")]
    evs.append(_insert(("D12", 12, "double"), 0, order))
    g2 = _game()
    for s in [("D12", 12, "double"), ("S5", 5, "single")]:
        g2.apply_throw(Throw(*s))
    evs.append({"type": "throw_voided", "visit_idx": 1, "after": after(g2)})
    assert [x["score"] for x in effective_throws(evs)] == ["D12", "S5"]
    assert after(replay_match(CFG, ["A", "B"], evs))["remaining"] == [472, 501]


def test_insert_only_reaches_the_open_visit():
    """visit_idx is scoped to the visit the dart arrives in — a boundary re-bases it, so a
    late dart can never reorder a visit that has already been pulled."""
    _g, evs = live_and_events([("S20", 20, "single"), "VISIT_END", "PULL",
                               ("S1", 1, "single")])
    g = _game()
    g.apply_throw(Throw("S20", 20, "single"))
    g.commit_visit_end()
    g.new_visit()
    for s in [("S3", 3, "single"), ("S1", 1, "single")]:
        g.apply_throw(Throw(*s))
    e = T("S3", 3, "single")
    e["visit_idx"] = 0
    e["after"] = after(g)
    evs.append(e)
    assert [x["score"] for x in effective_throws(evs)] == ["S20", "S3", "S1"]
    assert after(replay_match(CFG, ["A", "B"], evs)) == after(g)
