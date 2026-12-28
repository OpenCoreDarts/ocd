"""Kind-1706 amendments, latest version, and equivocation.

Vectors live in fixtures/pass_vectors.json (append-only). Named row E is copied
verbatim. Rig ids are read from the fixture.
"""
from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path

import pytest

import trainer.ocd_verify as _verify_mod
from trainer.ocd_verify import (
    DELEGATION_GRACE_S,
    ResultView,
    RulesError,
    canonical_json,
    check_event,
    check_vector,
    event_id,
    find_equivocations,
    is_uint_str,
    latest_version,
    set_schnorr_verifier,
    verify_amendment,
)
from trainer.tests._index_games import ELEVEN, NINE, correction, game, leg


@pytest.fixture(autouse=True)
def _no_schnorr_hook():
    set_schnorr_verifier(None)
    yield
    set_schnorr_verifier(None)


@pytest.fixture(autouse=True, scope="module")
def _schnorr_hook_stays_clear():
    yield
    assert _verify_mod._schnorr_verifier is None


FIXTURE = Path(__file__).parent / "fixtures" / "pass_vectors.json"
APPENDIX = Path(__file__).parent / "fixtures" / "delegation_appendix.json"
_DAY = 86400
# The frozen content fields. The test names them itself, so dropping one in
# ocd_verify changes a row's code without this list shrinking to match.
_FROZEN = ("v", "gid", "rig", "mode", "rules", "mp", "played_ts", "pl", "passes")
_SPOT = (
    ("played_ts changed", "played_ts"),
    ("pl name changed", "pl"),
    ("gid changed", "gid"),
)


def _obj(value: object) -> dict[str, object]:
    if type(value) is not dict:
        raise AssertionError("object")
    out: dict[str, object] = {}
    for key, val in value.items():
        if type(key) is not str:
            raise AssertionError("key")
        out[key] = val
    return out


def _load(path: Path) -> dict[str, object]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return _obj(raw)


def _rows(doc: dict[str, object], key: str) -> list[dict[str, object]]:
    raw = doc[key]
    if type(raw) is not list or len(raw) == 0:
        raise AssertionError(key)
    return [_obj(item) for item in raw]


def _str(row: dict[str, object], key: str) -> str:
    val = row[key]
    if type(val) is not str:
        raise AssertionError(key)
    return val


def _int(row: dict[str, object], key: str) -> int:
    val = row[key]
    if type(val) is not int or type(val) is bool:
        raise AssertionError(key)
    return val


def _opt_int(row: dict[str, object], key: str) -> int | None:
    if key not in row:
        raise AssertionError(key)
    val = row[key]
    if val is None:
        return None
    if type(val) is not int or type(val) is bool:
        raise AssertionError(key)
    return val


def _event(row: dict[str, object]) -> dict[str, object]:
    return _obj(row["event"])


def _body(evt: dict[str, object]) -> dict[str, object]:
    raw = json.loads(_str(evt, "content"))
    return _obj(raw)


DOC = _load(FIXTURE)
APPENDIX_DOC = _load(APPENDIX)
_ROWS = _rows(DOC, "amendments_1706")
_EQUIV = _rows(DOC, "equivocations")
_BY_NAME = {_str(r, "name"): r for r in _ROWS}
_EQ_NAME = {_str(r, "name"): r for r in _EQUIV}


def _by(name: str) -> dict[str, object]:
    row = _BY_NAME.get(name)
    if row is None:
        raise AssertionError(name)
    return row


def _eq(name: str) -> dict[str, object]:
    row = _EQ_NAME.get(name)
    if row is None:
        raise AssertionError(name)
    return row


def _letter(name: str) -> dict[str, object]:
    return _obj(APPENDIX_DOC[name])


def _call(row: dict[str, object], orig: dict[str, object]) -> tuple[str, ResultView | None]:
    try:
        view = verify_amendment(
            _event(row), orig, rig_id=_str(row, "rig_id"),
            receive_ts=_int(row, "receive_ts"),
            orig_receive_ts=_opt_int(row, "orig_receive_ts"),
        )
    except RulesError as e:
        return e.code, None
    return "ok", view


def _expiry(evt: dict[str, object]) -> int:
    body = _body(evt)
    passes = body["passes"]
    if type(passes) is not list or len(passes) == 0:
        raise AssertionError("passes")
    tags = _obj(passes[0])["tags"]
    if type(tags) is not list:
        raise AssertionError("tags")
    for tag in tags:
        if type(tag) is not list or len(tag) != 2:
            continue
        val = tag[1]
        if tag[0] == "expiration" and type(val) is str and is_uint_str(val):
            return int(val)
    raise AssertionError("expiration")


