"""Which signed results the indexer counts, and why it leaves the others out."""
from __future__ import annotations

import copy
import random

import pytest

from trainer import ocd_verify
from trainer.indexer.accept import CODES, EVERYONE, accept
from trainer.indexer.snapshots import build
from trainer.tests._index_games import (
    DAY, ELEVEN, FIFTEEN, NINE, T0, board_list, correction, end_of, game, leg, new_key, pass_for, pub,
    random_leg, sign)

CLUB = [(pub("curator"), "club")]


def _solo(run="run-1", player="ann", board="board-a", visits=NINE, **more):
    return game(board, run, [player], [leg(visits)], **more)


def _by(done):
    """Which end or key change kept a result out, for the results where it was one."""
    return {one.event_id: one.by for one in done.refusals if one.by}


def _codes(done):
    return {r.event_id: r.code for r in done.refusals}


def _ids(done):
    return [r.view.event_id for r in done.results]


# ── one event ───────────────────────────────────────────────────────────────────────────────
def test_a_signed_finished_game_counts():
    evt = _solo()
    done = accept([evt])
    assert _ids(done) == [evt["id"]]
    assert done.refusals == () and done.unreadable == 0
    assert done.results[0].verified is False


def test_the_same_event_twice_is_one():
    evt = _solo()
    assert accept([evt, copy.deepcopy(evt), evt]) == accept([evt])


def test_a_copy_with_a_broken_signature_does_not_hide_the_good_one():
    evt = _solo()
    broken = {**evt, "sig": "0" * 128}
    assert accept([broken, evt]) == accept([evt, broken]) == accept([evt])
    assert _codes(accept([broken])) == {evt["id"]: "bad_event"}


def test_rubbish_is_counted_and_does_not_stop_anything():
    evt = _solo()
    deep: list = []
    for _ in range(5000):
        deep = [deep]
    done = accept([None, 5, "x", [], {}, {"id": "abc"}, {"id": 7}, deep, evt])
    assert _ids(done) == [evt["id"]] and done.unreadable == 8 and done.refusals == ()


def test_a_kind_the_indexer_does_not_know_is_refused():
    other = sign("ann", 1, T0, [], "hello")
    assert _codes(accept([other])) == {other["id"]: "wrong_kind"}


def test_a_refused_result_says_why():
    evt = _solo()
    body = ocd_verify.check_canonical(evt["content"])
    body["win"] = None
    lie = sign("board-a", 1701, evt["created_at"], evt["tags"], ocd_verify.canonical_json(body))
    assert _codes(accept([lie])) == {lie["id"]: "replay_mismatch"}


@pytest.mark.parametrize("code, evt", [
    ("time_unknown", _solo(unknown_time=True)),
    ("not_finished", game("board-a", "r", ["ann"], [{"s": 0, "t": "0:T20,T20,T20"}], outcome="abandoned")),
    ("unpinned_rules", game("board-a", "r", ["ann"], [{"s": 0, "t": "0:T20,T20,T20"}], mode="killer",
                            mp={"lives": 3}, rules="ocd-unpinned-0")),
])
def test_games_that_are_kept_out_of_every_list(code, evt):
    done = accept([evt])
    assert done.results == () and _codes(done) == {evt["id"]: code}


@pytest.mark.parametrize("ended, counts", [
    (-1, False), (0, True), (253_402_300_799, True), (253_402_300_800, False), (2 ** 53 - 400, False)])
def test_a_time_outside_the_calendar_counts_nowhere(ended, counts):
    evt = game("board-a", "r", [None], [leg(NINE)], played=ended, ended=ended)
    done = accept([evt], show=EVERYONE)
    assert _codes(done) == ({} if counts else {evt["id"]: "bad_time"})
    assert bool(done.results) is counts and build(done, ["all", "9999", "1970"]) == []


