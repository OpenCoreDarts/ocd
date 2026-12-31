"""Kind-31210 consent passes, check digits v2, and the Answer QR rebuild.

Vectors live in fixtures/pass_vectors.json (append-only). Named rows A–C are copied
verbatim from fixtures/delegation_appendix.json. Rig ids are read from the fixture.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

import trainer.ocd_verify as _verify_mod
from trainer import guest_pass as gp
from trainer import identity
from trainer.ocd_verify import (
    PassView,
    RulesError,
    VectorSkipped,
    check_digits_v1,
    check_pass,
    check_vector,
    consent_of,
    rebuild_answer,
    set_schnorr_verifier,
)
from trainer.tests._vector_keys import identity_for_pubkey, other_vector_identity

FIXTURE = Path(__file__).parent / "fixtures" / "pass_vectors.json"
APPENDIX = Path(__file__).parent / "fixtures" / "delegation_appendix.json"
_VERBATIM = {
    "A embedded": "A",
    "A lan": "A",
    "A released board": "A",
    "B home": "B",
    "C board resident": "C",
    "C lan": "C",
    "answer QR with c": "A",
    "answer QR without c": "A",
}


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


def _opt_str(row: dict[str, object], key: str) -> str | None:
    if key not in row:
        return None
    return _str(row, key)


@pytest.fixture(autouse=True)
def _no_schnorr_hook():
    set_schnorr_verifier(None)
    yield
    set_schnorr_verifier(None)


@pytest.fixture(autouse=True, scope="module")
def _schnorr_hook_stays_clear():
    yield
    assert _verify_mod._schnorr_verifier is None


def _loose(fn: Callable[..., object], *args: object, **kwargs: object) -> str:
    try:
        fn(*args, **kwargs)
    except RulesError as err:
        return err.code
    return "ok"


DOC = _load(FIXTURE)
_CONSENT = _rows(DOC, "consent_passes")
_DIGITS_V2 = _rows(DOC, "check_digits_v2")
_PASSES = _rows(DOC, "passes")
_DIGITS = _rows(DOC, "digits")


def _event_of(row: dict[str, object]) -> dict[str, object]:
    """The event the row checks. An answer row is rebuilt first; ``c`` absent stays play-only."""
    stored = _obj(row["event"])
    if "answer" not in row:
        return stored
    rebuilt = rebuild_answer(row["challenge"], row["answer"])
    if _str(row, "expect") == "ok":
        assert rebuilt == stored, _str(row, "name")
    else:
        assert rebuilt["content"] == "", _str(row, "name")
        assert rebuilt["id"] != stored["id"], _str(row, "name")
    return rebuilt


def _code(row: dict[str, object], evt: dict[str, object]) -> str | PassView:
    path = _str(row, "path")
    if path == "released":
        # The shipped board. The row's expect is labelled for that board, not for check_pass.
        try:
            gp.check(
                evt, rig_id=_str(row, "rig_id"), guest_pk_hex=_str(row, "guest_pk"),
                nonce_hex=_str(row, "nonce"), now=_int(row, "now"),
                allow_permanent=row.get("allow_permanent") is True,
            )
        except gp.PassError as e:
            return e.code
        return "ok"
    try:
        return check_pass(
            evt, path=path, rig_pk=_str(row, "rig_pk"), rig_id=_str(row, "rig_id"),
            now=row.get("now"), guest_pk=_opt_str(row, "guest_pk"), nonce=_opt_str(row, "nonce"),
            allow_permanent=row.get("allow_permanent") is True,
        )
    except RulesError as e:
        return e.code


def _tag(evt: dict[str, object], name: str) -> str | None:
    tags = evt["tags"]
    if type(tags) is not list:
        raise AssertionError("tags")
    for tag in tags:
        if type(tag) is not list or len(tag) != 2 or type(tag[0]) is not str or type(tag[1]) is not str:
            raise AssertionError("tag")
        if tag[0] == name:
            return tag[1]
    return None


@pytest.mark.parametrize("row", _CONSENT, ids=[_str(r, "name") for r in _CONSENT])
def test_consent_pass(row: dict[str, object]) -> None:
    evt = _event_of(row)
    name = _str(row, "name")
    if _str(row, "path") == "released":
        with pytest.raises(VectorSkipped) as skipped:
            check_vector("consent_passes", row, document=DOC)
        assert str(skipped.value) == name
    else:
        check_vector("consent_passes", row, document=DOC)
    got = _code(row, evt)
    expect = _str(row, "expect")
    if expect != "ok":
        if _str(row, "path") == "released":
            assert got == expect, name
        return
    assert type(got) is PassView, _str(row, "name")
    view = got
    assert view.pass_kind == _str(row, "pass_kind")
    assert view.pass_id == evt["id"]
    assert view.signer == evt["pubkey"]
    assert view.created_at == evt["created_at"]
    guest = _tag(evt, "guest")
    assert guest is not None and view.guest == guest and view.signer != view.guest
    assert view.grant_id == _tag(evt, "d")
    assert view.venue == _tag(evt, "venue")
    name = _tag(evt, "name")
    assert name is not None and view.name == name.strip() and view.name != ""
    exp = _tag(evt, "expiration")
    if exp is None:
        assert view.permanent is True and view.expires_at is None
    else:
        assert view.permanent is False and view.expires_at == int(exp)
    content = evt["content"]
    assert type(content) is str
    if content == "":
        assert view.consent is None
    else:
        assert content == "ocd-consent:v1:" + (view.consent or "")
        assert view.consent == _str(row, "rig_pk")


def test_appendix_events_are_verbatim() -> None:
    appendix = _load(APPENDIX)
    by_name = {_str(r, "name"): r for r in _CONSENT}
    for name, letter in _VERBATIM.items():
        assert _obj(by_name[name]["event"]) == _obj(appendix[letter]), name


def test_check_digits_v2_rows() -> None:
    assert len(_DIGITS_V2) >= 3
    for row in _DIGITS_V2:
        check_vector("check_digits_v2", row)
        guest, nonce = _str(row, "guest_pk"), _str(row, "nonce")
        rig, grant = _str(row, "rig_id"), _str(row, "grant_id")
        assert gp.check_digits(guest, nonce, rig, grant) == _str(row, "v1"), _str(row, "name")


def test_check_digits_v1_matches_the_board_on_every_frozen_row() -> None:
    assert len(_DIGITS) >= 3
    for row in _DIGITS:
        guest, nonce = _str(row, "guest_pk"), _str(row, "nonce")
        rig, grant = _str(row, "rig_id"), _str(row, "grant_id")
        assert check_digits_v1(guest, nonce, rig, grant) == gp.check_digits(guest, nonce, rig, grant)
        assert check_digits_v1(guest, nonce, rig, grant) == _str(row, "expect")


def test_rebuild_answer_matches_the_board_when_c_is_absent() -> None:
    """No frozen pass row carries an answer. With ``c`` absent, the rebuild is the board's."""
    assert not any("answer" in row for row in _PASSES)
    for row in _PASSES:
        evt = _obj(row["event"])
        length = _tag(evt, "length")
        exp = _tag(evt, "expiration")
        grant = _tag(evt, "d")
        name = _tag(evt, "name")
        assert grant is not None and name is not None, _str(row, "name")
        challenge: dict[str, object] = {
            "grant_id": grant,
            "guest_pk": _str(row, "guest_pk"),
            "rig_id": _str(row, "rig_id"),
            "nonce": _str(row, "nonce"),
        }
        answer: dict[str, object] = {
            "pubkey": evt["pubkey"],
            "created_at": evt["created_at"],
            "name": name,
            "sig": evt["sig"],
        }
        if length is not None:
            challenge["household"] = True
        else:
            assert exp is not None, _str(row, "name")
            answer["exp"] = int(exp)
        assert "c" not in answer
        assert rebuild_answer(challenge, answer) == gp.rebuild(challenge, answer), _str(row, "name")
        assert rebuild_answer(challenge, answer)["content"] == ""


