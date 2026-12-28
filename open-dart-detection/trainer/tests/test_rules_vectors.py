"""Golden ocd-rules-1 replays. A frozen vector is append-only: edit nothing, bump the rules id."""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path

import pytest

import trainer.ocd_verify as _verify_mod
from trainer.games.base import Throw
from trainer.games.cricket import TARGETS
from trainer.games.registry import NON_REPLAYABLE_MODES, is_replayable
from trainer.ocd_verify import (
    PINNED_MODES,
    RULES_ID,
    Replayed,
    RulesError,
    check_mp,
    count_corrected,
    parse_legs,
    replay_legs,
    set_schnorr_verifier,
    token_throw,
)


@pytest.fixture(autouse=True)
def _no_schnorr_hook():
    set_schnorr_verifier(None)
    yield
    set_schnorr_verifier(None)


@pytest.fixture(autouse=True, scope="module")
def _schnorr_hook_stays_clear():
    yield
    assert _verify_mod._schnorr_verifier is None

FIXTURE = Path(__file__).parent / "fixtures" / "rules_vectors.json"
_FIELDS = ("over", "win", "darts", "legs", "remaining", "points", "closed", "metric", "cor", "after_end")
_ALWAYS = ("over", "win", "darts", "metric", "cor", "after_end")
_OPTIONAL = ("legs", "remaining", "points", "closed")
# These two stay open until step 4b. A tied race is already over on the second checkout.
_PULL_ENDS = frozenset({
    "x01-2p-catch-up-answer-does-not-finish",
    "x01-2p-catch-up-answer-cannot-tie",
})

