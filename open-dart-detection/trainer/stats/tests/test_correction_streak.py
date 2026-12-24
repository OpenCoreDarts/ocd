"""How long this board has gone since a correction, and what that correction was.

The classifier and the walk are pure (no database). Each kind the classifier can return has its
own assertion. A row that is not a correction comes back with no kind and no stop.
"""
from trainer.stats.correction_streak import classify_removed, classify_throw, summarize


def _throw(**kw):
    row = {
        "id": 1, "captured_ts": 1_000.0, "voided": 0, "corrected": 0, "source": "model",
        "bounce": 0, "x_mm": 0.0, "y_mm": 50.0, "proposed_x_mm": 0.0, "proposed_y_mm": 50.0,
        "score": "S20", "dart_origin": "detected",
    }
    row.update(kw)
    return row


def _segment(**kw):
    """Proposal sits on S20; the player left T20."""
    row = _throw(corrected=1, score="T20", x_mm=0.0, y_mm=103.0,
                 proposed_x_mm=0.0, proposed_y_mm=50.0)
    row.update(kw)
    return row


def _removed(**kw):
    row = {"id": 1, "reason": "phantom", "dart_origin": "detected", "removed_ts": 1_000.0,
           "context": {}}
    row.update(kw)
    return row


def test_a_wrong_score_is_wrong_placement():
    got = classify_throw(_segment())
    assert got["kind"] == "wrong_placement" and got["detail"] == "segment"


def test_inner_and_outer_single_are_wrong_placement_of_the_field():
    # proposal (0, 50) is the inner single; (0, 130) is the outer single. Both score S20.
    got = classify_throw(_throw(corrected=1, score="S20", x_mm=0.0, y_mm=130.0))
    assert got["kind"] == "wrong_placement" and got["detail"] == "bed"


def test_a_marker_moved_inside_the_field_is_wrong_placement():
    # same bed (inner single 20), corrected flag already set: the marker moved, the score did not.
    got = classify_throw(_throw(corrected=1, score="S20", x_mm=0.0, y_mm=58.0))
    assert got["kind"] == "wrong_placement" and got["detail"] == "cosmetic"


def test_a_sub_6mm_same_score_tap_is_not_a_correction():
    got = classify_throw(_throw(corrected=0, dart_origin="detected", x_mm=0.0, y_mm=52.0))
    assert got["kind"] is None and got["stop"] is None and got["counts"] is True


def test_a_dart_added_by_hand_is_motion():
    got = classify_throw(_throw(dart_origin="added_by_player", corrected=0,
                                proposed_x_mm=None, proposed_y_mm=None))
    assert got["kind"] == "motion" and got["detail"] == "missed_dart"


def test_a_bounce_the_player_added_is_motion():
    got = classify_throw(_throw(dart_origin="bounce_by_player", corrected=0, bounce=1,
                                x_mm=None, y_mm=None, proposed_x_mm=None, proposed_y_mm=None))
    assert got["kind"] == "motion" and got["detail"] == "bounce_not_seen"


def test_a_detected_dart_turned_into_a_bounce_is_motion():
    got = classify_throw(_throw(dart_origin="detected", bounced_by_player=True, corrected=0,
                                bounce=1, x_mm=None, y_mm=None))
    assert got["kind"] == "motion" and got["detail"] == "bounce_not_seen"


def test_a_bounce_the_board_called_and_the_player_left_is_not_a_correction():
    got = classify_throw(_throw(dart_origin="auto_bounce", auto_bounce_overturned=False,
                                corrected=0, bounce=1, x_mm=None, y_mm=None,
                                proposed_x_mm=None, proposed_y_mm=None, source="auto-bounce"))
    assert got["kind"] is None and got["stop"] is None and got["counts"] is True


def test_a_false_bounce_call_is_motion():
    got = classify_throw(_throw(dart_origin="auto_bounce", auto_bounce_overturned=True,
                                corrected=0, source="auto-bounce"))
    assert got["kind"] == "motion" and got["detail"] == "false_bounce"


