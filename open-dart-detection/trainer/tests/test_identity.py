"""The identity module is the highest-risk piece of the crypto-ID feature:
BIP32 hardened+normal derivation with HMAC-SHA512 is easy to get subtly wrong. The path is pinned
by deriving the BIP-39 test mnemonic (and a second phrase built at runtime from fixed entropy)
through from_mnemonic and through identity._derive_nip06, and by the 20 passphrase vectors in
fixtures/nip06_vectors.json. The same words must mean the same npub in any Nostr client. No
secret is stored in this file."""
import os
import stat

import pytest

from trainer.identity import (_key_path, bech32_decode, bech32_encode, forget,
                              from_mnemonic, generate, load, normalize_player, save,
                              sign_challenge)


def published_phrase() -> str:
    """The only mnemonic this tree stores: BIP-39's published test phrase."""
    return " ".join(["abandon"] * 11 + ["about"])


def other_words() -> str:
    """A second throwaway mnemonic, built at runtime from fixed entropy. Never written down."""
    from mnemonic import Mnemonic
    return Mnemonic("english").to_mnemonic(b"\x11" * 16)


def test_test_phrase_matches_the_nip06_path():
    """from_mnemonic is the empty-passphrase NIP-06 path, not a second derivation."""
    from mnemonic import Mnemonic
    from trainer.identity import Identity, _derive_nip06
    words = published_phrase()
    via_api = from_mnemonic(words)
    via_path = Identity(_derive_nip06(Mnemonic.to_seed(words, "")))
    assert via_api.npub == via_path.npub
    assert via_api.pubkey_xonly == via_path.pubkey_xonly


def test_twenty_four_words_use_the_same_path():
    """A 24-word phrase (fixed entropy, not stored) takes the same path as 12 words."""
    from mnemonic import Mnemonic
    from trainer.identity import Identity, _derive_nip06
    words = Mnemonic("english").to_mnemonic(b"\x00" * 32)
    via_api = from_mnemonic(words)
    via_path = Identity(_derive_nip06(Mnemonic.to_seed(words, "")))
    n = len(words.split())
    assert n == 24
    assert via_api.npub == via_path.npub
    assert via_api.pubkey_xonly == via_path.pubkey_xonly


def test_a_passphrase_is_a_different_key_on_the_same_path():
    from mnemonic import Mnemonic
    from trainer.identity import Identity, _derive_nip06
    words = published_phrase()
    plain = from_mnemonic(words)
    other = Identity(_derive_nip06(Mnemonic.to_seed(words, "ocd-nip06-1")))
    assert plain.npub != other.npub


def test_generate_roundtrip_and_word_count():
    words, ident = generate()
    assert len(words.split()) == 12
    again = from_mnemonic(words)
    assert again.npub == ident.npub and again.nsec == ident.nsec


def test_bad_mnemonic_rejected():
    with pytest.raises(ValueError):
        from_mnemonic("abandon " * 10)  # 10 words
    # a fixed phrase whose BIP39 checksum is invalid (verified)
    with pytest.raises(ValueError):
        from_mnemonic("abandon " * 11 + "zoo")


def test_bech32_roundtrip():
    raw = os.urandom(32)
    assert bech32_decode("npub", bech32_encode("npub", raw)) == raw
    with pytest.raises(ValueError):                       # wrong hrp rejected
        bech32_decode("nsec", bech32_encode("npub", raw))


def test_schnorr_sign_verify_roundtrip():
    import hashlib
    from coincurve.keys import PublicKeyXOnly
    _, ident = generate()
    msg = hashlib.sha256(b"hello").digest()
    sig = bytes.fromhex(ident.sign(msg))
    assert PublicKeyXOnly(ident.pubkey_xonly).verify(sig, msg)


def test_sign_challenge_binds_purpose():
    """The purpose is INSIDE the signed digest: a signature made for one purpose must verify
    ONLY against that purpose's digest — this is the cross-use replay protection."""
    import hashlib
    from coincurve.keys import PublicKeyXOnly
    _, ident = generate()
    ch = "ab" * 32
    sig = bytes.fromhex(sign_challenge(ident, ch, "claim:ann"))
    pub = PublicKeyXOnly(ident.pubkey_xonly)
    right = hashlib.sha256(("%s:%s:%s" % (ch, ident.npub, "claim:ann")).encode()).digest()
    wrong = hashlib.sha256(("%s:%s:%s" % (ch, ident.npub, "restore")).encode()).digest()
    assert pub.verify(sig, right)
    assert not pub.verify(sig, wrong)


def test_repr_never_leaks_the_secret():
    _, ident = generate()
    for rendered in (repr(ident), str(ident), "%s" % ident, f"{ident}"):
        assert ident.nsec not in rendered
        assert ident._secret.hex() not in rendered
        assert "npub1" in rendered                     # it still identifies the player


def test_normalize_player():
    assert normalize_player("  Ann ") == "ann"