def test_bool_c_does_not_count_as_consent() -> None:
    """``true`` is not the integer 1. A JavaScript ``==`` would blur them; this rebuild does not."""
    row = next(r for r in _PASSES if _str(r, "expect") == "ok" and not r.get("household"))
    evt = _obj(row["event"])
    k = _str(_CONSENT[0], "rig_pk")
    grant = _tag(evt, "d")
    name = _tag(evt, "name")
    exp = _tag(evt, "expiration")
    assert grant is not None and name is not None and exp is not None
    challenge: dict[str, object] = {
        "grant_id": grant, "guest_pk": _str(row, "guest_pk"),
        "rig_id": _str(row, "rig_id"), "nonce": _str(row, "nonce"), "rig_pk": k,
    }
    answer: dict[str, object] = {
        "pubkey": evt["pubkey"], "created_at": evt["created_at"], "name": name,
        "sig": evt["sig"], "exp": int(exp), "c": True,
    }
    assert rebuild_answer(challenge, answer)["content"] == ""
    answer["c"] = 1
    assert rebuild_answer(challenge, answer)["content"] == "ocd-consent:v1:" + k


def test_lan_codes_match_guest_pass_on_the_frozen_passes() -> None:
    """Empty-content passes, which is every frozen row. Renew's wrong_person is offer(), not check()."""
    k = _str(_CONSENT[0], "rig_pk")
    for row in _PASSES:
        allow = row.get("household") is True
        evt = _obj(row["event"])
        try:
            gp.check(
                evt, rig_id=_str(row, "rig_id"), guest_pk_hex=_str(row, "guest_pk"),
                nonce_hex=_str(row, "nonce"), now=_int(row, "now"), allow_permanent=allow,
            )
            board = "ok"
        except gp.PassError as e:
            board = e.code
        try:
            check_pass(
                evt, path="lan", rig_pk=k, rig_id=_str(row, "rig_id"), now=_int(row, "now"),
                guest_pk=_str(row, "guest_pk"), nonce=_str(row, "nonce"), allow_permanent=allow,
            )
            ours = "ok"
        except RulesError as e:
            ours = e.code
        assert ours == board, _str(row, "name")