def test_a_phantom_is_motion():
    got = classify_removed(_removed(reason="phantom", dart_origin="detected"))
    assert got["kind"] == "motion" and got["detail"] == "phantom"


def test_a_phantom_from_a_pull_that_came_too_soon_is_its_own_detail():
    got = classify_removed(_removed(context={"occlusion": True}))
    assert got["kind"] == "motion" and got["detail"] == "pull_too_soon"


def test_an_undo_a_clear_and_a_superseded_row_are_not_corrections():
    for reason in ("undone", "cleared", "superseded", "refused", "bounce"):
        got = classify_removed(_removed(reason=reason))
        assert got["kind"] is None and got["stop"] is None and got["counts"] is False, reason


def test_a_dart_that_missed_the_board_is_not_a_correction():
    got = classify_throw(_throw(dart_origin="missed_board_by_player", source="missed-board",
                                corrected=0, x_mm=None, y_mm=None,
                                proposed_x_mm=None, proposed_y_mm=None))
    assert got["kind"] is None and got["stop"] is None and got["counts"] is True


def test_a_corrected_dart_with_no_proposal_is_unknown_kind():
    got = classify_throw(_throw(corrected=1, proposed_x_mm=None, proposed_y_mm=None))
    assert got["stop"] == "unknown_kind" and got["kind"] is None and got["detail"] is None


def test_an_unknown_source_is_unreadable():
    got = classify_throw(_throw(source="restore", corrected=0, dart_origin=None,
                                x_mm=0.0, y_mm=50.0))
    assert got["stop"] == "unreadable"
    assert got["kind"] is None and got["counts"] is False


def test_a_missing_origin_is_read_from_source():
    got = classify_throw(_throw(dart_origin=None, source="manual-add", corrected=0,
                                proposed_x_mm=None, proposed_y_mm=None, x_mm=0.0, y_mm=70.0))
    assert got["kind"] == "motion" and got["detail"] == "missed_dart"


def test_an_unstamped_corrected_dart_with_a_proposal_is_wrong_placement():
    got = classify_throw(_segment(dart_origin=None, source="model"))
    assert got["kind"] == "wrong_placement" and got["detail"] == "segment"


def _clean(i, ts, **kw):
    return _throw(id=i, captured_ts=ts, **kw)


def test_the_streak_counts_darts_committed_after_the_last_correction():
    rows = [_segment(id=1, captured_ts=100.0),
            _clean(2, 200.0), _clean(3, 300.0), _clean(4, 400.0)]
    got = summarize(rows, [], 1_000.0)
    assert got["darts"] == 3 and got["kind"] == "wrong_placement" and got["state"] == "clean_run"
    assert got["detail"] == "segment" and got["last_ts"] == 100.0


def test_a_later_phantom_wins_over_an_earlier_placement():
    rows = [_segment(id=1, captured_ts=100.0), _clean(2, 150.0), _clean(3, 600.0)]
    removed = [_removed(removed_ts=500.0)]
    got = summarize(rows, removed, 1_000.0)
    assert got["kind"] == "motion" and got["detail"] == "phantom" and got["state"] == "clean_run"
    assert got["darts"] == 1 and got["last_ts"] == 500.0


def test_voided_darts_are_not_in_the_streak():
    rows = [_segment(id=1, captured_ts=100.0),
            _clean(2, 200.0, voided=1), _clean(3, 300.0)]
    got = summarize(rows, [], 1_000.0)
    assert got["darts"] == 1 and got["state"] == "clean_run"


def test_an_unfinished_games_darts_count():
    """The walk never reads a game row, so a dart from a game that is still open counts."""
    rows = [_segment(id=1, captured_ts=100.0), _clean(2, 200.0)]
    assert "status" not in rows[1]
    got = summarize(rows, [], 1_000.0)
    assert got["darts"] == 1 and got["state"] == "clean_run"