def test_save_load_0600_and_normalized_filename(tmp_path):
    import hashlib
    _, ident = generate()
    path = save(str(tmp_path), "  Zoë! ", ident)
    # sanitizer DROPS chars outside [a-z0-9_-]; because that is lossy, a stable 6-hex suffix of the
    # NORMALIZED name is appended so distinct names cannot collide on disk.
    suffix = hashlib.sha256("zoë!".encode()).hexdigest()[:6]
    assert os.path.basename(path) == "zo-%s.nsec" % suffix
    mode = stat.S_IMODE(os.stat(path).st_mode)
    assert mode == 0o600
    back = load(str(tmp_path), "zoë!")
    assert back is not None and back.npub == ident.npub
    assert load(str(tmp_path), "nobody") is None
    # distinct names that sanitize to the same stem must NOT share a file
    assert _key_path(str(tmp_path), "zoë") != _key_path(str(tmp_path), "zo")


def test_forget_deletes_only_this_rigs_key(tmp_path):
    # forget removes THIS rig's key file; the words (and central) are untouched, so a fresh
    # save/import brings the same npub back.
    _, ident = generate()
    save(str(tmp_path), "Ann", ident)
    assert load(str(tmp_path), "ann") is not None
    assert forget(str(tmp_path), "Ann") is True            # normalizes the name like save/load
    assert load(str(tmp_path), "ann") is None
    assert forget(str(tmp_path), "ann") is False           # nothing left to forget


# ---: what the board was shown ---------------------------------
def test_classify_secret_kinds():
    from trainer.identity import classify_secret, generate, bech32_encode
    words, ident = generate()
    assert classify_secret(words) == ("words", words)
    spaced = "  " + "  \n ".join(words.split()) + "\n"
    assert classify_secret(spaced) == ("words", words)
    nsec, npub = ident.nsec, ident.npub
    assert classify_secret(nsec) == ("nsec", nsec)
    assert classify_secret("NOSTR:" + nsec.upper()) == ("nsec", nsec)
    assert classify_secret(npub) == ("npub", npub)
    assert classify_secret("nostr:" + npub) == ("npub", npub)
    enc = bech32_encode("ncryptsec", b"\x02" + bytes(90))
    assert classify_secret(enc)[0] == "ncryptsec"
    assert classify_secret("hello")[0] == "other"
    assert classify_secret(" ".join(words.split()[:11]))[0] == "other"


def test_from_nsec_round_trip():
    from trainer.identity import from_nsec, generate
    _w, ident = generate()
    assert from_nsec(ident.nsec).npub == ident.npub
    with pytest.raises(ValueError) as e:
        from_nsec("nsec1qqqq")
    assert str(e.value) == "invalid nsec"


def test_from_nsec_refuses_a_short_payload_and_a_zero_scalar():
    from trainer.identity import from_nsec, bech32_encode
    for raw in (bytes(31) + b"", bytes(32)):
        with pytest.raises(ValueError) as e:
            from_nsec(bech32_encode("nsec", raw if raw else bytes(31)))
        assert str(e.value) == "invalid nsec"


def test_has_permanent(tmp_path):
    from trainer.identity import has_permanent, save, generate
    d = str(tmp_path)
    assert has_permanent(d) is False
    _w, ident = generate()
    p = save(d, "ann", ident)
    assert has_permanent(d) is True
    os.remove(p)
    assert has_permanent(d) is False


def test_a_key_typed_with_spaces_is_still_a_key():
    """An nsec/ncryptsec typed with inner spaces or line breaks is a key, not words."""
    from trainer.identity import classify_secret, generate, bech32_encode
    _w, ident = generate()
    spaced = " ".join(ident.nsec[i:i + 8] for i in range(0, len(ident.nsec), 8))
    assert classify_secret(spaced) == ("nsec", ident.nsec)
    assert classify_secret(ident.npub[:20] + "\n" + ident.npub[20:]) == ("npub", ident.npub)
    enc = bech32_encode("ncryptsec", b"\x02" + bytes(90))
    assert classify_secret(enc[:30] + " " + enc[30:])[0] == "ncryptsec"


def test_the_nip06_fixture_for_other_implementations_still_holds():
    """fixtures/nip06_vectors.json (written by gen_nip06_vectors.py) is what an app's key holder is
    checked against. Each row is the test phrase plus a passphrase. The board must derive the same
    npub and agree on the event id. The file stores no words and no secret."""
    import json
    from pathlib import Path
    from mnemonic import Mnemonic
    from trainer.identity import Identity, _derive_nip06, event_id, verify_event
    path = Path(__file__).parent / "fixtures" / "nip06_vectors.json"
    text = path.read_text(encoding="utf-8")
    assert "nsec1" not in text
    doc = json.loads(text)
    assert len(doc["vectors"]) == 20
    phrase = published_phrase()
    npubs = []
    for v in doc["vectors"]:
        assert "words" not in v and "nsec" not in v
        if v["passphrase"] == "":
            ident = from_mnemonic(phrase)
        else:
            ident = Identity(_derive_nip06(Mnemonic.to_seed(phrase, v["passphrase"])))
        assert (ident.npub, ident.pubkey_xonly.hex()) == (v["npub"], v["pubkey_hex"])
        assert event_id(v["event"]).hex() == v["event"]["id"] and verify_event(v["event"])
        assert v["event"]["pubkey"] == v["pubkey_hex"]
        npubs.append(ident.npub)
    assert len(set(npubs)) == 20
