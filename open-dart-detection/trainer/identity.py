"""Player crypto identity.

12 BIP39 words -> NIP-06 derivation (m/44'/1237'/0'/0/0) -> secp256k1 keypair -> bech32
npub/nsec, BIP340 Schnorr signatures. The words ARE the identity: this module is pinned by the
official NIP-06 test vectors so the same words mean the same npub in any Nostr client, forever.

SECRETS ARE NEVER LOGGED. Nothing in this module prints; callers must never put the mnemonic or
nsec into the event log, telemetry, feedback, or outbox payloads (the secret key stays on the board).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass
from importlib.util import find_spec

# The crypto libraries are imported where keys are made or used, not here: colors.py and
# roster.py import this module for normalize_player, and the pipeline imports colors — so a
# top-level import made coincurve a hard dependency of the whole trainer, though player IDs are
# opt-in. AVAILABLE is what server.py gates the identity routes on (501 when False).
AVAILABLE = find_spec("coincurve") is not None and find_spec("mnemonic") is not None

# --- bech32 (BIP-173 reference implementation, MIT; constant BECH32, not bech32m) ----------
_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _polymod(values):
    gen = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    chk = 1
    for v in values:
        b = chk >> 25
        chk = ((chk & 0x1FFFFFF) << 5) ^ v
        for i in range(5):
            chk ^= gen[i] if ((b >> i) & 1) else 0
    return chk


def _hrp_expand(hrp):
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def _convertbits(data, frombits, tobits, pad=True):
    acc, bits, ret = 0, 0, []
    maxv = (1 << tobits) - 1
    for value in data:
        acc = (acc << frombits) | value
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            ret.append((acc >> bits) & maxv)
    if pad:
        if bits:
            ret.append((acc << (tobits - bits)) & maxv)
    elif bits >= frombits or ((acc << (tobits - bits)) & maxv):
        raise ValueError("invalid bech32 padding")
    return ret


def bech32_encode(hrp: str, data: bytes) -> str:
    five = _convertbits(data, 8, 5)
    values = _hrp_expand(hrp) + five
    checksum = _polymod(values + [0, 0, 0, 0, 0, 0]) ^ 1
    chk = [(checksum >> 5 * (5 - i)) & 31 for i in range(6)]
    return hrp + "1" + "".join(_CHARSET[d] for d in five + chk)


def bech32_decode(expected_hrp: str, s: str) -> bytes:
    s = s.lower()
    pos = s.rfind("1")
    if pos < 1 or pos + 7 > len(s):
        raise ValueError("malformed bech32 string")
    hrp, data_part = s[:pos], s[pos + 1:]
    if hrp != expected_hrp:
        raise ValueError("wrong bech32 hrp: expected %s" % expected_hrp)
    if any(c not in _CHARSET for c in data_part):
        raise ValueError("invalid bech32 character")
    data = [_CHARSET.index(c) for c in data_part]
    if _polymod(_hrp_expand(hrp) + data) != 1:
        raise ValueError("bad bech32 checksum")
    return bytes(_convertbits(data[:-6], 5, 8, pad=False))


# --- BIP32 (secp256k1) — only what NIP-06 needs: master from seed + hardened/normal CKDpriv ----
_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_HARDENED = 0x80000000
_NIP06_PATH = (44 + _HARDENED, 1237 + _HARDENED, 0 + _HARDENED, 0, 0)


def _ckd_priv(k_par: bytes, c_par: bytes, index: int) -> tuple[bytes, bytes]:
    if index >= _HARDENED:
        data = b"\x00" + k_par + index.to_bytes(4, "big")
    else:   # normal derivation needs the parent PUBLIC key (compressed)
        from coincurve import PublicKey
        data = PublicKey.from_valid_secret(k_par).format(compressed=True) + index.to_bytes(4, "big")
    i = hmac.new(c_par, data, hashlib.sha512).digest()
    il, c_child = i[:32], i[32:]
    il_int = int.from_bytes(il, "big")
    k_child = (il_int + int.from_bytes(k_par, "big")) % _N
    if il_int >= _N or k_child == 0:            # probability ~2^-127; per BIP32 this index is invalid
        raise ValueError("invalid BIP32 child (astronomically rare) — regenerate the mnemonic")
    return k_child.to_bytes(32, "big"), c_child


def _derive_nip06(seed: bytes) -> bytes:
    i = hmac.new(b"Bitcoin seed", seed, hashlib.sha512).digest()
    k, c = i[:32], i[32:]
    if not (0 < int.from_bytes(k, "big") < _N):
        raise ValueError("invalid BIP32 master key (astronomically rare)")
    for index in _NIP06_PATH:
        k, c = _ckd_priv(k, c, index)
    return k


# --- the identity -------------------------------------------------------------------------------
@dataclass(frozen=True, repr=False)
class Identity:
    _secret: bytes                     # 32-byte secp256k1 secret; NEVER log or serialize

    def __repr__(self) -> str:         # repr must identify, never leak (npub is public)
        return "Identity(npub=%s)" % self.npub

    @property
    def pubkey_xonly(self) -> bytes:
        # x-only (BIP340): compressed pubkey without the parity byte
        from coincurve import PublicKey
        return PublicKey.from_valid_secret(self._secret).format(compressed=True)[1:]

    @property
    def npub(self) -> str:
        return bech32_encode("npub", self.pubkey_xonly)

    @property
    def nsec(self) -> str:
        return bech32_encode("nsec", self._secret)

    def sign(self, message: bytes) -> str:
        """BIP340 Schnorr over a 32-byte message; hex signature."""
        from coincurve import PrivateKey
        return PrivateKey(self._secret).sign_schnorr(message).hex()


def generate() -> tuple[str, Identity]:
    from mnemonic import Mnemonic
    words = Mnemonic("english").generate(strength=128)     # 12 words
    return words, from_mnemonic(words)


def from_nsec(nsec: str) -> Identity:
    """A raw private key (bech32 `nsec1…`). The error text is FIXED: it must never echo input."""
    try:
        raw = bech32_decode("nsec", nsec.strip())
    except ValueError:
        raise ValueError("invalid nsec") from None
    if len(raw) != 32 or not 0 < int.from_bytes(raw, "big") < _N:
        raise ValueError("invalid nsec")
    return Identity(raw)


_BECH32_KINDS = ("nsec", "npub", "ncryptsec")


def classify_secret(text: str) -> tuple[str, str]:
    """What a player typed or showed the board: ("words" | "nsec" | "npub" | "ncryptsec" |
    "other", cleaned). Strips whitespace and one NIP-21 `nostr:` prefix; bech32 forms are
    lower-cased; words are single-spaced. Whether words or a key are VALID is not decided here."""
    s = (text or "").strip()
    if s.lower().startswith("nostr:"):
        s = s[len("nostr:"):].strip()
    # A key may arrive typed in chunks or wrapped across lines: test it with ALL whitespace gone.
    low = "".join(s.split()).lower()
    for kind in _BECH32_KINDS:
        if low.startswith(kind + "1"):
            return kind, low
    toks = s.split()
    if len(toks) in (12, 24) and all(t.isalpha() for t in toks):
        return "words", " ".join(t.lower() for t in toks)
    return "other", s


def central_key(npub: str) -> str:
    """The key central files an ID holder's stats under: 'p_' + sha256(npub)[:16]. The same rule
    as central's app/player_keys.player_key — the board needs it to recognise its own players in
    a list (stats keyed by ID)."""
    return "p_" + hashlib.sha256((npub or "").strip().lower().encode()).hexdigest()[:16]


def key_files(out_dir: str) -> list[str]:
    """The player key files on this board (paths), oldest name first.

    Only files in ``identities/`` itself: a subdirectory such as ``retired/`` or
    ``before-rename/`` is not a live key."""
    d = os.path.join(out_dir, "identities")
    try:
        return sorted(os.path.join(d, n) for n in os.listdir(d)
                      if n.endswith(".nsec") and os.path.isfile(os.path.join(d, n)))
    except OSError:
        return []


def load_file(path: str) -> "Identity | None":
    """A key file by path — for proving a key without knowing the name it was saved under (the
    file name always carries a hash of the normalised name, so two names cannot share a file)."""
    try:
        return Identity(bech32_decode("nsec", open(path).read().strip()))
    except (OSError, ValueError):
        return None


_NPUB_CACHE: dict = {}


def npub_of(out_dir: str, player: str) -> str:
    """The npub of this player's key file on this board, "" when there is none. Cached by the
    file's mtime: it runs on every upload, and deriving a public key is not free on a Pi."""
    path = _key_path(out_dir, player)
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return ""
    hit = _NPUB_CACHE.get(path)
    if hit is not None and hit[0] == mtime:
        return hit[1]
    ident = load_file(path)
    npub = ident.npub if ident is not None else ""
    _NPUB_CACHE[path] = (mtime, npub)
    return npub


