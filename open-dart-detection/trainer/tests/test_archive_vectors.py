"""The published archive vector rebuilds with S1, byte for byte.

`trainer/tests/data/archive_vectors.json` is the file `docs/ARCHIVE_FORMAT.md` points at.
The only word list here is the BIP-39 test mnemonic.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import cast

from trainer.archive_envelope import archive_sk_from_mnemonic, encode_ocdak, open_archive, seal

_PATH = Path(__file__).resolve().parent / "data" / "archive_vectors.json"


def _vectors() -> list[dict[str, object]]:
    loaded = json.loads(_PATH.read_text(encoding="utf-8"))
    root = cast(dict[str, object], loaded)
    items = root["vectors"]
    assert isinstance(items, list) and items
    return [cast(dict[str, object], item) for item in items]


def test_each_vector_rebuilds_and_opens() -> None:
    """archive_sk, the ocdak string, and the sealed bytes match a fresh S1 seal."""
    for item in _vectors():
        words = item["mnemonic"]
        plain = item["plaintext"]
        created = item["created_ts"]
        mode = item["kdf_mode"]
        sealed = item["sealed_b64"]
        assert isinstance(words, str)
        assert isinstance(plain, str)
        assert isinstance(created, int) and not isinstance(created, bool)
        assert isinstance(mode, int) and not isinstance(mode, bool)
        assert isinstance(sealed, str)
        sk = archive_sk_from_mnemonic(words)
        assert sk.hex() == item["archive_sk"]
        assert encode_ocdak(sk) == item["ocdak"]
        blob = seal(
            plain.encode("utf-8"),
            mode,
            sk,
            created_ts=created,
            salt=bytes.fromhex(cast(str, item["salt"])),
            nonce=bytes.fromhex(cast(str, item["nonce"])),
        )
        assert blob == base64.b64decode(sealed)
        assert "".join(open_archive(blob, sk)) == plain
