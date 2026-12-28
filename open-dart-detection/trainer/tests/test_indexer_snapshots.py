"""The lists built from accepted results."""
from __future__ import annotations

import json
import random
import time
from datetime import UTC, datetime

import pytest

from trainer.games.registry import make_game
from trainer.indexer.accept import EVERYONE, accept
from trainer.indexer.snapshots import LOWER_IS_BETTER, build, periods_of
from trainer.tests._index_games import (
    DAY, ELEVEN, FIFTEEN, NINE, T0, board_list, correction, end_of, game, leg, new_key, pass_for, pub, random_leg,
    sign)

CLUB = [(pub("curator"), "club")]


def _lists(events, *, show=EVERYONE, curators=(), periods=("all",)):
    return {s.d: s for s in build(accept(events, show=show, curators=curators), periods)}


def _rows(events, d, **more):
    snap = _lists(events, **more).get(d)
    return None if snap is None else json.loads(snap.content)["rows"]


def _values(events, d, **more):
    return [(r["name"], r["value"]) for r in _rows(events, d, **more) or []]


def _solo(who="ann", visits=NINE, run="r", **more):
    return game("board-a", run, [who], [leg(visits)], **more)


def _match(run, legs, seats=("ann", "bob"), **more):
    return game("board-a", run, list(seats), legs, mode="match501", **more)


# ── periods ─────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("when, periods", [
    ("2026-12-31T23:59:59", {"all", "2026", "2026-12", "2026-W53"}),
    ("2027-01-01T00:00:00", {"all", "2027", "2027-01", "2026-W53"}),
    ("2027-01-04T00:00:00", {"all", "2027", "2027-01", "2027-W01"}),
    ("2024-12-30T00:00:00", {"all", "2024", "2024-12", "2025-W01"}),
    ("1970-01-01T00:00:00", {"all", "1970", "1970-01", "1970-W01"}),
])
def test_a_game_belongs_to_the_periods_it_ended_in_utc(when, periods):
    assert set(periods_of(int(datetime.fromisoformat(when).replace(tzinfo=UTC).timestamp()))) == periods


def test_a_list_of_a_period_holds_only_its_games():
    night = int(datetime(2027, 1, 1, tzinfo=UTC).timestamp())
    before = _solo(run="r1", visits=ELEVEN, played=night - 600, ended=night - 1)
    after = _solo(run="r2", visits=NINE, played=night - 600, ended=night)
    assert _values([before, after], "lb/x01/2026/open", periods=["2026"]) == [("Ann", 11)]
    assert _values([before, after], "lb/x01/2027/open", periods=["2027"]) == [("Ann", 9)]
    assert _values([before, after], "lb/x01/2026-W53/open", periods=["2026-W53"]) == [("Ann", 9)]


@pytest.mark.parametrize("bad", ["", "26", "2026-13", "2026-W54", "2026-W00", "2026-1", "ALL", "2026\n", 2026])
def test_a_period_that_is_none_stops(bad):
    with pytest.raises(ValueError):
        build(accept([]), [bad])


# ── leaderboards ────────────────────────────────────────────────────────────────────────────
def test_the_best_game_of_each_player_fewest_darts_first():
    events = [_solo("ann", FIFTEEN, "r1"), _solo("ann", ELEVEN, "r2"), _solo("bob", NINE, "r3")]
    assert _rows(events, "lb/x01/all/open") == [
        {"pk": pub("bob"), "name": "Bob", "value": 9, "ended_ts": T0 + 900, "event": events[2]["id"]},
        {"pk": pub("ann"), "name": "Ann", "value": 11, "ended_ts": T0 + 900, "event": events[1]["id"]}]


def test_a_tie_goes_to_the_earlier_game_and_then_to_the_lower_id():
    late, early = _solo("ann", run="r1", ended=T0 + 901), _solo("bob", run="r2", ended=T0 + 900)
    assert _values([late, early], "lb/x01/all/open") == [("Bob", 9), ("Ann", 9)]
    same = [_solo(who, run=who) for who in ("ann", "bob", "cat")]
    want = [e["id"] for e in sorted(same, key=lambda e: e["id"])]
    assert [r["event"] for r in _rows(same, "lb/x01/all/open")] == want


