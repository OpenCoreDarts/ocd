"""`.ocd-archive` v1 envelope: key derivation, framing, and decrypt.

Pure module. No files, no network, no logs, no process-wide state. Callers pass bytes
and strings and get bytes and strings back. Key material is never put in an exception
message.

Wire layout and HKDF inputs follow the archive design. `meta_json` is sorted-key JSON
(`created_ts` then `v`), which is the appendix header, not the prose order.
Bech32 stays `trainer.identity`. scrypt parameters match the key seal;
this module does not call `backup.seal`.

Decrypt reads the caller's buffer through a memoryview and does not copy it, except with
an old cryptography library that takes only bytes. AES-GCM
returns the decrypted payload, which is held until the one-pass read. Gzip output is
streamed in chunks under a 64 MiB cap and is not assembled into one buffer. Unknown
record types are counted and omitted. The record schema itself belongs to the restore
and export steps.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import zlib
from collections.abc import Iterator
from typing import cast

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from trainer.archive_limits import MAX_ARCHIVE_BYTES
from trainer.identity import bech32_decode, bech32_encode, from_mnemonic

MAX_PLAIN_BYTES = 64 * 1024 * 1024
MAX_META_BYTES = 4096
MAX_LINE_BYTES = 64 * 1024
MIN_PASSPHRASE_CHARS = 8

_ARCHIVE_SALT = b"ocd-archive-salt-v1"
_ARCHIVE_INFO = b"ocd/archive/v1"
_FILE_INFO = b"ocd/archive-file/v1"
_KNOWN_TYPES = frozenset({"manifest", "event", "mm", "legacy"})
# Same alphabet as trainer.ocd_verify.is_hex64: 64 lowercase hex, or null.
_HEX = frozenset("0123456789abcdef")
_CHUNK = 64 * 1024


class ArchiveError(Exception):
    """Base error. `code` is what an archive route maps onto its HTTP body."""

    code = "invalid_archive"


class UnsupportedArchive(ArchiveError):
    code = "unsupported_archive"


class InvalidArchive(ArchiveError):
    code = "invalid_archive"


class InvalidKeyOrCorruptArchive(ArchiveError):
    code = "invalid_key_or_corrupt_archive"


class ArchiveTooLarge(ArchiveError):
    code = "archive_too_large"


class PassphraseTooShort(ArchiveError):
    code = "passphrase_too_short"


def archive_sk_from_nsec(nsec: bytes) -> bytes:
    """HKDF-SHA256 of a 32-byte nsec. Salt `ocd-archive-salt-v1`, info `ocd/archive/v1`."""
    if not isinstance(nsec, (bytes, bytearray)) or len(nsec) != 32:
        raise InvalidKeyOrCorruptArchive("invalid key or corrupt archive")
    return _hkdf(bytes(nsec), _ARCHIVE_SALT, _ARCHIVE_INFO)


def archive_sk_from_mnemonic(mnemonic: str) -> bytes:
    """Derive `archive_sk` from 12 or 24 words. The words are not retained here."""
    ident = from_mnemonic(mnemonic)
    nsec = bech32_decode("nsec", ident.nsec)
    return archive_sk_from_nsec(nsec)


def encode_ocdak(archive_sk: bytes) -> str:
    """Bech32 `ocdak1…` for a 32-byte archive key."""
    if not isinstance(archive_sk, (bytes, bytearray)) or len(archive_sk) != 32:
        raise InvalidKeyOrCorruptArchive("invalid archive key")
    return bech32_encode("ocdak", bytes(archive_sk))


def decode_ocdak(text: str) -> bytes:
    """Decode `ocdak1…`. Wrong hrp, bad checksum, or a payload that is not 32 bytes."""
    if not isinstance(text, str):
        raise InvalidKeyOrCorruptArchive("invalid archive key")
    try:
        raw = bech32_decode("ocdak", text.strip())
    except ValueError:
        raise InvalidKeyOrCorruptArchive("invalid archive key") from None
    if len(raw) != 32:
        raise InvalidKeyOrCorruptArchive("invalid archive key")
    return raw


def file_key(kdf_mode: int, key_or_passphrase: bytes | str, file_salt: bytes) -> bytes:
    """Per-file AES key. Mode 1 is HKDF(`archive_sk`); mode 2 is scrypt(passphrase)."""
    salt = _salt16(file_salt)
    if kdf_mode == 1:
        if not isinstance(key_or_passphrase, (bytes, bytearray)) or len(key_or_passphrase) != 32:
            raise InvalidKeyOrCorruptArchive("invalid key or corrupt archive")
        return _hkdf(bytes(key_or_passphrase), salt, _FILE_INFO)
    if kdf_mode == 2:
        return _scrypt_key(key_or_passphrase, salt)
    raise UnsupportedArchive("unsupported archive")


def seal(
    plaintext_ndjson: bytes,
    kdf_mode: int,
    key_or_passphrase: bytes | str,
    *,
    created_ts: int,
    salt: bytes | None = None,
    nonce: bytes | None = None,
) -> bytes:
    """Encrypt one NDJSON payload. `salt` and `nonce` are injected only to replay the appendix."""
    if not isinstance(plaintext_ndjson, (bytes, bytearray)):
        raise InvalidArchive("archive plaintext must be bytes")
    if isinstance(created_ts, bool) or not isinstance(created_ts, int):
        raise InvalidArchive("archive header is not valid")
    if kdf_mode not in (1, 2):
        raise UnsupportedArchive("unsupported archive")
    if len(plaintext_ndjson) > MAX_PLAIN_BYTES:
        raise ArchiveTooLarge("decompressed archive is larger than 64 MiB")
    file_salt = _exact(salt, 16) if salt is not None else secrets.token_bytes(16)
    file_nonce = _exact(nonce, 12) if nonce is not None else secrets.token_bytes(12)
    meta = _meta_bytes(created_ts)
    # Passphrase length is checked inside file_key, before scrypt and before gzip.
    derived = file_key(kdf_mode, key_or_passphrase, file_salt)
    payload = _gzip(plaintext_ndjson)
    header = _header(kdf_mode, 0x0001, meta, file_salt, file_nonce)
    try:
        ciphertext = AESGCM(derived).encrypt(file_nonce, payload, header)
    finally:
        del derived
    blob = header + ciphertext
    if len(blob) > MAX_ARCHIVE_BYTES:
        raise ArchiveTooLarge("archive is larger than 32 MiB")
    return blob


class OpenedArchive:
    """One authenticated archive. Iterating yields kept NDJSON lines, newlines included.

    Unknown record types increment `skipped_unknown` and are not yielded. The decrypted
    payload can be read once and is dropped when iteration finishes.
    """

    def __init__(
        self,
        payload: bytes,
        compressed: bool,
        created_ts: int,
        v: int,
        kdf_mode: int,
    ) -> None:
        self.created_ts = created_ts
        self.v = v
        self.kdf_mode = kdf_mode
        self.compressed = compressed
        self.skipped_unknown = 0
        self._payload: bytes | None = payload

    def __iter__(self) -> Iterator[str]:
        payload = self._payload
        if payload is None:
            raise InvalidArchive("archive plaintext was already read")
        self._payload = None
        try:
            yield from self._lines(payload)
        finally:
            del payload

    def _lines(self, payload: bytes) -> Iterator[str]:
        index = 0
        for line in _split_lines(_capped_plain(payload, self.compressed)):
            text = self._take(line, index)
            if text == "":
                continue
            index += 1
            if text is not None:
                yield text
        if index == 0:
            raise InvalidArchive("archive does not start with a manifest")

    def _take(self, line: bytes, index: int) -> str | None:
        body = line[:-1] if line.endswith(b"\n") else line
        if body.endswith(b"\r"):
            body = body[:-1]
        if body.strip() == b"":
            return ""
        obj = _json_object(body)
        typ = obj.get("type")
        if index == 0 and typ != "manifest":
            raise InvalidArchive("archive does not start with a manifest")
        if typ == "manifest":
            if index != 0:
                raise InvalidArchive("archive manifest is not valid")
            if "holder_pk" not in obj:
                raise InvalidArchive("archive manifest is not valid")
            _check_holder_pk(obj["holder_pk"])
        if not isinstance(typ, str) or typ not in _KNOWN_TYPES:
            self.skipped_unknown += 1
            return None
        # The body was decoded as strict UTF-8 before json.loads. Put that line back.
        return line.decode("utf-8")


def open_archive(blob: bytes, key_or_passphrase: bytes | str) -> OpenedArchive:
    """Check the framing limits, verify the tag, and return a one-pass line iterator.

    The archive buffer is read through a memoryview and is copied only for an old
    cryptography library. AES-GCM returns
    the decrypted payload, which the result holds until the one-pass read. Gzip output,
    when bit 0 is set, is produced in chunks under the 64 MiB cap and is not assembled
    into one buffer.
    """
    if not isinstance(blob, (bytes, bytearray)):
        raise InvalidArchive("archive is not a byte string")
    payload, compressed, created_ts, v, kdf_mode = _authenticated_payload(
        memoryview(blob), key_or_passphrase
    )
    return OpenedArchive(payload, compressed, created_ts, v, kdf_mode)


def _hkdf(ikm: bytes, salt: bytes, info: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=info).derive(ikm)


def _scrypt_key(passphrase: bytes | str, salt: bytes) -> bytes:
    if not isinstance(passphrase, str):
        raise InvalidKeyOrCorruptArchive("invalid key or corrupt archive")
    if len(passphrase) < MIN_PASSPHRASE_CHARS:
        raise PassphraseTooShort("passphrase must be at least 8 characters")
    return hashlib.scrypt(
        passphrase.encode("utf-8"),
        salt=salt,
        n=2**15,
        r=8,
        p=1,
        dklen=32,
        maxmem=64 * 1024 * 1024,
    )


def _salt16(file_salt: bytes) -> bytes:
    return _exact(file_salt, 16)


def _exact(value: bytes | None, size: int) -> bytes:
    if not isinstance(value, (bytes, bytearray)) or len(value) != size:
        raise InvalidArchive("archive header is not valid")
    return bytes(value)


def _meta_bytes(created_ts: int) -> bytes:
    raw = json.dumps(
        {"created_ts": created_ts, "v": 1},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    if len(raw) > MAX_META_BYTES:
        raise InvalidArchive("archive header is not valid")
    return raw


def _gzip(plain: bytes | bytearray) -> bytes:
    comp = zlib.compressobj(wbits=16 + zlib.MAX_WBITS)
    return comp.compress(plain) + comp.flush()


def _header(kdf_mode: int, flags: int, meta: bytes, file_salt: bytes, nonce: bytes) -> bytes:
    return b"".join((
        b"OCDA",
        bytes((1, kdf_mode)),
        flags.to_bytes(2, "big"),
        len(meta).to_bytes(4, "big"),
        meta,
        file_salt,
        nonce,
    ))


def _authenticated_payload(
    blob: memoryview, key_or_passphrase: bytes | str
) -> tuple[bytes, bool, int, int, int]:
    if len(blob) > MAX_ARCHIVE_BYTES:
        raise ArchiveTooLarge("archive is larger than 32 MiB")
    if len(blob) < 40 + 16:
        raise InvalidArchive("archive is truncated")
    if blob[:4] != b"OCDA":
        raise UnsupportedArchive("unsupported archive")
    version = blob[4]
    kdf_mode = blob[5]
    if version != 1 or kdf_mode not in (1, 2):
        raise UnsupportedArchive("unsupported archive")
    flags = int.from_bytes(blob[6:8], "big")
    if flags & ~0x0001:
        raise UnsupportedArchive("unsupported archive")
    meta_len = int.from_bytes(blob[8:12], "big")
    if meta_len > MAX_META_BYTES:
        raise InvalidArchive("archive header is not valid")
    header_len = 40 + meta_len
    if len(blob) < header_len + 16:
        raise InvalidArchive("archive is truncated")
    # json.loads does not accept memoryview. Meta is at most 4096 bytes.
    created_ts, v = _parse_meta(bytes(blob[12:12 + meta_len]))
    salt = bytes(blob[12 + meta_len:28 + meta_len])
    nonce = bytes(blob[28 + meta_len:header_len])
    aad = bytes(blob[:header_len])
    payload = _decrypt(kdf_mode, key_or_passphrase, salt, nonce, aad, blob[header_len:])
    return payload, bool(flags & 0x0001), created_ts, v, kdf_mode


def _open_sealed(aes: AESGCM, nonce: bytes, ciphertext: memoryview, aad: bytes) -> bytes:
    """Decrypt without a copy where the library allows it. cryptography 38 (Debian 12) takes only bytes."""
    try:
        return aes.decrypt(nonce, ciphertext, aad)
    except TypeError:
        return aes.decrypt(nonce, bytes(ciphertext), aad)


def _decrypt(
    kdf_mode: int,
    key_or_passphrase: bytes | str,
    salt: bytes,
    nonce: bytes,
    aad: bytes,
    ciphertext: memoryview,
) -> bytes:
    derived = file_key(kdf_mode, key_or_passphrase, salt)
    try:
        return _open_sealed(AESGCM(derived), nonce, ciphertext, aad)
    except InvalidTag:
        raise InvalidKeyOrCorruptArchive("invalid key or corrupt archive") from None
    finally:
        del derived


def _parse_meta(raw: bytes) -> tuple[int, int]:
    try:
        parsed = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise InvalidArchive("archive header is not valid") from None
    if not isinstance(parsed, dict) or set(parsed) != {"v", "created_ts"}:
        raise InvalidArchive("archive header is not valid")
    version = cast(object, parsed["v"])
    created = cast(object, parsed["created_ts"])
    if isinstance(version, bool) or version != 1:
        raise UnsupportedArchive("unsupported archive")
    if isinstance(created, bool) or not isinstance(created, int):
        raise InvalidArchive("archive header is not valid")
    return created, 1


def _capped_plain(payload: bytes, compressed: bool) -> Iterator[bytes]:
    if not compressed:
        if len(payload) > MAX_PLAIN_BYTES:
            raise ArchiveTooLarge("decompressed archive is larger than 64 MiB")
        view = memoryview(payload)
        for start in range(0, len(view), _CHUNK):
            yield bytes(view[start:start + _CHUNK])
        return
    yield from _gunzip_capped(payload)


def _gunzip_capped(payload: bytes) -> Iterator[bytes]:
    """Yield gzip output in chunks. Refuse a stream that does not finish or would pass 64 MiB."""
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    produced = 0
    view = memoryview(payload)
    offset = 0
    pending: bytes | memoryview = b""
    try:
        while offset < len(view) or pending:
            room = MAX_PLAIN_BYTES - produced
            if room <= 0:
                if _ends_without_more_plain(dec, pending, view, offset):
                    return
                raise ArchiveTooLarge("decompressed archive is larger than 64 MiB")
            if pending:
                src: bytes | memoryview = pending
                pending = b""
            else:
                nxt = min(offset + _CHUNK, len(view))
                src = view[offset:nxt]
                offset = nxt
            out = dec.decompress(src, room if room < _CHUNK else _CHUNK)
            nxt_pending = dec.unconsumed_tail
            if out:
                produced += len(out)
                pending = nxt_pending
                yield out
                continue
            if dec.eof:
                return
            # The same input back, with no output, would spin if it were fed again.
            if nxt_pending and bytes(nxt_pending) == bytes(src):
                break
            if not nxt_pending:
                continue
            pending = nxt_pending
        if not dec.eof:
            raise InvalidArchive("archive payload is not valid")
    except zlib.error:
        raise InvalidArchive("archive payload is not valid") from None


def _ends_without_more_plain(
    dec: zlib._Decompress,
    pending: bytes | memoryview,
    view: memoryview,
    offset: int,
) -> bool:
    """True when the gzip stream is finished and no further plaintext byte exists."""
    src: bytes | memoryview = pending if pending else b""
    fed_rest = False
    try:
        for _ in range(6):
            if not src and not fed_rest and offset < len(view):
                src = view[offset:]
                fed_rest = True
            extra = dec.decompress(src if src else b"", 1)
            src = dec.unconsumed_tail
            if extra:
                return False
            if dec.eof:
                return True
    except zlib.error:
        raise InvalidArchive("archive payload is not valid") from None
    return False


def _split_lines(chunks: Iterator[bytes]) -> Iterator[bytes]:
    buf = bytearray()
    for chunk in chunks:
        buf.extend(chunk)
        while True:
            nl = buf.find(b"\n")
            if nl < 0:
                break
            if nl + 1 > MAX_LINE_BYTES:
                raise InvalidArchive("archive line is too long")
            line = bytes(buf[:nl + 1])
            del buf[:nl + 1]
            yield line
        if len(buf) > MAX_LINE_BYTES:
            raise InvalidArchive("archive line is too long")
    if buf:
        yield bytes(buf)


def _json_object(body: bytes) -> dict[str, object]:
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        raise InvalidArchive("archive line is not a json object") from None
    try:
        # json.loads(bytes) sniffs UTF-16/32 and strips a BOM. The decode above
        # is the check: only strict UTF-8 reaches the parser.
        parsed = json.loads(text)
    except (json.JSONDecodeError, RecursionError, ValueError, OverflowError):
        raise InvalidArchive("archive line is not a json object") from None
    if not isinstance(parsed, dict):
        raise InvalidArchive("archive line is not a json object")
    # JSON object keys are strings. json.loads does not produce any other key type.
    return cast(dict[str, object], parsed)


def _check_holder_pk(value: object) -> None:
    if value is None:
        return
    if type(value) is str and len(value) == 64 and all(c in _HEX for c in value):
        return
    raise InvalidArchive("archive manifest is not valid")
