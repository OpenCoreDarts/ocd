"""Keys that re-sign the public pass vectors.

Each event pubkey in those vectors is the NIP-06 key of the BIP-39 test phrase
under a passphrase ``ocd-vector-N`` for N from 0 through 5. A test that mutates
an event looks the signer up by the pubkey already on it. The words and the
secret are not stored.
"""
from __future__ import annotations

from trainer import identity

_READY: list[identity.Identity] | None = None


def _phrase() -> str:
    return " ".join(["abandon"] * 11 + ["about"])


def vector_identities() -> list[identity.Identity]:
    global _READY
    if _READY is None:
        from mnemonic import Mnemonic

        mnemonic = Mnemonic("english")
        words = _phrase()
        built: list[identity.Identity] = []
        for index in range(6):
            seed = mnemonic.to_seed(words, "ocd-vector-%d" % index)
            built.append(identity.Identity(identity._derive_nip06(seed)))
        _READY = built
    return _READY


def identity_for_pubkey(pubkey_hex: str) -> identity.Identity:
    for who in vector_identities():
        if who.pubkey_xonly.hex() == pubkey_hex:
            return who
    raise AssertionError("vector key")


def other_vector_identity(*excluded: str) -> identity.Identity:
    banned = set(excluded)
    for who in vector_identities():
        if who.pubkey_xonly.hex() not in banned:
            return who
    raise AssertionError("vector key")