@pytest.mark.parametrize("seats", [("ann", "bob"), ("bob", "ann")])
@pytest.mark.parametrize("before", [[], [("ann", FIFTEEN)], [("bob", FIFTEEN)]])
def test_two_players_level_in_one_game_are_in_the_order_of_their_keys(seats, before):
    """The same value, the same game: neither the seats nor an older game decide."""
    level = {"s": 0, "t": "|".join("%d:%s" % (seat, visit) for visit in NINE for seat in (0, 1))}
    both = game("board-a", "r9", list(seats), [level], played=T0 + DAY,
                mp={"start": 501, "double_out": True, "catch_up": True})
    older = [_solo(who, visits, "r-" + who) for who, visits in before]
    for d in ("lb/x01/all/open", "lb/x01_finish/all/open", "lb/x01_180/all/open", "lb/n140/all/open"):
        rows = _rows([*older, both], d)
        assert len({(row["value"], row["event"]) for row in rows}) == 1, d
        assert [row["pk"] for row in rows] == sorted([pub("ann"), pub("bob")]), d


@pytest.mark.parametrize("mp, board", [
    ({"start": 501, "double_out": True}, "x01"),
    ({"start": 501, "double_out": False}, "x01_501_so"),
    ({"start": 501, "double_out": True, "double_in": True}, "x01_di"),
    ({"start": 301, "double_out": True}, "x01_301"),
    ({"start": 701, "double_out": False, "double_in": True}, "x01_701_so_di"),
])
def test_every_way_to_play_x01_has_its_own_list(mp, board):
    rng = random.Random(1)
    one = random_leg(rng, 1, **mp)
    assert [d for d in _lists([game("board-a", "r", ["ann"], [one], mp=mp)]) if d.startswith("lb/" + board + "/")]


def test_a_start_the_board_does_not_offer_has_no_list():
    evt = game("board-a", "r", ["ann"], [{"s": 0, "t": "0:D1"}], mp={"start": 2, "double_out": True})
    assert not [d for d in _lists([evt]) if d.startswith("lb/x01_2/")]
    evt = game("board-a", "r", ["ann"], [{"s": 0, "t": "0:T20,T20,D20|0:D10"}],
               mp={"start": 180, "double_out": True})
    assert "lb/x01_180/all/open" not in _lists([evt])


def test_the_legs_of_a_match_count_and_so_do_its_checkouts():
    evt = _match("r", [leg(ELEVEN, FIFTEEN), leg(FIFTEEN, NINE, starter=1), leg(ELEVEN, FIFTEEN)])
    assert _values([evt], "lb/x01/all/open") == [("Bob", 9), ("Ann", 11)]
    assert _values([evt], "lb/x01_finish/all/open") == [("Bob", 141), ("Ann", 81)]


def test_a_checkout_without_a_double_or_after_a_double_in_is_no_highest_finish():
    straight = _solo(run="r1", mp={"start": 501, "double_out": False})
    both = game("board-a", "r2", ["ann"], [{"s": 0, "t": "0:D20,T20,T20|0:T20,T20,T20|0:T20,T17,50"}],
                mp={"start": 501, "double_out": True, "double_in": True})
    assert "lb/x01_finish/all/open" not in _lists([straight, both])


def test_180s_and_140s_are_counted_over_all_games():
    events = [_solo("ann", NINE, "r1"), _solo("ann", ELEVEN, "r2"), _solo("bob", FIFTEEN, "r3"),
              _match("r4", [leg(NINE, FIFTEEN)], seats=("cat", "ann"))]
    assert _values(events, "lb/x01_180/all/open") == [("Ann", 4), ("Cat", 2)]
    assert _values(events, "lb/n140/all/open") == [("Ann", 5), ("Cat", 3)]