def has_permanent(out_dir: str) -> bool:
    """True when this board holds at least one player key file."""
    d = os.path.join(out_dir, "identities")
    try:
        return any(n.endswith(".nsec") and os.path.isfile(os.path.join(d, n))
                   for n in os.listdir(d))
    except OSError:
        return False


def from_mnemonic(words: str) -> Identity:
    words = " ".join(words.strip().lower().split())
    if len(words.split()) not in (12, 24):
        raise ValueError("a player ID is 12 or 24 words")
    from mnemonic import Mnemonic
    m = Mnemonic("english")
    if not m.check(words):
        raise ValueError("mnemonic checksum failed — a word is wrong or missing")
    seed = Mnemonic.to_seed(words, passphrase="")
    return Identity(_derive_nip06(seed))


def sign_challenge(identity: Identity, challenge: str, purpose: str) -> str:
    """The one signing format central accepts: purpose is INSIDE the signed message so
    a claim signature can never be replayed as a restore (or vice versa)."""
    msg = hashlib.sha256(("%s:%s:%s" % (challenge, identity.npub, purpose)).encode()).digest()
    return identity.sign(msg)


# --- NIP-01 events ---------------------------------------------------------------------------------
# The SECOND envelope. sign_challenge signs an opaque hash preimage, which no third-party signer
# (Amber / nsec.app / any NIP-46 bunker) will touch — they only expose sign_event. So anything a
# remote signer must one day produce is a NIP-01 event instead: session grants, presence,
# and NIP-98 kind 27235 HTTP auth. Keep the canonical serialization exact (NIP-01 compact JSON) —
# any whitespace difference silently invalidates every signature.
def event_id(evt: dict) -> bytes:
    """sha256 over NIP-01's compact `[0, pubkey, created_at, kind, tags, content]`.
    No whitespace; tags keep the event's own order (never sorted)."""
    payload = [0, evt["pubkey"], int(evt["created_at"]), int(evt["kind"]),
               evt.get("tags") or [], evt.get("content") or ""]
    ser = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(ser.encode("utf-8")).digest()


