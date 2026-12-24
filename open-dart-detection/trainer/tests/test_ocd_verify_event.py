"""NIP-01 event check and canonical JSON. Named rows A–I are the fixture events, copied verbatim."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

import trainer.ocd_verify as _verify_mod
from trainer.ocd_verify import (
    RulesError,
    canonical_json,
    check_canonical,
    check_event,
    event_id,
    is_hex,
    is_hex64,
    is_uint_str,
    replay_legs,
    set_schnorr_verifier,
)

FIXTURE = Path(__file__).parent / "fixtures" / "delegation_appendix.json"
RULES = Path(__file__).parent / "fixtures" / "rules_vectors.json"
MODULE = Path(__file__).resolve().parents[1] / "ocd_verify.py"
_LETTERS = list("ABCDEFGHI")
_CONTENT = list("DEHI")


def _load_events() -> dict[str, dict[str, object]]:
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    if type(raw) is not dict:
        raise AssertionError("appendix is not an object")
    out: dict[str, dict[str, object]] = {}
    for key, val in raw.items():
        if type(key) is not str or type(val) is not dict:
            raise AssertionError("appendix entry")
        item: dict[str, object] = {}
        for ik, iv in val.items():
            if type(ik) is not str:
                raise AssertionError("appendix field")
            item[ik] = iv
        out[key] = item
    if set(out) != set(_LETTERS):
        raise AssertionError("appendix letters")
    return out


@pytest.fixture(scope="module")
def appendix() -> dict[str, dict[str, object]]:
    return _load_events()


@pytest.fixture(autouse=True)
def _no_schnorr_hook():
    set_schnorr_verifier(None)
    yield
    set_schnorr_verifier(None)


@pytest.fixture(autouse=True, scope="module")
def _schnorr_hook_stays_clear():
    yield
    assert _verify_mod._schnorr_verifier is None


def _flip_last(value: object) -> str:
    if type(value) is not str or value == "":
        raise AssertionError("hex")
    return value[:-1] + ("0" if value[-1] != "0" else "1")


def _accept(pk: str, msg: bytes, sig: str) -> bool:
    return True


@pytest.mark.parametrize("letter", _LETTERS)
def test_appendix_event_verifies(letter: str, appendix: dict[str, dict[str, object]]) -> None:
    evt = appendix[letter]
    got = check_event(evt)
    assert got["id"] == evt["id"]
    assert event_id(evt) == evt["id"]


@pytest.mark.parametrize("letter", _CONTENT)
def test_appendix_content_is_canonical(letter: str, appendix: dict[str, dict[str, object]]) -> None:
    content = appendix[letter]["content"]
    assert type(content) is str
    parsed = check_canonical(content)
    assert parsed["v"] == 1
    assert canonical_json(parsed) == content


def test_flipped_sig_bit(appendix: dict[str, dict[str, object]]) -> None:
    evt = copy.deepcopy(appendix["A"])
    evt["sig"] = _flip_last(evt["sig"])
    with pytest.raises(RulesError) as ei:
        check_event(evt)
    assert ei.value.code == "bad_event"


def test_id_mismatch_is_bad_event_even_when_the_hook_accepts(
        appendix: dict[str, dict[str, object]]) -> None:
    evt = copy.deepcopy(appendix["A"])
    evt["id"] = _flip_last(evt["id"])
    set_schnorr_verifier(_accept)
    with pytest.raises(RulesError) as ei:
        check_event(evt)
    assert ei.value.code == "bad_event"


def test_upper_case_sig_is_bad_event(appendix: dict[str, dict[str, object]]) -> None:
    # bytes.fromhex accepts upper case, and the sig is not part of the id.
    evt = copy.deepcopy(appendix["A"])
    sig = evt["sig"]
    assert type(sig) is str
    evt["sig"] = sig.upper()
    with pytest.raises(RulesError) as ei:
        check_event(evt)
    assert ei.value.code == "bad_event"


def test_trailing_newline_sig_is_bad_event(appendix: dict[str, dict[str, object]]) -> None:
    # bytes.fromhex accepts the newline. fullmatch must refuse it.
    evt = copy.deepcopy(appendix["A"])
    sig = evt["sig"]
    assert type(sig) is str
    evt["sig"] = sig + "\n"
    with pytest.raises(RulesError) as ei:
        check_event(evt)
    assert ei.value.code == "bad_event"


def test_extra_field_is_bad_event(appendix: dict[str, dict[str, object]]) -> None:
    evt = copy.deepcopy(appendix["A"])
    evt["extra"] = 1
    with pytest.raises(RulesError) as ei:
        check_event(evt)
    assert ei.value.code == "bad_event"


def test_missing_field_is_bad_event(appendix: dict[str, dict[str, object]]) -> None:
    evt = copy.deepcopy(appendix["A"])
    del evt["content"]
    with pytest.raises(RulesError) as ei:
        check_event(evt)
    assert ei.value.code == "bad_event"


def test_kind_string_is_bad_event(appendix: dict[str, dict[str, object]]) -> None:
    evt = copy.deepcopy(appendix["A"])
    kind = evt["kind"]
    assert type(kind) is int
    evt["kind"] = str(kind)
    # Left as signed: int() coercion would make this the original valid event.
    with pytest.raises(RulesError) as ei:
        check_event(evt)
    assert ei.value.code == "bad_event"
    evt["id"] = event_id(evt)
    set_schnorr_verifier(_accept)
    with pytest.raises(RulesError) as ei2:
        check_event(evt)
    assert ei2.value.code == "bad_event"


def test_bool_created_at_is_bad_event(appendix: dict[str, dict[str, object]]) -> None:
    evt = copy.deepcopy(appendix["A"])
    evt["created_at"] = True
    evt["id"] = event_id(evt)
    set_schnorr_verifier(_accept)
    with pytest.raises(RulesError) as ei:
        check_event(evt)
    assert ei.value.code == "bad_event"


def test_negative_created_at_is_bad_event(appendix: dict[str, dict[str, object]]) -> None:
    evt = copy.deepcopy(appendix["A"])
    evt["created_at"] = -1
    evt["id"] = event_id(evt)
    set_schnorr_verifier(_accept)
    with pytest.raises(RulesError) as ei:
        check_event(evt)
    assert ei.value.code == "bad_event"


def test_created_at_zero_verifies_when_the_hook_accepts(
        appendix: dict[str, dict[str, object]]) -> None:
    evt = copy.deepcopy(appendix["A"])
    evt["created_at"] = 0
    evt["id"] = event_id(evt)
    set_schnorr_verifier(_accept)
    assert check_event(evt)["created_at"] == 0


def test_float_is_not_canonical() -> None:
    with pytest.raises(RulesError) as ei:
        canonical_json({"a": 1.0})
    assert ei.value.code == "not_canonical"
    with pytest.raises(RulesError) as ei2:
        check_canonical('{"a":1.0}')
    assert ei2.value.code == "not_canonical"


@pytest.mark.parametrize("text", ['{"a":NaN}', '{"a":Infinity}', '{"a":-Infinity}'])
def test_nan_and_infinity_are_not_canonical(text: str) -> None:
    with pytest.raises(RulesError) as ei:
        check_canonical(text)
    assert ei.value.code == "not_canonical"


def test_duplicate_key_is_not_canonical() -> None:
    with pytest.raises(RulesError) as ei:
        check_canonical('{"a":1,"a":1}')
    assert ei.value.code == "not_canonical"


def test_lone_surrogate_is_not_canonical() -> None:
    # This text round-trips through json.dumps(..., ensure_ascii=False). Equality
    # alone would accept it; the surrogate check is what refuses.
    text = '{"a":"%s"}' % "\ud800"
    with pytest.raises(RulesError) as ei:
        check_canonical(text)
    assert ei.value.code == "not_canonical"
    with pytest.raises(RulesError) as ei2:
        canonical_json({"a": "\ud800"})
    assert ei2.value.code == "not_canonical"


def test_spacing_is_not_canonical() -> None:
    with pytest.raises(RulesError) as ei:
        check_canonical('{"a": 1}')
    assert ei.value.code == "not_canonical"
    assert check_canonical('{"a":1}') == {"a": 1}


def test_key_order_is_not_canonical() -> None:
    with pytest.raises(RulesError) as ei:
        check_canonical('{"b":1,"a":2}')
    assert ei.value.code == "not_canonical"
    assert canonical_json({"b": 1, "a": 2}) == '{"a":2,"b":1}'


def test_depth_33_is_not_canonical() -> None:
    obj: object = 0
    for _ in range(32):
        obj = [obj]
    assert canonical_json(obj).count("[") == 32
    with pytest.raises(RulesError) as ei:
        canonical_json([obj])
    assert ei.value.code == "not_canonical"
    inner = "0"
    for _ in range(32):
        inner = "[" + inner + "]"
    with pytest.raises(RulesError) as ei2:
        check_canonical('{"a":%s}' % inner)
    assert ei2.value.code == "not_canonical"
    shallow = "0"
    for _ in range(31):
        shallow = "[" + shallow + "]"
    assert "a" in check_canonical('{"a":%s}' % shallow)


def test_int_2_60_is_not_canonical() -> None:
    with pytest.raises(RulesError) as ei:
        canonical_json({"n": 2**60})
    assert ei.value.code == "not_canonical"
    with pytest.raises(RulesError) as ei2:
        check_canonical('{"n":%d}' % (2**60,))
    assert ei2.value.code == "not_canonical"
    # I-JSON / JavaScript safe integer. 2**53 is not distinguishable from 2**53+1.
    last = 2**53 - 1
    assert canonical_json({"n": last}) == '{"n":%d}' % (last,)
    assert canonical_json({"n": -last}) == '{"n":%d}' % (-last,)
    assert check_canonical('{"n":%d}' % (last,))["n"] == last
    assert check_canonical('{"n":%d}' % (-last,))["n"] == -last
    for n in (2**53, -(2**53), 2**53 + 1):
        with pytest.raises(RulesError) as ei3:
            canonical_json({"n": n})
        assert ei3.value.code == "not_canonical"
        with pytest.raises(RulesError) as ei4:
            check_canonical('{"n":%d}' % (n,))
        assert ei4.value.code == "not_canonical"


def test_non_ascii_key_is_not_canonical() -> None:
    with pytest.raises(RulesError) as ei:
        canonical_json({"ö": 1})
    assert ei.value.code == "not_canonical"
    assert canonical_json({"n": "Jöhn"}) == '{"n":"Jöhn"}'


def test_wrong_kind_after_a_valid_signature(appendix: dict[str, dict[str, object]]) -> None:
    with pytest.raises(RulesError) as ei:
        check_event(appendix["A"], kinds={1701})
    assert ei.value.code == "wrong_kind"
    assert check_event(appendix["A"], kinds={31210})["kind"] == 31210


def test_bad_signature_before_wrong_kind(appendix: dict[str, dict[str, object]]) -> None:
    evt = copy.deepcopy(appendix["A"])
    evt["sig"] = _flip_last(evt["sig"])
    with pytest.raises(RulesError) as ei:
        check_event(evt, kinds={1701})
    assert ei.value.code == "bad_event"


def test_hook_follows_the_stub(appendix: dict[str, dict[str, object]]) -> None:
    evt = copy.deepcopy(appendix["A"])
    seen: list[bytes] = []

    def refuse(pk: str, msg: bytes, sig: str) -> bool:
        seen.append(msg)
        return False

    set_schnorr_verifier(refuse)
    with pytest.raises(RulesError) as ei:
        check_event(evt)
    assert ei.value.code == "bad_event"
    ident = evt["id"]
    assert type(ident) is str
    assert seen == [bytes.fromhex(ident)]

    flipped = copy.deepcopy(evt)
    flipped["sig"] = _flip_last(flipped["sig"])

    def accept_flipped(pk: str, msg: bytes, sig: str) -> bool:
        return sig == flipped["sig"] and len(msg) == 32

    set_schnorr_verifier(accept_flipped)
    assert check_event(flipped)["id"] == evt["id"]


def test_no_coincurve_refuses_and_replay_still_works(
        monkeypatch: pytest.MonkeyPatch, appendix: dict[str, dict[str, object]]) -> None:
    monkeypatch.setitem(sys.modules, "coincurve", None)
    set_schnorr_verifier(None)
    with pytest.raises(RulesError) as ei:
        check_event(appendix["A"])
    assert ei.value.code == "bad_event"
    raw = json.loads(RULES.read_text(encoding="utf-8"))
    vector = next(v for v in raw["vectors"] if v["id"] == "x01-solo-501do-nine-darter")
    got = replay_legs(vector["mode"], vector["mp"], vector["seats"], vector["legs"])
    assert got.over is True
    assert got.win == vector["expect"]["win"]


def test_check_event_agrees_with_identity(appendix: dict[str, dict[str, object]]) -> None:
    from trainer.identity import verify_event
    for letter, evt in appendix.items():
        assert verify_event(evt) is True, letter
        assert check_event(evt)["id"] == evt["id"]


def test_hex_and_uint_str() -> None:
    assert is_hex64("a" * 64) is True
    assert is_hex64("A" * 64) is False
    assert is_hex64(("a" * 64) + "\n") is False
    assert is_hex64("a" * 63) is False
    assert is_hex("b" * 32, 32) is True
    assert is_hex("b" * 32, 64) is False
    assert is_uint_str("0") is True
    assert is_uint_str("00") is False
    assert is_uint_str("01") is False
    assert is_uint_str("1790010800") is True
    assert is_uint_str("١") is False
    assert is_uint_str(" 1") is False
    assert is_uint_str("-1") is False
    assert is_uint_str("") is False
    assert is_uint_str("1" * 20) is True
    assert is_uint_str("1" * 21) is False
    assert is_uint_str(1) is False


def test_a_33_deep_dict_is_not_canonical() -> None:
    obj: object = 0
    for _ in range(33):
        obj = {"k": obj}
    with pytest.raises(RulesError) as ei:
        canonical_json(obj)
    assert ei.value.code == "not_canonical"


def test_a_bad_tag_shape_and_a_non_string_content_are_bad_event(
        appendix: dict[str, dict[str, object]]) -> None:
    """Both are signed bytes a caller can hand over once the id is recomputed."""
    set_schnorr_verifier(_accept)
    tagged = copy.deepcopy(appendix["A"])
    tagged["tags"] = [["d", 1]]
    tagged["id"] = event_id(tagged)
    with pytest.raises(RulesError) as ei:
        check_event(tagged)
    assert ei.value.code == "bad_event"
    numbered = copy.deepcopy(appendix["A"])
    numbered["content"] = 1
    numbered["id"] = event_id(numbered)
    with pytest.raises(RulesError) as ei2:
        check_event(numbered)
    assert ei2.value.code == "bad_event"
