"""Which stats.db rows feed the board's own detection meter."""
import pytest

from trainer.stats import detection_local as dl
from trainer.stats.store import StatsStore


def _t(i, cid, origin="detected", *, voided=0, corrected=0, ts=None, rig="seat-n1", ctx=None, **kw):
    c = {} if origin is None else {"dart_origin": origin}
    c.update(ctx or {})
    row = {"id": i, "run_id": "r1", "capture_id": cid, "voided": voided, "corrected": corrected,
           "captured_ts": float(i) if ts is None else ts, "rig_id": rig, "context": c,
           "score": "S20", "x_mm": 0.0, "y_mm": 50.0, "proposed_x_mm": 0.0, "proposed_y_mm": 50.0}
    row.update(kw)
    return row


def _r(cid, reason="phantom", origin="detected", *, voids=None, ts=100.0, rig="seat-n1"):
    return {"capture_id": cid, "reason": reason, "dart_origin": origin, "voided_capture_id": voids,
            "removed_ts": ts, "held_ts": None, "rig_id": rig}


def _det(throws, removed=(), **kw):
    (g,) = dl.select(list(throws), list(removed), **kw).values()
    return dl.meter.summarize(g["buckets"], g["removed"], g["voided"]), g


def test_an_undo_of_a_dart_that_never_left_the_board_is_dropped_and_the_rethrow_is_the_dart():
    d, g = _det([_t(1, "s-r1-t01"), _t(2, "s-r1-t02", voided=1), _t(3, "s-r1-t02", corrected=1)])
    assert (d["detected"], d["detected_ok"], d["detected_corrected"], d["voided"]) == (2, 1, 1, 0)
    assert [t["id"] for t in g["field"]] == [1, 3]


def test_an_undone_dart_with_no_rethrow_and_no_record_is_no_dart():
    d, g = _det([_t(1, "s-r1-t01"), _t(2, "s-r1-t02", voided=1)])
    assert d["detected"] == 1 and d["voided"] == 0 and len(g["field"]) == 1


def test_a_paired_revert_is_one_live_row_per_dart():
    rows = [_t(1, "a", voided=1), _t(2, "b", voided=1), _t(3, "a"), _t(4, "b", corrected=1)]
    d, g = _det(rows)
    assert (d["detected"], d["detected_ok"], d["detected_corrected"]) == (2, 1, 1)
    assert [t["id"] for t in g["field"]] == [3, 4]


def test_a_reverted_dart_removed_as_a_phantom_is_voided_plus_one_phantom():
    d, g = _det([_t(1, "a"), _t(2, "b", voided=1)], [_r("rm1", voids="b")])
    assert (d["detected"], d["voided"], d["phantoms"]) == (1, 1, 1)
    assert d["denominator"] == 2 and d["numerator"] == 1
    assert [t["id"] for t in g["field"]] == [1], "a voided throw is out of the field record too"


def test_a_throw_a_record_names_is_voided_even_while_its_row_still_reads_live():
    """Central's rule is the record, not a flag: mirror it."""
    d, _ = _det([_t(1, "a")], [_r("rm1", "undone", voids="a")])
    assert (d["detected"], d["voided"], d["undone"], d["denominator"]) == (0, 1, 1, 0)
    assert d["detection_acceptance"] is None


def test_rows_without_a_capture_id_are_unstamped_whatever_their_context_says():
    rows = [_t(1, None), _t(2, None, origin="restored", source="restored"), _t(3, None, origin=None),
            _t(4, None, voided=1), _t(5, "a")]
    d, g = _det(rows)
    assert d["unstamped"] == 3 and d["detected"] == 1 and d["unknown"] == 0
    assert d["denominator"] == 1
    assert [t["id"] for t in g["field"]] == [1, 2, 3, 5], "they are still darts of the field record"


def test_the_review_facts_are_read_from_the_context():
    rows = [_t(1, "a", corrected=1, ctx={"bounced_by_player": True}),
            _t(2, "b", "auto_bounce", ctx={"auto_bounce_overturned": True}, corrected=1),
            _t(3, "c", "auto_bounce"), _t(4, "d", "added_by_player", corrected=1),
            _t(5, "e", "bounce_by_player"), _t(6, "f", "missed_board_by_player"), _t(7, "g", "unknown")]
    d, _ = _det(rows)
    assert (d["bounced_by_player"], d["auto_bounce_overturned"], d["auto_bounce_ok"]) == (1, 1, 1)
    assert (d["added_by_player"], d["bounce_by_player"], d["missed_board_by_player"], d["unknown"]) == (1, 1, 1, 1)
    assert d["numerator"] == 1 and d["denominator"] == 5


def test_a_dart_the_card_calls_a_bounce_it_did_not_see_is_a_detection_miss():
    """A placed dart the player bounced is the motion detection's
    miss. The card's predicate (recap._bounced_by_player) and the meter read the same stamped fact
    (trainer.pipeline.origin): in the denominator, never in the numerator."""
    from trainer.stats import recap
    bounced = _t(1, "a", ctx={"bounced_by_player": True}, x_mm=None, y_mm=None, score="MISS")
    assert recap._bounced_by_player(bounced)
    d, _ = _det([bounced, _t(2, "b")])
    assert (d["detected"], d["detected_ok"], d["bounced_by_player"]) == (2, 1, 1)
    assert (d["numerator"], d["denominator"]) == (1, 2)