def _signer_of(evt: dict[str, object]) -> identity.Identity:
    pk = evt["pubkey"]
    if type(pk) is not str:
        raise AssertionError("pubkey")
    return identity_for_pubkey(pk)


def _copy_tags(evt: dict[str, object]) -> list[list[str]]:
    raw = evt["tags"]
    if type(raw) is not list:
        raise AssertionError("tags")
    out: list[list[str]] = []
    for tag in raw:
        if type(tag) is not list or len(tag) != 2 or type(tag[0]) is not str or type(tag[1]) is not str:
            raise AssertionError("tag")
        out.append([tag[0], tag[1]])
    return out


def _resign(evt: dict[str, object], signer: identity.Identity, *, content: str | None = None,
            tags: list[list[str]] | None = None) -> dict[str, object]:
    unsigned: dict[str, object] = {
        "kind": evt["kind"],
        "created_at": evt["created_at"],
        "content": evt["content"] if content is None else content,
        "tags": _copy_tags(evt) if tags is None else tags,
    }
    signed = identity.sign_event(signer, unsigned)
    return _obj(signed)


def test_seat_is_the_signer_not_the_guest_tag() -> None:
    row = next(r for r in _CONSENT if _str(r, "name") == "A lan")
    evt = _obj(row["event"])
    view = check_pass(
        evt, path="lan", rig_pk=_str(row, "rig_pk"), rig_id=_str(row, "rig_id"), now=_int(row, "now"),
        guest_pk=_str(row, "guest_pk"), nonce=_str(row, "nonce"),
    )
    guest = _tag(evt, "guest")
    assert guest is not None and guest != evt["pubkey"]
    assert view.signer == evt["pubkey"]
    assert view.signer != view.guest
    assert view.signer != _str(row, "rig_pk")
    assert view.pass_kind == "guest"


