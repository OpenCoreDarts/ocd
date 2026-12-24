"""The board's signing key K.

One secp256k1 key per board, in ``<out_dir>/.rig-key`` as ``nsec1…``, created at
mode 0600. ``load_or_create`` never replaces a file that is already there. A keys
restore installs the archive's key whenever the key plan installs; the previous
file is kept under ``replaced-*/``. ``sign`` returns one NIP-01 event and
refuses every other shape: kinds 1701, 1706, 1703 and 1716, and kind 27235 only for
``POST <indexer>/v1/rigs/key``. The secret is never logged.
"""
from __future__ import annotations

import os
import re
import secrets
import time

from trainer import identity, ocd_verify

_BOARD_KINDS = frozenset({1701, 1706, 1703, 1716})
_BIND_KIND = 27235
_BIND_SUFFIX = "/v1/rigs/key"
_REFUSED = "rig key will not sign this"
# First time this board showed the key it holds now. Public: the pubkey and a unix second.
# Not the key file's creation time — a keys import would make that the restore time.
_ADVERTISED = ".rig-key-advertised"
_PUB_RE = re.compile(r"^[0-9a-f]{64}$")


class RigKey:
    """A board key that is already on disk. Holds the secret; ``repr`` does not."""

    def __init__(self, ident: identity.Identity) -> None:
        self._ident = ident

    def __repr__(self) -> str:
        return "RigKey()"

    @property
    def pubkey(self) -> str:
        """64 lower-case hex, x-only (BIP-340)."""
        return self._ident.pubkey_xonly.hex()

    def sign(self, kind: int, tags: list[list[str]], content: str,
             created_at: int) -> dict[str, object]:
        """One NIP-01 event. Refuses every kind this key is not allowed to sign."""
        copied = _copy_tags(tags)
        if copied is None or type(kind) is not int or type(content) is not str \
                or type(created_at) is not int or created_at < 0 \
                or not _kind_allowed(kind, copied):
            raise ValueError(_REFUSED)
        pubkey = self.pubkey
        body: dict[str, object] = {
            "pubkey": pubkey, "created_at": created_at, "kind": kind,
            "tags": copied, "content": content,
        }
        eid = ocd_verify.event_id(body)
        return {
            "id": eid, "pubkey": pubkey, "created_at": created_at, "kind": kind,
            "tags": copied, "content": content, "sig": self._ident.sign(bytes.fromhex(eid)),
        }


def load(out_dir: str) -> RigKey | None:
    """The board's key if it is already on disk. Never creates one.

    ``None`` when the crypto libraries are missing or the file is absent. A damaged
    file is not replaced: the error is the same one ``load_or_create`` raises.
    """
    if not identity.AVAILABLE:
        return None
    path = os.path.join(out_dir, ".rig-key")
    if not os.path.lexists(path):
        return None
    return _load(path)


def advertise(out_dir: str) -> str | None:
    """This board's public key, creating K the first time it is shown.

    ``None`` when there is no key to show: crypto is missing (nothing is written, and
    nothing is logged — a poll must not repeat that line), or the file on disk does
    not parse (it is left as it is). The first successful show of a pubkey writes
    ``.rig-key-advertised`` (that pubkey and the unix time). A later show of the same
    pubkey leaves the time. The secret is never returned and never logged.
    """
    if not identity.AVAILABLE:
        return None
    try:
        key = load_or_create(out_dir)
    except (OSError, ValueError):
        return None
    if key is None:
        return None
    _note_advertise(out_dir, key.pubkey)
    return key.pubkey


def read_advertised(out_dir: str) -> tuple[str, int] | None:
    """``(pubkey, unix time)`` when the file has both. ``None`` when it is missing or unreadable.

    Does not create a key and does not look at the key file. A time that is not a
    unix second, or a pubkey that is not 64 lower-case hex, is unreadable.
    """
    path = os.path.join(out_dir, _ADVERTISED)
    try:
        text = open(path, encoding="utf-8").read()
    except (OSError, UnicodeError):
        return None
    lines = text.splitlines()
    if len(lines) != 2 or not _PUB_RE.fullmatch(lines[0]) or not lines[1].isdigit():
        return None
    if len(lines[1]) > 16:
        return None
    return lines[0], int(lines[1])


def current_advertised_at(out_dir: str) -> int | None:
    """Unix time of the first advertise of the key now on disk.

    ``None`` when the record is missing, unreadable, or names a different pubkey.
    Does not create a key, and does not fall back to the key file's creation time.
    """
    try:
        key = load(out_dir)
    except (OSError, ValueError):
        return None
    rec = read_advertised(out_dir)
    if key is None or rec is None or rec[0] != key.pubkey:
        return None
    return rec[1]


