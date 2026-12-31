"""S1: `.ocd-archive` envelope vectors, framing limits, and the plain-text cap.

The only mnemonic in this file is the BIP-39 test vector from the design appendix,
and only `test_archive_sk_from_test_mnemonic` passes it to `from_mnemonic`.
"""
import secrets
import tracemalloc
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import trainer.archive_envelope as envelope

from trainer.archive_envelope import (
    MAX_ARCHIVE_BYTES,
    MAX_LINE_BYTES,
    MAX_PLAIN_BYTES,
    ArchiveError,
    ArchiveTooLarge,
    InvalidArchive,
    InvalidKeyOrCorruptArchive,
    PassphraseTooShort,
    UnsupportedArchive,
    archive_sk_from_mnemonic,
    archive_sk_from_nsec,
    decode_ocdak,
    encode_ocdak,
    file_key,
    open_archive,
    seal,
)
from trainer.identity import bech32_encode

_NSEC = "5f29af3b9676180290e77a4efad265c4c2ff28a5302461f73597fda26bb25731"
_ARCHIVE_SK = "c7037c3d570aad04fac4ceb0b7af52dd59b038c686ed8f3af34bca5346149073"
_FILE_KEY = "7d051caaff3499444d438060b3b30afc8bb888770570a5870338ec456105a084"
_OCDAK = "ocdak1cuphc02hp2ksf7kye6ct0t6jm4vmqwxxsmkc7whnf099x3s5jpesqq29yw"
_SALT = bytes.fromhex("00112233445566778899aabbccddeeff")
_NONCE = bytes.fromhex("a1b2c3d4e5f60718293a4b5c")
_HEADER = (
    "4f434441010100010000001f7b22637265617465645f7473223a313739303030323030302c2276223a317d"
    "00112233445566778899aabbccddeeffa1b2c3d4e5f60718293a4b5c"
)
_APPENDIX = (
    "4f434441010100010000001f7b22637265617465645f7473223a313739303030323030302c2276223a317d"
    "00112233445566778899aabbccddeeffa1b2c3d4e5f60718293a4b5c"
    "4ff22a20540fbfc006f0394ac05d820dad2f54ce5a547575a72512ef9effb8dcca1e133e986816b31e"
    "2947c1f53f568aef8f3c51841b978c64a4860a07d95a0adf8d261954355a35a3dbacf68745d3d1b7cc"
    "a08705d3b4c9ce4ee1f25887c70dfc4545bf3778a977becbcdac7ec5f3f4a9f3e4c3bad3586fc7b066"
    "b5ba722d7c5ac582f1109fe257ef530e665cf2d841b72f11566e20d75cf6e8083ef5b2f0583cec4cb"
    "896baf10e3cd921bb62ba50ce3c22ec593acdfa45aa5c"
)
_PLAIN = (
    '{"counts":{"events":0,"legacy":0,"mm":0},"created_ts":1790002000,'
    '"holder_pk":"e8bcf3823669444d0b49ad45d65088635d9fd8500a75b5f20b59abefa56a144f",'
    '"source_rig":"board-a","type":"manifest","v":1}\n'
)
_MANIFEST = b'{"holder_pk":null,"type":"manifest","v":1}\n'


def _sk() -> bytes:
    return bytes.fromhex(_ARCHIVE_SK)


def _no_scrypt(*_args: object, **_kwargs: object) -> bytes:
    raise AssertionError("scrypt was called")


def _no_aes(self: object, key: bytes) -> None:
    raise AssertionError("decrypt path was reached")


def test_archive_sk_matches_appendix() -> None:
    """HKDF of the appendix nsec bytes is the published archive_sk."""
    assert archive_sk_from_nsec(bytes.fromhex(_NSEC)).hex() == _ARCHIVE_SK


def test_archive_sk_from_test_mnemonic() -> None:
    """The BIP-39 test mnemonic derives the same archive_sk, via from_mnemonic."""
    words = " ".join(["abandon"] * 11 + ["about"])
    assert archive_sk_from_mnemonic(words).hex() == _ARCHIVE_SK


def test_ocdak_matches_appendix() -> None:
    """ocdak bech32 of archive_sk matches the appendix and decodes to those 32 bytes."""
    sk = _sk()
    assert encode_ocdak(sk) == _OCDAK
    assert decode_ocdak(_OCDAK) == sk


def test_ocdak_rejects_wrong_hrp() -> None:
    """A valid bech32 string with another human-readable part is an archive-key error."""
    foreign = bech32_encode("npub", _sk())
    with pytest.raises(InvalidKeyOrCorruptArchive) as raised:
        decode_ocdak(foreign)
    assert raised.value.code == "invalid_key_or_corrupt_archive"
    assert foreign not in str(raised.value)
    assert _ARCHIVE_SK not in str(raised.value)