CLOSED = "T20,T19,T18|0:T17,T16,T15|0:50,25"


@pytest.mark.parametrize("variant, legs, rows", [
    ("score", "0:T20,T20,T19|1:0,0,0|0:T18,T17,T16|1:0,0,0|0:T15,50,25", [("Ann", 60), ("Bob", 0)]),
    ("cutthroat", "0:T20,T20,T19|1:0,0,0|0:T18,T17,T16|1:0,0,0|0:T15,50,25", [("Ann", 0)]),
    ("noscore", "0:T20,T19,T18|1:0,0,0|0:T17,T16,T15|1:0,0,0|0:50,25", [("Ann", 8)]),
])
def test_cricket_has_a_list_for_each_variant(variant, legs, rows):
    evt = game("board-a", "r", ["ann", "bob"], [{"s": 0, "t": legs}], mode="cricket",
               mp={"variant": variant, "targets_mode": "standard"})
    assert _values([evt], "lb/cricket_%s/all/open" % variant) == rows


@pytest.mark.parametrize("variant", ["score", "noscore", "cutthroat"])
def test_which_way_cricket_ranks_is_the_games_own_rule(variant):
    kind = make_game("cricket", {"variant": variant, "players": ["a", "b"]}).metric_kind
    assert ("cricket_" + variant in LOWER_IS_BETTER) is (kind == "lower_better")


def test_a_players_darts_are_all_the_darts_thrown():
    """Two darts after a checkout in the catch-up round are no part of the leg, but they were thrown."""
    evt = game("board-a", "r", ["ann", "bob"], [{"s": 0, "t": "0:T20,T20,T10|1:T20,T20,T10|0:D10,S5,S5|1:D10"}],
               mp={"start": 170, "double_out": True, "catch_up": True})
    lists = _lists([evt])
    assert {who: json.loads(lists["ps/%s/all/open" % pub(who)].content)["darts"] for who in ("ann", "bob")} == {
        "ann": 6, "bob": 4}
    assert {row["value"] for row in _rows([evt], "lb/x01_170/all/open")} == {4}


# ── who is shown, and the tier ──────────────────────────────────────────────────────────────
def test_a_player_who_is_not_shown_is_in_no_list():
    evt = _match("r", [leg(NINE, FIFTEEN)])
    lists = _lists([evt], show={pub("bob")})
    assert not any(pub("ann") in s.content or "Ann" in s.content or pub("ann") in s.d for s in lists.values())
    assert "ps/%s/all/open" % pub("bob") in lists
    assert _lists([evt], show=()) == {}


def test_a_seat_without_a_name_is_in_no_list():
    evt = game("board-a", "r", ["ann", None], [leg(FIFTEEN, NINE)])
    assert _values([evt], "lb/x01_180/all/open") == []
    assert _values([evt], "lb/x01/all/open") == []


def test_verified_lists_hold_only_boards_on_an_accepted_list():
    good = _solo("ann", run="r1")
    other = game("board-b", "r2", ["bob"], [leg(ELEVEN)])
    listed = board_list("curator", "club", ("board-a", 0))
    lists = _lists([good, other, listed], curators=CLUB)
    assert _values([good, other, listed], "lb/x01/all/verified", curators=CLUB) == [("Ann", 9)]
    assert _values([good, other, listed], "lb/x01/all/open", curators=CLUB) == [("Ann", 9), ("Bob", 11)]
    assert {s.tier for s in lists.values()} == {"open", "verified"}
    assert {s.tier for s in _lists([good, other, listed]).values()} == {"open"}


def test_two_newest_games_in_one_second_show_the_name_of_the_higher_id():
    games = [game("board-a", "r1", [pass_for("ann", "board-a", name="Ann")], [leg(NINE)]),
             game("board-b", "r2", [pass_for("ann", "board-b", name="Annie")], [leg(NINE)])]
    newest = max(games, key=lambda evt: evt["id"])
    name = json.loads(newest["content"])["pl"][0]["name"]
    assert [row["name"] for row in _rows(games, "lb/x01/all/open") or []] == [name]