def test_guest_tag_equal_to_the_rig_key_is_refused_on_a_guest_or_home_path() -> None:
    """Supplying K as the challenge guest must not admit a resident tag on the LAN paths."""
    guest_row = next(r for r in _CONSENT if _str(r, "name") == "A lan")
    base = _obj(guest_row["event"])
    player = _signer_of(base)
    k = _str(guest_row, "rig_pk")
    tags = _copy_tags(base)
    assert tags[1][0] == "guest" and tags[1][1] != k
    tags[1] = ["guest", k]
    evt = _resign(base, player, tags=tags)
    with pytest.raises(RulesError) as ei:
        check_pass(
            evt, path="lan", rig_pk=k, rig_id=_str(guest_row, "rig_id"), now=_int(guest_row, "now"),
            guest_pk=k, nonce=_str(guest_row, "nonce"),
        )
    assert ei.value.code == "wrong_guest"
    home_row = next(r for r in _CONSENT if _str(r, "name") == "B home")
    home = _obj(home_row["event"])
    home_tags = _copy_tags(home)
    assert home_tags[1][0] == "guest" and home_tags[3] == ["length", "permanent"]
    home_tags[1] = ["guest", k]
    home_evt = _resign(home, player, tags=home_tags)
    with pytest.raises(RulesError) as ei2:
        check_pass(
            home_evt, path="lan", rig_pk=k, rig_id=_str(home_row, "rig_id"), now=_int(home_row, "now"),
            guest_pk=k, nonce=_str(home_row, "nonce"), allow_permanent=True,
        )
    assert ei2.value.code == "wrong_guest"


def test_trailing_newline_in_consent_is_bad_event() -> None:
    row = next(r for r in _CONSENT if _str(r, "name") == "A lan")
    evt = _obj(row["event"])
    content = evt["content"]
    assert type(content) is str and content != ""
    broken = content + "\n"
    with pytest.raises(RulesError) as ei:
        consent_of(broken)
    assert ei.value.code == "bad_event"
    signed = _resign(evt, _signer_of(evt), content=broken)
    with pytest.raises(RulesError) as ei2:
        check_pass(
            signed, path="lan", rig_pk=_str(row, "rig_pk"), rig_id=_str(row, "rig_id"),
            now=_int(row, "now"), guest_pk=_str(row, "guest_pk"), nonce=_str(row, "nonce"),
        )
    assert ei2.value.code == "bad_event"


def test_upper_case_consent_key_is_bad_event() -> None:
    row = next(r for r in _CONSENT if _str(r, "name") == "A lan")
    evt = _obj(row["event"])
    k = _str(row, "rig_pk")
    assert k.upper() != k
    broken = "ocd-consent:v1:" + k.upper()
    with pytest.raises(RulesError) as ei:
        consent_of(broken)
    assert ei.value.code == "bad_event"
    signed = _resign(evt, _signer_of(evt), content=broken)
    with pytest.raises(RulesError) as ei2:
        check_pass(
            signed, path="lan", rig_pk=k, rig_id=_str(row, "rig_id"), now=_int(row, "now"),
            guest_pk=_str(row, "guest_pk"), nonce=_str(row, "nonce"),
        )
    assert ei2.value.code == "bad_event"