def verify_event(evt) -> bool:
    """True when `evt` is a well-formed NIP-01 event whose id is the hash of its own fields and whose
    BIP340 signature is valid for its pubkey. Never raises."""
    try:
        if not isinstance(evt, dict) or not isinstance(evt.get("created_at"), int) \
                or not isinstance(evt.get("kind"), int):
            return False
        eid = event_id(evt)
        if eid.hex() != str(evt.get("id", "")).lower():
            return False
        from coincurve import PublicKeyXOnly
        return bool(PublicKeyXOnly(bytes.fromhex(evt["pubkey"])).verify(bytes.fromhex(evt["sig"]), eid))
    except Exception:
        return False


def sign_event(identity: Identity, evt: dict) -> dict:
    """Complete an unsigned NIP-01 event: stamp `pubkey`, compute `id`, sign it.

    No new crypto — a NIP-01 id is a 32-byte sha256 and Identity.sign already signs exactly that.
    Returns a new dict; the caller's is not mutated."""
    out = dict(evt)
    out["pubkey"] = identity.pubkey_xonly.hex()
    eid = event_id(out)
    out["id"] = eid.hex()
    out["sig"] = identity.sign(eid)
    return out


# --- rig-side key storage ------------------------------------------------------------------------
def normalize_player(name: str) -> str:
    """THE normalization rule: matches central's Highscore/Elo convention."""
    return name.strip().lower()


def _name_hash(norm: str) -> str:
    return hashlib.sha256(norm.encode()).hexdigest()[:6]


def _legacy_stem(player: str) -> str:
    """The old file stem: a hash was appended only when sanitising dropped a character."""
    norm = normalize_player(player)
    safe = re.sub(r"[^a-z0-9_-]", "", norm) or "player"
    if safe != norm:
        safe += "-" + _name_hash(norm)
    return safe


def _key_stem(player: str) -> str:
    """An injective stem: the sanitised name plus a hash of the normalised name."""
    norm = normalize_player(player)
    safe = re.sub(r"[^a-z0-9_-]", "", norm) or "player"
    return safe + "-" + _name_hash(norm)


def stem_ends_in_hash(stem: str) -> bool:
    """True when `stem` ends in '-' and six hex digits, the old hashed-name shape."""
    if len(stem) < 8 or stem[-7] != "-":
        return False
    return all(ch in "0123456789abcdef" for ch in stem[-6:])