def test_a_stats_off_throw_counts():
    rows = [_segment(id=1, captured_ts=100.0), _clean(2, 200.0, tracked=0)]
    got = summarize(rows, [], 1_000.0)
    assert got["darts"] == 1


def test_a_guest_throw_counts_on_the_board():
    rows = [_segment(id=1, captured_ts=100.0),
            _clean(2, 200.0, context={"thrower": "a guest"})]
    assert "thrower_npub" not in rows[1].get("context", {})
    got = summarize(rows, [], 1_000.0)
    assert got["darts"] == 1


def test_a_calibration_change_does_not_reset_the_streak():
    rows = [_segment(id=1, captured_ts=100.0, calibration_id="old"),
            _clean(2, 200.0, calibration_id="new"),
            _clean(3, 300.0, calibration_id="new")]
    got = summarize(rows, [], 1_000.0)
    assert got["darts"] == 2 and got["state"] == "clean_run" and got["last_ts"] == 100.0


def test_a_model_change_does_not_reset_the_streak():
    rows = [_segment(id=1, captured_ts=100.0, model_version="m1"),
            _clean(2, 200.0, model_version="m2")]
    got = summarize(rows, [], 1_000.0)
    assert got["darts"] == 1 and got["last_ts"] == 100.0


def test_a_restored_placement_still_counts():
    """A restore keeps corrected and dart_origin. capture_id stays null. It is still the event."""
    rows = [_segment(id=1, captured_ts=100.0, backfilled=1, capture_id=None),
            _clean(2, 200.0)]
    got = summarize(rows, [], 1_000.0)
    assert got["state"] == "clean_run" and got["kind"] == "wrong_placement" and got["darts"] == 1
    assert got["last_ts"] == 100.0


def test_a_restored_row_with_no_origin_and_source_restore_stops_the_number():
    rows = [_segment(id=1, captured_ts=100.0),
            _throw(id=2, captured_ts=200.0, source="restore", corrected=0, dart_origin=None)]
    got = summarize(rows, [], 1_000.0)
    assert got["state"] == "unreadable" and got["darts"] is None
    assert got["kind"] is None and got["detail"] is None


def test_no_corrections_and_every_dart_readable_says_none():
    got = summarize([_clean(1, 100.0), _clean(2, 200.0)], [], 1_000.0)
    assert got == {"state": "none", "darts": 2, "last_ts": None, "kind": None, "detail": None}


def test_no_rows_says_empty():
    got = summarize([], [], 1_000.0)
    assert got == {"state": "empty", "darts": None, "last_ts": None, "kind": None, "detail": None}


def test_darts_of_the_visit_committed_after_a_phantom_count_as_after_it():
    removed = [_removed(removed_ts=100.0)]
    rows = [_clean(1, 200.0), _clean(2, 300.0)]
    got = summarize(rows, removed, 1_000.0)
    assert got["state"] == "clean_run" and got["detail"] == "phantom" and got["darts"] == 2
    assert got["last_ts"] == 100.0


def test_an_unknown_kind_withholds_the_count():
    rows = [_throw(id=1, captured_ts=100.0, corrected=1, proposed_x_mm=None, proposed_y_mm=None),
            _clean(2, 50.0)]
    got = summarize(rows, [], 1_000.0)
    assert got["state"] == "unknown_kind" and got["darts"] is None and got["last_ts"] == 100.0


def test_an_auto_bounce_the_player_left_does_not_break_the_streak():
    rows = [_segment(id=1, captured_ts=100.0),
            _throw(id=2, captured_ts=200.0, dart_origin="auto_bounce", auto_bounce_overturned=False,
                   bounce=1, x_mm=None, y_mm=None, proposed_x_mm=None, proposed_y_mm=None,
                   source="auto-bounce", score="MISS"),
            _clean(3, 300.0)]
    got = summarize(rows, [], 1_000.0)
    assert got["state"] == "clean_run" and got["darts"] == 2 and got["kind"] == "wrong_placement"