def test_ocdak_rejects_bad_checksum() -> None:
    """A flipped checksum character is rejected and the text is not echoed."""
    alphabet = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
    last = _OCDAK[-1]
    broken = _OCDAK[:-1] + alphabet[(alphabet.index(last) + 1) % 32]
    with pytest.raises(InvalidKeyOrCorruptArchive) as raised:
        decode_ocdak(broken)
    assert broken not in str(raised.value)
    assert _ARCHIVE_SK not in str(raised.value)


def test_ocdak_rejects_wrong_length() -> None:
    """A checksum-valid ocdak payload that is not 32 bytes is rejected."""
    short = bech32_encode("ocdak", b"\x02" * 16)
    with pytest.raises(InvalidKeyOrCorruptArchive) as raised:
        decode_ocdak(short)
    assert short not in str(raised.value)


def test_file_key_matches_appendix() -> None:
    """HKDF file key for the appendix salt matches the published hex."""
    assert file_key(1, _sk(), _SALT).hex() == _FILE_KEY


def test_decrypt_appendix_bytes() -> None:
    """The 257-byte appendix decrypts to the one manifest line, trailing newline included."""
    blob = bytes.fromhex(_APPENDIX)
    assert len(blob) == 257
    opened = open_archive(blob, _sk())
    assert opened.created_ts == 1790002000
    assert opened.v == 1
    assert opened.kdf_mode == 1
    assert opened.compressed is True
    assert "".join(opened) == _PLAIN
    assert opened.skipped_unknown == 0


def test_meta_json_is_created_ts_then_v() -> None:
    """Sealing the appendix manifest with its salt and nonce reproduces the 71-byte header."""
    blob = seal(
        _PLAIN.encode("utf-8"),
        1,
        _sk(),
        created_ts=1790002000,
        salt=_SALT,
        nonce=_NONCE,
    )
    assert blob[:71].hex() == _HEADER
    assert len(bytes.fromhex(_HEADER)) == 71


def test_flipped_header_byte_raises() -> None:
    """One flipped header byte fails the tag and returns no plaintext."""
    raw = bytearray(bytes.fromhex(_APPENDIX))
    raw[70] ^= 0x01
    got: list[str] = []
    with pytest.raises(InvalidKeyOrCorruptArchive) as raised:
        got.extend(open_archive(bytes(raw), _sk()))
    assert got == []
    assert raised.value.code == "invalid_key_or_corrupt_archive"
    assert _ARCHIVE_SK not in str(raised.value)


def test_unknown_flag_bit_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any flags bit above bit 0 raises before decrypt."""
    monkeypatch.setattr("trainer.archive_envelope.AESGCM.__init__", _no_aes)
    raw = bytearray(bytes.fromhex(_APPENDIX))
    raw[6] = 0x01
    with pytest.raises(UnsupportedArchive) as raised:
        open_archive(bytes(raw), _sk())
    assert raised.value.code == "unsupported_archive"


def test_meta_rejects_extra_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """A meta object that carries an npub raises before decrypt and does not echo it."""
    monkeypatch.setattr("trainer.archive_envelope.AESGCM.__init__", _no_aes)
    meta = b'{"created_ts":1790002000,"npub":"abc","v":1}'
    blob = (
        b"OCDA"
        + bytes((1, 1))
        + (1).to_bytes(2, "big")
        + len(meta).to_bytes(4, "big")
        + meta
        + _SALT
        + _NONCE
        + b"\x00" * 16
    )
    with pytest.raises(InvalidArchive) as raised:
        open_archive(blob, _sk())
    assert raised.value.code == "invalid_archive"
    assert "npub" not in str(raised.value)
    assert "abc" not in str(raised.value)


def test_short_passphrase_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fewer than 8 characters raises, and scrypt is not called."""
    monkeypatch.setattr("trainer.archive_envelope.hashlib.scrypt", _no_scrypt)
    with pytest.raises(PassphraseTooShort) as raised:
        seal(_MANIFEST, 2, "1234567", created_ts=1)
    assert raised.value.code == "passphrase_too_short"
    assert "1234567" not in str(raised.value)
    with pytest.raises(PassphraseTooShort):
        open_archive(_mode2_header(), "1234567")


def test_scrypt_roundtrip() -> None:
    """kdf_mode 2 seals and opens one manifest line with an 8-character passphrase."""
    phrase = "12345678"
    blob = seal(_MANIFEST, 2, phrase, created_ts=1790002000)
    assert blob[4] == 1
    assert blob[5] == 2
    opened = open_archive(blob, phrase)
    assert opened.kdf_mode == 2
    assert "".join(opened) == _MANIFEST.decode("utf-8")