def is_new_key_stem(stem: str) -> bool:
    """True when `stem` is already the injective stem of the name in front of its hash."""
    if len(stem) < 8 or stem[-7] != "-":
        return False
    prefix, suffix = stem[:-7], stem[-6:]
    if not prefix or any(ch not in "0123456789abcdef" for ch in suffix):
        return False
    return suffix == _name_hash(normalize_player(prefix))


def _key_path(out_dir: str, player: str) -> str:
    return os.path.join(out_dir, "identities", _key_stem(player) + ".nsec")


def _legacy_key_path(out_dir: str, player: str) -> str:
    return os.path.join(out_dir, "identities", _legacy_stem(player) + ".nsec")


def _bound_names(out_dir: str, extra: list[str] | None = None) -> list[str]:
    names: list[str] = []
    seen = set()

    def add(name):
        if not isinstance(name, str):
            return
        key = normalize_player(name)
        if key and key not in seen:
            seen.add(key)
            names.append(name)

    try:
        with open(os.path.join(out_dir, "bindings.json"), encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        raw = {}
    rows = raw.get("names") if isinstance(raw, dict) else None
    if isinstance(rows, dict):
        for key, row in rows.items():
            add(key)
            if isinstance(row, dict):
                add(row.get("name"))
    for name in extra or []:
        add(name)
    return names


def migrate_key_files(out_dir: str, names: list[str] | None = None, elog=None) -> None:
    """Rename old key files onto the injective names.

    A stem that does not end in '-' and six hex digits was written for the name equal to
    that stem, so it is renamed without a name list. A stem that does end that way is
    renamed only when exactly one known name owns it. A file that cannot be matched stays
    where it is. Nothing is deleted. Each rename is one decision-log line, and an unmatched
    file is reported there when a logger is given. Before a rename, the old
    bytes are copied into identities/before-rename/ under the old name; a
    rename never happens without that copy."""
    ident_dir = os.path.join(out_dir, "identities")
    try:
        files = [n for n in os.listdir(ident_dir) if n.endswith(".nsec")]
    except OSError:
        return
    known = _bound_names(out_dir, names)
    new_of = {_key_stem(n) + ".nsec": n for n in known}
    legacy_of: dict[str, list[str]] = {}
    for n in known:
        legacy_of.setdefault(_legacy_stem(n) + ".nsec", []).append(n)

    def log_unmatched(filename: str) -> None:
        if elog is not None:
            elog("identity_key_unmatched", file=filename)

    def backup_before_rename(filename: str) -> bool:
        """Copy `filename` into identities/before-rename/ under the same name.

        True when the copy on disk equals the source (just written, or already
        there). False when the copy could not be made, or an existing copy
        differs: the caller must not rename. Never overwrites or deletes."""
        dest_dir = os.path.join(ident_dir, "before-rename")
        dest = os.path.join(dest_dir, filename)
        src = os.path.join(ident_dir, filename)

        def log(kind: str) -> None:
            if elog is not None:
                elog(kind, file=filename)

        def existing_matches(data: bytes) -> bool:
            with open(dest, "rb") as fh:
                kept = fh.read()
            if kept == data:
                log("identity_key_backup_exists")
                return True
            log("identity_key_backup_differs")
            return False

        try:
            os.makedirs(dest_dir, mode=0o700, exist_ok=True)
            if os.path.islink(dest_dir) or not os.path.isdir(dest_dir):
                raise OSError("before-rename is not a directory")
            try:
                os.chmod(dest_dir, 0o700)
            except OSError:
                pass
            with open(src, "rb") as fh:
                data = fh.read()
            if os.path.lexists(dest):
                return existing_matches(data)
        except OSError:
            log("identity_key_backup_failed")
            return False
        try:
            fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            try:
                return existing_matches(data)
            except OSError:
                log("identity_key_backup_failed")
                return False
        except OSError:
            log("identity_key_backup_failed")
            return False
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(data)
            with open(dest, "rb") as fh:
                written = fh.read()
            if written != data:
                log("identity_key_backup_failed")
                return False
            log("identity_key_backed_up")
            return True
        except OSError:
            log("identity_key_backup_failed")
            return False

    def rename_to(filename: str, owner: str) -> None:
        src = os.path.join(ident_dir, filename)
        dest_name = _key_stem(owner) + ".nsec"
        if dest_name == filename:
            return
        dest = os.path.join(ident_dir, dest_name)
        if os.path.exists(dest):
            log_unmatched(filename)
            return
        words_src = src[:-len(".nsec")] + ".words"
        words_dst = dest[:-len(".nsec")] + ".words"
        words_move = os.path.isfile(words_src) and not os.path.exists(words_dst)
        if not backup_before_rename(filename):
            return
        if words_move and not backup_before_rename(filename[:-len(".nsec")] + ".words"):
            return
        os.replace(src, dest)
        if words_move:
            os.replace(words_src, words_dst)
        if elog is not None:
            elog("identity_key_renamed", old=filename, new=dest_name)

    for filename in files:
        if filename in new_of:
            continue
        stem = filename[:-len(".nsec")]
        if not stem_ends_in_hash(stem):
            rename_to(filename, stem)
            continue
        owners = legacy_of.get(filename) or []
        if len(owners) != 1:
            log_unmatched(filename)
            continue
        rename_to(filename, owners[0])


def key_path(out_dir: str, player: str) -> str:
    """Where this player's key file is (or would be) on this board."""
    return _key_path(out_dir, player)


def save(out_dir: str, player: str, identity: Identity) -> str:
    path = _key_path(out_dir, player)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # 0600 from the first byte (TOCTOU-safe; same pattern as the rig token)
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(identity.nsec)
    return path


def words_path(out_dir: str, player: str) -> str:
    """Where the 12 words of a key the BOARD made are kept (trainer.board_ids): beside the key file,
    the same name with `.words`. Only a board-made key has one — a key put on the board from words
    or a raw key never does (the board never had those words to keep)."""
    return _key_path(out_dir, player)[:-len(".nsec")] + ".words"


def save_words(out_dir: str, player: str, words: str) -> str:
    """Keep a board-made key's words, 0600 from the first byte like the key file. NEVER log them."""
    path = words_path(out_dir, player)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(" ".join(words.split()))
    return path


def load_words(out_dir: str, player: str) -> str | None:
    """A board-made key's words, or None (no words kept here, or they do not give this key)."""
    try:
        words = open(words_path(out_dir, player)).read().strip()
    except OSError:
        return None
    held = load(out_dir, player)
    try:
        if held is None or from_mnemonic(words).npub != held.npub:
            return None                  # stale or foreign words never pass for this key's backup
    except ValueError:
        return None
    return words


def has_words(out_dir: str, player: str) -> bool:
    return os.path.isfile(words_path(out_dir, player))


def drop_words(out_dir: str, player: str) -> bool:
    """Delete a board-made key's kept words (the player wrote them down).
    The one exception to never-delete: the words are a secret COPY of the key, not data — the key
    file stays. False when there was nothing to remove."""
    try:
        os.unlink(words_path(out_dir, player))
    except OSError:
        return False
    return True


def set_aside(out_dir: str, player: str, ts: float) -> str | None:
    """Move this player's key file (and kept words) to identities/retired/, never deleted: the key
    leaves the board's players (a board-made key whose name went to the player's own ID). Returns
    the new key path, or None when there was no key."""
    src = _key_path(out_dir, player)
    if not os.path.isfile(src):
        return None
    d = os.path.join(out_dir, "identities", "retired")
    os.makedirs(d, exist_ok=True)
    stem = "%s-%d" % (os.path.basename(src)[:-len(".nsec")], int(ts))
    dst = os.path.join(d, stem + ".nsec")
    os.replace(src, dst)
    w = words_path(out_dir, player)
    if os.path.isfile(w):
        os.replace(w, os.path.join(d, stem + ".words"))
    return dst


def load(out_dir: str, player: str) -> Identity | None:
    path = _key_path(out_dir, player)
    try:
        nsec = open(path).read().strip()
        return Identity(bech32_decode("nsec", nsec))
    except (OSError, ValueError):
        return None


def forget(out_dir: str, player: str) -> bool:
    """Delete this player's SECRET key from THIS rig only. The 12 words keep working everywhere;
    central's npub<->name binding, the local stats.db and this board's own name<->npub binding
    (trainer.bindings: the tombstone) are untouched. False if there was nothing
    to remove."""
    path = _key_path(out_dir, player)
    if not os.path.isfile(path):
        return False
    os.unlink(path)
    try:
        os.unlink(words_path(out_dir, player))    # a board-made key's words go with it
    except OSError:
        pass
    return True