def _events(row: dict[str, object]) -> list[dict[str, object]]:
    raw = row["events"]
    if type(raw) is not list or len(raw) == 0:
        raise AssertionError("events")
    out: list[dict[str, object]] = []
    for item in raw:
        if type(item) is str:
            out.append(copy.deepcopy(_letter(item)))
        else:
            out.append(copy.deepcopy(_obj(item)))
    return out


def _pair(evt: dict[str, object]) -> tuple[str, str]:
    tags = evt["tags"]
    if type(tags) is not list:
        raise AssertionError("tags")
    for tag in tags:
        if type(tag) is list and len(tag) == 2 and tag[0] == "run" and type(tag[1]) is str:
            return _str(evt, "pubkey"), tag[1]
    raise AssertionError("run")


def test_names_are_unique() -> None:
    names = [_str(row, "name") for row in _ROWS]
    assert len(names) == len(set(names))
    equiv = [_str(row, "name") for row in _EQUIV]
    assert len(equiv) == len(set(equiv))


@pytest.mark.parametrize("row", _ROWS, ids=[_str(r, "name") for r in _ROWS])
def test_amendment_row(row: dict[str, object]) -> None:
    evt = _event(row)
    orig = _letter(_str(row, "orig"))
    assert event_id(evt) == evt["id"]
    check_event(evt, kinds={1706})
    check_vector("amendments_1706", row, document=DOC)
    expect = row["expect"]
    if type(expect) is not dict:
        return
    code, view = _call(row, orig)
    assert code == "ok"
    assert type(view) is ResultView
    assert view.event_id == evt["id"]
    assert view.event_id != _str(orig, "id")
    assert view.pubkey == evt["pubkey"]
    body = _body(evt)
    assert view.ended_ts == body["ended_ts"]
    assert view.played_ts == body["played_ts"]
    rep = view.replayed
    assert rep is not None
    assert rep.after_end == 0


def test_e_row_is_the_appendix_event() -> None:
    assert _event(_by("E ok")) == _letter("E")


def test_e_id_recomputes_from_d() -> None:
    """Named row E is D with the last dart marked, cor 1, dur 910, ended_ts 1790001510."""
    base = _letter("D")
    amended = _letter("E")
    assert event_id(base) == _str(base, "id")
    body = _body(base)
    legs = body["legs"]
    assert type(legs) is list and len(legs) == 1
    leg = _obj(legs[0])
    text = leg["t"]
    assert type(text) is str and text.endswith("D12") and not text.endswith("D12!")
    leg["t"] = text[:-3] + "D12!"
    body["legs"] = [leg]
    body["cor"] = 1
    body["dur"] = 910
    body["ended_ts"] = 1790001510
    assert canonical_json(body) == _str(amended, "content")
    tags = amended["tags"]
    base_tags = base["tags"]
    assert type(tags) is list and type(base_tags) is list
    assert tags == list(base_tags) + [["corrects", event_id(base)]]
    assert amended["created_at"] == 1790001540
    assert amended["pubkey"] == base["pubkey"]
    assert amended["kind"] == 1706
    built = {
        "kind": 1706, "created_at": 1790001540, "content": canonical_json(body),
        "tags": tags, "pubkey": amended["pubkey"],
    }
    assert event_id(built) == _str(amended, "id")


@pytest.mark.parametrize("name,key", _SPOT)
def test_one_frozen_field_is_the_only_change(name: str, key: str) -> None:
    row = _by(name)
    body = _body(_event(row))
    orig_evt = _letter(_str(row, "orig"))
    orig = _body(orig_evt)
    for field in _FROZEN:
        if field == key:
            assert body[field] != orig[field], name
        else:
            assert body[field] == orig[field], name
    assert ("tu" in body) == ("tu" in orig)
    if key == "played_ts":
        played = body["played_ts"]
        ended = body["ended_ts"]
        assert type(played) is int and type(ended) is int
        assert body["dur"] == max(0, ended - played)
        assert body["dur"] != orig["dur"]
    assert _call(row, orig_evt) == ("bad_event", None)


def test_created_window_is_inclusive() -> None:
    bound = _by("window bound")
    late = _by("outside 24h")
    orig = _letter("D")
    opened = _int(orig, "created_at")
    bound_at = _int(_event(bound), "created_at")
    late_at = _int(_event(late), "created_at")
    assert bound_at == opened + _DAY
    assert late_at == opened + _DAY + 1
    assert _int(bound, "receive_ts") == bound_at
    assert _int(bound, "orig_receive_ts") == bound_at
    assert _int(late, "receive_ts") == late_at
    assert _int(late, "orig_receive_ts") == late_at
    assert _call(bound, orig)[0] == "ok"
    assert _call(late, orig) == ("outside_window", None)


