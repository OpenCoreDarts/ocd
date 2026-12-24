"""Guest pass rules and check digits.

The pass is a NIP-01 event the visitor's phone signs; the board rebuilds it from its own challenge
plus the few fields the phone sends back, and checks it. Three implementations (board, app, phone
page) must agree on the exact bytes, so the rules are pinned by fixed vectors."""
import json
from pathlib import Path

import pytest

from trainer import guest_pass as gp
from trainer import identity

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

VECTORS = Path(__file__).parent / "fixtures" / "pass_vectors.json"
RIG = "seat-n1"
NOW = 1_790_000_000


def _ident(seed: str):
    import hashlib
    return identity.Identity(hashlib.sha256(seed.encode()).digest())


def _signed(parent, *, guest_pk, nonce, rig=RIG, grant="c" * 32, name="Jöhn", created=NOW - 10,
            exp=NOW + 3 * 3600, tags=None, kind=gp.KIND_PASS, content=""):
    evt = {"kind": kind, "created_at": created, "content": content,
           "tags": tags if tags is not None else gp.build_tags(grant, guest_pk, rig, exp, name, nonce)}
    return identity.sign_event(parent, evt)


# ── check digits ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("guest_pk,nonce,rig,grant,expect", [
    ("a" * 64, "b" * 32, "board-a", "c" * 32, "8745"),
    ("0123456789abcdef" * 4, "00" * 16, "board-b", "ff" * 16, "7750"),
    ("1" * 64, "2" * 32, "rig-000000000001", "3" * 32, "9881"),
    ("%064x" % 2, "b" * 32, "board-a", "c" * 32, "0265"),            # leading zeros kept
])
def test_check_digits_vectors(guest_pk, nonce, rig, grant, expect):
    assert gp.check_digits(guest_pk, nonce, rig, grant) == expect


# ── the event ────────────────────────────────────────────────────────────────────────────────

def test_rebuild_gives_the_signed_id():
    parent, guest = _ident("parent"), _ident("guest")
    gpk, nonce = guest.pubkey_xonly.hex(), "d" * 32
    evt = _signed(parent, guest_pk=gpk, nonce=nonce)
    challenge = {"grant_id": "c" * 32, "guest_pk": gpk, "rig_id": RIG, "nonce": nonce}
    answer = {k: evt[k] for k in ("pubkey", "created_at", "sig")}
    answer.update(exp=NOW + 3 * 3600, name="Jöhn")
    rebuilt = gp.rebuild(challenge, answer)
    assert rebuilt["id"] == evt["id"] and identity.verify_event(rebuilt)


def test_a_valid_pass_checks_out():
    parent, guest = _ident("parent"), _ident("guest")
    gpk, nonce = guest.pubkey_xonly.hex(), "d" * 32
    p = gp.check(_signed(parent, guest_pk=gpk, nonce=nonce), rig_id=RIG, guest_pk_hex=gpk, nonce_hex=nonce, now=NOW)
    assert (p.grant_id, p.guest_pk, p.rig_id, p.name) == ("c" * 32, gpk, RIG, "Jöhn")
    assert p.parent_npub == parent.npub and p.exp == NOW + 3 * 3600


def _reject(evt, gpk, nonce, code, now=NOW):
    with pytest.raises(gp.PassError) as e:
        gp.check(evt, rig_id=RIG, guest_pk_hex=gpk, nonce_hex=nonce, now=now)
    assert e.value.code == code