def _note_advertise(out_dir: str, pubkey: str) -> None:
    """Write the record the first time this pubkey is shown. A later show leaves the time."""
    rec = read_advertised(out_dir)
    if rec is not None and rec[0] == pubkey:
        return
    path = os.path.join(out_dir, _ADVERTISED)
    body = "%s\n%d\n" % (pubkey, int(time.time()))
    tmp = path + ".tmp"
    try:
        fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
        os.replace(tmp, path)
        os.chmod(path, 0o644)
    except OSError:
        return


def load_or_create(out_dir: str) -> RigKey | None:
    """The board's key, creating it the first time.

    ``None`` when the crypto libraries are missing: one log line, and nothing is
    written. A file that is already there and does not parse is left as it is.
    """
    if not identity.AVAILABLE:
        print("[rig-key] crypto libraries are missing; no board key", flush=True)
        return None
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, ".rig-key")
    if os.path.lexists(path):
        loaded = _load(path)
        if loaded is not None:
            return loaded
    return _create(path)


def _random_identity() -> identity.Identity:
    while True:
        raw = secrets.token_bytes(32)
        try:
            return identity.from_nsec(identity.bech32_encode("nsec", raw))
        except ValueError:
            continue


def _load(path: str) -> RigKey | None:
    """The key in ``path``, or ``None`` when the file is not there.

    A damaged or unreadable file is not replaced.
    """
    try:
        text = open(path, encoding="utf-8").read()
    except FileNotFoundError:
        return None
    except OSError as e:
        print("[rig-key] board key could not be read (%s) and was not replaced" % e, flush=True)
        raise
    try:
        ident = identity.from_nsec(text)
    except ValueError:
        print("[rig-key] board key file is damaged and was not replaced", flush=True)
        raise ValueError("rig key file is damaged") from None
    return RigKey(ident)


def stage_next(out_dir: str) -> RigKey:
    """A replacement key at ``.rig-key-next``, created once, mode 0600.

    Not the live key: ``load`` reads ``.rig-key`` only. A file already there is reused,
    so a restart between the pass ends and the retirement does not mint a second key.
    """
    if not identity.AVAILABLE:
        raise ValueError("rig key file is damaged")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, ".rig-key-next")
    if os.path.lexists(path):
        loaded = _load(path)
        if loaded is None:
            raise ValueError("rig key file is damaged")
        return loaded
    return _create(path)


def adopt_next(out_dir: str, new_pk: str) -> None:
    """Install ``.rig-key-next`` as ``.rig-key`` when it is ``new_pk``.

    The previous live key moves to ``rig-keys-aside/<pubkey>.nsec`` (0600) and is not
    deleted. When the live key is already ``new_pk``, this does nothing to it.
    """
    live_path = os.path.join(out_dir, ".rig-key")
    nxt_path = os.path.join(out_dir, ".rig-key-next")
    current = _load(live_path)
    if current is not None and current.pubkey == new_pk:
        return
    if current is None:
        raise ValueError("rig key file is damaged")
    nxt = _load(nxt_path)
    if nxt is None or nxt.pubkey != new_pk:
        raise ValueError("rig key file is damaged")
    aside = os.path.join(out_dir, "rig-keys-aside")
    os.makedirs(aside, mode=0o700, exist_ok=True)
    dest = os.path.join(aside, current.pubkey + ".nsec")
    if not os.path.lexists(dest):
        os.replace(live_path, dest)
    else:
        try:
            same = open(dest, "rb").read() == open(live_path, "rb").read()
        except OSError:
            same = False
        if same:
            os.replace(live_path, dest)
        else:
            stamp = os.path.join(aside, "%s-%d.nsec" % (current.pubkey, int(time.time())))
            os.replace(live_path, stamp)
            os.chmod(stamp, 0o600)
    os.chmod(dest, 0o600)
    os.replace(nxt_path, live_path)
    os.chmod(live_path, 0o600)


def _create(path: str) -> RigKey:
    ident = _random_identity()
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        loaded = _load(path)
        if loaded is None:
            raise ValueError("rig key file is damaged")
        return loaded
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(ident.nsec + "\n")
    print("[rig-key] board key created", flush=True)
    return RigKey(ident)


def _copy_tags(tags: object) -> list[list[str]] | None:
    if type(tags) is not list:
        return None
    copied: list[list[str]] = []
    for tag in tags:
        if type(tag) is not list:
            return None
        row: list[str] = []
        for item in tag:
            if type(item) is not str:
                return None
            row.append(item)
        copied.append(row)
    return copied


def _kind_allowed(kind: int, tags: list[list[str]]) -> bool:
    if kind in _BOARD_KINDS:
        return True
    if kind != _BIND_KIND or len(tags) != 3:
        return False
    url, method, rig = tags
    if len(url) != 2 or url[0] != "u" or not url[1].endswith(_BIND_SUFFIX):
        return False
    if method != ["method", "POST"]:
        return False
    return len(rig) == 2 and rig[0] == "rig" and rig[1] != ""