# sha256 of json.dumps(vector, sort_keys=True, separators=(",", ":"), ensure_ascii=False).
# Adding a vector means adding its digest here, in the same change. Never edit one.
FROZEN = {
    "x01-solo-501do-nine-darter": "e0debac83ceb47e4caa9e07865b372b0f8bd3152c2e9a7cc211419f1cac644cf",
    "x01-solo-301-straight-out": "23219640586084d33ef073b1e3212bb950e075979309144c149dcc3ce31f6d91",
    "x01-solo-101-bust-bull-and-miss": "82a17967c847fd69f393f2eac0fcd2043bbd32d9aa4aa4d6b5062f47f5393df8",
    "x01-solo-501do-corrected-finish": "f2780a0184d13ee52969f7b729384188ebc9d83a2b681e42fa2db4801d7c9aba",
    "x01-2p-catch-up-false-seat-0": "163d86f471b1046a8e3d960d7545c90fd590ba46f8bc17d7660d65506f3b8fe9",
    "x01-2p-catch-up-false-seat-1-starts": "cdc135c3aac40a5a32656c6097237b9e509110315d259d64e8f4cb1310195a1c",
    "x01-2p-catch-up-answer-does-not-finish": "b38204d2cd00c8edfe25f073e2c5e5cddd31cfa0c987f536e7ddb84d1bd45601",
    "x01-2p-catch-up-answer-cannot-tie": "1e870dc6563279859cafc5d12268caf9edf863ed3eb96246b8f3b4be924af35d",
    "x01-2p-catch-up-tie-seat-0-starts": "41b5fa0cf427e98453c4ec66f601551cf1c56cfa4fd96047d2c07380bf985466",
    "x01-2p-catch-up-tie-seat-1-starts": "04bf51e101fb0b103a6c73a0171729a9d650f12025e7ce62f7013531ba5b2d37",
    "x01-3p-catch-up-tie-two-finish": "5ea9f9a3022639dd7369ad984e21ec88f63290a767923f39a691272594200055",
    "x01-3p-catch-up-false": "8cdb04a270bd9ce727410513818ca5d9c9bb8cc92546b8b15685f5fc447c9426",
    "x01-2p-per-seat-start": "1634d3f90d50954fe557358f6f35b642de21a4f1c4847db135716f9afe77cdae",
    "x01-2p-per-seat-double-out": "79fbfe4027f9f853021c1eda6717d035dcca156700a1a7ccb508e3331b118942",
    "match501-first-to-1": "d5e9809aa5e159a95c42894734bfd0a8a40d0b0571119f06843687c03b8d15a8",
    "match501-2-0-spec-h": "7589e98e848c8a062f6a634e5965f440878300f9f5d095de74095c3aef407216",
    "match501-2-1-alternating-decider": "5e7a43773a55bc4f3958f6600e99d19d495b7020b546ce38376c5f0fe48f5646",
    "match501-2-1-non-alternating-decider": "58c20a98adee0d2e99c107fd7f59e2ddfd6b2b70c8ec9d165d3db6ad22322ba3",
    "match501-3-2-non-alternating-decider": "157e3dbd8f90813ff1409653b04870047c4f14dec3df6531bf37ce7b99e67c1b",
    "match501-bust-inside-leg": "e414a7674e35c8775e7d59d23c050f9f6bd302376323aadb0b043390f14b372e",
    "cricket-score-close-while-ahead": "8a2770540edf50342dfbc215de30d18ca8b88366808563a11a82fb8025c7c480",
    "cricket-score-close-behind-then-ahead": "391bd15ca74e2854c44a4e6e4bba340bda2895fbf59031be53c4ed73b8cc3c57",
    "cricket-noscore-2p": "1ea31730b8eb6a6872b3fc731c21a40912e9d2421cfb590e04e03a12ba878472",
    "cricket-cutthroat-2p": "5a90b45faf33c32b9ea81c173faf7f21e06096067c1709ebc87f08e28e831265",
    "cricket-cutthroat-3p": "e006caab4e8190a84adc9ebfb528ee6f61232db98d235953660f93f70ba5c9e3",
    "cricket-random-pinned": "20e1cc497b55d7e31bd9cefebba8c84ba26940f675746569407278faf9fa64a5",
    "cricket-hidden-pinned": "d5beef6a11dbcc7e4d46f24f1b91fd10afefc21cf62c5e9bf16828476acae702",
    "cricket-score-4p": "a62cdad343b309bda0ad1d9ee827ab42912f9bcfc21fb63cc2cbe471d1266008",
    "match501-forged-leg-starter": "c8b52dd70d2bb5fc31612af9cc2c3a73500cbacf401e4c7b0cafedcb0e17984e",
    "x01-forged-visit-seat": "20180d0e6c3c97372ddae4540bf75ba8ada3534ad2e8f8d5fc3fc538aefcb931",
    "match501-forged-decider-starter": "425a5311fa4f4b9b73a460c77c2429eea7200ff7e7a00eabc94ce370e125e0c4",
    "x01-solo-unfinished": "bc4f65c6b19b8e71a98f1de73ccb1d887fd7bf4ea9cbbec81ac96a28d8820b50",
    "cricket-cutthroat-2p-level-close": "797aedc846089f5b309cbdd12823b3779cf2a44831056141c181468d5fa30778",
    "cricket-cutthroat-3p-level-close": "3e4bf5bf299b2d9ccec65160a96ec08b11080d071856eb3efa0c1a2c39a7f879",
    "cricket-score-closes-level-not-zero": "288fe02e3511088d0deba489d1fb591401c96bf49b45573adce41822ef399690",
    "x01-2p-catch-up-answer-wins-on-fewer-darts": "32637cd3dd2814875770505a4664311d7e48b26b51dfcecd1384306917d1c5bc",
    "x01-2p-catch-up-seat-1-starts-answer-wins-on-fewer-darts": "6a3018a786d7562dd325d89543ce94ef3f85981d113bd181f2a3658871f6d6ea",
    "x01-solo-101-double-in": "c3c82c44555199d5008a111e664b11540d29c4106af41da943939af28804311b",
    "x01-solo-501-double-in-double-out": "81b6fcb206dec9028533a14178a2d691f6db5d491f9ee85ff537d346ef83e59f",
    "x01-2p-double-in-catch-up-false": "e416031ed4ce9b1f60177cce93c60eb8a5094766ce61846c4bf470de22c81cfc",
    "match501-double-in-first-to-1": "53730fb34848b239cefc16b9edf8e7186f8877114fbcee16fa736a63651c3122",
}


def _load() -> tuple[dict, list[dict]]:
    raw = json.loads(FIXTURE.read_text())
    vectors = raw["vectors"]
    assert isinstance(vectors, list)
    return raw, vectors