def test_digit_and_consent_arguments_are_refused() -> None:
    with pytest.raises(RulesError) as ei:
        check_digits_v1(1, "a", "b", "c")
    assert ei.value.code == "bad_event"
    with pytest.raises(RulesError) as ei2:
        consent_of("", "zz")
    assert ei2.value.code == "bad_event"
    with pytest.raises(RulesError) as ei3:
        consent_of(None)
    assert ei3.value.code == "bad_event"


def test_pass_arguments_and_tag_shapes_are_refused() -> None:
    row = next(r for r in _CONSENT if _str(r, "name") == "A lan")
    evt = _obj(row["event"])
    player = _signer_of(evt)
    kw = {
        "path": "lan", "rig_pk": _str(row, "rig_pk"), "rig_id": _str(row, "rig_id"),
        "now": _int(row, "now"), "guest_pk": _str(row, "guest_pk"), "nonce": _str(row, "nonce"),
    }
    assert _loose(check_pass, evt, **{**kw, "now": float("nan")}) == "bad_event"
    assert _loose(check_pass, evt, **{**kw, "guest_pk": 1}) == "bad_event"
    assert _loose(check_pass, evt, **{**kw, "path": "nope"}) == "bad_event"
    short = _resign(evt, player, tags=_copy_tags(evt)[:-1])
    assert _loose(check_pass, short, **kw) == "bad_tags"
    wide = _copy_tags(evt)
    wide[0] = ["d", wide[0][1], "extra"]
    extra = _resign(evt, player, tags=wide)
    assert _loose(check_pass, extra, **kw) == "bad_tags"


def test_rebuild_answer_refuses_a_non_object_and_a_bool_expiry() -> None:
    with pytest.raises(RulesError) as ei:
        rebuild_answer([], {})
    assert ei.value.code == "bad_event"
    challenge = {
        "household": False, "grant_id": "a", "guest_pk": "b", "rig_id": "c", "nonce": "d",
    }
    answer = {"exp": True, "created_at": 1, "pubkey": "ab", "sig": "cd", "name": "n"}
    with pytest.raises(RulesError) as ei2:
        rebuild_answer(challenge, answer)
    assert ei2.value.code == "bad_event"
    missing = {"created_at": 1, "pubkey": "ab", "sig": "cd", "name": "n"}
    with pytest.raises(RulesError) as ei3:
        rebuild_answer(challenge, missing)
    assert ei3.value.code == "bad_event"


def test_resident_consent_venue_and_bounds_are_reached() -> None:
    """Each of these is accepted once that one resident check is gone."""
    resident = next(r for r in _CONSENT if _str(r, "name") == "C board resident")
    evt = _obj(resident["event"])
    k = _str(resident, "rig_pk")
    rid = _str(resident, "rig_id")
    assert _loose(
        check_pass, evt, path="board_resident", rig_pk=k, rig_id=rid + "x",
    ) == "wrong_venue"
    far = next(
        r for r in _CONSENT if _str(r, "name") == "embedded resident expiry past 400 days"
    )
    assert _loose(
        check_pass, _obj(far["event"]), path="board_resident",
        rig_pk=_str(far, "rig_pk"), rig_id=_str(far, "rig_id"),
    ) == "bad_expiry"
    opponent = _signer_of(evt)
    player = other_vector_identity(k, opponent.pubkey_xonly.hex())
    assert player.pubkey_xonly.hex() != k
    other = _resign(evt, opponent, content="ocd-consent:v1:" + player.pubkey_xonly.hex())
    assert _loose(
        check_pass, other, path="board_resident", rig_pk=k, rig_id=rid,
    ) == "wrong_rig_key"


def test_the_contract_quotes_the_vectors_own_event_id() -> None:
    row = next(r for r in _CONSENT if r["name"] == "answer QR with c")
    text = (Path(__file__).parents[2] / "docs" / "SIGNER_CONTRACT.md").read_text(encoding="utf-8")
    said = text.split('Vector "answer QR with c"', 1)[1].split("`", 2)[1]
    assert said == _str(_obj(row["event"]), "id")