def test_opens_with_a_library_that_only_takes_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Debian 12 ships cryptography 38. Its AES-GCM refuses a memoryview."""

    class _BytesOnly:
        def __init__(self, key: bytes) -> None:
            self._aes = AESGCM(key)

        def decrypt(self, nonce: bytes, data: bytes, aad: bytes) -> bytes:
            if not all(isinstance(value, bytes) for value in (nonce, data, aad)):
                raise TypeError("data must be bytes")
            return self._aes.decrypt(nonce, data, aad)

    blob = seal(_MANIFEST, 1, _sk(), created_ts=42)
    monkeypatch.setattr(envelope, "AESGCM", _BytesOnly)
    assert "".join(open_archive(blob, _sk())) == _MANIFEST.decode("utf-8")


def test_plain_cap_stops_a_gzip_bomb() -> None:
    """A gzip whose plaintext would pass 64 MiB raises, and the test keeps only a counter."""
    assert MAX_PLAIN_BYTES == 64 * 1024 * 1024
    bomb = _gzip_over_plain_cap()
    assert len(bomb) < 1024 * 1024
    blob = _seal_precompressed(bomb)
    yielded = 0
    with pytest.raises(ArchiveTooLarge) as raised:
        for line in open_archive(blob, _sk()):
            if '"type":"event"' in line:
                yielded += 1
            assert yielded * 60000 <= MAX_PLAIN_BYTES
    assert raised.value.code == "archive_too_large"
    # Known-type pad lines are yielded until the cap. The bomb has one line past
    # 64 MiB, so a parser that ignores the cap returns every one of them.
    full = 0
    inflated = len(_MANIFEST)
    pad = len(b'{"type":"event","pad":"' + (b"0" * 60000) + b'"}\n')
    while inflated <= MAX_PLAIN_BYTES:
        full += 1
        inflated += pad
    assert yielded > 0
    assert yielded < full


def test_total_size_limit_is_32_mib(monkeypatch: pytest.MonkeyPatch) -> None:
    """Archives over 32 MiB are refused from the length, before a header is parsed."""
    assert MAX_ARCHIVE_BYTES == 32 * 1024 * 1024
    monkeypatch.setattr("trainer.archive_envelope.MAX_ARCHIVE_BYTES", 80)
    blob = b"OCDA" + b"\x00" * 80
    with pytest.raises(ArchiveTooLarge) as raised:
        open_archive(blob, _sk())
    assert raised.value.code == "archive_too_large"


def test_meta_len_over_4096_rejected() -> None:
    """meta_len above 4096 is invalid even when the meta is well-formed and the tag would verify."""
    digits = "1" * 4100
    meta = ('{"created_ts":' + digits + ',"v":1}').encode()
    assert len(meta) > 4096
    blob = _framed(meta, _MANIFEST, flags=0)
    got: list[str] = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert raised.value.code == "invalid_archive"


def test_bad_magic_version_and_kdf_mode() -> None:
    """Bad magic, a version other than 1, and an unknown kdf_mode are unsupported."""
    base = bytearray(bytes.fromhex(_APPENDIX))
    magic = bytearray(base)
    magic[0] ^= 0xFF
    with pytest.raises(UnsupportedArchive):
        open_archive(bytes(magic), _sk())
    version = bytearray(base)
    version[4] = 2
    with pytest.raises(UnsupportedArchive):
        open_archive(bytes(version), _sk())
    mode = bytearray(base)
    mode[5] = 9
    with pytest.raises(UnsupportedArchive):
        open_archive(bytes(mode), _sk())


def test_line_over_64kib_is_invalid_archive() -> None:
    """A JSON line longer than 64 KiB is invalid_archive."""
    assert MAX_LINE_BYTES == 64 * 1024
    pad = b"a" * (MAX_LINE_BYTES + 1)
    plain = _MANIFEST + b'{"type":"event","pad":"' + pad + b'"}\n'
    blob = seal(plain, 1, _sk(), created_ts=1)
    with pytest.raises(InvalidArchive) as raised:
        list(open_archive(blob, _sk()))
    assert raised.value.code == "invalid_archive"


def test_non_object_line_is_invalid_archive() -> None:
    """A line that is not one JSON object is invalid_archive."""
    plain = _MANIFEST + b"[]\n"
    blob = seal(plain, 1, _sk(), created_ts=1)
    with pytest.raises(InvalidArchive) as raised:
        list(open_archive(blob, _sk()))
    assert raised.value.code == "invalid_archive"


def test_holder_pk_must_be_hex_or_null() -> None:
    """Manifest holder_pk must be 64 hex characters or null, and a name is not echoed."""
    plain = b'{"holder_pk":"nothex","type":"manifest","v":1}\n'
    blob = seal(plain, 1, _sk(), created_ts=1)
    with pytest.raises(InvalidArchive) as raised:
        list(open_archive(blob, _sk()))
    assert "nothex" not in str(raised.value)


def test_unknown_record_type_is_counted_and_skipped() -> None:
    """A record type this writer does not know is counted and omitted from the lines."""
    plain = _MANIFEST + b'{"type":"future","n":1}\n' + b'{"type":"event","id":"a"}\n'
    blob = seal(plain, 1, _sk(), created_ts=1)
    opened = open_archive(blob, _sk())
    text = "".join(opened)
    assert "future" not in text
    assert '"type":"event"' in text
    assert opened.skipped_unknown == 1


def test_flag_bit0_clear_is_raw_ndjson() -> None:
    """Bit 0 clear is already NDJSON and still has to fit the plain cap."""
    meta = b'{"created_ts":1790002000,"v":1}'
    header = b"OCDA" + bytes((1, 1)) + (0).to_bytes(2, "big") + len(meta).to_bytes(4, "big")
    header += meta + _SALT + _NONCE
    blob = header + AESGCM(file_key(1, _sk(), _SALT)).encrypt(_NONCE, _MANIFEST, header)
    opened = open_archive(blob, _sk())
    assert opened.compressed is False
    assert "".join(opened) == _MANIFEST.decode("utf-8")


def test_seal_roundtrip_with_generated_salt() -> None:
    """A mode-1 seal with a generated salt and nonce opens back to the same line."""
    blob = seal(_MANIFEST, 1, _sk(), created_ts=42)
    opened = open_archive(blob, _sk())
    assert opened.created_ts == 42
    assert "".join(opened) == _MANIFEST.decode("utf-8")


def test_plaintext_is_not_reread() -> None:
    """The streamed plaintext is released after one read."""
    blob = seal(_MANIFEST, 1, _sk(), created_ts=1)
    opened = open_archive(blob, _sk())
    assert "".join(opened) == _MANIFEST.decode("utf-8")
    with pytest.raises(InvalidArchive):
        list(opened)


def test_wrong_key_message_has_no_key_material() -> None:
    """A wrong archive key fails the tag, and neither key appears in the message."""
    wrong = bytes(range(32))
    with pytest.raises(InvalidKeyOrCorruptArchive) as raised:
        list(open_archive(bytes.fromhex(_APPENDIX), wrong))
    message = str(raised.value)
    assert _ARCHIVE_SK not in message
    assert wrong.hex() not in message
    assert "abandon" not in message
    assert isinstance(raised.value, ArchiveError)


def test_archive_sk_rejects_short_nsec() -> None:
    """HKDF is not asked to stretch a key that is not 32 bytes."""
    got = None
    with pytest.raises(InvalidKeyOrCorruptArchive) as raised:
        got = archive_sk_from_nsec(b"\x11" * 31)
    assert got is None
    assert raised.value.code == "invalid_key_or_corrupt_archive"


def test_encode_ocdak_rejects_short_key() -> None:
    """bech32 is not asked to encode a key that is not 32 bytes."""
    short = b"\x02" * 16
    got = None
    with pytest.raises(InvalidKeyOrCorruptArchive) as raised:
        got = encode_ocdak(short)
    assert got is None
    assert short.hex() not in str(raised.value)
    assert raised.value.code == "invalid_key_or_corrupt_archive"


def test_decode_ocdak_rejects_non_string() -> None:
    """A non-string is an archive-key error, not a later attribute error."""
    got = None
    with pytest.raises(InvalidKeyOrCorruptArchive) as raised:
        got = decode_ocdak(cast(str, b"ocdak1qqqq"))
    assert got is None
    assert raised.value.code == "invalid_key_or_corrupt_archive"


def test_file_key_mode1_rejects_short_key() -> None:
    """Mode 1 does not run HKDF on a key that is not 32 bytes."""
    got = None
    with pytest.raises(InvalidKeyOrCorruptArchive) as raised:
        got = file_key(1, b"\x11" * 16, _SALT)
    assert got is None
    assert raised.value.code == "invalid_key_or_corrupt_archive"


def test_file_key_rejects_unknown_mode() -> None:
    """A kdf_mode other than 1 or 2 is unsupported at the file_key boundary."""
    got = None
    with pytest.raises(UnsupportedArchive) as raised:
        got = file_key(3, _sk(), _SALT)
    assert got is None
    assert raised.value.code == "unsupported_archive"


def test_seal_rejects_non_bytes() -> None:
    """Seal refuses a str before it gzips or encrypts."""
    got = None
    with pytest.raises(InvalidArchive) as raised:
        got = seal(cast(bytes, "not-bytes"), 1, _sk(), created_ts=1)
    assert got is None
    assert raised.value.code == "invalid_archive"


def test_seal_rejects_bool_created_ts() -> None:
    """True is an int subclass and is still not a timestamp."""
    got = None
    with pytest.raises(InvalidArchive) as raised:
        got = seal(_MANIFEST, 1, _sk(), created_ts=cast(int, True))
    assert got is None
    assert raised.value.code == "invalid_archive"


def test_seal_rejects_unknown_kdf_before_file_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unknown kdf_mode is refused before file_key, gzip, or AES."""
    def _no_file_key(*_args: object, **_kwargs: object) -> bytes:
        raise AssertionError("file_key was called")

    monkeypatch.setattr("trainer.archive_envelope.file_key", _no_file_key)
    got = None
    with pytest.raises(UnsupportedArchive) as raised:
        got = seal(_MANIFEST, 3, _sk(), created_ts=1)
    assert got is None
    assert raised.value.code == "unsupported_archive"