def test_the_name_is_the_one_of_the_newest_game():
    old = game("board-a", "r1", [pass_for("ann", "board-a", name="Annie")], [leg(NINE)])
    new = game("board-a", "r2", [pass_for("ann", "board-a", name="Annika")], [leg(FIFTEEN)], played=T0 + DAY)
    assert _values([new, old], "lb/x01/all/open") == [("Annika", 9)]


# ── one player ──────────────────────────────────────────────────────────────────────────────
def test_the_figures_of_one_player():
    events = [_match("r1", [leg(NINE, ELEVEN), leg(FIFTEEN, ELEVEN, starter=1), leg(ELEVEN, FIFTEEN)]),
              _solo("ann", FIFTEEN, "r2"),
              game("board-a", "r3", ["ann"], [{"s": 0, "t": "0:" + CLOSED}], mode="cricket",
                   mp={"variant": "score", "targets_mode": "standard"})]
    ann = json.loads(_lists(events)["ps/%s/all/open" % pub("ann")].content)
    # Bob starts the second leg and ends it with his fourth visit, after three of Ann's: 9 darts.
    assert ann == {"pk": pub("ann"), "name": "Ann", "games": 3, "legs_won": 2, "legs_lost": 1,
                   "darts": 9 + 9 + 11 + 15 + 8, "n180": 4, "n140": 5, "best_finish": 141, "best_leg": 9}


def test_figures_that_do_not_exist_are_null():
    evt = game("board-a", "r", ["ann", "bob"], [leg(NINE, FIFTEEN)])
    bob = json.loads(_lists([evt])["ps/%s/all/open" % pub("bob")].content)
    assert bob["best_finish"] is None and bob["best_leg"] is None and bob["games"] == 1


# ── the average ─────────────────────────────────────────────────────────────────────────────
RATING = "rating/ppr30/501do/all/%s"


def test_the_average_counts_won_and_lost_legs_and_every_dart():
    evt = _match("r", [leg(NINE, ELEVEN)])
    # Bob threw 180 twice in the leg Ann won.
    assert _rows([evt], RATING % "open") == [
        {"pk": pub("bob"), "name": "Bob", "avg_x100": 18000, "legs": 1, "darts": 6, "points": 360, "provisional": True},
        {"pk": pub("ann"), "name": "Ann", "avg_x100": 16700, "legs": 1, "darts": 9, "points": 501, "provisional": True}]