def test_check_rejects():
    parent, guest = _ident("parent"), _ident("guest")
    gpk, nonce = guest.pubkey_xonly.hex(), "d" * 32
    good = gp.build_tags("c" * 32, gpk, RIG, NOW + 3600, "Jöhn", nonce)
    _reject(_signed(parent, guest_pk=gpk, nonce=nonce, tags=[good[1], good[0]] + good[2:]), gpk, nonce, "bad_tags")
    _reject(_signed(parent, guest_pk=gpk, nonce=nonce, exp=NOW - 10 + 25 * 3600), gpk, nonce, "bad_expiry")
    _reject(_signed(parent, guest_pk=gpk, nonce=nonce, created=NOW - 7200, exp=NOW - 1), gpk, nonce, "expired")
    _reject(_signed(parent, guest_pk=gpk, nonce=nonce, rig="seat-n2"), gpk, nonce, "wrong_venue")
    _reject(_signed(parent, guest_pk="e" * 64, nonce=nonce), gpk, nonce, "wrong_guest")
    _reject(_signed(parent, guest_pk=gpk, nonce="f" * 32), gpk, nonce, "wrong_nonce")
    length = [t if t[0] != "expiration" else ["length", "permanent"] for t in good]
    _reject(_signed(parent, guest_pk=gpk, nonce=nonce, tags=length), gpk, nonce, "length_not_offered")
    _reject(_signed(parent, guest_pk=gpk, nonce=nonce, name="  "), gpk, nonce, "empty_name")
    _reject(_signed(parent, guest_pk=gpk, nonce=nonce, kind=1), gpk, nonce, "wrong_kind")
    changed = _signed(parent, guest_pk=gpk, nonce=nonce)
    changed["content"] = "x"                                     # signature no longer matches
    _reject(changed, gpk, nonce, "bad_event")


def test_verify_event_never_raises():
    for junk in (None, {}, {"id": "zz"}, {"kind": 1, "pubkey": "nothex", "sig": "00", "id": "00"},
                 {"kind": 1, "pubkey": "a" * 64, "created_at": "x", "tags": [], "content": "", "id": "a" * 64,
                  "sig": "b" * 128}):
        assert identity.verify_event(junk) is False


# ── the shared vectors ───────────────────────────────────────────────────────────────────────

def test_check_vectors():
    vectors = json.loads(VECTORS.read_text())
    assert len(vectors["passes"]) >= 5 and len(vectors["digits"]) >= 3
    assert any(v.get("household") and v["expect"] == "ok" for v in vectors["passes"])
    assert any(v.get("for_npub") and v["expect"] == "wrong_person" for v in vectors["passes"])
    for v in vectors["passes"]:
        household = bool(v.get("household"))           # checked as the household route checks it
        if v.get("for_npub"):
            # a Renew slot (SIGNER_CONTRACT §8 `wrong_person`): checked the way GuestStore.offer does
            # it — a valid pass, and then its signer must be the row's own npub
            from trainer.guest import Challenge, GuestStore
            store = GuestStore.__new__(GuestStore)
            import threading
            store._lock, store.rig_id = threading.Lock(), v["rig_id"]
            tags = {t[0]: t[1] for t in v["event"]["tags"]}
            store._challenge = Challenge(nonce=v["nonce"], grant_id=tags["d"], guest_pk=v["guest_pk"],
                                         rig_id=v["rig_id"], opened=v["now"], guest_sk=b"",
                                         for_npub=v["for_npub"], for_name="row")
            if v["expect"] == "ok":
                assert store.offer(v["nonce"], v["event"], v["now"]).parent_npub == v["for_npub"], v["name"]
            else:
                with pytest.raises(gp.PassError) as e:
                    store.offer(v["nonce"], v["event"], v["now"])
                assert e.value.code == v["expect"], v["name"]
            continue
        if v["expect"] == "ok":
            p = gp.check(v["event"], rig_id=v["rig_id"], guest_pk_hex=v["guest_pk"], nonce_hex=v["nonce"],
                         now=v["now"], allow_permanent=household)
            assert p.permanent is household, v["name"]
        else:
            with pytest.raises(gp.PassError) as e:
                gp.check(v["event"], rig_id=v["rig_id"], guest_pk_hex=v["guest_pk"], nonce_hex=v["nonce"],
                         now=v["now"], allow_permanent=household)
            assert e.value.code == v["expect"], v["name"]
    for d in vectors["digits"]:
        assert gp.check_digits(d["guest_pk"], d["nonce"], d["rig_id"], d["grant_id"]) == d["expect"]