def test_seal_rejects_plaintext_over_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    """Seal enforces the 64 MiB plain cap without allocating 64 MiB."""
    monkeypatch.setattr("trainer.archive_envelope.MAX_PLAIN_BYTES", 8)
    got = None
    with pytest.raises(ArchiveTooLarge) as raised:
        got = seal(_MANIFEST, 1, _sk(), created_ts=1)
    assert got is None
    assert raised.value.code == "archive_too_large"


def test_seal_rejects_blob_over_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    """Seal drops an encrypted blob that would exceed the 32 MiB archive cap."""
    monkeypatch.setattr("trainer.archive_envelope.MAX_ARCHIVE_BYTES", 32)
    got = None
    with pytest.raises(ArchiveTooLarge) as raised:
        got = seal(_MANIFEST, 1, _sk(), created_ts=1)
    assert got is None
    assert raised.value.code == "archive_too_large"


def test_empty_archive_has_no_manifest() -> None:
    """A gzip of zero bytes has no manifest line and yields nothing."""
    blob = seal(b"", 1, _sk(), created_ts=1)
    got: list[str] = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert str(raised.value) == "archive does not start with a manifest"


def test_first_line_must_be_manifest() -> None:
    """An event on line 1 is not a manifest, and that line is not returned."""
    plain = b'{"type":"event","id":"a"}\n'
    blob = seal(plain, 1, _sk(), created_ts=1)
    got: list[str] = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert str(raised.value) == "archive does not start with a manifest"