def test_tu_window_follows_the_receipts() -> None:
    inside = _by("tu receipt inside")
    outside = _by("tu receipt outside")
    offline = _by("tu offline")
    orig = _letter("I")
    opened = _int(orig, "created_at")
    assert _int(_event(inside), "created_at") > opened + _DAY
    assert _int(inside, "receive_ts") == _int(inside, "orig_receive_ts") + _DAY
    assert _int(_event(outside), "created_at") <= opened + _DAY
    assert _int(outside, "receive_ts") == _int(outside, "orig_receive_ts") + _DAY + 1
    assert _int(_event(offline), "created_at") > opened + _DAY
    assert offline["orig_receive_ts"] is None
    assert _body(_event(inside))["tu"] is True
    ok, view = _call(inside, orig)
    assert ok == "ok" and type(view) is ResultView and view.time_unknown is True
    assert _call(outside, orig) == ("outside_window", None)
    offline_code, offline_view = _call(offline, orig)
    assert offline_code == "ok" and type(offline_view) is ResultView
    assert offline_view.time_unknown is True


def test_null_win_on_a_decided_leg_is_replay_mismatch() -> None:
    row = _by("replay mismatch")
    body = _body(_event(row))
    assert body["outcome"] == "finished"
    assert body["win"] is None
    assert _call(row, _letter("D")) == ("replay_mismatch", None)


def test_h_winner_replays_to_seat_1() -> None:
    row = _by("H winner")
    body = _body(_event(row))
    orig = _body(_letter("H"))
    assert orig["win"] == 0
    assert body["win"] == 1
    assert body["legs"] != orig["legs"]
    code, view = _call(row, _letter("H"))
    assert code == "ok" and type(view) is ResultView and view.ranked is True
    assert view.replayed is not None and view.replayed.win == 1


def test_wrong_corrects_names_another_event() -> None:
    row = _by("wrong corrects")
    tags = _event(row)["tags"]
    orig = _letter("D")
    assert type(tags) is list and len(tags) >= 1
    last = tags[-1]
    assert last == ["corrects", _str(_letter("H"), "id")]
    assert event_id(orig) != _str(_letter("H"), "id")
    assert tags[:-1] == orig["tags"]
    assert _call(row, orig) == ("bad_tags", None)


def test_different_author_verifies_and_is_refused() -> None:
    row = _by("different author")
    evt = _event(row)
    orig = _letter(_str(row, "orig"))
    check_event(evt, kinds={1706})
    assert evt["pubkey"] != orig["pubkey"]
    assert _call(row, orig) == ("bad_event", None)


def test_orig_refusal_comes_back_unchanged() -> None:
    """The original is checked at orig_receive_ts. Its too_late is not remapped."""
    row = _by("E ok")
    orig = _letter("D")
    late = _expiry(orig) + DELEGATION_GRACE_S + 1
    with pytest.raises(RulesError) as ei:
        verify_amendment(
            _event(row), orig, rig_id=_str(row, "rig_id"),
            receive_ts=_int(row, "receive_ts"), orig_receive_ts=late,
        )
    assert ei.value.code == "too_late"


def test_later_created_at_wins() -> None:
    root = _letter("D")
    early = _event(_by("E ok"))
    later = _event(_by("amend later"))
    assert _int(early, "created_at") < _int(later, "created_at")
    assert latest_version(root, [early, later]) is later
    assert latest_version(root, [later, early]) is later


def test_tie_keeps_the_lower_id() -> None:
    root = _letter("D")
    left = _event(_by("tie a"))
    right = _event(_by("tie b"))
    assert _int(left, "created_at") == _int(right, "created_at")
    assert left["id"] != right["id"]
    low = left if _str(left, "id") < _str(right, "id") else right
    assert latest_version(root, [left, right]) is low
    assert latest_version(root, [right, left]) is low


def test_the_root_is_replayed_once_for_all_its_amendments(monkeypatch) -> None:
    root = game("board-a", "r-1", ["ann"], [leg(NINE)])
    fixes = [correction(root, [leg(ELEVEN)], created=root["created_at"] + n, signer="board-a") for n in range(1, 6)]
    replayed = []
    real = _verify_mod.replay_legs
    monkeypatch.setattr(_verify_mod, "replay_legs", lambda *a, **k: replayed.append(1) or real(*a, **k))
    assert latest_version(root, fixes) is fixes[-1]
    assert latest_version(root, fixes, receipts={root["id"]: root["created_at"]}) is fixes[-1]
    assert len(replayed) == 2 * 6


