"""docs/RESULT_FORMAT.md against the verifier: its example, its sample program and its tables."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from trainer import ocd_verify as v

ROOT = Path(__file__).resolve().parents[2]
DOC = (ROOT / "docs" / "RESULT_FORMAT.md").read_text(encoding="utf-8")
VECTORS = json.loads((ROOT / "trainer/tests/fixtures/pass_vectors.json").read_text(encoding="utf-8"))


def _block(language: str) -> str:
    found = re.findall(r"```%s\n(.*?)```" % language, DOC, re.S)
    assert len(found) == 1, "the page has one %s block" % language
    return found[0]


def _section(start: str, end: str) -> str:
    return DOC[DOC.index(start):DOC.index(end)]


def test_the_example_is_the_first_vector_and_verifies():
    event = next(r["event"] for r in VECTORS["results_1701"] if r["name"] == "D solo")
    assert v.canonical_json(json.loads(_block("json"))) == event["content"]
    assert v.verify_result(event).replayed is not None


def test_the_sample_program_runs(monkeypatch, capsys):
    monkeypatch.chdir(ROOT)
    exec(compile(_block("python"), "RESULT_FORMAT.md", "exec"), {})
    assert capsys.readouterr().out == "r-20260912-0001 won by seat 0 in [9] darts\n"


def test_the_content_table_names_every_key():
    table = _section("| key | meaning |", "There is no score in the record.")
    named = {key for row in re.findall(r"^\| (`.*?) \|", table, re.M) for key in re.findall(r"`(\w+)`", row)}
    assert named == v._RESULT_KEYS | {"tu"}


def test_every_refusal_the_vectors_expect_is_on_the_page():
    codes = {row["expect"].get("code") if isinstance(row["expect"], dict) else row["expect"]
             for row in VECTORS["results_1701"]}
    codes = {c for c in codes if c and c != "ok"}
    assert len(codes) > 10
    checks = _section("## 5. Checking a result", "## 6. Corrections")
    assert {c for c in codes if "`%s`" % c not in checks} == set()


def _solo() -> dict:
    return json.loads(json.dumps(next(r["event"] for r in VECTORS["results_1701"] if r["name"] == "D solo")))


def _sealed(event: dict, body: dict, change_pass=None) -> dict:
    """The event with a new body and right ids. The signatures are not made: the test turns that check off."""
    if change_pass is not None:
        change_pass(body["passes"][0])
    body["passes"][0]["id"] = v.event_id(body["passes"][0])
    if body["pl"][0]["pass"] == event["tags"][4][1]:
        body["pl"][0]["pass"] = event["tags"][4][1] = body["passes"][0]["id"]
    event["content"] = v.canonical_json(body)
    event["id"] = v.event_id(event)
    return event


# One change per row of the table in chapter 5, in the table's order: the code, and what breaks it.
# A change gets the event, its body and its pass.
_BREAKS = [
    ("bad_tags", lambda e, b, p: e["tags"].append(["x", "1"])),
    ("bad_tags", lambda e, b, p: b.update(gid="another")),
    ("bad_event", lambda e, b, p: b.update(more=1)),
    ("bad_mp", lambda e, b, p: b.update(rules="ocd-rules-0")),
    ("wrong_rig", lambda e, b, p: b.update(rig="board-b")),
    ("bad_event", lambda e, b, p: b["pl"][0].update(more=1)),
    ("wrong_kind", lambda e, b, p: p.update(kind=1)),
    ("rig_key_as_player", lambda e, b, p: p.update(pubkey=e["pubkey"])),
    ("bad_tags", lambda e, b, p: p["tags"].append(["x", "1"])),
    ("no_consent", lambda e, b, p: p.update(content="ocd-consent:v1:" + "0" * 64)),
    ("wrong_venue", lambda e, b, p: p["tags"][2].__setitem__(1, "board-c")),
    ("bad_expiry", lambda e, b, p: p["tags"][3].__setitem__(1, str(p["created_at"] + 86_701))),
    ("bad_event", lambda e, b, p: b["pl"][0].update({"pass": "0" * 64})),
    ("npub_mismatch", lambda e, b, p: b["pl"][0].update(name="p_ann")),
    ("name_reserved", lambda e, b, p: (p["tags"][6].__setitem__(1, " P_ann"), b["pl"][0].update(name=" P_ann"))),
    ("bad_tags", lambda e, b, p: e["tags"][3].__setitem__(1, "0" * 64)),
    ("bad_event", lambda e, b, p: b.update(win=1)),
    ("bad_legs", lambda e, b, p: b.update(cor=1)),
    ("bad_mp", lambda e, b, p: b.update(mp={"start": 501})),
    ("outside_window", lambda e, b, p: b.update(played_ts=p["created_at"] - 301, dur=b["ended_ts"] - p["created_at"] + 301)),
    ("replay_mismatch", lambda e, b, p: b.update(win=None)),
]


@pytest.fixture
def unsigned():
    v.set_schnorr_verifier(lambda *_a: True)
    yield
    v.set_schnorr_verifier(None)


def _code_of(*changes) -> str | None:
    event = _solo()
    body = json.loads(event["content"])
    for change in changes:
        change(event, body, body["passes"][0])
    try:
        v.verify_result(_sealed(event, body), rig_id="board-a")
    except v.RulesError as refused:
        return refused.code
    return None


def test_the_checks_run_in_the_order_of_the_table(unsigned):
    assert _code_of() is None
    assert [_code_of(change) for _code, change in _BREAKS] == [code for code, _change in _BREAKS]
    for at, (code, first) in enumerate(_BREAKS):
        for _later, second in _BREAKS[at + 1:]:
            # the later change goes in first, so the earlier one is not undone by it
            assert _code_of(second, first) == code, (code, _later)
    table = _section("| what has to be true |", "Two clocks may differ")
    listed = [set(re.findall(r"`(\w+)`", row.split("|")[2])) for row in table.splitlines()[2:] if row.strip()]
    at = 0
    for code, _change in _BREAKS:
        at = next(i for i in range(at, len(listed)) if code in listed[i]) + 1


def test_the_page_says_the_numbers_the_verifier_uses():
    assert "86,700 seconds" in DOC and v._MAX_GUEST_S == 86_700
    assert "400 days" in DOC and v._RESIDENT_MAX_S == 400 * 86_400
    assert "within 14 days" in DOC and v.DELEGATION_GRACE_S == 14 * 86_400
    assert "up to 300 seconds" in DOC and v._CLOCK_SKEW_S == 300
    assert "within 24 hours" in DOC and v._AMEND_WINDOW_S == 86_400
    assert "2^53 - 1" in DOC and v._CANON_INT == 2 ** 53 - 1
    assert "32 levels" in DOC and v._MAX_NESTING == 32


def test_a_correction_may_change_exactly_what_the_page_says():
    may = _section("It may change", "everything else stays the same")
    assert set(re.findall(r"`(\w+)`", may)) == v._RESULT_KEYS - set(v._FROZEN_RESULT)


@pytest.mark.parametrize("mode, seats, required, optional", [
    ("x01", 1, {"start": 501, "double_out": True}, {"double_in": True}),
    ("x01", 2, {"start": 501, "double_out": True, "catch_up": False}, {"double_in": True}),
    ("match501", 2, {"start": 501, "double_out": True, "legs_to_win": 3}, {"double_in": True}),
    ("cricket", 2, {"variant": "score", "targets_mode": "standard"},
     {"targets": [20, 19, 18, 17, 16, 15, "Bull"]}),
])
def test_the_settings_table_is_what_the_verifier_takes(mode, seats, required, optional):
    table = _section("| mode | required | optional |", "- With more than one seat")
    rows = [line for line in table.splitlines() if line.startswith("| `%s`" % mode)]
    line = rows[0] if len(rows) == 1 or seats == 1 else rows[1]
    cells = [set(re.findall(r"`(\w+)`", cell)) for cell in line.strip("|").split("|")]
    assert cells[1] == set(required) and cells[2] == set(optional)
    v.check_mp(mode, required, seats)
    v.check_mp(mode, {**required, **optional}, seats)
    for key in required:
        with pytest.raises(v.RulesError) as refused:
            v.check_mp(mode, {k: val for k, val in required.items() if k != key}, seats)
        assert refused.value.code == "bad_mp"
