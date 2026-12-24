"""Kind 1703 pass ends, kind 1716 retirements, and the effective end.

Vectors live in fixtures/pass_vectors.json (append-only). F and G are the appendix
events. Refusal order is the numbered order in ocd_verify's 1703/1716 section.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

import trainer.ocd_verify as _verify_mod
from trainer import identity
from trainer.ocd_verify import (
    RulesError,
    check_event,
    check_pass_end,
    check_retirement,
    check_vector,
    effective_end,
    event_id,
    is_uint_str,
    key_live,
    set_schnorr_verifier,
    verify_result,
)
from trainer.tests._vector_keys import identity_for_pubkey, other_vector_identity

FIXTURE = Path(__file__).parent / "fixtures" / "pass_vectors.json"
APPENDIX = Path(__file__).parent / "fixtures" / "delegation_appendix.json"

_END_NAMES = [
    "F player end",
    "board end of A",
    "backdated remote player end",
    "board end before last result",
    "future-dated end",
    "unknown signer",
    "venue mismatch",
    "end before pass",
    "play-only ended by K",
    "purge tag ignored",
    "purge not 1",
    "content not empty",
]
_RETIRE_NAMES = [
    "G retirement",
    "names itself",
    "older than newest result",
    "result before retirement",
    "result at retirement",
    "result after retirement",
]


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
    if type(val) is not int:
        raise AssertionError(key)
    return val


def _as_str(value: object) -> str:
    if type(value) is not str:
        raise AssertionError("str")
    return value


def _as_int(value: object) -> int:
    if type(value) is not int:
        raise AssertionError("int")
    return value


def _tag(evt: dict[str, object], name: str) -> str | None:
    tags = evt["tags"]
    if type(tags) is not list:
        raise AssertionError("tags")
    found: str | None = None
    for tag in tags:
        if type(tag) is not list or len(tag) != 2 or type(tag[0]) is not str or type(tag[1]) is not str:
            raise AssertionError("tag")
        if tag[0] == name and found is None:
            found = tag[1]
    return found


def _code(fn: Callable[[], object]) -> str:
    try:
        fn()
    except RulesError as e:
        return e.code
    return "ok"


def _signer_of(evt: dict[str, object]) -> identity.Identity:
    return identity_for_pubkey(_as_str(evt["pubkey"]))


def _sign(who: identity.Identity, kind: int, created: int, tags: list[list[str]],
          content: str = "") -> dict[str, object]:
    signed = identity.sign_event(who, {
        "kind": kind, "created_at": created, "tags": tags, "content": content,
    })
    return _obj(signed)


def _pairs(evt: dict[str, object]) -> list[list[str]]:
    tags = evt["tags"]
    if type(tags) is not list:
        raise AssertionError("tags")
    out: list[list[str]] = []
    for tag in tags:
        if type(tag) is not list or len(tag) != 2 or type(tag[0]) is not str or type(tag[1]) is not str:
            raise AssertionError("tag")
        out.append([tag[0], tag[1]])
    return out


DOC = _load(FIXTURE)
ENDS = _rows(DOC, "ends_1703")
RETIRE = _rows(DOC, "retirements_1716")
_APPENDIX_RAW = _load(APPENDIX)
APPENDIX_EVENTS = {key: _obj(val) for key, val in _APPENDIX_RAW.items()}


def _by_name(rows: list[dict[str, object]], name: str) -> dict[str, object]:
    found = [row for row in rows if _str(row, "name") == name]
    if len(found) != 1:
        raise AssertionError(name)
    return found[0]


def _g_event() -> dict[str, object]:
    return _obj(_by_name(RETIRE, "G retirement")["event"])


G_EVT = _g_event()


def _resolve_event(row: dict[str, object]) -> dict[str, object]:
    if "event" in row:
        return _obj(row["event"])
    ref = row.get("event_ref", row.get("retirement"))
    if ref == "G":
        return G_EVT
    raise AssertionError(_str(row, "name"))


def _resolve_pass(row: dict[str, object]) -> dict[str, object]:
    if "pass_event" in row:
        return _obj(row["pass_event"])
    return APPENDIX_EVENTS[_str(row, "pass")]


@pytest.fixture(autouse=True)
def _no_schnorr_hook():
    set_schnorr_verifier(None)
    yield
    set_schnorr_verifier(None)


@pytest.fixture(autouse=True, scope="module")
def _schnorr_hook_stays_clear():
    yield
    assert _verify_mod._schnorr_verifier is None


def test_row_names_are_the_section() -> None:
    assert [_str(r, "name") for r in ENDS] == _END_NAMES
    assert [_str(r, "name") for r in RETIRE] == _RETIRE_NAMES


def test_f_and_g_are_verbatim_and_ids_recompute() -> None:
    f_evt = _resolve_event(_by_name(ENDS, "F player end"))
    assert f_evt == APPENDIX_EVENTS["F"]
    assert G_EVT == APPENDIX_EVENTS["G"]
    for evt in (f_evt, G_EVT):
        assert event_id(evt) == evt["id"]
        assert _code(lambda: check_event(evt)) == "ok"


def test_every_new_event_id_recomputes() -> None:
    seen = 0
    for row in ENDS:
        for key in ("event", "pass_event"):
            if key not in row:
                continue
            evt = _obj(row[key])
            assert event_id(evt) == evt["id"], _str(row, "name")
            assert _code(lambda: check_event(evt)) == "ok", _str(row, "name")
            seen += 1
    for row in RETIRE:
        if "event" not in row:
            continue
        evt = _obj(row["event"])
        assert event_id(evt) == evt["id"], _str(row, "name")
        assert _code(lambda: check_event(evt)) == "ok", _str(row, "name")
        seen += 1
    n_pass = sum(1 for row in ENDS if "pass_event" in row)
    n_retire = sum(1 for row in RETIRE if "event" in row)
    assert n_pass == 1 and n_retire == 2
    assert seen == len(ENDS) + n_pass + n_retire


@pytest.mark.parametrize("row", ENDS, ids=[_str(r, "name") for r in ENDS])
def test_end_row(row: dict[str, object]) -> None:
    evt = _resolve_event(row)
    pass_evt = _resolve_pass(row)
    name = _str(row, "name")
    created = _as_int(evt["created_at"])
    pass_created = _as_int(pass_evt["created_at"])
    same_venue = _tag(evt, "venue") == _tag(pass_evt, "venue")
    same_signer = evt["pubkey"] == pass_evt["pubkey"]
    if name == "backdated remote player end":
        assert _int(row, "first_seen") > created
        assert _int(row, "effective") == _int(row, "first_seen")
    elif name == "board end before last result":
        assert created < _int(row, "max_result_ts")
        assert _int(row, "effective") == _int(row, "max_result_ts")
    elif name == "future-dated end":
        assert _int(row, "first_seen") < created
        assert _int(row, "effective") == created
    elif name == "unknown signer":
        assert not same_signer and same_venue and created >= pass_created
    elif name == "venue mismatch":
        assert same_signer and not same_venue and created >= pass_created
    elif name == "end before pass":
        assert same_signer and same_venue and created < pass_created
    elif name == "play-only ended by K":
        assert pass_evt["content"] == ""
        assert not same_signer and same_venue and created >= pass_created
    elif name == "content not empty":
        assert evt["content"] != ""
        assert same_signer and same_venue and created >= pass_created
    elif name == "purge not 1":
        assert evt["content"] == ""
        tags = evt["tags"]
        if type(tags) is not list or len(tags) != 3:
            raise AssertionError("tags")
        assert tags[2] == ["purge", "0"]
    check_vector("ends_1703", row, document=DOC)


@pytest.mark.parametrize("row", RETIRE, ids=[_str(r, "name") for r in RETIRE])
def test_retirement_row(row: dict[str, object]) -> None:
    evt = _resolve_event(row)
    name = _str(row, "name")
    expect = row["expect"]
    dropped = _as_int(evt["created_at"])
    if type(expect) is bool:
        assert _str(row, "k") == evt["pubkey"]
        when = _int(row, "created_at")
        if name == "result before retirement":
            assert when < dropped and expect is True
        elif name == "result at retirement":
            assert when == dropped and expect is True
        elif name == "result after retirement":
            assert when > dropped and expect is False
        else:
            raise AssertionError(name)
        check_vector("retirements_1716", row, document=DOC)
        return
    assert type(expect) is str, name
    if "old_k" in row:
        assert _str(row, "old_k") == evt["pubkey"]
    if "rig_id" in row:
        assert _str(row, "rig_id") == _tag(evt, "venue")
    if name == "names itself":
        assert _tag(evt, "p") == evt["pubkey"]
    if name == "older than newest result":
        assert _int(row, "max_result_ts") > dropped
    check_vector("retirements_1716", row, document=DOC)


def test_two_broken_rules_report_the_first() -> None:
    """Venue is step 6 and the clock is step 8, so a wrong venue dated before the pass is wrong_venue.

    Content is step 2 and the tag shape is step 3, so a non-empty content with a bad tag is bad_event.
    The signer is step 7, so an unknown signer dated before the pass is bad_event, not end_before_pass.
    """
    pass_evt = APPENDIX_EVENTS["A"]
    player = _signer_of(pass_evt)
    venue = _tag(pass_evt, "venue")
    pass_id = _as_str(pass_evt["id"])
    created = _as_int(pass_evt["created_at"])
    assert venue is not None and created > 0
    both = _sign(player, 1703, created - 1, [["e", pass_id], ["venue", venue + "x"]])
    assert _code(lambda: check_event(both)) == "ok"
    assert _as_int(both["created_at"]) < created
    assert _tag(both, "venue") != venue
    assert _code(lambda: check_pass_end(both, pass_evt)) == "wrong_venue"

    opponent = other_vector_identity(_as_str(pass_evt["pubkey"]))
    assert opponent.pubkey_xonly.hex() != pass_evt["pubkey"]
    early = _sign(opponent, 1703, created - 1, [["e", pass_id], ["venue", venue]])
    assert _code(lambda: check_event(early)) == "ok"
    assert _code(lambda: check_pass_end(early, pass_evt)) == "bad_event"

    messy = _sign(player, 1703, created + 1, [["venue", venue], ["e", pass_id]], content="x")
    assert _code(lambda: check_event(messy)) == "ok"
    assert _code(lambda: check_pass_end(messy, pass_evt)) == "bad_event"


def test_pass_id_must_be_this_pass() -> None:
    """F is a player end of A. B has the same signer and venue and an earlier created_at."""
    f_evt = APPENDIX_EVENTS["F"]
    b_evt = APPENDIX_EVENTS["B"]
    assert f_evt["pubkey"] == b_evt["pubkey"]
    assert _tag(f_evt, "venue") == _tag(b_evt, "venue")
    assert _as_int(f_evt["created_at"]) >= _as_int(b_evt["created_at"])
    assert _tag(f_evt, "e") != b_evt["id"]
    assert _code(lambda: check_pass_end(f_evt, b_evt)) == "bad_event"


def test_effective_end_rules() -> None:
    a_evt = APPENDIX_EVENTS["A"]
    b_evt = APPENDIX_EVENTS["B"]
    exp_raw = _tag(a_evt, "expiration")
    assert exp_raw is not None and is_uint_str(exp_raw)
    exp = int(exp_raw)
    assert _tag(b_evt, "expiration") is None
    assert _tag(b_evt, "length") == "permanent"
    assert effective_end(a_evt, []) == exp
    assert effective_end(a_evt, ()) == exp
    assert effective_end(b_evt, []) is None

    f_row = _by_name(ENDS, "F player end")
    board_row = _by_name(ENDS, "board end of A")
    back_row = _by_name(ENDS, "backdated remote player end")
    f_evt = _resolve_event(f_row)
    board = _resolve_event(board_row)
    back = _resolve_event(back_row)
    f_at = _as_int(f_evt["created_at"])
    board_at = _as_int(board["created_at"])
    assert _int(f_row, "effective") != _int(board_row, "effective")
    assert effective_end(a_evt, [f_evt, board]) == min(_int(f_row, "effective"), _int(board_row, "effective"))
    assert effective_end(a_evt, [board, f_evt]) == min(_int(f_row, "effective"), _int(board_row, "effective"))

    # A first_seen after the expiration clips to the expiration. Keyed by the end id.
    late = exp + 1000
    f_id = _as_str(f_evt["id"])
    assert effective_end(a_evt, [f_evt], first_seen={f_id: late}) == exp
    # The pass id is not the end id, so it does not floor F.
    assert f_id != a_evt["id"]
    pushed = f_at + 5000
    assert pushed < exp
    assert effective_end(a_evt, [f_evt], first_seen={_as_str(a_evt["id"]): pushed}) == f_at
    # Offline: no first_seen, the backdated end takes effect at its own created_at.
    assert _int(back_row, "effective") != back["created_at"]
    assert effective_end(a_evt, [back]) == back["created_at"]
    # A board end ignores first_seen. A player end ignores max_result_ts.
    board_pushed = board_at + 5000
    assert board_pushed < exp
    assert effective_end(a_evt, [board], first_seen={_as_str(board["id"]): board_pushed}) == board_at
    player_pushed = f_at + 5000
    assert player_pushed < exp
    assert effective_end(a_evt, [f_evt], max_result_ts=player_pushed) == f_at
    # An end check_pass_end refuses is ignored. The unknown signer does not raise or move F.
    unknown = _resolve_event(_by_name(ENDS, "unknown signer"))
    assert _code(lambda: check_pass_end(unknown, a_evt)) == "bad_event"
    assert effective_end(a_evt, [unknown, f_evt]) == _int(f_row, "effective")
    assert effective_end(a_evt, [unknown]) == exp


def test_player_can_end_a_pass_whose_content_is_not_consent() -> None:
    """The player match is before consent_of. A bad content is not bad_event for the player."""
    pass_evt = APPENDIX_EVENTS["A"]
    player = _signer_of(pass_evt)
    broken = _sign(
        player, _as_int(pass_evt["kind"]), _as_int(pass_evt["created_at"]),
        _pairs(pass_evt), content="nope",
    )
    venue = _tag(broken, "venue")
    assert venue is not None
    end = _sign(player, 1703, _as_int(broken["created_at"]) + 1, [
        ["e", _as_str(broken["id"])], ["venue", venue],
    ])
    view = check_pass_end(end, broken)
    assert view.by == "player"
    assert view.pass_id == broken["id"]


def test_retirement_boundaries_and_who_stays_live() -> None:
    g = G_EVT
    venue = _tag(g, "venue")
    new_k = _tag(g, "p")
    signer = _as_str(g["pubkey"])
    dropped = _as_int(g["created_at"])
    assert venue is not None and new_k is not None and new_k != signer
    view = check_retirement(g, old_k=signer, rig_id=venue, max_result_ts=dropped)
    assert view.created_at == dropped
    assert _code(lambda: check_retirement(g, old_k=new_k, rig_id=venue)) == "wrong_rig"
    assert _code(lambda: check_retirement(g, old_k=signer, rig_id=venue + "x")) == "wrong_venue"
    # A p value that is not 64 lower hex is bad_replacement, not bad_tags. An extra tag is bad_tags.
    rig = identity_for_pubkey(signer)
    short = _sign(rig, 1716, dropped, [["p", "ab"], ["venue", venue]])
    assert _code(lambda: check_event(short)) == "ok"
    assert _code(lambda: check_retirement(short, old_k=signer, rig_id=venue)) == "bad_replacement"
    extra = _sign(rig, 1716, dropped, [["p", new_k], ["venue", venue], ["purge", "1"]])
    assert _code(lambda: check_retirement(extra, old_k=signer, rig_id=venue)) == "bad_tags"
    # The replacement key, and a different key, are not retired by G. A self-naming 1716 is not valid.
    assert key_live(new_k, dropped + 10, [g]) is True
    player = _as_str(APPENDIX_EVENTS["A"]["pubkey"])
    assert player != signer
    assert key_live(player, dropped + 10, [g]) is True
    self_evt = _resolve_event(_by_name(RETIRE, "names itself"))
    assert key_live(signer, dropped + 10, [self_evt]) is True
    assert key_live(signer, 0, []) is True
    # Two valid retirements: the earlier created_at is the drop.
    earlier = _sign(rig, 1716, dropped - 100, [["p", new_k], ["venue", venue]])
    assert key_live(signer, dropped - 50, [g]) is True
    assert key_live(signer, dropped - 50, [g, earlier]) is False
    assert key_live(signer, dropped - 100, [earlier, g]) is True


def test_garbage_is_a_code() -> None:
    a_evt = APPENDIX_EVENTS["A"]
    g = G_EVT
    signer = _as_str(g["pubkey"])
    eid = _as_str(a_evt["id"])
    cases = [
        lambda: check_pass_end(None, None),
        lambda: check_retirement(None),
        lambda: check_retirement(g, old_k=True),
        lambda: check_retirement(g, rig_id=1),
        lambda: check_retirement(g, max_result_ts=True),
        lambda: check_retirement(g, max_result_ts=-1),
        lambda: check_retirement(g, max_result_ts=1.5),
        lambda: effective_end(None, []),
        lambda: effective_end(a_evt, None),
        lambda: effective_end(a_evt, "no"),
        lambda: effective_end(a_evt, [], first_seen=[]),
        lambda: effective_end(a_evt, [], first_seen={"nope": 1}),
        lambda: effective_end(a_evt, [], first_seen={eid: True}),
        lambda: effective_end(a_evt, [], max_result_ts=True),
        lambda: key_live(None, 1, []),
        lambda: key_live(signer, True, []),
        lambda: key_live(signer, -1, []),
        lambda: key_live(signer, 1, None),
        lambda: key_live("ab", 1, []),
    ]
    for fn in cases:
        assert _code(fn) == "bad_event"
    # A pass presented as an end, and an end presented as a retirement, are the wrong kind.
    assert _code(lambda: check_pass_end(a_evt, a_evt)) == "wrong_kind"
    f_evt = APPENDIX_EVENTS["F"]
    assert _code(lambda: check_retirement(f_evt)) == "wrong_kind"


def test_a_backdated_player_end_composes_with_the_result() -> None:
    """first_seen floors the end, and verify_result treats None as still open."""
    a_evt = APPENDIX_EVENTS["A"]
    d_evt = APPENDIX_EVENTS["D"]
    created = _as_int(a_evt["created_at"])
    exp_raw = _tag(a_evt, "expiration")
    venue = _tag(a_evt, "venue")
    assert exp_raw is not None and venue is not None and is_uint_str(exp_raw)
    exp = int(exp_raw)
    d_body = _obj(json.loads(_as_str(d_evt["content"])))
    played = d_body["played_ts"]
    rig = d_body["rig"]
    assert type(played) is int and type(rig) is str
    end_at = created + 110
    assert created < end_at < played < exp
    player = _signer_of(a_evt)
    end = _sign(player, 1703, end_at, [["e", _as_str(a_evt["id"])], ["venue", venue]])
    seen = played + (exp - played) // 2
    assert end_at < played < seen < exp
    pid = _as_str(a_evt["id"])
    assert effective_end(a_evt, [end], first_seen={_as_str(end["id"]): seen}) == seen
    opened = verify_result(
        d_evt, rig_id=rig, receive_ts=_as_int(d_evt["created_at"]), ends={pid: seen},
    )
    assert opened.event_id == d_evt["id"]
    assert effective_end(a_evt, [end]) == end_at
    received = _as_int(d_evt["created_at"])
    assert _code(lambda: verify_result(
        d_evt, rig_id=rig, receive_ts=received, ends={pid: end_at},
    )) == "ended"
    still_open: dict[str, int | None] = {pid: None}
    again = verify_result(
        d_evt, rig_id=rig, receive_ts=_as_int(d_evt["created_at"]), ends=still_open,
    )
    assert again.event_id == d_evt["id"]


def test_end_and_retirement_tag_shapes_are_bad_tags() -> None:
    """A later check would accept these once the tag-shape raise is gone."""
    a_evt = APPENDIX_EVENTS["A"]
    venue = _tag(a_evt, "venue")
    pid = _as_str(a_evt["id"])
    assert venue is not None
    player = _signer_of(a_evt)
    created = _as_int(a_evt["created_at"]) + 1
    four = _sign(player, 1703, created, [
        ["e", pid], ["venue", venue], ["purge", "1"], ["x", "y"],
    ])
    assert _code(lambda: check_pass_end(four, a_evt)) == "bad_tags"
    short_e = _sign(player, 1703, created, [["e", "zz"], ["venue", venue]])
    assert _code(lambda: check_pass_end(short_e, a_evt)) == "bad_tags"
    place = _sign(player, 1703, created, [["e", pid], ["place", venue]])
    assert _code(lambda: check_pass_end(place, a_evt)) == "bad_tags"

    g = G_EVT
    new_k = _tag(g, "p")
    g_venue = _tag(g, "venue")
    assert new_k is not None and g_venue is not None
    rig = _signer_of(g)
    dropped = _as_int(g["created_at"])
    wrong_p = _sign(rig, 1716, dropped, [["k", new_k], ["venue", g_venue]])
    assert _code(lambda: check_retirement(wrong_p, rig_id=g_venue)) == "bad_tags"
    wrong_room = _sign(rig, 1716, dropped, [["p", new_k], ["room", g_venue]])
    assert _code(lambda: check_retirement(wrong_room, rig_id=g_venue)) == "bad_tags"