def test_a_bust_adds_darts_and_no_points():
    bust = {"s": 0, "t": "0:T20,T20,T20|1:0,0,0|0:T20,T20,T20|1:0,0,0|0:T20,T20,S20|1:0,0,0|0:T20,T19,D12"}
    ann = _rows([_match("r", [bust])], RATING % "open")[0]
    assert (ann["points"], ann["darts"], ann["avg_x100"]) == (501, 12, 501 * 300 // 12)


def test_only_the_last_thirty_legs_count():
    old = [_match("old%d" % i, [leg(NINE, FIFTEEN)], played=T0 + i * DAY) for i in range(5)]
    new = [_match("new%d" % i, [leg(FIFTEEN, ["0,0,0"] * 5)], played=T0 + (10 + i) * DAY) for i in range(30)]
    ann = _rows([*new, *old], RATING % "open")[0]
    assert (ann["legs"], ann["darts"], ann["points"], ann["provisional"]) == (30, 450, 30 * 501, False)


def test_one_player_on_both_seats_has_played_one_game_with_the_legs_of_both():
    held = [pass_for("ann", "board-a", name=name) for name in ("Ann", "Annie")]
    legs = [leg(ELEVEN if i < 2 else NINE, FIFTEEN, starter=i % 2) for i in range(16)]
    lists = _lists([_match("m1", legs, seats=held, mp={"start": 501, "double_out": True, "legs_to_win": 16})])
    one = json.loads(lists["ps/%s/all/open" % pub("ann")].content)
    assert (one["name"], one["games"], one["legs_won"], one["legs_lost"]) == ("Annie", 1, 16, 16)
    second = 9 + 12 + 7 * 6 + 7 * 9                   # darts of the second seat, who never finished a leg
    assert one["darts"] == 2 * 11 + 14 * 9 + second
    average = json.loads(lists["rating/ppr30/501do/all/open"].content)["rows"][0]
    assert (average["legs"], average["darts"]) == (30, 14 * 9 + second)     # without the first two legs of seat 0


def test_fewer_than_ten_legs_are_provisional_and_come_last():
    few = _match("few", [leg(NINE, ["0,0,0"] * 3)], seats=("cat", "dan"))
    many = [_match("m%d" % i, [leg(FIFTEEN, ["S1,S1,S1"] * 5)], played=T0 + i * DAY) for i in range(10)]
    rows = _rows([few, *many], RATING % "open")
    assert [(r["name"], r["provisional"]) for r in rows] == [
        ("Ann", False), ("Bob", False), ("Cat", True), ("Dan", True)]


@pytest.mark.parametrize("evt", [
    _match("r", [leg(NINE, FIFTEEN, FIFTEEN)], seats=("ann", "bob", "cat")),
    _match("r", [leg(NINE, FIFTEEN)], mp={"start": 501, "double_out": False, "legs_to_win": 1}),
    game("board-a", "r", ["ann", "bob"], [leg(NINE, FIFTEEN)]),
])
def test_games_the_average_leaves_out(evt):
    assert RATING % "open" not in _lists([evt])


def test_the_average_exists_only_for_all_time():
    assert not [d for d in _lists([_match("r", [leg(NINE, FIFTEEN)])], periods=["2026"]) if "rating" in d]


# ── the envelope ────────────────────────────────────────────────────────────────────────────
def _fingerprint(events, tier="open", period="all", **more):
    tags = {s.tier: dict(s.tags) for s in _lists(events, periods=[period], **more).values()}
    return tags[tier]["input_fp"]


def test_the_tags_say_what_the_list_is():
    snap = _lists([_solo()])["lb/x01/all/open"]
    assert snap.kind == 30701 and [t[0] for t in snap.tags] == ["d", "v", "rules", "tier", "period", "input_fp"]
    assert [t[1] for t in snap.tags][:5] == ["lb/x01/all/open", "1", "ocd-rules-1", "open", "all"]
    kinds = {s.d.split("/")[0]: s.kind for s in _lists([_match("r", [leg(NINE, FIFTEEN)])]).values()}
    assert kinds == {"lb": 30701, "ps": 30702, "rating": 30703}


def test_there_is_no_fraction_in_any_list():
    def walk(x):
        assert type(x) is not float
        for y in x.values() if isinstance(x, dict) else x if isinstance(x, list) else []:
            walk(y)
    for snap in _lists([_match("r", [leg(NINE, FIFTEEN)]), _solo()]).values():
        walk(json.loads(snap.content))


def test_the_fingerprint_changes_with_everything_the_answer_depends_on():
    evt, more = _solo(run="r1"), _solo("bob", run="r2", played=T0 + DAY)
    base = _fingerprint([evt, more])
    listed = board_list("curator", "club", ("board-a", 0))
    held = pass_for("bob", "board-a")
    changed = {
        "a result": _fingerprint([evt]),
        "a correction": _fingerprint([evt, more, correction(evt, [leg(ELEVEN)], created=T0 + 1000, signer="board-a")]),
        "who is shown": _fingerprint([evt, more], show={pub("ann")}),
        "the tier": _fingerprint([evt, more, listed], "verified", curators=CLUB),
        "the period": _fingerprint([evt, more], period="2026"),
    }
    newer = board_list("curator", "club", ("board-a", 1), created=T0 + 1)
    changed["the board list"] = _fingerprint([evt, more, listed, newer], "verified", curators=CLUB)
    assert len({base, *changed.values()}) == len(changed) + 1
    # An end and a key change only show in the results they keep out.
    ended, retired = end_of(held, by="bob", created=T0), new_key("board-a", "board-a-new", created=T0 + 905)
    assert _fingerprint([evt, more, ended]) == _fingerprint([evt, more, retired]) == changed["a result"]


def test_the_fingerprint_ignores_what_changes_nothing():
    evt = _solo()
    base = _fingerprint([evt])
    assert base == _fingerprint([evt, evt, None, "x", sign("bob", 1, T0, [], "")])
    assert base == _fingerprint([evt, end_of(pass_for("ann", "board-a"), by="ann", created=T0 + 1)])
    assert base == _fingerprint([evt, new_key("board-a", "board-a-new", created=T0 + 5000)])
    assert base == _fingerprint([evt, board_list("curator", "club", ("board-b", 0))], curators=CLUB)
    late = _solo("bob", run="r2", played=T0 + 400 * DAY)
    assert _fingerprint([evt], period="2026") == _fingerprint([evt, late], period="2026")


def test_results_that_do_not_count_leave_no_trace_in_the_fingerprint():
    """So two readers with the same lists have the same fingerprint, whatever else they were sent."""
    held = pass_for("bob", "board-b")
    kept_out = [game("board-b", "r2", [held], [leg(NINE)]), end_of(held, by="bob", created=T0 - 1),
                _solo("cat", run="r3", played=T0 + DAY), new_key("board-a", "board-a-new", created=T0 + 5000)]
    evt = _solo()
    assert {r.code for r in accept([evt, *kept_out]).refusals} == {"ended", "retired_key"}
    assert _lists([evt, *kept_out]) == _lists([evt])


def test_a_match_with_double_in_ranks_the_fewest_darts_first():
    """The slower player is the one whose key comes first, so only the darts can decide."""
    slow, fast = sorted(("ann", "bob"), key=pub)
    rng = random.Random(2)
    legs = sorted((random_leg(rng, 1, double_in=True) for _ in range(20)), key=lambda one: one["t"].count(","))
    mp = {"start": 501, "double_out": True, "double_in": True}
    rows = _rows([game("board-a", "r1", [slow], [legs[-1]], mp=mp), game("board-a", "r2", [fast], [legs[0]], mp=mp)],
                 "lb/x01_di/all/open")
    assert [row["pk"] for row in rows] == [pub(fast), pub(slow)] and rows[0]["value"] < rows[1]["value"]


def test_the_order_of_the_input_changes_no_byte():
    rng = random.Random(11)
    events: list = [board_list("curator", "club", ("board-a", 0)), None]
    for i in range(200):
        who = rng.sample(["ann", "bob", "cat", "dan"], 2)
        board, played = rng.choice(["board-a", "board-b"]), T0 + rng.randrange(200) * DAY
        if i % 3:
            events.append(game(board, "r%d" % i, who, [random_leg(rng, 2)], mode="match501", played=played))
        else:
            events.append(game(board, "r%d" % i, who[:1], [random_leg(rng, 1)], played=played))
    want = build(accept(events, curators=CLUB, show=EVERYONE), ["all", "2026", "2027"])
    assert len(want) > 40 and [s.d for s in want] == sorted(s.d for s in want)
    for _ in range(3):
        rng.shuffle(events)
        assert build(accept(events, curators=CLUB, show=EVERYONE), ["2027", "all", "2026", "all"]) == want


def test_a_match_of_many_legs_costs_no_more_than_its_length():
    legs = 6_000
    evt = game("board-a", "r1", ["ann", "bob"], [leg(NINE, FIFTEEN, starter=i % 2) for i in range(legs)],
               mode="match501", mp={"start": 501, "double_out": True, "legs_to_win": legs})
    done = accept([evt], show=EVERYONE)
    begin = time.perf_counter()
    average = next(json.loads(snap.content)["rows"] for snap in build(done) if snap.kind == 30703)
    assert time.perf_counter() - begin < 1
    assert [row["darts"] for row in average] == [30 * 9, 15 * 6 + 15 * 9]