def test_the_contract_vectors_cover_a_consent_pass_a_consent_answer_and_v2_digits():
    """SIGNER_CONTRACT.md cites these three rows. They are the appendix seeds, not new keys."""
    from trainer.ocd_verify import check_digits_v2
    vectors = json.loads(VECTORS.read_text())
    contract = (Path(__file__).resolve().parents[2] / "docs" / "SIGNER_CONTRACT.md").read_text(encoding="utf-8")
    lan = next(v for v in vectors["consent_passes"] if v["name"] == "A lan")
    passed = gp.check(lan["event"], rig_id=lan["rig_id"], guest_pk_hex=lan["guest_pk"],
                      nonce_hex=lan["nonce"], now=lan["now"], rig_pk=lan["rig_pk"])
    assert passed.consent is True and passed.rig_pk == lan["rig_pk"]
    assert lan["event"]["content"] == "ocd-consent:v1:" + lan["rig_pk"]
    answer = next(v for v in vectors["consent_passes"] if v["name"] == "answer QR with c")
    assert type(answer["answer"]["c"]) is int and answer["answer"]["c"] == 1
    rebuilt = gp.rebuild(answer["challenge"], answer["answer"])
    assert rebuilt["content"] == answer["event"]["content"]
    assert rebuilt["id"] == answer["event"]["id"]
    assert identity.verify_event(rebuilt)
    digits = next(v for v in vectors["check_digits_v2"] if v["name"] == "digits vector 0 plus K")
    assert digits["rig_id"] == "board-a"
    assert gp.check_digits(digits["guest_pk"], digits["nonce"], digits["rig_id"], digits["grant_id"]) == "8745"
    assert check_digits_v2(digits["guest_pk"], digits["nonce"], digits["rig_id"], digits["grant_id"],
                           digits["rig_pk"]) == "5517"
    assert digits["v1"] == "8745" and digits["v2"] == "5517"
    assert digits["rig_pk"] in contract and "board-a" in contract
    for needle in ("ocd-consent:v1:", "exactly the integer 1", "ocd-pass-check-v2:",
                   "v1 signer:", "rig_key_as_player", "wrong_rig_key",
                   "when the commit that ends it lands"):
        assert needle in contract, needle


def test_a_pass_dated_in_the_future_cannot_outlast_a_day():
    """The bound was against the phone's created_at only — created_at = now + 30 days
    with exp a day after that passed, and lived a month."""
    p = _ident("future")
    gpk, nonce = "e" * 64, "f" * 32
    month = 30 * 86400
    _reject(_signed(p, guest_pk=gpk, nonce=nonce, created=NOW + month, exp=NOW + month + 3600), gpk, nonce, "bad_expiry")
    _reject(_signed(p, guest_pk=gpk, nonce=nonce, created=NOW + 3600, exp=NOW + 2 * 3600), gpk, nonce, "bad_expiry")
    # a phone a few minutes ahead still works
    gp.check(_signed(p, guest_pk=gpk, nonce=nonce, created=NOW + 120, exp=NOW + 24 * 3600 + 120),
             rig_id=RIG, guest_pk_hex=gpk, nonce_hex=nonce, now=NOW)


# ── the household pass ─────────────────────────────────────────────────────