def _digest(vector: dict) -> str:
    blob = json.dumps(vector, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _vectors() -> list[dict]:
    _, vectors = _load()
    return vectors


VECTORS = _vectors()


def _outcome(vector: dict, *, final_pull: bool) -> tuple[str, str | Replayed]:
    try:
        got = replay_legs(vector["mode"], vector["mp"], vector["seats"], vector["legs"],
                          final_pull=final_pull)
    except RulesError as e:
        return ("err", e.code)
    return ("ok", got)


def _assert_expect(got: Replayed, exp: dict) -> None:
    assert set(exp) <= set(_FIELDS)
    for key in _ALWAYS:
        assert key in exp
    for key, want in exp.items():
        assert getattr(got, key) == want
    for key in _OPTIONAL:
        if key not in exp:
            assert getattr(got, key) is None
    assert type(got.over) is bool
    assert got.win is None or type(got.win) is int
    assert all(type(n) is int for n in got.darts)
    assert all(m is None or type(m) is float for m in got.metric)
    assert type(got.cor) is int and type(got.after_end) is int


def test_fixture_is_append_only_rules() -> None:
    raw, vectors = _load()
    assert raw["format"] == 1
    assert isinstance(raw["about"], str) and "append-only" in raw["about"]
    ids = [v["id"] for v in vectors]
    assert len(ids) == len(set(ids))
    assert ids
    for vector in vectors:
        assert re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", vector["id"])
        assert vector["rules"] == RULES_ID
        assert vector["mode"] in PINNED_MODES
    file_ids = set(ids)
    for frozen_id in FROZEN:
        assert frozen_id in file_ids, (
            "frozen vector %s is missing from rules_vectors.json; a frozen vector may never be removed"
            % frozen_id)
    for vector in vectors:
        digest = _digest(vector)
        frozen = FROZEN.get(vector["id"])
        assert frozen is not None, (
            "vector %s has no frozen digest; add its sha256 to FROZEN so the addition is deliberate "
            "and visible in review" % vector["id"])
        assert digest == frozen, (
            "frozen vector %s was edited; a frozen vector may never be edited — a rules change bumps "
            "the rules id instead" % vector["id"])


@pytest.mark.parametrize("vector", VECTORS, ids=[v["id"] for v in VECTORS])
def test_vector_replays_to_its_expect(vector: dict) -> None:
    exp = vector["expect"]
    if "error" in exp:
        assert set(exp) == {"error"}
        with pytest.raises(RulesError) as ei:
            replay_legs(vector["mode"], vector["mp"], vector["seats"], vector["legs"])
        assert ei.value.code == exp["error"]
        return
    got = replay_legs(vector["mode"], vector["mp"], vector["seats"], vector["legs"])
    _assert_expect(got, exp)


def test_spec_examples_are_the_signed_legs() -> None:
    by_id = {v["id"]: v for v in VECTORS}
    solo = by_id["x01-solo-501do-nine-darter"]
    assert solo["legs"] == [{"s": 0, "t": "0:T20,T20,T20|0:T20,T20,T20|0:T20,T19,D12"}]
    assert solo["expect"]["win"] == 0
    match = by_id["match501-2-0-spec-h"]
    assert match["mp"] == {"start": 501, "double_out": True, "legs_to_win": 2}
    assert match["legs"][1]["t"].endswith("0:T20,T19,D12")
    assert match["expect"]["win"] == 0 and match["expect"]["legs"] == [2, 0]
    race = by_id["x01-2p-catch-up-false-seat-0"]
    assert "1:0,0,0" in race["legs"][0]["t"]
    assert race["mp"]["catch_up"] is False and race["expect"]["win"] == 0


def test_final_pull_ends_only_the_open_catch_up_races() -> None:
    differs: set[str] = set()
    for vector in VECTORS:
        off = _outcome(vector, final_pull=False)
        on = _outcome(vector, final_pull=True)
        if off != on:
            differs.add(vector["id"])
            assert off == ("err", "replay_mismatch")
            assert on[0] == "ok"
        else:
            assert vector["id"] not in _PULL_ENDS
    assert differs == _PULL_ENDS


def test_replay_is_deterministic() -> None:
    pinned = [v for v in VECTORS
              if v["mode"] == "cricket" and v["mp"].get("targets_mode") in ("random", "hidden")
              and "error" not in v["expect"]]
    assert {v["mp"]["targets_mode"] for v in pinned} == {"random", "hidden"}
    assert all("targets" in v["mp"] and len(v["mp"]["targets"]) == 7 for v in pinned)
    first = [_outcome(v, final_pull=True) for v in VECTORS]
    second = [_outcome(v, final_pull=True) for v in VECTORS]
    assert first == second


def test_tie_is_a_draw_while_the_board_names_seat_0() -> None:
    """Equal checkouts are a draw. The board's standings stay on seat 0."""
    from trainer.game_resume import _rebuild_game

    vector = next(v for v in VECTORS if v["id"] == "x01-2p-catch-up-tie-seat-1-starts")
    got = replay_legs(vector["mode"], vector["mp"], vector["seats"], vector["legs"])
    assert got.win is None and got.darts == [9, 9] and got.metric == [9.0, 9.0]
    cfg = dict(vector["mp"])
    cfg["players"] = ["0", "1"]
    cfg["leg_starter"] = vector["legs"][0]["s"]
    game = _rebuild_game("x01", cfg)
    first = True
    for visit in vector["legs"][0]["t"].split("|"):
        if not first:
            game.new_visit()
        first = False
        _seat, _, toks = visit.partition(":")
        for tok in toks.split(","):
            game.apply_throw(token_throw(tok))
    assert game.is_over is True
    assert game.state()["winner"] == "0"


@pytest.mark.parametrize("tok,throw", [
    ("S1", Throw("S1", 1, "single")),
    ("S20", Throw("S20", 20, "single")),
    ("D1", Throw("D1", 1, "double")),
    ("D20", Throw("D20", 20, "double")),
    ("T1", Throw("T1", 1, "triple")),
    ("T20", Throw("T20", 20, "triple")),
    ("T19!", Throw("T19", 19, "triple")),
    ("25", Throw("25", None, "25")),
    ("25!", Throw("25", None, "25")),
    ("50", Throw("BULL", None, "bull")),
    ("50!", Throw("BULL", None, "bull")),
    ("0", Throw("MISS", None, "miss")),
    ("0!", Throw("MISS", None, "miss")),
])
def test_token_throw(tok: str, throw: Throw) -> None:
    assert token_throw(tok) == throw


def test_token_throw_rejects_a_non_token() -> None:
    with pytest.raises(RulesError) as ei:
        token_throw("T25")
    assert ei.value.code == "bad_legs"


def test_count_corrected_counts_bang_tokens() -> None:
    assert count_corrected([{"s": 0, "t": "0:T20!,T20,D12!|0:25!"}]) == 3
    assert count_corrected([{"s": 0, "t": "0:T20,T20,T20"}]) == 0
    corrected = next(v for v in VECTORS if v["id"] == "x01-solo-501do-corrected-finish")
    assert count_corrected(corrected["legs"]) == 1
    assert corrected["expect"]["cor"] == 1


@pytest.mark.parametrize("t", [
    "0:T25", "0:D25", "0:S0", "0:00", "0:+5", "0:T20, T20",
    "0:", "0:T20|", "0:T20,T20,T20,T20", "2:T20",
])
def test_bad_visit_grammar(t: str) -> None:
    with pytest.raises(RulesError) as ei:
        parse_legs([{"s": 0, "t": t}], 2)
    assert ei.value.code == "bad_legs"


@pytest.mark.parametrize("leg,seats", [
    ({"s": 2, "t": "0:T20"}, 2),
    ({"s": -1, "t": "0:T20"}, 2),
    ({"s": 1, "t": "0:T20"}, 1),
    ({"s": 0, "t": "0:T20", "x": 1}, 1),
    ({"s": "0", "t": "0:T20"}, 1),
])
def test_bad_leg_shape(leg: dict, seats: int) -> None:
    with pytest.raises(RulesError) as ei:
        parse_legs([leg], seats)
    assert ei.value.code == "bad_legs"


def test_empty_legs_are_bad_legs() -> None:
    with pytest.raises(RulesError) as ei:
        replay_legs("x01", {"start": 501, "double_out": True}, 1, [])
    assert ei.value.code == "bad_legs"


@pytest.mark.parametrize("mode,mp,seats", [
    ("x01", {"start": 501, "double_out": True, "player_npubs": ["a"]}, 1),
    ("x01", {"start": 501, "double_out": True}, 2),
    ("x01", {"start": True, "double_out": True}, 1),
    ("x01", {"start": 501, "double_out": 1}, 1),
    ("x01", {"start": 501, "double_out": True, "catch_up": False}, 1),
    ("x01", {"start": [501], "double_out": True}, 1),
    ("x01", {"start": 501, "double_out": True, "catch_up": False, "teams": [[0], [1]]}, 2),
    ("match501", {"start": 501, "double_out": True, "legs_to_win": 2, "teams": [[0], [1]]}, 2),
    ("cricket", {"variant": "score", "targets_mode": "standard", "teams": [[0], [1]]}, 2),
    ("cricket", {"variant": "score", "targets_mode": "random"}, 2),
    ("cricket", {"variant": "score", "targets_mode": "hidden"}, 2),
    ("cricket", {"variant": "score", "targets_mode": "random", "targets": [20, 19, 18, 17, 16, "Bull"]}, 2),
    ("cricket", {"variant": "score", "targets_mode": "random",
                 "targets": [20, 20, 19, 18, 17, 16, "Bull"]}, 2),
    ("cricket", {"variant": "score", "targets_mode": "random",
                 "targets": ["BULL", 20, 19, 18, 17, 16, 15]}, 2),
])
def test_mp_allowlist(mode: str, mp: dict, seats: int) -> None:
    with pytest.raises(RulesError) as ei:
        check_mp(mode, mp, seats)
    assert ei.value.code == "bad_mp"


@pytest.mark.parametrize("mode", ["not-a-mode", "killer", "group_builder", "pin_sniper"])
def test_unpinned_mode_is_bad_mode(mode: str) -> None:
    with pytest.raises(RulesError) as ei:
        replay_legs(mode, {}, 1, [{"s": 0, "t": "0:T20"}])
    assert ei.value.code == "bad_mode"


def test_replayable_modes() -> None:
    assert NON_REPLAYABLE_MODES == frozenset({"group_builder", "pin_sniper"})
    assert is_replayable("group_builder") is False
    assert is_replayable("pin_sniper") is False
    assert is_replayable("bulloff", {"mode": "bulloff_nearest"}) is False
    assert is_replayable("bulloff", {"mode": "bulloff_closest"}) is False
    assert is_replayable("bulloff", {"mode": "bulloff_official"}) is True
    assert is_replayable("bulloff") is True
    assert is_replayable("bulloff", {"mode": "not-zones"}) is False
    assert is_replayable("killer") is True
    for mode in PINNED_MODES:
        assert mode not in NON_REPLAYABLE_MODES
        assert is_replayable(mode) is True
        assert is_replayable(mode, {"mode": "bulloff_nearest"}) is True


def _refuses(code: str, fn: Callable[[], object]) -> None:
    with pytest.raises(RulesError) as ei:
        fn()
    assert ei.value.code == code


def test_mp_and_visit_refusals_are_reached() -> None:
    """Each input is accepted when that one check is gone."""
    solo = {"start": 501, "double_out": True}
    match = {"start": 501, "double_out": True, "legs_to_win": 1}
    standard = {"variant": "score", "targets_mode": "standard"}
    _refuses("bad_mp", lambda: check_mp("x01", [], 1))
    _refuses("bad_mp", lambda: check_mp("x01", {1: 1}, 1))
    _refuses("bad_mp", lambda: check_mp("x01", solo, True))
    _refuses("bad_legs", lambda: parse_legs([{"s": 0, "t": "0:T20"}], True))
    _refuses("bad_legs", lambda: parse_legs([{"s": 0, "t": 1}], 1))
    _refuses("bad_mp", lambda: check_mp("x01", {"catch_up": False}, 2))
    _refuses("bad_mp", lambda: check_mp("match501", match, 1))
    _refuses("bad_mp", lambda: check_mp("match501", {"start": 501, "double_out": True}, 2))
    _refuses("bad_mp", lambda: check_mp("match501", {**match, "legs_to_win": 0}, 2))
    _refuses("bad_mp", lambda: check_mp("cricket", standard, 5))
    _refuses("bad_mp", lambda: check_mp("cricket", {"variant": "nope", "targets_mode": "standard"}, 2))
    pinned = {"variant": "score", "targets_mode": "nope", "targets": list(TARGETS)}
    _refuses("bad_mp", lambda: check_mp("cricket", pinned, 2))
    wrong = {"variant": "score", "targets_mode": "standard", "targets": [1]}
    _refuses("bad_mp", lambda: check_mp("cricket", wrong, 2))
    short = {"start": [501], "double_out": True, "catch_up": False}
    _refuses("bad_mp", lambda: check_mp("x01", short, 2))
    outs = {"start": 501, "double_out": [True], "catch_up": False}
    _refuses("bad_mp", lambda: check_mp("x01", outs, 2))
    # "01" is not a seat token. int("01") is 1, which would be in range.
    _refuses("bad_legs", lambda: parse_legs([{"s": 0, "t": "01:T20"}], 2))