def test_manifest_requires_holder_pk() -> None:
    """A manifest object with no holder_pk key is invalid and is not returned."""
    plain = b'{"type":"manifest","v":1}\n'
    blob = seal(plain, 1, _sk(), created_ts=1)
    got: list[str] = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert raised.value.code == "invalid_archive"


def test_open_rejects_non_bytes() -> None:
    """A str is an archive framing error, not a later memoryview error."""
    got = None
    with pytest.raises(InvalidArchive) as raised:
        got = open_archive(cast(bytes, "OCDA"), _sk())
    assert got is None
    assert raised.value.code == "invalid_archive"


def test_scrypt_rejects_non_string(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mode 2 takes a str. Bytes are not encoded, and scrypt is not called."""
    monkeypatch.setattr("trainer.archive_envelope.hashlib.scrypt", _no_scrypt)
    raw = b"12345678"
    got = None
    with pytest.raises(InvalidKeyOrCorruptArchive) as raised:
        got = seal(_MANIFEST, 2, raw, created_ts=1)
    assert got is None
    assert raw.hex() not in str(raised.value)
    assert raised.value.code == "invalid_key_or_corrupt_archive"


def test_seal_rejects_bad_salt_length() -> None:
    """An injected salt that is not 16 bytes is refused before AES."""
    got = None
    with pytest.raises(InvalidArchive) as raised:
        got = seal(_MANIFEST, 1, _sk(), created_ts=1, salt=b"\x00" * 15)
    assert got is None
    assert raised.value.code == "invalid_archive"
    got = None
    with pytest.raises(InvalidArchive):
        got = seal(_MANIFEST, 1, _sk(), created_ts=1, nonce=b"\x00" * 11)
    assert got is None


def test_seal_rejects_meta_over_4096() -> None:
    """A created_ts whose canonical JSON exceeds 4096 bytes is not sealed."""
    got = None
    with pytest.raises(InvalidArchive) as raised:
        got = seal(_MANIFEST, 1, _sk(), created_ts=10**4100)
    assert got is None
    assert raised.value.code == "invalid_archive"


def test_open_rejects_truncated_framing() -> None:
    """A buffer shorter than the fixed header is truncated, not a bad magic byte."""
    got = None
    with pytest.raises(InvalidArchive) as raised:
        got = open_archive(b"", _sk())
    assert got is None
    assert str(raised.value) == "archive is truncated"
    assert raised.value.code == "invalid_archive"


def test_truncated_after_header_is_invalid() -> None:
    """A complete header whose tag is cut short is truncated, not a bad key."""
    meta = b'{"created_ts":1,"v":1}'
    blob = _header_bytes(meta, flags=1) + b"\x00" * 8
    assert len(blob) >= 56
    assert len(blob) < len(_header_bytes(meta, flags=1)) + 16
    got = None
    with pytest.raises(InvalidArchive) as raised:
        got = open_archive(blob, _sk())
    assert got is None
    assert str(raised.value) == "archive is truncated"


def test_meta_rejects_invalid_json() -> None:
    """Meta that is not JSON is invalid before the tag is checked."""
    blob = _header_bytes(b"{", flags=1) + b"\x00" * 16
    got = None
    with pytest.raises(InvalidArchive) as raised:
        got = open_archive(blob, _sk())
    assert got is None
    assert str(raised.value) == "archive header is not valid"
    assert "not-json" not in str(raised.value)


def test_meta_v_must_be_one() -> None:
    """meta.v other than 1 is unsupported, and the payload is not returned."""
    blob = _framed(b'{"created_ts":1,"v":2}', _MANIFEST, flags=0)
    got: list[str] = []
    with pytest.raises(UnsupportedArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert raised.value.code == "unsupported_archive"


def test_meta_created_ts_must_be_int() -> None:
    """JSON true is a bool, not a timestamp, and the payload is not returned."""
    blob = _framed(b'{"created_ts":true,"v":1}', _MANIFEST, flags=0)
    got: list[str] = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert str(raised.value) == "archive header is not valid"


def test_raw_plaintext_over_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bit 0 clear still refuses a payload over the plain cap, before any line is yielded."""
    monkeypatch.setattr("trainer.archive_envelope.MAX_PLAIN_BYTES", 8)
    blob = _framed(b'{"created_ts":1,"v":1}', _MANIFEST, flags=0)
    got: list[str] = []
    with pytest.raises(ArchiveTooLarge) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert raised.value.code == "archive_too_large"


def test_truncated_gzip_is_invalid() -> None:
    """A gzip member that never reaches eof is an invalid payload and yields nothing."""
    raw = _gzip_bytes(_MANIFEST)[:8]
    blob = _framed(b'{"created_ts":1,"v":1}', raw, flags=1)
    got: list[str] = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert str(raised.value) == "archive payload is not valid"


def test_garbage_payload_is_invalid() -> None:
    """Bytes that are not gzip fail in zlib and yield nothing."""
    blob = _framed(b'{"created_ts":1,"v":1}', b"not-a-gzip-payload!!", flags=1)
    got: list[str] = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert str(raised.value) == "archive payload is not valid"


def test_decompress_stall_is_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    """A decompress that returns the same input with no output is refused."""
    class _Stall:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            self.eof = False
            self.unconsumed_tail = b""
            self.calls = 0

        def decompress(self, data: bytes, max_length: int = -1) -> bytes:
            self.calls += 1
            if self.calls == 1:
                self.unconsumed_tail = bytes(data)
                return b""
            self.eof = True
            self.unconsumed_tail = b""
            return _MANIFEST

    blob = _framed(b'{"created_ts":1,"v":1}', _gzip_bytes(_MANIFEST), flags=1)
    monkeypatch.setattr("trainer.archive_envelope.zlib.decompressobj", _Stall)
    got: list[str] = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert str(raised.value) == "archive payload is not valid"


def test_corrupt_trailer_at_plain_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    """A checksum error on the one-byte lookahead at the plain cap is invalid, not too-large."""
    monkeypatch.setattr("trainer.archive_envelope.MAX_PLAIN_BYTES", 199)
    raw = bytearray(_gzip_bytes(b"C" * 200))
    raw[-1] ^= 0x5A
    blob = _framed(b'{"created_ts":1,"v":1}', bytes(raw), flags=1)
    got: list[str] = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert str(raised.value) == "archive payload is not valid"
    assert raised.value.code == "invalid_archive"


def test_line_cap_stops_mid_line(monkeypatch: pytest.MonkeyPatch) -> None:
    """A line over the cap is refused as soon as the buffer exceeds it, before the newline."""
    monkeypatch.setattr("trainer.archive_envelope.MAX_LINE_BYTES", 80)
    monkeypatch.setattr("trainer.archive_envelope._CHUNK", 40)
    pulled = {"n": 0}
    real = envelope._capped_plain

    def counting(payload: bytes, compressed: bool) -> Iterator[bytes]:
        for chunk in real(payload, compressed):
            pulled["n"] += len(chunk)
            yield chunk

    monkeypatch.setattr("trainer.archive_envelope._capped_plain", counting)
    plain = b'{"type":"event","pad":"' + (b"x" * 400) + b'"}\n'
    blob = _framed(b'{"created_ts":1,"v":1}', plain, flags=0)
    got: list[str] = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert raised.value.code == "invalid_archive"
    assert pulled["n"] < len(plain)


def test_line_must_be_json_object() -> None:
    """Non-UTF-8 and non-JSON lines are invalid and yield nothing.

    A file that is only a newline has no manifest: blank lines are skipped, the
    same rule the restore parser uses.
    """
    for plain in (b"\xff\n", b"{not\n"):
        blob = seal(plain, 1, _sk(), created_ts=1)
        got: list[str] = []
        with pytest.raises(InvalidArchive) as raised:
            got.extend(open_archive(blob, _sk()))
        assert got == []
        assert str(raised.value) == "archive line is not a json object"
    blank = seal(b"\n", 1, _sk(), created_ts=1)
    got = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blank, _sk()))
    assert got == []
    assert str(raised.value) == "archive does not start with a manifest"