# ── two results for one run ─────────────────────────────────────────────────────────────────
def test_two_results_for_one_run_count_neither():
    one, two = _solo(), _solo(visits=ELEVEN)
    fixed = correction(one, [leg(FIFTEEN)], created=one["created_at"] + 60, signer="board-a")
    done = accept([one, two, fixed])
    assert done.results == ()
    assert _codes(done) == {one["id"]: "equivocation", two["id"]: "equivocation", fixed["id"]: "no_original"}


def test_two_boards_may_use_the_same_run_id():
    one, two = _solo(), _solo(board="board-b")
    assert sorted(_ids(accept([one, two]))) == sorted([one["id"], two["id"]])


# ── corrections ─────────────────────────────────────────────────────────────────────────────
def test_the_newest_valid_correction_replaces_the_original():
    evt = _solo()
    first = correction(evt, [leg(ELEVEN)], created=evt["created_at"] + 60, signer="board-a")
    last = correction(evt, [leg(FIFTEEN)], created=evt["created_at"] + 120, signer="board-a")
    late = correction(evt, [leg(NINE)], created=evt["created_at"] + DAY + 1, signer="board-a")
    forged = correction(evt, [leg(NINE)], created=evt["created_at"] + 180, signer="board-b")
    done = accept([forged, last, evt, late, first])
    assert _ids(done) == [last["id"]] and done.results[0].root_id == evt["id"]
    replayed = done.results[0].view.replayed
    assert replayed is not None and replayed.darts == [15]
    assert _codes(done) == {evt["id"]: "replaced", first["id"]: "replaced",
                            late["id"]: "outside_window", forged["id"]: "bad_event"}
    latest = ocd_verify.latest_version(evt, [first, last, late, forged])
    assert isinstance(latest, dict) and done.results[0].view.event_id == latest["id"]


def test_every_version_of_a_game_is_replayed_once(monkeypatch):
    """A correction can be small and its original long, so the original must not be replayed for each."""
    evt = _solo()
    fixes = [correction(evt, [leg(ELEVEN)], created=evt["created_at"] + n, signer="board-a") for n in range(1, 6)]
    replayed = []
    real = ocd_verify.replay_legs
    monkeypatch.setattr(ocd_verify, "replay_legs", lambda *a, **k: replayed.append(1) or real(*a, **k))
    assert _ids(accept([evt, *fixes])) == [fixes[-1]["id"]]
    assert len(replayed) == 6


def test_a_correction_that_takes_the_win_away_takes_the_game_off_the_lists():
    evt = _solo()
    undone = correction(evt, [{"s": 0, "t": "0:T20,T20,T20"}], created=evt["created_at"] + 60,
                        signer="board-a", outcome="abandoned")
    done = accept([evt, undone])
    assert done.results == () and _codes(done) == {evt["id"]: "replaced", undone["id"]: "not_finished"}


def test_a_correction_without_its_original_does_not_count():
    evt = _solo()
    fixed = correction(evt, [leg(ELEVEN)], created=evt["created_at"] + 60, signer="board-a")
    assert _codes(accept([fixed])) == {fixed["id"]: "no_original"}


# ── passes that end ─────────────────────────────────────────────────────────────────────────
def test_a_player_ends_a_pass_from_the_moment_in_the_event():
    held = pass_for("ann", "board-a")
    before, at = _solo("run-1"), _solo("run-2", played=T0 + DAY)
    end = end_of(held, by="ann", created=T0 + DAY)
    done = accept([end, at, before])
    assert _ids(done) == [before["id"]] and _codes(done) == {at["id"]: "ended"}
    assert _by(done) == {at["id"]: end["id"]}
    with pytest.raises(ocd_verify.RulesError, match="ended"):
        ocd_verify.verify_result(at, ends={held["id"]: T0 + DAY})


