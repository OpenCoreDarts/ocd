"""The after-game card counts a dart the board missed: "right first time".

A dart the player added by hand had no proposal, so it never entered the card, and a board that
misses darts could read 100 %. The card now counts every dart of the window: the board's own
(proposed, or its own bounce-out call) and the ones a person had to add."""
from trainer.stats import recap
from trainer.stats.store import StatsStore


def _row(s, run, i, *, score="T20", proposed=None, x=0.0, y=103.0, source="model",
         late_add=False, bounce=False, corrected=False, context=None, ts0=1000.0):
    s.add_throw(run_id=run, round_idx=1 + i // 3, dart_in_visit=1 + i % 3, captured_ts=ts0 + i,
                score=score, sector=20, ring="triple", x_mm=x, y_mm=y, proposed_mm=proposed,
                source=source, corrected=corrected, late_add=late_add, context=context or {},
                bounce=bounce, model_version="m1")


def _card_game(path, rows, run="run-1", player="ann"):
    s = StatsStore(str(path))
    s.new_game(run, "x01", {"start": 501}, player, "rig", 1000.0)
    for i, kw in enumerate(rows):
        _row(s, run, i, **kw)
    s.finish_game(run, 2000.0, float(len(rows)), "lower_better",
                  {"game": "x01", "darts": len(rows), "start": 501})
    return s


def _model(s, run="run-1", player="ann"):
    return recap.build_recap(s, run)["by_player"][player]["model"]


_P = {"x": 0.0, "y": 103.0}
_ADDED = {"proposed": None, "source": "manual-add", "late_add": True}
_MISS = {"x": None, "y": None, "score": "MISS"}


def test_a_dart_added_by_hand_is_a_missed_dart(tmp_path):
    """A card read 100 % with a dart Detect now did not find."""
    s = _card_game(tmp_path, [{"proposed": _P}, {"proposed": _P}, dict(_ADDED)])
    m = _model(s)
    for card in (m["this_game"], m["usual"]):
        assert (card["darts"], card["missed"], card["right"]) == (3, 1, 2)
        assert abs(card["right_first_time"] - 2 / 3) < 1e-9
        # the old figures stay as they were, for a page that still reads them
        assert (card["throws"], card["accepted"], card["moved_field"]) == (2, 2, 0)
        assert card["acceptance"] == 1.0


def test_a_dart_moved_to_another_field_is_not_right_first_time(tmp_path):
    s = _card_game(tmp_path, [{"proposed": _P},
                              {"proposed": {"x": 0.0, "y": 120.0}, "corrected": True, "y": 80.0}])
    tg = _model(s)["this_game"]
    assert (tg["darts"], tg["missed"], tg["right"]) == (2, 0, 1)
    assert tg["right_first_time"] == 0.5


def test_a_bounce_the_board_called_is_not_a_miss(tmp_path):
    """An auto bounce-out is the board's own call: right first time when it stands. A player's
    💥 on an empty card is a dart the board did not see (the detection meter counts it so too)."""
    auto = {"proposed": None, "source": "auto-bounce", "late_add": True, "bounce": True, **_MISS}
    tg = _model(_card_game(tmp_path / "a", [{"proposed": _P}, auto]))["this_game"]
    assert (tg["darts"], tg["missed"], tg["right"]) == (2, 0, 2)
    typed = {**_ADDED, "bounce": True, **_MISS}
    tg = _model(_card_game(tmp_path / "b", [{"proposed": _P}, typed]))["this_game"]
    assert (tg["darts"], tg["missed"], tg["right"]) == (2, 1, 1)


def test_an_auto_bounce_the_player_placed_is_not_right_first_time(tmp_path):
    placed = {"proposed": None, "source": "auto-bounce", "late_add": True}
    tg = _model(_card_game(tmp_path, [{"proposed": _P}, placed]))["this_game"]
    assert (tg["darts"], tg["missed"], tg["right"]) == (2, 0, 1)


def test_a_dart_that_missed_the_board_is_not_on_the_card(tmp_path):
    """No board could see a dart that never touched it: outside the card."""
    off = {"proposed": None, "source": "missed-board", "late_add": True, **_MISS}
    tg = _model(_card_game(tmp_path, [{"proposed": _P}, off]))["this_game"]
    assert (tg["darts"], tg["missed"], tg["right_first_time"]) == (1, 0, 1.0)


def test_a_game_without_detection_does_not_count(tmp_path):
    """A game the board did not watch (scored by hand, no model): its typed darts are no misses."""
    s = _card_game(tmp_path, [dict(_ADDED), dict(_ADDED),
                              {"proposed": None, "source": "manual", "late_add": False}])
    m = _model(s)
    for card in (m["this_game"], m["usual"]):
        assert (card["darts"], card["missed"], card["right_first_time"]) == (0, 0, None)


def test_the_usual_window_takes_the_newest_darts_proposed_or_added(tmp_path, monkeypatch):
    s = _card_game(tmp_path, [{"proposed": _P}] * 4 + [dict(_ADDED)])
    monkeypatch.setattr(recap, "USUAL_N", 2)
    ya = _model(s)["usual"]
    assert (ya["darts"], ya["missed"], ya["right"]) == (2, 1, 1)