def test_holder_pk_is_lowercase_hex() -> None:
    """holder_pk is 64 lowercase hex characters, matching ocd_verify.is_hex64."""
    pk = "e8bcf3823669444d0b49ad45d65088635d9fd8500a75b5f20b59abefa56a144f"
    bad = "E" + pk[1:]
    plain_bad = ('{"holder_pk":"%s","type":"manifest","v":1}\n' % bad).encode()
    blob = seal(plain_bad, 1, _sk(), created_ts=1)
    got: list[str] = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert bad not in str(raised.value)
    assert raised.value.code == "invalid_archive"
    plain_ok = ('{"holder_pk":"%s","type":"manifest","v":1}\n' % pk).encode()
    assert "".join(open_archive(seal(plain_ok, 1, _sk(), created_ts=1), _sk())) == plain_ok.decode()


def test_second_manifest_is_rejected() -> None:
    """A second manifest line is invalid and is not yielded. The first line already was."""
    second = (
        b'{"holder_pk":"abababababababababababababababababababababababababababababababab",'
        b'"type":"manifest","v":1}\n'
    )
    plain = _MANIFEST + second
    blob = seal(plain, 1, _sk(), created_ts=1)
    got: list[str] = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert raised.value.code == "invalid_archive"
    assert got == [_MANIFEST.decode()]