def test_a_board_cannot_end_a_pass_before_the_newest_result_it_signed_under_it():
    held = pass_for("ann", "board-a")
    first, last = _solo("run-1"), _solo("run-2", played=T0 + DAY)
    backdated = end_of(held, by="board-a", created=T0 - DAY)
    done = accept([backdated, first, last])
    assert sorted(_ids(done)) == sorted([first["id"], last["id"]]) and done.refusals == ()


def test_the_earliest_end_counts_and_an_invalid_one_does_not():
    held = pass_for("ann", "board-a")
    evt = _solo(played=T0 + DAY)
    early, late = end_of(held, by="ann", created=T0), end_of(held, by="ann", created=T0 + 5 * DAY)
    stranger = end_of(held, by="bob", created=T0)
    assert _codes(accept([evt, late, early])) == {evt["id"]: "ended"}
    assert _by(accept([evt, late, early])) == {evt["id"]: early["id"]}
    done = accept([evt, late, stranger])
    assert _ids(done) == [evt["id"]] and _codes(done) == {stranger["id"]: "bad_event"}


def test_an_end_for_a_pass_nobody_played_under_is_left_out():
    end = end_of(pass_for("bob", "board-a"), by="bob", created=T0)
    assert _codes(accept([_solo(), end])) == {end["id"]: "no_pass"}


# ── keys that are retired ───────────────────────────────────────────────────────────────────
def test_a_retired_key_counts_up_to_the_moment_it_was_retired():
    before, after = _solo("run-1"), _solo("run-2", played=T0 + DAY)
    gone = new_key("board-a", "board-a-new", created=before["created_at"])
    done = accept([after, gone, before])
    assert _ids(done) == [before["id"]] and _codes(done) == {after["id"]: "retired_key"}
    assert _by(done) == {after["id"]: gone["id"]}
    for evt in (before, after):
        assert ocd_verify.key_live(pub("board-a"), evt["created_at"], [gone]) is (evt is before)


def test_a_correction_signed_after_the_key_was_retired_does_not_count():
    evt = _solo()
    fixed = correction(evt, [leg(ELEVEN)], created=evt["created_at"] + 60, signer="board-a")
    gone = new_key("board-a", "board-a-new", created=evt["created_at"] + 1)
    done = accept([evt, fixed, gone])
    assert _ids(done) == [evt["id"]] and _codes(done) == {fixed["id"]: "retired_key"}
    assert _by(done) == {fixed["id"]: gone["id"]}


def test_a_second_result_signed_after_the_key_was_retired_takes_nothing_away():
    """Whoever still has the old key could otherwise cancel every game it ever signed."""
    evt = _solo("run-1")
    gone = new_key("board-a", "board-a-new", created=T0 + DAY)
    second = game("board-a", "run-1", ["ann"], [leg(ELEVEN)], played=T0 + 5 * DAY)
    done = accept([evt, gone, second])
    assert _ids(done) == [evt["id"]] and _codes(done) == {second["id"]: "retired_key"}
    same_day = game("board-a", "run-1", ["ann"], [leg(ELEVEN)])
    assert set(_codes(accept([evt, gone, same_day])).values()) == {"equivocation"}


def test_a_retirement_that_names_its_own_key_changes_nothing():
    evt, gone = _solo(), sign("board-a", 1716, T0 - DAY, [["p", pub("board-a")], ["venue", "board-a"]])
    done = accept([evt, gone])
    assert _ids(done) == [evt["id"]] and _codes(done) == {gone["id"]: "bad_replacement"}


# ── the verified tier ───────────────────────────────────────────────────────────────────────
def _verified(events, curators=CLUB):
    return [r.view.event_id for r in accept(events, curators=curators).results if r.verified]


def test_no_list_means_nobody_is_verified():
    evt, listed = _solo(), board_list("curator", "club", ("board-a", 0))
    assert _verified([evt, listed], []) == []
    assert _codes(accept([evt, listed])) == {listed["id"]: "not_chosen"}
    assert _verified([evt, listed]) == [evt["id"]]