def test_an_amendment_of_a_root_that_does_not_verify_never_counts() -> None:
    root = game("board-a", "r-1-p0", ["ann"], [leg(NINE)])
    fixed = correction(root, [leg(ELEVEN)], created=root["created_at"] + 1, signer="board-a")
    assert latest_version(root, [fixed]) is root


def test_an_invalid_amendment_is_ignored() -> None:
    root = _letter("D")
    later = _event(_by("amend later"))
    bad = _event(_by("played_ts changed"))
    assert _int(bad, "created_at") > _int(later, "created_at")
    assert _call(_by("played_ts changed"), root) == ("bad_event", None)
    assert latest_version(root, [later, bad]) is later
    assert latest_version(root, [bad]) is root
    assert latest_version(root, []) is root


@pytest.mark.parametrize("row", _EQUIV, ids=[_str(r, "name") for r in _EQUIV])
def test_equivocation_row(row: dict[str, object]) -> None:
    events = _events(row)
    expect = _str(row, "expect")
    if expect == "flagged":
        assert len(events) >= 2
        assert events[0]["kind"] == 1701 and events[1]["kind"] == 1701
        assert events[0]["id"] != events[1]["id"]
        assert _pair(events[0]) == _pair(events[1])
    else:
        assert expect == "clear"
    check_vector("equivocations", row, document=DOC)


def test_an_amendment_is_not_a_second_root() -> None:
    events = _events(_eq("root plus amendment"))
    assert events[0]["kind"] == 1701 and events[1]["kind"] == 1706
    assert events[0]["id"] != events[1]["id"]
    assert _pair(events[0]) == _pair(events[1])
    assert find_equivocations(events) == set()


def test_the_same_id_is_one_root() -> None:
    events = _events(_eq("same root twice"))
    assert events[0] is not events[1]
    assert events[0]["id"] == events[1]["id"]
    assert find_equivocations(events) == set()


def test_a_bad_signature_is_not_a_root() -> None:
    events = _events(_eq("bad signature"))
    with pytest.raises(RulesError) as ei:
        check_event(events[1])
    assert ei.value.code == "bad_event"
    assert events[0]["id"] != events[1]["id"]
    assert _pair(events[0]) == _pair(events[1])
    assert find_equivocations(events) == set()


def test_garbage_is_bad_event() -> None:
    with pytest.raises(RulesError) as ei:
        verify_amendment([], [])
    assert ei.value.code == "bad_event"
    with pytest.raises(RulesError) as ei:
        find_equivocations(None)
    assert ei.value.code == "bad_event"
    with pytest.raises(RulesError) as ei:
        latest_version(None, [])
    assert ei.value.code == "bad_event"
    with pytest.raises(RulesError) as ei:
        latest_version(_letter("D"), None)
    assert ei.value.code == "bad_event"


def test_a_result_is_the_wrong_kind() -> None:
    root = _letter("D")
    check_event(root, kinds={1701})
    with pytest.raises(RulesError) as ei:
        verify_amendment(root, root)
    assert ei.value.code == "wrong_kind"


def _invoke(fn: Callable[..., object], *args: object, **kwargs: object) -> object:
    return fn(*args, **kwargs)


def test_receipts_apply_the_tu_window_inside_latest_version() -> None:
    """A newer tu amendment wins offline. The same pair of receipts keeps the root."""
    outside = _by("tu receipt outside")
    orig = _letter("I")
    later = _event(outside)
    assert _int(later, "created_at") > _int(orig, "created_at")
    assert latest_version(orig, [later]) is later
    assert latest_version(orig, [later], receipts=None) is later
    gap = _int(outside, "receive_ts") - _int(outside, "orig_receive_ts")
    assert gap == _DAY + 1
    book = {
        _str(later, "id"): _int(outside, "receive_ts"),
        _str(orig, "id"): _int(outside, "orig_receive_ts"),
    }
    assert latest_version(orig, [later], receipts=book) is orig
    with pytest.raises(RulesError) as ei:
        _invoke(latest_version, orig, [later], receipts={_str(later, "id"): True})
    assert ei.value.code == "bad_event"
    with pytest.raises(RulesError) as ei2:
        latest_version({"created_at": 1, "id": "zz"}, [])
    assert ei2.value.code == "bad_event"