def test_open_peak_is_one_payload_buffer() -> None:
    """A 32 MiB-class open does not allocate a second copy of the archive."""
    blob = _near_cap_archive()
    assert 30 * 1024 * 1024 < len(blob) <= MAX_ARCHIVE_BYTES
    tracemalloc.start()
    try:
        opened = open_archive(blob, _sk())
        count = 0
        for _line in opened:
            count += 1
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert count > 1
    # The decrypted payload is about len(blob). Another full copy would add ~32 MiB.
    assert peak < len(blob) + 8 * 1024 * 1024, peak


def _gzip_bytes(data: bytes) -> bytes:
    comp = zlib.compressobj(wbits=16 + zlib.MAX_WBITS)
    return comp.compress(data) + comp.flush()


def _header_bytes(meta: bytes, *, flags: int, mode: int = 1) -> bytes:
    return b"".join((
        b"OCDA",
        bytes((1, mode)),
        flags.to_bytes(2, "big"),
        len(meta).to_bytes(4, "big"),
        meta,
        _SALT,
        _NONCE,
    ))


def _framed(meta: bytes, payload: bytes, *, flags: int, mode: int = 1) -> bytes:
    header = _header_bytes(meta, flags=flags, mode=mode)
    return header + AESGCM(file_key(mode, _sk(), _SALT)).encrypt(_NONCE, payload, header)