def test_a_household_pass_needs_the_household_route():
    parent = _ident("member")
    gpk, nonce = _ident("guest").pubkey_xonly.hex(), "d" * 32
    tags = gp.build_tags("c" * 32, gpk, RIG, None, "Kim", nonce)
    assert tags[3] == ["length", "permanent"]
    evt = _signed(parent, guest_pk=gpk, nonce=nonce, tags=tags)
    _reject(evt, gpk, nonce, "length_not_offered")
    p = gp.check(evt, rig_id=RIG, guest_pk_hex=gpk, nonce_hex=nonce, now=NOW, allow_permanent=True)
    assert p.permanent and p.exp is None and p.parent_npub == parent.npub
    # "permanent" is the one length; a household pass is not dated ahead of the board
    for bad in (["length", "forever"], ["length", "86400"]):
        odd = _signed(parent, guest_pk=gpk, nonce=nonce, tags=tags[:3] + [bad] + tags[4:])
        with pytest.raises(gp.PassError) as e:
            gp.check(odd, rig_id=RIG, guest_pk_hex=gpk, nonce_hex=nonce, now=NOW, allow_permanent=True)
        assert e.value.code == "bad_tags"
    future = _signed(parent, guest_pk=gpk, nonce=nonce, tags=tags, created=NOW + 3600)
    with pytest.raises(gp.PassError) as e:
        gp.check(future, rig_id=RIG, guest_pk_hex=gpk, nonce_hex=nonce, now=NOW, allow_permanent=True)
    assert e.value.code == "bad_created"


def test_the_household_vector_rebuilds_from_an_answer_without_expiry():
    """The no-network answer code of a household pass is pubkey, created_at, name, sig: the board's
    own challenge says it is a household one and the board inserts `length permanent` itself."""
    vectors = json.loads(VECTORS.read_text())
    v = next(v for v in vectors["passes"] if v.get("household") and v["expect"] == "ok")
    tag = {t[0]: t[1] for t in v["event"]["tags"]}
    challenge = {"grant_id": tag["d"], "guest_pk": v["guest_pk"], "rig_id": v["rig_id"], "nonce": v["nonce"],
                 "household": True}
    answer = {"pubkey": v["event"]["pubkey"], "created_at": v["event"]["created_at"], "name": tag["name"],
              "sig": v["event"]["sig"]}
    rebuilt = gp.rebuild(challenge, answer)
    assert rebuilt["id"] == v["event"]["id"] and identity.verify_event(rebuilt)


def test_rebuild_refuses_an_answer_that_has_no_expiry():
    """The verifier's refusal is re-raised. Dropping that raise returns None."""
    challenge = {"grant_id": "c" * 32, "guest_pk": "e" * 64, "rig_id": RIG, "nonce": "d" * 32}
    answer = {"pubkey": "a" * 64, "created_at": NOW, "name": "Kim", "sig": "b" * 128}
    with pytest.raises(ValueError, match="bad_event"):
        gp.rebuild(challenge, answer)


def test_offer_answer_says_bad_answer_when_the_answer_has_no_expiry():
    import threading

    from trainer.guest import Challenge, GuestStore
    store = GuestStore.__new__(GuestStore)
    store._lock, store.rig_id = threading.Lock(), RIG
    store._challenge = Challenge(
        nonce="d" * 32, grant_id="c" * 32, guest_pk="e" * 64, rig_id=RIG, opened=float(NOW), guest_sk=b"")
    answer = {"pubkey": "a" * 64, "created_at": NOW, "name": "Kim", "sig": "b" * 128}
    with pytest.raises(gp.PassError) as e:
        store.offer_answer("d" * 32, answer, float(NOW))
    assert e.value.code == "bad_answer"
    assert store._challenge.tries == 1


def test_four_malformed_answers_use_up_the_challenge():
    import threading

    from trainer.guest import Challenge, GuestStore
    store = GuestStore.__new__(GuestStore)
    store._lock, store.rig_id = threading.Lock(), RIG
    store._challenge = Challenge(
        nonce="d" * 32, grant_id="c" * 32, guest_pk="e" * 64, rig_id=RIG, opened=float(NOW), guest_sk=b"")
    answer = {"pubkey": "a" * 64, "created_at": NOW, "name": "Kim", "sig": "b" * 128}
    for _ in range(3):
        with pytest.raises(gp.PassError) as e:
            store.offer_answer("d" * 32, answer, float(NOW))
        assert e.value.code == "bad_answer"
    with pytest.raises(gp.PassError) as e:
        store.offer_answer("d" * 32, answer, float(NOW))
    assert e.value.code == "unknown_challenge"
    assert store.challenge("d" * 32, float(NOW)) is None