def test_the_window_is_inclusive_and_the_voided_set_is_not_windowed():
    throws = [_t(1, "a", ts=10.0), _t(2, "b", ts=20.0), _t(3, "c", ts=30.0, voided=1)]
    removed = [_r("rm1", ts=20.0), _r("rm2", ts=99.0, voids="c"), _r("rm3", "cleared", ts=5.0)]
    d, _ = _det(throws, removed, from_ts=10.0, to_ts=30.0)
    assert (d["detected"], d["voided"], d["phantoms"], d["cleared"]) == (2, 1, 1, 0)
    assert dl.select(throws, removed, from_ts=10.5, to_ts=19.5) == {}
    d, _ = _det(throws, removed, from_ts=20.0, to_ts=20.0)
    assert (d["detected"], d["voided"], d["phantoms"]) == (1, 0, 1)


def test_each_rig_gets_its_own_numbers():
    out = dl.select([_t(1, "a"), _t(2, "b", rig="seat-n2")], [_r("rm1", rig="seat-n2")])
    assert set(out) == {"seat-n1", "seat-n2"}
    assert out["seat-n2"]["removed"] == ["phantoms"] and out["seat-n1"]["removed"] == []


def test_times_are_read_as_central_reads_them():
    assert dl.parse_ts(None) is None and dl.parse_ts("") is None
    assert dl.parse_ts("1700000000.5") == 1700000000.5
    assert dl.parse_ts("2026-01-02T03:04:05Z") == dl.parse_ts("2026-01-02T03:04:05+00:00") == dl.parse_ts("2026-01-02T03:04:05")
    assert dl.parse_ts("nan") is None and dl.parse_ts("inf") is None
    with pytest.raises(ValueError):
        dl.parse_ts("last tuesday")


def test_the_field_half_names_a_wrong_segment_a_wrong_bed_and_a_polish():
    rows = [_t(1, "a"),                                                          # accepted
            _t(2, "b", corrected=1, score="S1", x_mm=30.0, y_mm=60.0),           # proposal said S20
            _t(3, "c", corrected=1, score="S20", x_mm=0.0, y_mm=130.0),          # same score, outer single
            _t(4, "d", corrected=1, score="S20", x_mm=0.0, y_mm=58.0),           # same bed, 8 mm
            _t(5, "e", corrected=1, proposed_x_mm=None, proposed_y_mm=None)]     # typed in: nothing to judge
    f = dl.field_summary(rows)
    assert tuple(f) == dl.FIELD_KEYS
    assert (f["throws"], f["accepted"], f["corrected"]) == (5, 1, 4)
    assert (f["corrected_segment"], f["corrected_bed"], f["corrected_cosmetic"]) == (1, 1, 1)
    assert f["score_accuracy"] == pytest.approx(3 / 5) and f["bed_accuracy"] == pytest.approx(2 / 5)
    assert f["correction_mm_median"] == pytest.approx(31.6227766) and f["first_ts"] == 1.0 and f["last_ts"] == 5.0
    assert f["regime_mixed"] is False
    empty = dl.field_summary([])
    assert empty["acceptance"] is None and empty["score_accuracy"] is None and empty["first_ts"] is None


def test_the_route_body_from_a_real_store(tmp_path):
    from trainer.stats.tests.test_store_detection import _facts, _meta
    store = StatsStore(str(tmp_path))
    store.new_game("r1", "x01", {}, "ann", "seat-n1", 1.0)
    store.add_dart(_facts(), round_idx=1, corrected=False, capture_id="s-r0001-t01")
    store.add_dart(_facts(run_id="lost-run"), round_idx=1, corrected=False, capture_id="s-r0001-t02")
    store.add_removed(_meta(rig_id=None))
    body = dl.build_rig_stats(store, own_rig="seat-n1")
    assert body["source"] == "local" and body["basis"]
    (rig,) = body["rigs"]
    assert rig["rig_id"] == "seat-n1" and rig["throws"] == 2
    assert rig["detection"]["detected_ok"] == 2 and rig["detection"]["phantoms"] == 1
    assert rig["detection"]["detection_acceptance"] == pytest.approx(2 / 3)
    empty = dl.build_rig_stats(StatsStore(str(tmp_path / "empty")))
    assert empty["rigs"] == []
    assert empty["correction_streak"]["state"] == "empty"


def test_the_streak_counts_this_board_and_not_a_carried_over_card(tmp_path):
    """A stats.db copied from another card still holds that card's rows. They are not this board."""
    store = StatsStore(str(tmp_path))
    store.new_game("there", "x01", {}, "ann", "seat-n2", 1.0)
    store.new_game("here", "x01", {}, "ann", "seat-n1", 2.0)
    store.add_throw("there", 1, 1, 100.0, "T20", 20, "treble", 0.0, 103.0, {"x": 0.0, "y": 50.0},
                    "model", True, False, {"dart_origin": "detected"}, capture_id="other")
    store.add_throw("here", 1, 1, 200.0, "S20", 20, "single", 0.0, 50.0, {"x": 0.0, "y": 50.0},
                    "model", False, False, {"dart_origin": "detected"}, capture_id="mine")
    streak = dl.build_rig_stats(store, own_rig="seat-n1")["correction_streak"]
    assert streak == {"state": "none", "darts": 1, "last_ts": None, "kind": None, "detail": None}