def _near_cap_archive() -> bytes:
    """Uncompressed NDJSON whose ciphertext sits just under the 32 MiB cap.

    Hex does not shrink, and bit 0 is clear, so the ciphertext stays that large.
    """
    meta = b'{"created_ts":1,"v":1}'
    hex_len = MAX_ARCHIVE_BYTES - (40 + len(meta) + 16 + 64 * 1024)
    hex_len -= hex_len % 2
    chars = secrets.token_hex(hex_len // 2)
    parts: list[bytes] = [_MANIFEST]
    step = 60000
    for start in range(0, len(chars), step):
        piece = chars[start:start + step].encode()
        parts.append(b'{"type":"event","pad":"' + piece + b'"}\n')
    return _framed(meta, b"".join(parts), flags=0)


def _mode2_header() -> bytes:
    meta = b'{"created_ts":1,"v":1}'
    return (
        b"OCDA"
        + bytes((1, 2))
        + (1).to_bytes(2, "big")
        + len(meta).to_bytes(4, "big")
        + meta
        + _SALT
        + _NONCE
        + b"\x00" * 16
    )


def _gzip_over_plain_cap() -> bytes:
    """Highly compressible NDJSON whose inflated size is just over 64 MiB."""
    comp = zlib.compressobj(wbits=16 + zlib.MAX_WBITS)
    line = b'{"type":"event","pad":"' + (b"0" * 60000) + b'"}\n'
    parts = [comp.compress(_MANIFEST)]
    inflated = len(_MANIFEST)
    while inflated <= MAX_PLAIN_BYTES:
        parts.append(comp.compress(line))
        inflated += len(line)
    parts.append(comp.flush())
    return b"".join(parts)


def _seal_precompressed(gzip_payload: bytes) -> bytes:
    """Build one real mode-1 envelope whose AES plaintext is an already-gzipped bomb."""
    meta = b'{"created_ts":1,"v":1}'
    header = b"OCDA" + bytes((1, 1)) + (1).to_bytes(2, "big") + len(meta).to_bytes(4, "big")
    header += meta + _SALT + _NONCE
    return header + AESGCM(file_key(1, _sk(), _SALT)).encrypt(_NONCE, gzip_payload, header)


def test_utf16_line_is_invalid_archive() -> None:
    """json.loads on bytes would accept UTF-16. The line is strict UTF-8 first."""
    plain = '{"type":"manifest","v":1,"holder_pk":null}\n'.encode("utf-16")
    blob = seal(plain, 1, _sk(), created_ts=1)
    got: list[str] = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert raised.value.code == "invalid_archive"


def test_bom_line_is_invalid_archive() -> None:
    """A UTF-8 BOM is not stripped. The line is not a JSON object."""
    plain = b'\xef\xbb\xbf{"type":"manifest","v":1,"holder_pk":null}\n'
    blob = seal(plain, 1, _sk(), created_ts=1)
    got: list[str] = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert raised.value.code == "invalid_archive"


def test_nested_envelope_line_is_invalid_archive(monkeypatch: pytest.MonkeyPatch) -> None:
    """A deeply nested JSON line is InvalidArchive, not a raw RecursionError."""
    monkeypatch.setattr(envelope, "MAX_LINE_BYTES", 400_000)
    n = 80_000
    plain = (
        b'{"type":"manifest","v":' + (b"[" * n) + b"1" + (b"]" * n)
        + b',"holder_pk":null}\n'
    )
    blob = seal(plain, 1, _sk(), created_ts=1)
    got: list[str] = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert raised.value.code == "invalid_archive"


def test_huge_int_envelope_line_is_invalid_archive() -> None:
    """A 5000-digit integer is InvalidArchive, not a raw ValueError."""
    plain = b'{"type":"manifest","v":1,"holder_pk":null,"pad":' + (b"9" * 5000) + b"}\n"
    blob = seal(plain, 1, _sk(), created_ts=1)
    got: list[str] = []
    with pytest.raises(InvalidArchive) as raised:
        got.extend(open_archive(blob, _sk()))
    assert got == []
    assert raised.value.code == "invalid_archive"


def test_interior_cr_is_one_line_in_s1_and_s2(tmp_path: Path) -> None:
    """S1 and S2 split on LF only. An interior CR stays inside the one manifest line.

    A blank line between records is skipped by both. A file that is only a newline
    still has no manifest.
    """
    from trainer.stats.restore_events import restore_archive
    from trainer.stats.store import StatsStore

    plain = b'{"type":"manifest",\r"v":1,"holder_pk":null,"created_ts":1}\n'
    opened = list(open_archive(seal(plain, 1, _sk(), created_ts=1), _sk()))
    assert len(opened) == 1
    assert "\r" in opened[0]
    out = tmp_path / "cr"
    out.mkdir()
    store = StatsStore(str(out))
    try:
        report = restore_archive(store, plain)
        assert report.unknown_types == 0
        assert report.skipped_invalid == 0
    finally:
        store.close()
    blank = (
        b'{"holder_pk":null,"type":"manifest","v":1,"created_ts":1}\n'
        b"\n"
        b'{"type":"mm","gid":"g1","throws":[]}\n'
    )
    lines = list(open_archive(seal(blank, 1, _sk(), created_ts=1), _sk()))
    assert len(lines) == 2
    assert lines[0].startswith('{"holder_pk":null')
    out2 = tmp_path / "blank"
    out2.mkdir()
    store2 = StatsStore(str(out2))
    try:
        second = restore_archive(store2, blank)
        assert second.unknown_types == 0
    finally:
        store2.close()