@pytest.mark.parametrize("entry, counts", [
    (("board-a", T0), True),
    (("board-a", T0 + 1), False),
    (("board-a", 0, T0 + 900), True),
    (("board-a", 0, T0 + 899), False),
    (("board-a", 0, None, T0 + 906), True),
    (("board-a", 0, None, T0 + 905), False),      # signed at the moment the key was taken
    (("board-a", 0, None, T0), False),
    (("board-b", 0), False),
])
def test_a_board_is_verified_for_the_time_on_the_list(entry, counts):
    evt = _solo()
    assert bool(_verified([evt, board_list("curator", "club", entry)])) is counts


def test_a_taint_in_any_entry_or_any_accepted_list_counts():
    evt = _solo()
    good = board_list("curator", "club", ("board-a", T0 - DAY, T0 + DAY), ("board-a", T0 + 2 * DAY, None, T0))
    assert _verified([evt, good]) == []
    mine = board_list("curator", "club", ("board-a", 0))
    theirs = board_list("curator-2", "league", ("board-a", 5 * T0, None, T0))
    both = [*CLUB, (pub("curator-2"), "league")]
    assert _verified([evt, mine, theirs]) == [evt["id"]]
    assert _verified([evt, mine, theirs], both) == []


def test_lists_are_joined():
    a, b = _solo(), _solo(board="board-b")
    lists = [board_list("curator", "club", ("board-a", 0)), board_list("curator-2", "league", ("board-b", 0))]
    both = [*CLUB, (pub("curator-2"), "league")]
    assert sorted(_verified([a, b, *lists], both)) == sorted([a["id"], b["id"]])


def test_the_newest_valid_list_of_a_curator_counts():
    evt = _solo()
    old = board_list("curator", "club", ("board-a", 0), created=T0)
    new = board_list("curator", "club", ("board-b", 0), created=T0 + 1)
    broken = sign("curator", 30704, T0 + 2, [["d", "tb/club"], ["v", "1"], ["board", "x", "0", "", ""]])
    done = accept([new, broken, old, evt], curators=CLUB)
    assert [r.verified for r in done.results] == [False]
    assert _codes(done) == {old["id"]: "replaced", broken["id"]: "bad_tags"}
    assert done.lists == (new["id"],)


def test_of_two_lists_of_one_moment_the_lower_id_counts():
    one = board_list("curator", "club", ("board-a", 0))
    two = board_list("curator", "club", ("board-a", 1))
    assert accept([one, two], curators=CLUB).lists == (min(one["id"], two["id"]),)
    assert accept([two, one], curators=CLUB).lists == (min(one["id"], two["id"]),)


def test_a_list_signed_by_somebody_else_under_the_same_name_is_not_chosen():
    fake = board_list("stranger", "club", ("board-a", 0))
    assert _codes(accept([fake], curators=CLUB)) == {fake["id"]: "not_chosen"}


# ── who may be shown ────────────────────────────────────────────────────────────────────────
def test_nobody_is_shown_unless_the_caller_says_so():
    evt = game("board-a", "r", ["ann", "bob"], [leg(NINE, FIFTEEN)])
    assert not accept([evt]).may_show(pub("ann"))
    some = accept([evt], show={pub("ann")})
    assert some.may_show(pub("ann")) and not some.may_show(pub("bob"))
    assert accept([evt], show=EVERYONE).may_show(pub("bob"))


@pytest.mark.parametrize("bad", [None, True, "everyone", [pub("ann"), "ann"], {"x": 1}])
def test_a_mistake_in_who_may_be_shown_is_not_everyone(bad):
    with pytest.raises(ValueError):
        accept([], show=bad)


@pytest.mark.parametrize("bad", [[("x", "club")], [(pub("curator"), "Club")], [pub("curator")], None])
def test_a_mistake_in_the_curators_stops(bad):
    with pytest.raises(ValueError):
        accept([], curators=bad)


