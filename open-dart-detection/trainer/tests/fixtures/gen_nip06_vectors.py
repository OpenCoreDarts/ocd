"""Write nip06_vectors.json: 20 keys from the BIP-39 test mnemonic.

Each vector is the same 12-word test phrase with a different BIP-39 passphrase (empty on the
first, then ocd-nip06-1 .. ocd-nip06-19), derived on m/44'/1237'/0'/0/0 — the path
identity.from_mnemonic uses. The empty passphrase goes through from_mnemonic; the others go
through Mnemonic.to_seed and identity._derive_nip06, which is that same path. The file stores
the passphrase, the npub, the x-only public key and one signed NIP-01 event. It does not store
the words or the secret.

Signatures use a fixed 32-byte aux, so a second run writes the same bytes. An empty aux would
be fresh randomness.
Run once from open-dart-detection/:

    python3 trainer/tests/fixtures/gen_nip06_vectors.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from coincurve import PrivateKey  # noqa: E402
from mnemonic import Mnemonic  # noqa: E402

from trainer import identity  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nip06_vectors.json")
PHRASE = " ".join(["abandon"] * 11 + ["about"])
# b"" is fresh randomness. 32 zero bytes is the repeatable aux the type accepts.
_AUX = b"\x00" * 32


def _ident(passphrase: str) -> identity.Identity:
    if passphrase == "":
        return identity.from_mnemonic(PHRASE)
    seed = Mnemonic.to_seed(PHRASE, passphrase)
    return identity.Identity(identity._derive_nip06(seed))


def _sign(ident: identity.Identity, evt: dict) -> dict:
    out = dict(evt)
    out["pubkey"] = ident.pubkey_xonly.hex()
    eid = identity.event_id(out)
    out["id"] = eid.hex()
    out["sig"] = PrivateKey(ident._secret).sign_schnorr(eid, aux_randomness=_AUX).hex()
    return out


def main():
    rows = []
    for i in range(20):
        passphrase = "" if i == 0 else "ocd-nip06-%d" % i
        ident = _ident(passphrase)
        # Non-ASCII in the content and a tag: the id hashes UTF-8 as written, never \\u escapes.
        evt = _sign(ident, {"kind": 1, "created_at": 1_790_000_000 + i,
                            "tags": [["t", "ocd"], ["name", "Zoë %d" % i]],
                            "content": "fixture %d — ✓ \"quoted\" \\ back\nline" % i})
        assert identity.verify_event(evt)
        rows.append({"passphrase": passphrase, "npub": ident.npub,
                     "pubkey_hex": ident.pubkey_xonly.hex(), "event": evt})
    assert len({r["npub"] for r in rows}) == 20
    doc = {"_about": "NIP-06 cross-check: 20 keys from the BIP-39 English test mnemonic, "
                     "one BIP-39 passphrase each (empty on the first), path m/44'/1237'/0'/0/0, "
                     "and one signed NIP-01 event. Compare npub, the x-only public key and the "
                     "event id. This file stores no mnemonic and no secret key. "
                     "gen_nip06_vectors.py writes it; a second run writes the same bytes.",
           "vectors": rows}
    text = json.dumps(doc, indent=1, ensure_ascii=False) + "\n"
    if "nsec1" in text:
        raise SystemExit(2)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(text)


if __name__ == "__main__":
    main()