def test_older_darts_without_an_origin_count_the_same_way(tmp_path):
    """Darts from before the origin stamp carry none: the card reads them from the
    columns the row has always had, so the history counts the same way."""
    s = _card_game(tmp_path, [{"proposed": _P, "context": {"dart_origin": "detected"}},
                              dict(_ADDED),                                   # no stamp at all
                              {**_ADDED, "context": {"dart_origin": "added_by_player"}}])
    tg = _model(s)["this_game"]
    assert (tg["darts"], tg["missed"]) == (3, 2)


def test_the_window_is_the_same_from_the_index_and_from_every_game(tmp_path):
    """The usual card picks its darts from the store's index (recap performance): the same darts
    as reading every game, the hand-added ones included, from the store and from the recap's view."""
    s = _card_game(tmp_path, [{"proposed": _P}, dict(_ADDED), {"proposed": _P},
                              {"proposed": None, "source": "missed-board", "late_add": True, **_MISS}])
    old = sorted(recap._card_rows(recap._player_throws_all(s, "ann")),
                 key=lambda t: t.get("captured_ts") or 0.0)
    for store in (s, recap._History(s)):
        new = recap._player_card_newest(store, "ann", recap.USUAL_N)
        assert [t["id"] for t in new] == [t["id"] for t in old]
    assert len(old) == 3


# ── a bounce the board did not see is a detection miss, not a field correction ──
#
# "whatever is a correction is a correction. but a missing bounce is not per se
# a correction for the model but for the motion detection". A dart the board placed that the player
# turned into a bounce-out (💥 on it) still lowers right first time, but the breakdown counts it as
# a bounce the board did not see, and nothing that judges a MODEL counts it at all.

_BOUNCED = {"proposed": _P, "x": None, "y": None, "score": "MISS", "bounce": True,
            "context": {"dart_origin": "detected", "bounced_by_player": True}}
_MOVED = {"proposed": {"x": 0.0, "y": 120.0}, "corrected": True, "y": 80.0}


def test_a_bounce_the_board_did_not_see_is_a_detection_miss_not_a_field_correction(tmp_path):
    s = _card_game(tmp_path, [{"proposed": _P}, dict(_BOUNCED), dict(_MOVED), dict(_ADDED)])
    for card in (_model(s)["this_game"], _model(s)["usual"]):
        # right first time is unchanged: every correction counts
        assert (card["darts"], card["right"], card["missed"]) == (4, 1, 1)
        # the breakdown: one moved to another field, one bounce it did not see, one it missed
        assert (card["moved"], card["moved_field"], card["bounce_missed"]) == (1, 1, 1)


def test_a_bounce_from_before_the_stamp_is_read_the_same_way(tmp_path):
    """No context fact: a placed dart that ends with no position is one the player bounced."""
    old = {"proposed": _P, "x": None, "y": None, "score": "MISS", "bounce": True}
    tg = _model(_card_game(tmp_path, [{"proposed": _P}, old]))["this_game"]
    assert (tg["right"], tg["moved"], tg["moved_field"], tg["bounce_missed"]) == (1, 0, 0, 1)


def test_model_figures_leave_out_a_bounce_the_player_made(tmp_path):
    """Neither accepted nor corrected: the model placed that dart where a dart was; motion missed
    that it fell out."""
    s = _card_game(tmp_path, [{"proposed": _P}, dict(_BOUNCED), dict(_MOVED)])
    rows = list(s.throws("run-1"))
    a = recap.acceptance_summary(rows)
    assert (a["throws"], a["accepted"], a["corrected"], a["acceptance"]) == (2, 1, 1, 0.5)
    assert recap._model_slice(rows, None)["throws"] == 2
    tg = _model(s)["this_game"]                        # the card's older, model-shaped figures too
    assert (tg["throws"], tg["accepted"], tg["corrected"], tg["acceptance"]) == (2, 1, 1, 0.5)


def test_the_board_stats_ranking_leaves_out_a_bounce_the_player_made(tmp_path):
    from trainer.stats.board import build_board_stats
    s = _card_game(tmp_path, [{"proposed": _P}, dict(_BOUNCED), dict(_MOVED)])
    b = build_board_stats(s)
    (m,) = b["by_model"]
    assert (m["throws"], m["accepted"], m["acceptance"]) == (2, 1, 0.5)
    assert (b["totals"]["model_throws"], b["totals"]["acceptance"]) == (2, 0.5)


def test_a_no_position_miss_the_player_accepted_is_the_models_and_not_a_bounce(tmp_path):
    """The model's own MISS (no position) that the player left is a right answer, not a bounce. A
    STAMPED dart is decided by its stamp alone, as central decides it (app/basis.bounced_by_player)."""
    accepted_miss = {"proposed": _P, "x": None, "y": None, "score": "MISS",
                     "context": {"dart_origin": "detected"}}
    s = _card_game(tmp_path, [{"proposed": _P}, accepted_miss])
    tg = _model(s)["this_game"]
    assert (tg["right"], tg["bounce_missed"]) == (2, 0)
    a = recap.acceptance_summary(list(s.throws("run-1")))
    assert (a["throws"], a["accepted"]) == (2, 2)


def test_an_unstamped_shown_miss_is_the_models_too(tmp_path):
    for i, ctx in enumerate(({"shown_miss": True}, {"arb": {"nopos_rescue": 1}})):
        miss = {"proposed": _P, "x": None, "y": None, "score": "MISS", "context": ctx}
        s = _card_game(tmp_path / f"s{i}.db", [miss])
        assert _model(s)["this_game"]["bounce_missed"] == 0
        a = recap.acceptance_summary(list(s.throws("run-1")))
        assert (a["throws"], a["accepted"]) == (1, 1)