# ── the whole ───────────────────────────────────────────────────────────────────────────────
def test_the_order_of_the_input_changes_nothing():
    rng = random.Random(5)
    events: list = [board_list("curator", "club", ("board-a", 0, T0 + 20 * DAY)), None, {"id": "x"}]
    for i in range(40):
        who = rng.sample(["ann", "bob", "cat", "dan"], 2)
        board = rng.choice(["board-a", "board-b"])
        evt = game(board, "run-%d" % (i % 25), who, [random_leg(rng, 2)], played=T0 + i * DAY)
        events.append(evt)
        if i % 7 == 0:
            events.append(correction(evt, [leg(NINE, FIFTEEN)], created=evt["created_at"] + 60, signer=board))
    events.append(end_of(pass_for("dan", "board-a"), by="dan", created=T0 + 9 * DAY))
    events.append(new_key("board-b", "board-b-new", created=T0 + 30 * DAY))
    want = accept(events, curators=CLUB, show={pub("ann")})
    assert {"ended", "retired_key", "equivocation", "replaced"} <= {r.code for r in want.refusals}
    for _ in range(5):
        rng.shuffle(events)
        assert accept(events, curators=CLUB, show={pub("ann")}) == want


def test_every_code_of_the_indexer_is_named_once():
    assert set(CODES) == {"equivocation", "replaced", "no_original", "no_pass", "retired_key", "time_unknown", "bad_time",
                          "unpinned_rules", "not_finished", "not_chosen"}


# ── exact borders ───────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("played, codes", [(-1, set()), (0, {"ended"}), (1, {"outside_window"})])
def test_a_game_has_to_start_before_the_second_its_pass_runs_out(played, codes):
    held = pass_for("ann", "board-a", created_at=T0 - 3600, expires=T0)
    evt = game("board-a", "r", [held], [leg(NINE)], played=T0 + played)
    assert set(_codes(accept([evt])).values()) == codes


@pytest.mark.parametrize("make", [
    lambda i: new_key("board-a", "board-a%d" % i, created=T0),
    lambda i: sign("ann", 1703, T0, [["e", pass_for("ann", "board-a")["id"]], ["venue", "board-a"],
                                     *([["purge", "1"]] if i % 2 else [])], "")])
def test_of_two_reasons_with_one_time_the_lower_id_is_named(make):
    evt = _solo(played=T0 + DAY)
    both = [make(i) for i in range(2)]
    assert both[0]["id"] != both[1]["id"]
    for order in (both, both[::-1]):
        assert _by(accept([evt, *order])) == {evt["id"]: min(one["id"] for one in both)}


def test_the_seat_whose_pass_ended_first_names_the_event():
    evt = game("board-a", "r", ["ann", "bob"], [leg(NINE, FIFTEEN)])
    later = end_of(pass_for("ann", "board-a"), by="ann", created=T0 - 10)
    earlier = end_of(pass_for("bob", "board-a"), by="bob", created=T0 - 20)
    assert _by(accept([evt, later, earlier])) == {evt["id"]: earlier["id"]}


def test_a_pass_that_ran_out_by_itself_names_no_event():
    held = pass_for("ann", "board-a", created_at=T0 - 3600, expires=T0)
    evt = game("board-a", "r", [held], [leg(NINE)], played=T0)
    done = accept([evt, end_of(held, by="ann", created=T0 - 5)])
    assert _codes(done) == {evt["id"]: "ended"} and _by(done) == {}


@pytest.mark.parametrize("tags", [lambda tags: tags[:-1], lambda tags: [], lambda tags: tags[:-1] + [["corrects"]]])
def test_a_correction_that_names_no_result_is_refused_for_its_tags(tags):
    evt = _solo()
    good = correction(evt, [leg(ELEVEN)], created=evt["created_at"] + 60, signer="board-a")
    bad = sign("board-a", 1706, good["created_at"], tags(good["tags"]), good["content"])
    assert _codes(accept([evt, bad])) == {bad["id"]: "bad_tags"}
