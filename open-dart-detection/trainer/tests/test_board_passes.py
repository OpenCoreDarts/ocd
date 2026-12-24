"""Consent on the board, resident passes, Answer QR ``c``, digits v2.

The board's answers are the verifier's. ``check`` without ``rig_pk`` stays the released
board (empty content only). A route never calls ``check_board_resident``.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from trainer import board_residents, guest_pass as gp, identity, rig_key
from trainer.guest import GuestStore
from trainer.ocd_verify import PassView, RulesError, check_digits_v2, check_pass, rebuild_answer
from trainer.server import create_app

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

FIXTURE = Path(__file__).parent / "fixtures" / "pass_vectors.json"
RIG = "seat-n1"
NOW = 1_700_000_000
_LIFE = 365 * 86400
_MONTH = 30 * 86400


def _doc() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _board_rows() -> list[dict]:
    return [r for r in _doc()["consent_passes"] if r.get("path") in ("lan", "board_resident")]


ROWS = _board_rows()


def _parent(seed: str) -> identity.Identity:
    return identity.Identity(hashlib.sha256(seed.encode()).digest())


def _event(row: dict) -> dict:
    """The event the row checks. An answer row is rebuilt first, same as the verifier tests."""
    if "answer" not in row:
        return row["event"]
    via_board = gp.rebuild(row["challenge"], row["answer"])
    via_verifier = rebuild_answer(row["challenge"], row["answer"])
    assert via_board == via_verifier, row["name"]
    return via_board


def _verifier(row: dict, evt: dict) -> str | PassView:
    try:
        return check_pass(
            evt, path=row["path"], rig_pk=row["rig_pk"], rig_id=row["rig_id"],
            now=row.get("now"), guest_pk=row.get("guest_pk"), nonce=row.get("nonce"),
            allow_permanent=row.get("allow_permanent") is True,
        )
    except RulesError as e:
        return e.code


def _board(row: dict, evt: dict) -> str | gp.Pass:
    try:
        if row["path"] == "board_resident":
            return gp.check_board_resident(evt, rig_pk=row["rig_pk"], rig_id=row["rig_id"])
        return gp.check(
            evt, rig_id=row["rig_id"], guest_pk_hex=row["guest_pk"], nonce_hex=row["nonce"],
            now=row["now"], allow_permanent=row.get("allow_permanent") is True, rig_pk=row["rig_pk"],
        )
    except gp.PassError as e:
        return e.code


def _code(row: dict) -> str:
    got = _board(row, _event(row))
    return got if isinstance(got, str) else "ok"


def _app(tmp_path):
    return TestClient(create_app(str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1"))


def _sign(parent: identity.Identity, ch, *, content: str, now: int, name: str = "Ada",
          permanent: bool = False) -> dict:
    exp = None if permanent else now + 3 * 3600
    evt = {
        "kind": gp.KIND_PASS, "created_at": now - 5, "content": content,
        "tags": gp.build_tags(ch.grant_id, ch.guest_pk, ch.rig_id, exp, name, ch.nonce),
    }
    return identity.sign_event(parent, evt)


def test_both_board_paths_are_in_the_fixture():
    paths = {r["path"] for r in ROWS}
    assert "lan" in paths and "board_resident" in paths
    assert len(ROWS) >= 8


@pytest.mark.parametrize("row", ROWS, ids=[r["name"] for r in ROWS])
def test_guest_pass_agrees_with_the_verifier(row):
    evt = _event(row)
    board = _board(row, evt)
    verifier = _verifier(row, evt)
    if isinstance(board, str):
        assert board == verifier == row["expect"], row["name"]
        return
    assert isinstance(verifier, PassView), row["name"]
    assert row["expect"] == "ok", row["name"]
    assert board.consent is (verifier.consent is not None)
    assert board.rig_pk == verifier.consent
    assert board.grant_id == verifier.grant_id and board.name == verifier.name
    assert board.guest_pk == verifier.guest and board.exp == verifier.expires_at
    assert board.created_at == verifier.created_at
    assert board.parent_npub.startswith("npub1")


def test_the_named_d5_rows_have_their_codes():
    by = {r["name"]: r for r in ROWS}
    expect = {
        "A lan": "ok",
        "lan empty signed by K": "rig_key_as_player",
        "pubkey is K": "rig_key_as_player",
        "wrong K": "wrong_rig_key",
        "consent trailing extra": "bad_event",
        "answer QR with c": "ok",
        "answer QR without c": "bad_event",
        "C board resident": "ok",
        "C lan": "wrong_guest",
    }
    for name, code in expect.items():
        assert by[name]["expect"] == code
        assert _code(by[name]) == code, name
    accepted = _board(by["A lan"], _event(by["A lan"]))
    assert isinstance(accepted, gp.Pass)
    assert accepted.consent is True and accepted.rig_pk == by["A lan"]["rig_pk"]
    with_c = _board(by["answer QR with c"], _event(by["answer QR with c"]))
    assert isinstance(with_c, gp.Pass) and with_c.consent is True and with_c.rig_pk == by["A lan"]["rig_pk"]
    resident = _board(by["C board resident"], _event(by["C board resident"]))
    assert isinstance(resident, gp.Pass) and resident.consent is True
    assert resident.rig_pk == by["C board resident"]["rig_pk"]


def test_an_empty_pass_stays_play_only_with_and_without_the_key():
    """App 1.18–1.19: content "" is accepted, and it is not consent."""
    row = next(v for v in _doc()["passes"] if v["expect"] == "ok" and not v.get("household") and v["event"]["content"] == "")
    evt = row["event"]
    rig_pk = "cd" * 32
    assert evt["pubkey"] != rig_pk
    bare = gp.check(evt, rig_id=row["rig_id"], guest_pk_hex=row["guest_pk"], nonce_hex=row["nonce"], now=row["now"])
    known = gp.check(
        evt, rig_id=row["rig_id"], guest_pk_hex=row["guest_pk"], nonce_hex=row["nonce"],
        now=row["now"], rig_pk=rig_pk,
    )
    assert bare.consent is False and bare.rig_pk is None
    assert known.consent is False and known.rig_pk is None
    assert (bare.grant_id, bare.parent_npub, bare.exp, bare.name) == (
        known.grant_id, known.parent_npub, known.exp, known.name)


def test_rebuild_sets_consent_only_for_the_integer_one():
    parent = _parent("phone")
    challenge = {
        "grant_id": "c" * 32, "guest_pk": "ab" * 32, "rig_id": RIG, "nonce": "d" * 32,
        "rig_pk": "ef" * 32,
    }
    answer = {
        "pubkey": parent.pubkey_xonly.hex(), "created_at": NOW, "exp": NOW + 3600,
        "name": "Ada", "sig": "ab" * 64,
    }
    plain = gp.rebuild(challenge, answer)
    assert plain["content"] == ""
    assert plain == rebuild_answer(challenge, answer)
    truthy = dict(answer)
    truthy["c"] = True
    assert gp.rebuild(challenge, truthy)["content"] == ""
    truthy["c"] = 1
    consented = gp.rebuild(challenge, truthy)
    assert consented["content"] == "ocd-consent:v1:" + "ef" * 32
    assert consented == rebuild_answer(challenge, truthy)
    no_key = dict(challenge)
    del no_key["rig_pk"]
    assert gp.rebuild(no_key, truthy)["content"] == ""


def test_a_resident_pass_is_stored_renewed_and_refused_on_lan(tmp_path):
    player = _parent("resident-ada")
    identity.save(str(tmp_path), "Ada", player)
    key = rig_key.load_or_create(str(tmp_path))
    assert key is not None
    assert board_residents.ensure(str(tmp_path), RIG, NOW, name_of=lambda _n, _s: "Ada") == [player.npub]
    path = tmp_path / "residents" / (hashlib.sha256(player.npub.encode()).hexdigest() + ".json")
    assert path.is_file()
    assert (path.stat().st_mode & 0o777) == 0o600
    assert not (tmp_path / "household").exists()
    first = path.read_bytes()
    rec = json.loads(first)
    evt = rec["event"]
    assert evt["pubkey"] == player.pubkey_xonly.hex() and evt["pubkey"] != key.pubkey
    tags = {t[0]: t[1] for t in evt["tags"]}
    assert len(evt["tags"]) == 8
    assert tags["guest"] == key.pubkey and tags["venue"] == RIG
    assert evt["content"] == "ocd-consent:v1:" + key.pubkey
    assert int(tags["expiration"]) == evt["created_at"] + _LIFE
    assert rec["name"] == "Ada" and rec["npub"] == player.npub
    passed = gp.check_board_resident(evt, rig_pk=key.pubkey, rig_id=RIG)
    assert passed.consent is True and passed.rig_pk == key.pubkey and passed.name == "Ada"
    view = check_pass(evt, path="board_resident", rig_pk=key.pubkey, rig_id=RIG)
    assert view.consent == key.pubkey and view.signer == evt["pubkey"]
    with pytest.raises(gp.PassError) as refused:
        gp.check(
            evt, rig_id=RIG, guest_pk_hex=key.pubkey, nonce_hex=tags["nonce"],
            now=NOW, rig_pk=key.pubkey,
        )
    assert refused.value.code == "wrong_guest"
    # 30 days left, exactly, is not yet a renewal. One second under is.
    exp = int(tags["expiration"])
    assert board_residents.ensure(str(tmp_path), RIG, exp - _MONTH, name_of=lambda _n, _s: "Ada") == [player.npub]
    assert path.read_bytes() == first
    assert board_residents.ensure(str(tmp_path), RIG, exp - _MONTH + 1, name_of=lambda _n, _s: "Ada") == [player.npub]
    renewed = json.loads(path.read_text(encoding="utf-8"))
    assert renewed["event"]["id"] != evt["id"]
    assert renewed["earlier"][0]["id"] == evt["id"]
    assert renewed["event"]["pubkey"] != key.pubkey
    again = gp.check_board_resident(renewed["event"], rig_pk=key.pubkey, rig_id=RIG)
    assert again.consent is True and again.exp == renewed["event"]["created_at"] + _LIFE
    # The .nsec leaving identities/ does not rewrite or remove the file.
    held = path.read_bytes()
    nsec = next((tmp_path / "identities").glob("*.nsec"))
    retired = tmp_path / "identities" / "retired"
    retired.mkdir()
    nsec.rename(retired / nsec.name)
    assert board_residents.ensure(str(tmp_path), RIG, exp - _MONTH + 1, name_of=lambda _n, _s: "Ada") == []
    assert path.read_bytes() == held


def test_no_resident_pass_without_a_player_key_or_from_the_board_key(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert rig_key.load_or_create(str(empty)) is not None
    assert board_residents.ensure(str(empty), RIG, NOW) == []
    assert not (empty / "residents").exists()
    board = tmp_path / "self"
    board.mkdir()
    assert rig_key.load_or_create(str(board)) is not None
    same = identity.from_nsec((board / ".rig-key").read_text(encoding="utf-8"))
    identity.save(str(board), "Self", same)
    assert board_residents.ensure(str(board), RIG, NOW) == []
    assert not (board / "residents").exists()


def test_confirm_persists_consent_and_end_keeps_it(tmp_path):
    store = GuestStore(str(tmp_path), RIG)
    guest = _parent("guest-player")
    home = _parent("home-player")
    ch = store.open_challenge(float(NOW))
    assert ch.rig_pk and (tmp_path / ".rig-key").is_file()
    store.offer(ch.nonce, _sign(guest, ch, content="", now=NOW), float(NOW))
    store.confirm(ch.nonce, "Ada", float(NOW))
    guest_path = tmp_path / "guests" / ("%s.json" % ch.grant_id)
    rec = json.loads(guest_path.read_text(encoding="utf-8"))
    assert rec["consent"] is False and rec["rig_pk"] is None
    store.end(ch.grant_id, float(NOW) + 1)
    kept = json.loads(guest_path.read_text(encoding="utf-8"))
    assert kept["consent"] is False and kept["rig_pk"] is None and kept["ended_ts"] == float(NOW) + 1
    ch2 = store.open_challenge(float(NOW) + 10, household=True)
    pk = ch2.rig_pk
    assert isinstance(pk, str) and pk != ""
    store.offer(
        ch2.nonce,
        _sign(home, ch2, content="ocd-consent:v1:" + pk, now=NOW + 10, name="Bea", permanent=True),
        float(NOW) + 10,
    )
    store.confirm_household(ch2.nonce, guest.npub, "Bea", float(NOW) + 10)
    home_rec = json.loads((tmp_path / "household" / ("%s.json" % ch2.grant_id)).read_text(encoding="utf-8"))
    assert home_rec["consent"] is True and home_rec["rig_pk"] == pk


def test_the_key_is_created_on_hello_and_not_at_startup(tmp_path, capsys):
    client = _app(tmp_path)
    assert not (tmp_path / ".rig-key").exists()
    capsys.readouterr()
    hello = client.get("/api/control/v1/hello")
    assert hello.status_code == 200
    key = rig_key.load(str(tmp_path))
    assert key is not None and hello.json()["rig_pk"] == key.pubkey
    assert "k" not in hello.json()
    logged = capsys.readouterr()
    secret = (tmp_path / ".rig-key").read_text(encoding="utf-8")
    assert secret not in logged.out and secret not in logged.err and key.pubkey not in logged.out
    status = client.get("/status")
    assert status.status_code == 200
    assert key.pubkey not in status.text and "nsec" not in status.text
    opened = client.post("/guest/open")
    assert opened.status_code == 200, opened.text
    body = opened.json()
    assert ("k=" + key.pubkey) in body["routes"]["code_url"]
    challenge = client.get("/api/guest/v1/challenge/%s" % body["nonce"]).json()
    assert challenge["rig_pk"] == key.pubkey
    v1 = gp.check_digits(challenge["guest_pk"], challenge["nonce"], challenge["rig_id"], challenge["grant_id"])
    v2 = check_digits_v2(challenge["guest_pk"], challenge["nonce"], challenge["rig_id"], challenge["grant_id"], key.pubkey)
    assert body["digits"] == v2 and body["digits_v1"] == v1 and body["digits_v2"] == v2
    assert challenge["digits"] == v2 and challenge["digits_v1"] == v1
    page = client.get("/g/%s" % body["nonce"])
    assert page.status_code == 200
    assert v2 in page.text and "nsec" not in page.text


def test_a_board_without_crypto_advertises_nothing_new(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(identity, "AVAILABLE", False)
    client = _app(tmp_path)
    capsys.readouterr()
    hello = client.get("/api/control/v1/hello")
    hello2 = client.get("/api/control/v1/hello")
    assert hello.status_code == 200 and "rig_pk" not in hello.json() and "k" not in hello.json()
    assert "rig_pk" not in hello2.json()
    opened = client.post("/guest/open")
    assert opened.status_code == 200, opened.text
    body = opened.json()
    assert "k=" not in body["routes"]["code_url"]
    assert "digits_v1" not in body and "digits_v2" not in body and "rig_pk" not in body
    challenge = client.get("/api/guest/v1/challenge/%s" % body["nonce"]).json()
    v1 = gp.check_digits(challenge["guest_pk"], challenge["nonce"], challenge["rig_id"], challenge["grant_id"])
    assert body["digits"] == v1 and challenge["digits"] == v1
    assert "rig_pk" not in challenge and "digits_v1" not in challenge
    assert not (tmp_path / ".rig-key").exists()
    logged = capsys.readouterr()
    assert logged.out == "" and logged.err == ""


def test_check_board_resident_is_not_mounted():
    routes = Path(__file__).resolve().parents[1] / "routes"
    found = [p.name for p in routes.glob("*.py") if "check_board_resident" in p.read_text(encoding="utf-8")]
    assert found == []


def test_the_shown_name_wins_over_the_roster_and_the_file_stem():
    npub = "npub1shown"

    class Shown:
        def display_of(self, got: str) -> str:
            assert got == npub
            return "  Shown  "

    class Roster:
        def recent(self, n: int) -> list[dict[str, object]]:
            assert n == 10_000
            return [{"npub": npub, "name": "  Roster  ", "guest": False}]

    shown = board_residents.names_from(type("Ctx", (), {"bindings": Shown(), "roster": Roster()})())
    assert shown(npub, "file-stem") == "Shown"
    blank = board_residents.names_from(type("Ctx", (), {
        "bindings": type("Blank", (), {"display_of": staticmethod(lambda _npub: "  ")})(),
        "roster": Roster(),
    })())
    assert blank(npub, "file-stem") == "Roster"
    stem = board_residents.names_from(type("Ctx", (), {})())
    assert stem(npub, "file-stem") == "file-stem"


def test_ensure_without_a_board_key_writes_nothing(tmp_path):
    identity.save(str(tmp_path), "Ada", _parent("no-board-key"))
    assert board_residents.ensure(str(tmp_path), RIG, NOW) == []
    assert not (tmp_path / "residents").exists()
    assert not (tmp_path / ".rig-key").exists()


def test_a_stored_pass_with_no_expiration_is_renewed(tmp_path):
    player = _parent("no-exp")
    identity.save(str(tmp_path), "Ada", player)
    assert rig_key.load_or_create(str(tmp_path)) is not None
    dest = tmp_path / "residents" / (hashlib.sha256(player.npub.encode()).hexdigest() + ".json")
    dest.parent.mkdir()
    bare = {
        "kind": gp.KIND_PASS, "content": "", "tags": [["name", "Ada"]],
        "pubkey": player.pubkey_xonly.hex(),
    }
    dest.write_text(json.dumps({"npub": player.npub, "name": "Ada", "event": bare}), encoding="utf-8")
    assert board_residents.ensure(str(tmp_path), RIG, NOW, name_of=lambda _n, _s: "Ada") == [player.npub]
    renewed = json.loads(dest.read_text(encoding="utf-8"))
    tags = renewed["event"]["tags"]
    assert any(isinstance(tag, list) and tag[:1] == ["expiration"] for tag in tags)
    assert renewed["earlier"][0] == bare
