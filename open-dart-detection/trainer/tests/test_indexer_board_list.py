"""Kind 30704: a curator's signed list of boards."""
from __future__ import annotations

from typing import Any

import pytest

from trainer.ocd_verify import BoardEntry, RulesError, build_board_list, check_board_list
from trainer.tests._index_games import T0, board_list, pub, sign

A, B = sorted((pub("board-a"), pub("board-b")))


def _signed(tags: list, content: str = "", kind: int = 30704) -> dict:
    return sign("curator", kind, T0, tags, content)


def _head(name: str = "club") -> list:
    return [["d", "tb/" + name], ["v", "1"]]


def test_a_list_reads_back_as_it_was_built():
    evt = board_list("curator", "club", ("board-b", 100), ("board-a", 50, 90), ("board-a", 200, None, 300))
    got = check_board_list(evt, curator=pub("curator"))
    assert (got.event_id, got.curator, got.name, got.created_at) == (evt["id"], pub("curator"), "club", T0)
    assert sorted((e.board, e.since, e.until, e.tainted_from) for e in got.entries) == sorted([
        (pub("board-a"), 50, 90, None), (pub("board-a"), 200, None, 300), (pub("board-b"), 100, None, None)])


def test_the_tags_have_one_order_whatever_order_the_entries_came_in():
    entries = [BoardEntry(B, 100), BoardEntry(A, 200, None, 300), BoardEntry(A, 50, 90)]
    made = build_board_list("club", entries)
    assert made == build_board_list("club", list(reversed(entries)))
    assert made == {"kind": 30704, "content": "", "tags": _head() + [
        ["board", A, "50", "90", ""], ["board", A, "200", "", "300"], ["board", B, "100", "", ""]]}


def test_a_list_may_be_empty():
    assert check_board_list(_signed(_head())).entries == ()


@pytest.mark.parametrize("code, evt", [
    ("bad_event", {**_signed(_head()), "sig": "0" * 128}),
    ("wrong_kind", _signed(_head(), kind=30703)),
    ("bad_event", _signed(_head(), content="{}")),
    ("bad_tags", _signed([["d", "tb/club"]])),
    ("bad_tags", _signed([["v", "1"], ["d", "tb/club"]])),
    ("bad_tags", _signed([["d", "tb/club"], ["v", "2"]])),
    ("bad_tags", _signed([["d", "club"], ["v", "1"]])),
    ("bad_tags", _signed(_head(""))),
    ("bad_tags", _signed(_head("Club"))),
    ("bad_tags", _signed(_head("club\n"))),
    ("bad_tags", _signed(_head("c" * 33))),
    ("bad_tags", _signed(_head() + [["board", A, "50", ""]])),
    ("bad_tags", _signed(_head() + [["rig", A, "50", "", ""]])),
    ("bad_tags", _signed(_head() + [["board", A.upper(), "50", "", ""]])),
    ("bad_tags", _signed(_head() + [["board", A, "", "", ""]])),
    ("bad_tags", _signed(_head() + [["board", A, "050", "", ""]])),
    ("bad_tags", _signed(_head() + [["board", A, "50", "-1", ""]])),
    ("bad_tags", _signed(_head() + [["board", A, "50", "", "x"]])),
    ("bad_tags", _signed(_head() + [["board", A, str(2 ** 53), "", ""]])),
    ("bad_entry", _signed(_head() + [["board", B, "50", "", ""], ["board", A, "50", "", ""]])),
    ("bad_entry", _signed(_head() + [["board", A, "50", "60", ""], ["board", A, "10", "20", ""]])),
    ("bad_entry", _signed(_head() + [["board", A, "50", "49", ""]])),
    ("bad_entry", _signed(_head() + [["board", A, "50", "", ""], ["board", A, "90", "", ""]])),
    ("bad_entry", _signed(_head() + [["board", A, "50", "90", ""], ["board", A, "90", "", ""]])),
    ("bad_entry", _signed(_head() + [["board", "%064x" % i, "1", "", ""] for i in range(5001)])),
])
def test_what_a_list_is_refused_for(code, evt):
    with pytest.raises(RulesError) as refused:
        check_board_list(evt)
    assert refused.value.code == code


def test_a_list_of_somebody_else_is_refused():
    with pytest.raises(RulesError) as refused:
        check_board_list(_signed(_head()), curator=pub("stranger"))
    assert refused.value.code == "wrong_curator"


def test_five_thousand_boards_fit():
    entries = [BoardEntry("%064x" % i, 1) for i in range(5000)]
    made: dict[str, Any] = build_board_list("club", entries)
    assert len(check_board_list(_signed(made["tags"])).entries) == 5000


@pytest.mark.parametrize("code, name, entries", [
    ("bad_tags", "Club", []),
    ("bad_tags", "club", [BoardEntry("board-a", 1)]),
    ("bad_tags", "club", [BoardEntry(A, -1)]),
    ("bad_entry", "club", [BoardEntry(A, 5, 4)]),
    ("bad_entry", "club", [BoardEntry(A, 5), BoardEntry(A, 9)]),
])
def test_a_list_that_would_be_refused_is_not_built(code, name, entries):
    with pytest.raises(RulesError) as refused:
        build_board_list(name, entries)
    assert refused.value.code == code


@pytest.mark.parametrize("evt", [None, [], "x", 5, {}, {"kind": 30704}])
def test_rubbish_is_refused_and_does_not_raise_anything_else(evt):
    with pytest.raises(RulesError) as refused:
        check_board_list(evt)
    assert refused.value.code == "bad_event"