def test_a_pass_ahead_of_the_board_clock_is_bad_expiry():
    """The second expiry check, against the board's clock. The relative window is still legal."""
    parent = _ident("skew")
    gpk, nonce = "e" * 64, "f" * 32

    def dated(created, exp):
        return {"pubkey": parent.pubkey_xonly.hex(), "created_at": created,
                "tags": gp.build_tags("c" * 32, gpk, RIG, exp, "Kim", nonce)}

    created = NOW + gp.CLOCK_SKEW_S + 1
    with pytest.raises(gp.PassError) as ahead:
        gp._pass_from_tags(dated(created, created + 3600), rig_id=RIG, guest_pk_hex=gpk,
                           nonce_hex=nonce, now=NOW, allow_permanent=False)
    assert ahead.value.code == "bad_expiry"
    # created is inside the skew; only the expiry is past a day from now
    created = NOW + 200
    with pytest.raises(gp.PassError) as late:
        gp._pass_from_tags(dated(created, NOW + gp.MAX_GUEST_S + 100), rig_id=RIG, guest_pk_hex=gpk,
                           nonce_hex=nonce, now=NOW, allow_permanent=False)
    assert late.value.code == "bad_expiry"


def test_check_stored_refuses_content_that_is_not_a_string():
    parent = _ident("member")
    gpk, nonce = _ident("guest").pubkey_xonly.hex(), "d" * 32
    tags = gp.build_tags("c" * 32, gpk, RIG, None, "Kim", nonce)
    evt = identity.sign_event(parent, {
        "kind": gp.KIND_PASS, "created_at": NOW - 10, "content": 1, "tags": tags})
    assert identity.verify_event(evt)
    with pytest.raises(gp.PassError) as e:
        gp.check_stored(evt, rig_id=RIG, guest_pk_hex=gpk, nonce_hex=nonce, now=NOW,
                        grant_id="c" * 32, parent_npub=parent.npub)
    assert e.value.code == "bad_event"


def _end(parent, tags):
    return identity.sign_event(parent, {
        "kind": gp.KIND_END, "created_at": NOW, "content": "", "tags": tags})


_END = "http://board/api/guest/v1/end"


def test_check_end_refuses_a_non_dict_and_a_bad_signature():
    parent = _ident("ender")
    tags = [["u", _END], ["method", "POST"], ["d", "c" * 32], ["venue", RIG]]
    with pytest.raises(gp.PassError) as missing:
        gp.check_end(None, rig_id=RIG, urls={_END}, now=NOW)
    assert missing.value.code == "bad_event"
    evt = _end(parent, tags)
    evt["sig"] = ("1" if evt["sig"][0] == "0" else "0") + evt["sig"][1:]
    with pytest.raises(gp.PassError) as bad:
        gp.check_end(evt, rig_id=RIG, urls={_END}, now=NOW)
    assert bad.value.code == "bad_event"


def test_check_end_refuses_a_tag_that_is_not_a_list():
    """A stray string still leaves the four real tags. Only the shape check refuses it."""
    evt = _end(_ident("ender"), [["u", _END], ["method", "POST"], ["d", "c" * 32], ["venue", RIG], "nope"])
    with pytest.raises(gp.PassError) as e:
        gp.check_end(evt, rig_id=RIG, urls={_END}, now=NOW)
    assert e.value.code == "bad_tags"


def test_check_end_refuses_a_duplicated_u_tag():
    """The first url is foreign. Keeping only the later one would accept the event."""
    tags = [["u", "http://evil.example/end"], ["method", "POST"], ["d", "c" * 32], ["venue", RIG], ["u", _END]]
    evt = _end(_ident("ender"), tags)
    with pytest.raises(gp.PassError) as e:
        gp.check_end(evt, rig_id=RIG, urls={_END}, now=NOW)
    assert e.value.code == "bad_tags"
