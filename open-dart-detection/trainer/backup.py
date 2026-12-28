"""Local backup of games, the roster, highscores, groups, and calibration.

One uncompressed tar in a directory the board can already write (a mounted USB, or a
subdirectory of the data dir). The daily run is `python3 -m trainer.backup` from the
systemd timer — this module does not schedule itself. config.env, the scoring model, and
session frames always stay out of the archive.

Keys are opt-in and manual only. Export now with keys adds the board's central token, its
dart-room pairing, the board's rig key (keys/rig.nsec) and the players' keys under keys/,
names the file `…-keys.tar`, writes it 0600 and never prunes it; the daily timer never
writes one. Importing it puts the keys back and, when this board's id was derived rather
than configured, records the archive's rig id in .rig-id-restored so the next start uploads
as the old board (trainer.__main__). The rig key is restored before household records are
checked. It follows the central token: it is installed whenever the key plan installs
(this board's own archive, or a derived rig id). set_config still installs player keys
only. The previous file is kept under replaced-*/ at 0600, never deleted and never
logged. A staged replacement of that key (rig-key-next) is kept beside it, so it
cannot later retire the restored key.

Household pass records (household/<grant_id>.json: the member's entry and the pass their phone
signed) go into every backup ("backup the pass record too"). The record goes in WITHOUT the board's per-pass secret
(`guest_sk`): it was made for the handshake and is never read again once the pass is confirmed, so
a restore does not need it. A member's own key is never on the board, so never in a backup.
A removal survives a restore: when this board holds an ENDED record for a grant the archive still
has live, the restored copy stays ended (_keep_removals). A pass counts only on its venue, so a
restore onto another rig id brings the records back set aside, not the members (trainer.guest).

Board resident passes (residents/<sha256(npub)>.json) go into every backup. They are signed
public passes and hold no secret. Import checks each one with check_board_resident against
the key now on disk and the rig id this board will have. A record that does not verify is
left out and counted. The residents tree is replaced only when at least one record verifies,
so a bad archive cannot wipe a local resident.

Import replaces only the members that are present (stats.db is required) and keeps the
previous copies under replaced-<timestamp>/ so a bad import can be undone. Those folders
are never deleted by the board (never throw away data); removing one is a manual act. Bookworm is
Python 3.11, which has no tarfile extractall(filter=...), so members are checked by hand.

A regular file or directory this version does not know is skipped: not extracted, no directory
created for it, and named in the result. A link, `..`, or a special file still rejects the whole
archive, and so does a known member that is damaged. A household record keeps keys this version
does not know. A household pass whose content is a consent line restores as an ordinary household
pass; any other content is left out of that one record.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import time
import traceback
from datetime import datetime, timedelta, timezone

_NAME_RE = re.compile(r"^trainer-backup-\d{8}-\d{6}(-keys)?\.tar$")
_KEYS_SUFFIX = "-keys.tar"
KEEP_ARCHIVES = 14
KEEP_MANUAL_ARCHIVES = 5  # newest manual archives kept; daily ones are not in this count
KEEP_KEY_ARCHIVES = 20    # key archives already in the folder: a new manual key export is refused
MANUAL_GAP_S = 60         # a second manual export inside this gap is refused
MAX_BYTES = 512 * 1024 * 1024
_MAX_MEMBERS = 10000
# Optional JSON members, in the order an import replaces and reports them. Each is a
# small file in the data dir; a missing one in the archive leaves the board's copy alone.
# bindings.json: name <-> npub (trainer.bindings) — public, no key; a restore
# MERGES it (the board's own bindings win), so an older archive never frees a name.
_JSON_MEMBERS = ("players.json", "highscores.json", "groups.json", "bindings.json", "settings.json")
_FILE_MEMBERS = frozenset({"stats.db", "manifest.json", *_JSON_MEMBERS})

# Keys (opt-in archives only). Archive path → data-dir path; identities are one file each.
_TOKEN_FILE = ".central-token"
_PAIR_FILE = "board_pair.json"
_IDENT_DIR = "identities"
RESTORED_RIG_ID = ".rig-id-restored"        # read by trainer.__main__._resolve_rig_id
_KEY_TOKEN = "keys/central-token"
_KEY_PAIR = "keys/board_pair.json"
_KEY_IDENT = "keys/identities/"
_RIG_KEY_FILE = ".rig-key"              # trainer.rig_key; the board's signing key K
_KEY_RIG = "keys/rig.nsec"
# First advertise of that key (pubkey + unix time). Travels only with keys/rig.nsec.
_ADVERTISED_FILE = ".rig-key-advertised"
_KEY_ADVERTISED = "keys/rig-advertised"
_ADVERTISED_PUB_RE = re.compile(r"^[0-9a-f]{64}$")
# A replacement staged before the retirement is signed (trainer.rig_key.stage_next). It is
# not the live key: a restore puts it back beside .rig-key, never in its place.
_RIG_NEXT_FILE = ".rig-key-next"
_KEY_RIG_NEXT = "keys/rig-next.nsec"
# Keys Replace board key moved aside (trainer.rig_key.adopt_next). Kept, never deleted.
_RIG_ASIDE_DIR = "rig-keys-aside"
_KEY_RIG_ASIDE = "keys/rig-aside/"
_ASIDE_NAME_RE = re.compile(r"^[0-9a-f]{64}(?:-\d+)?\.nsec$")
# Keys set aside (identities/retired/: a board-made key whose name went to the same person's own ID,
# trainer.board_ids.give_to_own_id), in the key archive only. They come
# back into retired/ and stay retired: never a player's key, never bound, proven or counted.
_RETIRED = "retired"
_KEY_RETIRED = _KEY_IDENT + _RETIRED + "/"
# Copies of the old key-file names, kept so a downgrade can put them back.
# They travel in the key archive as plain files and restore into
# identities/before-rename/; they are never a player's live key.
_BEFORE_RENAME = "before-rename"
_KEY_BEFORE = _KEY_IDENT + _BEFORE_RENAME + "/"
_NSEC_NAME_RE = re.compile(r"^[a-z0-9_-]{1,96}\.nsec$")    # identity._key_path's safe names
# A board-made key's 12 words (trainer.board_ids), kept beside its key: in the key archive only.
_WORDS_NAME_RE = re.compile(r"^[a-z0-9_-]{1,96}\.words$")
_WORDS_RE = re.compile(r"^[a-z]{3,8}( [a-z]{3,8}){11}$")
_NSEC_RE = re.compile(r"^nsec1[02-9ac-hj-np-z]{58}$")
_TOKEN_RE = re.compile(r"^[!-~]{8,512}$")                  # one printable word, no whitespace
_RIG_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")

# Household pass records (trainer.guest GuestStore._write): one JSON file per pass.
# Reserved names, case-insensitive: nsec, ncryptsec, sk, secret, seed, words, mnemonic, and
# any name ending _sk, _nsec, _secret, _seed or _words. true, false or null under a reserved
# name holds no key and is not judged; any other value there (string, number, list, object)
# is a secret. A top-level string that is an nsec, or starts with ncryptsec1, is a secret
# under any name. A 64-hex value is not: rig_pk is public. Export leaves the record out of
# the daily backup and counts it. Import leaves out that one record (left_out.household,
# left_out.names) and restores the rest. guest_sk set is not this case: it refuses the whole
# import ("carries a key").
# Never name a household field after a secret unless it is one; a secret never goes in a
# household record at all — it goes under keys/.
_HOUSEHOLD_DIR = "household"
_HOUSEHOLD_NAME_RE = re.compile(r"^[0-9a-f]{32}\.json$")
_RESIDENTS_DIR = "residents"
_RESIDENT_NAME_RE = re.compile(r"^[0-9a-f]{64}\.json$")
_HOUSEHOLD_KEYS = frozenset({"grant_id", "display", "name", "parent_npub", "guest_pk", "exp", "confirmed_ts",
                             "ended_ts", "event", "guest_sk", "permanent", "approved_by",
                             "consent", "rig_pk", "rescan_key", "rescan_app_dismissed"})
_HOUSEHOLD_MAX = 64 * 1024
# Skipped member names are untrusted text: sanitised, and capped, before they reach a journal.
_SKIP_NAMES = 20
_SKIP_NAME_LEN = 80
_SKIP_PART = re.compile(r"[^A-Za-z0-9._+-]")
_KEY_DIRS = (("keys",), ("keys", "identities"), ("keys", "identities", _RETIRED),
             ("keys", "identities", _BEFORE_RENAME), ("keys", "rig-aside"))


class BackupError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class _LeaveOut(Exception):
    """This one household record is not restored: unknown pass content, or a secret field.
    The rest of the archive still imports. A bad signature is not this."""


class _Skipped:
    """Unknown members and household passes an import left in the file. The report is present
    only when a file or a household pass was left out. An unknown directory on its own is not;
    its name still appears in `names` when there is a report."""

    def __init__(self) -> None:
        self.members = 0          # files only; a directory is named and not counted
        self.keys = False
        self.household = 0
        self.residents = 0
        self.names: list[str] = []
        self._have: set[str] = set()

    def note_member(self, member: tarfile.TarInfo) -> None:
        is_dir = member.isdir()
        if not is_dir:
            self.members += 1
        parts = [p for p in member.name.replace("\\", "/").split("/") if p]
        if parts and parts[0] == "keys":
            self.keys = True
        self._add(_safe_name(parts, is_dir))

    def note_household(self, arcname: str) -> None:
        self.household += 1
        parts = [p for p in arcname.replace("\\", "/").split("/") if p]
        self._add(_safe_name(parts, False))

    def note_resident(self, arcname: str) -> None:
        self.residents += 1
        parts = [p for p in arcname.replace("\\", "/").split("/") if p]
        self._add(_safe_name(parts, False))

    def _add(self, shown: str) -> None:
        if shown in self._have:
            return
        self._have.add(shown)
        if len(self.names) < _SKIP_NAMES:
            self.names.append(shown)

    def report(self) -> dict | None:
        if self.members == 0 and self.household == 0 and self.residents == 0:
            return None
        out = {"members": self.members, "keys": self.keys, "household": self.household,
               "names": list(self.names)}
        if self.residents:
            out["residents"] = self.residents
        return out


def _safe_name(parts: list[str], is_dir: bool) -> str:
    clean = "/".join(_SKIP_PART.sub("?", p) for p in parts)
    if is_dir:
        clean += "/"
    return clean[:_SKIP_NAME_LEN]


def _is_key_dir(member: tarfile.TarInfo) -> bool:
    try:
        parts = tuple(_member_parts(member))
    except BackupError:
        return False
    return parts in _KEY_DIRS


def _name_ok(name: str) -> bool:
    return _NAME_RE.fullmatch(name) is not None


def config_path(out_dir: str) -> str:
    return os.path.join(out_dir, "backup.json")


def load_config(out_dir: str) -> dict:
    """Missing file → write nothing, daily on (so the first saved folder is backed up)."""
    try:
        doc = json.loads(open(config_path(out_dir)).read())
    except (OSError, ValueError):
        return {"dir": "", "daily": True}
    if not isinstance(doc, dict):
        return {"dir": "", "daily": True}
    return {"dir": str(doc.get("dir") or ""), "daily": bool(doc.get("daily", True))}


def check_dir(path: str, out_dir: str, cal_root: str | None = None) -> str:
    """Absolute, existing, writable directory. Not the data dir itself and not calibration/.

    A subdirectory of the data dir is fine: export packs three members, not the tree.
    Returns the real path.
    """
    raw = (path or "").strip()
    if not raw or not os.path.isabs(raw):
        raise BackupError("backup folder must be an absolute path")
    if not os.path.isdir(raw):
        raise BackupError("backup folder does not exist")
    real = os.path.realpath(raw)
    real_out = os.path.realpath(out_dir)
    if real == real_out:
        raise BackupError(
            "pick a subfolder, or a folder on a USB stick — archives would sit next to the live files")
    cal = os.path.realpath(cal_root or os.path.join(out_dir, "calibration"))
    if real == cal or real.startswith(cal + os.sep):
        raise BackupError("the backup folder cannot be the calibration folder")
    probe = os.path.join(real, ".trainer-backup-probe-%d" % os.getpid())
    try:
        fd = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        os.close(fd)
        os.unlink(probe)
    except OSError as e:
        raise BackupError("backup folder is not writable by this board's user %s (%s). On the "
                          "Pi: sudo chown %s: %s" % (_user(), e.strerror, _user(), real))
    return real


def _user() -> str:
    """The account the trainer runs as (opendarts on a deb install), for permission hints."""
    try:
        import pwd
        return pwd.getpwuid(os.geteuid()).pw_name
    except (ImportError, KeyError):
        return "opendarts"


def save_config(out_dir: str, dest: str, daily: bool, cal_root: str | None = None) -> dict:
    dest = (dest or "").strip()
    if dest:
        dest = check_dir(dest, out_dir, cal_root)
    doc = {"dir": dest, "daily": bool(daily)}
    path = config_path(out_dir)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(doc, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return doc


def dir_ok(path: str, out_dir: str, cal_root: str | None = None) -> bool:
    if not path:
        return True
    try:
        check_dir(path, out_dir, cal_root)
    except BackupError:
        return False
    return True


def _sqlite_backup(src_path: str, dest_path: str) -> None:
    """Consistent copy via SQLite's backup API, including pages still in the WAL."""
    src = sqlite3.connect(src_path, timeout=30)
    try:
        dst = sqlite3.connect(dest_path)
        try:
            src.backup(dst, pages=64)
        finally:
            dst.close()
    finally:
        src.close()


def _counts(db_path: str) -> tuple[int, int]:
    con = sqlite3.connect(db_path)
    try:
        games = int(con.execute("SELECT COUNT(*) FROM games").fetchone()[0])
        throws = int(con.execute("SELECT COUNT(*) FROM throws").fetchone()[0])
        return games, throws
    finally:
        con.close()


def _pick_name(dest: str, now: datetime, keys: bool = False) -> tuple[str, datetime]:
    stamp = now
    for _ in range(120):
        name = "trainer-backup-%s%s" % (stamp.strftime("%Y%m%d-%H%M%S"),
                                        _KEYS_SUFFIX if keys else ".tar")
        if not os.path.exists(os.path.join(dest, name)):
            return name, stamp
        stamp = stamp + timedelta(seconds=1)
    raise BackupError("could not pick a backup name")


def _clear_partials(dest: str) -> None:
    for n in os.listdir(dest):
        if n.startswith("trainer-backup-") and n.endswith(".tar.partial"):
            try:
                os.unlink(os.path.join(dest, n))
            except OSError:
                pass


def _add_household(tar: tarfile.TarFile, out_dir: str, mtime: int) -> int:
    """Pack each household pass record, without the board's per-pass secret, keeping any key
    this version does not know. A name-matching file that cannot be packed (a link, unreadable,
    not a record, failing the shape check, or carrying a secret) is counted and left out.
    Returns how many were left out. Names that are not household records are ignored."""
    root = os.path.join(out_dir, _HOUSEHOLD_DIR)
    if not os.path.isdir(root) or os.path.islink(root):
        return 0
    left = 0
    for fn in sorted(os.listdir(root)):
        full = os.path.join(root, fn)
        if not _HOUSEHOLD_NAME_RE.fullmatch(fn):
            continue
        if os.path.islink(full) or not os.path.isfile(full):
            left += 1
            continue
        try:
            rec = json.loads(open(full, encoding="utf-8").read(_HOUSEHOLD_MAX))
        except (OSError, ValueError):
            left += 1
            continue
        if not isinstance(rec, dict):
            left += 1
            continue
        rec["guest_sk"] = None                   # the per-pass secret never leaves the board
        try:
            _check_household_record(rec, fn, verify=False)    # the import verifies the signature
        except (BackupError, _LeaveOut):
            left += 1
            continue
        raw = json.dumps(rec).encode("utf-8")
        info = tarfile.TarInfo(_HOUSEHOLD_DIR + "/" + fn)
        info.size, info.mode, info.mtime = len(raw), 0o600, mtime
        tar.addfile(info, io.BytesIO(raw))
    return left


def _add_residents(tar: tarfile.TarFile, out_dir: str, mtime: int) -> int:
    """Pack each resident pass. A name-matching file that is not a public record is counted
    and left out. The signature is checked on import, against the key then on the board."""
    root = os.path.join(out_dir, _RESIDENTS_DIR)
    if not os.path.isdir(root) or os.path.islink(root):
        return 0
    left = 0
    for fn in sorted(os.listdir(root)):
        full = os.path.join(root, fn)
        if not _RESIDENT_NAME_RE.fullmatch(fn):
            continue
        if os.path.islink(full) or not os.path.isfile(full):
            left += 1
            continue
        try:
            rec = json.loads(open(full, encoding="utf-8").read(_HOUSEHOLD_MAX))
        except (OSError, ValueError):
            left += 1
            continue
        try:
            _resident_shape(rec, fn)
        except _LeaveOut:
            left += 1
            continue
        raw = json.dumps(rec).encode("utf-8")
        info = tarfile.TarInfo(_RESIDENTS_DIR + "/" + fn)
        info.size, info.mode, info.mtime = len(raw), 0o600, mtime
        tar.addfile(info, io.BytesIO(raw))
    return left


def _resident_shape(rec, fn: str) -> None:
    """The public record board_residents writes. A secret, or a shape that is not one, is left out."""
    if not isinstance(rec, dict):
        raise _LeaveOut()
    if "guest_sk" in rec and rec.get("guest_sk") is not None:
        raise _LeaveOut()
    npub = rec.get("npub")
    name = rec.get("name")
    event = rec.get("event")
    if not isinstance(npub, str) or not npub.startswith("npub1") or not npub:
        raise _LeaveOut()
    if not isinstance(name, str) or not name:
        raise _LeaveOut()
    if not isinstance(event, dict):
        raise _LeaveOut()
    if "earlier" in rec and not isinstance(rec.get("earlier"), list):
        raise _LeaveOut()
    if fn != hashlib.sha256(npub.encode("utf-8")).hexdigest() + ".json":
        raise _LeaveOut()
    for key, value in rec.items():
        if _household_secret(key, value):
            raise _LeaveOut()


_SECRET_KEY_NAMES = frozenset({"nsec", "ncryptsec", "sk", "secret", "seed", "words", "mnemonic"})
_SECRET_KEY_SUFFIXES = ("_sk", "_nsec", "_secret", "_seed", "_words")


def _household_secret(name: str, value) -> bool:
    """True when this field is a secret the backup must not carry.
    true, false and null under a reserved name hold no key. The exact key guest_sk is not
    judged here: a set value refuses the import on its own."""
    if name == "guest_sk":
        return False
    n = name.lower()
    if n in _SECRET_KEY_NAMES or n.endswith(_SECRET_KEY_SUFFIXES):
        return value is not True and value is not False and value is not None
    return isinstance(value, str) and (
        _NSEC_RE.fullmatch(value) is not None or value.startswith("ncryptsec1"))


def _check_household_record(rec, fn: str, verify: bool = True) -> None:
    """A household pass record as GuestStore writes it. Keys this version does not know stay.
    A secret field leaves this one record out. guest_sk set, a bad shape, or a signature that
    does not verify refuses the whole import. See `_HOUSEHOLD_KEYS`."""
    if not isinstance(rec, dict):
        raise BackupError("a household pass in the backup holds something else")
    if rec.get("guest_sk") is not None:
        raise BackupError("a household pass in the backup carries a key")
    if rec.get("grant_id") != fn[:-5] or rec.get("permanent") is not True or rec.get("exp") is not None:
        raise BackupError("a household pass in the backup is damaged")
    if not str(rec.get("parent_npub") or "").startswith("npub1") or not isinstance(rec.get("event"), dict):
        raise BackupError("a household pass in the backup is damaged")
    for k in ("display", "name", "guest_pk"):
        if not isinstance(rec.get(k), str) or not rec[k]:
            raise BackupError("a household pass in the backup is damaged")
    if verify:
        _verify_household_pass(rec)
    for key, value in rec.items():
        if _household_secret(key, value):
            raise _LeaveOut()


def _verify_household_pass(rec: dict) -> None:
    """Membership needs the phone's own signature, on import as at the board: the pass verifies, is
    a household pass for this record's grant and guest key, and was signed by the npub the record
    names. Its venue is the board it was made at — after a new SD card without the keys backup
    that is no longer this board's id, and it is still the member's own signed pass."""
    evt = rec["event"]
    try:
        from trainer import guest_pass as gp
        tags = evt.get("tags") if isinstance(evt, dict) else None
        venue = tags[2][1] if isinstance(tags, list) and len(tags) == 8 else ""
        nonce = tags[7][1] if isinstance(tags, list) and len(tags) == 8 else ""
        p = gp.check_stored(evt, rig_id=str(venue), guest_pk_hex=rec["guest_pk"], nonce_hex=str(nonce),
                            now=time.time(), grant_id=rec["grant_id"], parent_npub=rec["parent_npub"])
    except ImportError:
        raise BackupError("this board cannot check a household pass (crypto libraries missing)")
    except gp.StoredContentUnknown:
        raise _LeaveOut()
    except (ValueError, TypeError, KeyError, IndexError) as e:   # gp.PassError is a ValueError
        raise BackupError("a household pass in the backup does not verify") from e
    if not p.permanent or p.grant_id != rec["grant_id"] or p.parent_npub != rec["parent_npub"]:
        raise BackupError("a household pass in the backup does not verify")


def _check_household(root: str, skipped: _Skipped) -> None:
    for fn in sorted(os.listdir(root)):
        if not _HOUSEHOLD_NAME_RE.fullmatch(fn):
            raise BackupError("unexpected archive member")
        path = os.path.join(root, fn)
        try:
            rec = json.loads(open(path, encoding="utf-8").read(_HOUSEHOLD_MAX + 1))
        except (OSError, ValueError) as e:
            raise BackupError("a household pass in the backup is damaged") from e
        try:
            _check_household_record(rec, fn)
        except _LeaveOut:
            try:
                os.unlink(path)
            except OSError as e:
                raise BackupError("a household pass in the backup could not be left out") from e
            skipped.note_household(_HOUSEHOLD_DIR + "/" + fn)


def _keep_removals(incoming: str, current: str) -> int:
    """A member removed after the backup was written stays removed: for each
    grant this board already holds as ENDED, the archive's copy gets the same end. The end time is
    not part of the signed pass, so the record still verifies. An ended record the archive does not
    have at all goes into the restored tree as it is, so a second, older archive cannot bring that
    member back either. Returns how many were kept ended."""
    kept = 0
    try:
        here = [fn for fn in os.listdir(current) if _HOUSEHOLD_NAME_RE.fullmatch(fn)]
    except OSError:
        here = []
    for fn in here:
        if os.path.exists(os.path.join(incoming, fn)):
            continue
        try:
            with open(os.path.join(current, fn), encoding="utf-8") as f:
                rec = json.loads(f.read(_HOUSEHOLD_MAX + 1))
            if not isinstance(rec, dict) or rec.get("ended_ts") is None:
                continue
            try:
                _check_household_record(rec, fn)    # only a record that verifies, as on import
            except _LeaveOut:
                pass                                # still a removal: an older archive must not revive it
        except (OSError, ValueError, BackupError):
            continue
        rec["guest_sk"] = None                      # an ended pass's secret is gone anyway
        fd = os.open(os.path.join(incoming, fn), os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(rec, f)
        kept += 1
    for fn in os.listdir(incoming):
        try:
            with open(os.path.join(current, fn), encoding="utf-8") as f:
                ended = json.loads(f.read(_HOUSEHOLD_MAX + 1)).get("ended_ts")
        except (OSError, ValueError, AttributeError):
            continue
        if ended is None:
            continue
        path = os.path.join(incoming, fn)
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
        if rec.get("ended_ts") is not None:
            continue
        rec["ended_ts"] = ended
        fd = os.open(path + ".tmp", os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(rec, f)
        os.replace(path + ".tmp", path)
        kept += 1
    return kept


def _add_calibration(tar: tarfile.TarFile, cal_root: str) -> bool:
    """Pack regular files under calibration/. Skip links. Omit the member entirely when
    the tree has no files — an empty dir in the tar would wipe a live calibration."""
    if not cal_root or not os.path.isdir(cal_root) or os.path.islink(cal_root):
        return False
    files = []
    for dirpath, dirnames, filenames in os.walk(cal_root, followlinks=False):
        dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            rel = os.path.relpath(full, cal_root).replace(os.sep, "/")
            if any(p in ("..", "") for p in rel.split("/")):
                continue
            files.append((full, "calibration/" + rel))
    for full, arc in files:
        tar.add(full, arcname=arc, recursive=False)
    return bool(files)


def is_keys_archive(name: str) -> bool:
    return name.endswith(_KEYS_SUFFIX)


def _collect_keys(out_dir: str) -> list[tuple[str, str]]:
    """(source path, archive name) for every key file this board holds. Links and odd
    names are skipped, never followed."""
    found = []

    def regular(path: str) -> bool:
        return os.path.isfile(path) and not os.path.islink(path)

    token = os.path.join(out_dir, _TOKEN_FILE)
    if regular(token):
        found.append((token, _KEY_TOKEN))
    rig = os.path.join(out_dir, _RIG_KEY_FILE)
    if regular(rig):
        found.append((rig, _KEY_RIG))
    shown = os.path.join(out_dir, _ADVERTISED_FILE)
    if regular(shown):
        found.append((shown, _KEY_ADVERTISED))
    nxt = os.path.join(out_dir, _RIG_NEXT_FILE)
    if regular(nxt):
        found.append((nxt, _KEY_RIG_NEXT))
    aside = os.path.join(out_dir, _RIG_ASIDE_DIR)
    if os.path.isdir(aside) and not os.path.islink(aside):
        for fn in sorted(os.listdir(aside)):
            full = os.path.join(aside, fn)
            if _ASIDE_NAME_RE.fullmatch(fn) and regular(full):
                found.append((full, _KEY_RIG_ASIDE + fn))
    pair = os.path.join(out_dir, _PAIR_FILE)
    if regular(pair):
        found.append((pair, _KEY_PAIR))
    ident = os.path.join(out_dir, _IDENT_DIR)
    if os.path.isdir(ident) and not os.path.islink(ident):
        for fn in sorted(os.listdir(ident)):
            full = os.path.join(ident, fn)
            if (_NSEC_NAME_RE.fullmatch(fn) or _WORDS_NAME_RE.fullmatch(fn)) and regular(full):
                found.append((full, _KEY_IDENT + fn))
        retired = os.path.join(ident, _RETIRED)
        if os.path.isdir(retired) and not os.path.islink(retired):
            for fn in sorted(os.listdir(retired)):
                full = os.path.join(retired, fn)
                if (_NSEC_NAME_RE.fullmatch(fn) or _WORDS_NAME_RE.fullmatch(fn)) and regular(full):
                    found.append((full, _KEY_RETIRED + fn))
        kept = os.path.join(ident, _BEFORE_RENAME)
        if os.path.isdir(kept) and not os.path.islink(kept):
            for fn in sorted(os.listdir(kept)):
                full = os.path.join(kept, fn)
                if (_NSEC_NAME_RE.fullmatch(fn) or _WORDS_NAME_RE.fullmatch(fn)) and regular(full):
                    found.append((full, _KEY_BEFORE + fn))
    return found


def _player_key(arc: str) -> bool:
    """A player's own key in a key archive (counted as a player): not a retired
    one, and not a before-rename copy of an old file name."""
    return (arc.startswith(_KEY_IDENT) and not arc.startswith(_KEY_RETIRED)
            and not arc.startswith(_KEY_BEFORE) and arc.endswith(".nsec"))


# --- optional password on the keys ---------------------------------------------------------
# scrypt (stdlib) stretches the password; AES-256-GCM (python3-cryptography, a deb dependency)
# seals an inner tar of keys/. Only keys/ is sealed: games are not secret, and the list must
# still show what a backup holds without asking for the password.
_SEAL_MAGIC = b"DTK1"
_SEAL_AAD = b"dart-trainer keys v1"
_SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1}
MIN_PASSWORD = 8
_KEYS_ENC = "keys.enc"


def _aesgcm():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:
        raise BackupError("this board cannot encrypt or decrypt: python3-cryptography is not "
                          "installed (sudo apt install python3-cryptography)", status=501)
    return AESGCM


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, dklen=32,
                          maxmem=64 * 1024 * 1024, **_SCRYPT)


def seal(blob: bytes, password: str) -> bytes:
    if len(password or "") < MIN_PASSWORD:
        raise BackupError("the key password needs at least %d characters" % MIN_PASSWORD)
    aes = _aesgcm()
    salt, nonce = os.urandom(16), os.urandom(12)
    return _SEAL_MAGIC + salt + nonce + aes(_derive(password, salt)).encrypt(nonce, blob, _SEAL_AAD)


def unseal(data: bytes, password: str) -> bytes:
    if not password:
        raise BackupError("this backup's keys are locked: enter its key password")
    if len(data) < 4 + 16 + 12 + 16 or not data.startswith(_SEAL_MAGIC):
        raise BackupError("the locked keys in this backup are damaged")
    aes = _aesgcm()
    from cryptography.exceptions import InvalidTag
    salt, nonce, body = data[4:20], data[20:32], data[32:]
    try:
        return aes(_derive(password, salt)).decrypt(nonce, body, _SEAL_AAD)
    except InvalidTag:
        raise BackupError("wrong key password, or the locked keys are damaged")


def _keys_tar(found: list[tuple[str, str]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:") as tar:
        for src, arc in found:
            tar.add(src, arcname=arc, recursive=False)
    return buf.getvalue()


def _archive_trigger(path: str) -> str:
    """daily, manual, or unknown.

    An archive written before the trigger was stored has a valid manifest and no
    trigger: that stays daily. A file this program did not write, an unreadable
    tar, or a tar with no manifest is unknown: not manual, not pruned, not counted.
    """
    try:
        with tarfile.open(path) as tar:
            try:
                member = tar.getmember("manifest.json")
            except KeyError:
                return "unknown"
            if not member.isfile():
                return "unknown"
            fh = tar.extractfile(member)
            if fh is None:
                return "unknown"
            raw = json.loads(fh.read().decode("utf-8"))
    except (OSError, tarfile.TarError, ValueError, UnicodeDecodeError, KeyError):
        return "unknown"
    if not isinstance(raw, dict):
        return "unknown"
    trigger = raw.get("trigger")
    return trigger if trigger in ("daily", "manual") else "daily"


def _archive_stamp(name: str) -> datetime | None:
    """The UTC time in a backup file name, or None."""
    try:
        return datetime.strptime(name[len("trainer-backup-"):][:15], "%Y%m%d-%H%M%S").replace(
            tzinfo=timezone.utc)
    except ValueError:
        return None


def _manual_names(dest: str, *, keys: bool) -> list[str]:
    names = []
    for n in os.listdir(dest):
        if not _name_ok(n):
            continue
        if is_keys_archive(n) != keys:
            continue
        if _archive_trigger(os.path.join(dest, n)) == "manual":
            names.append(n)
    return names


def _refuse_recent_manual(dest: str, stamp: datetime, keys: bool = False) -> None:
    """A manual export inside MANUAL_GAP_S of the previous manual one of the same kind is refused."""
    newest = None
    for n in _manual_names(dest, keys=keys):
        ts = _archive_stamp(n)
        if ts is not None and (newest is None or ts > newest):
            newest = ts
    if newest is not None and (stamp - newest).total_seconds() < MANUAL_GAP_S:
        raise BackupError(
            "A backup was written less than a minute ago. Wait a minute and try again.",
            status=429)


def _prune_archives(dest: str, keep: int = KEEP_ARCHIVES) -> None:
    """Daily archives only. A key archive was made by hand for a move and stays.
    A manual export is never deleted here, and never counts toward the daily keep."""
    names = []
    for n in os.listdir(dest):
        if not _name_ok(n) or is_keys_archive(n):
            continue
        trigger = _archive_trigger(os.path.join(dest, n))
        if trigger != "daily":
            continue
        names.append(n)
    names.sort(reverse=True)
    for n in names[keep:]:
        try:
            os.unlink(os.path.join(dest, n))
        except OSError:
            pass


def _refuse_full_key_folder(dest: str) -> None:
    """Key archives are never deleted by the program: another device could push out the owner's copy."""
    n = 0
    for name in os.listdir(dest):
        if _name_ok(name) and is_keys_archive(name):
            n += 1
    if n >= KEEP_KEY_ARCHIVES:
        raise BackupError("There are 20 key backups in the backup folder. Move or delete old ones first.")


def _prune_manual_archives(dest: str, keep: int = KEEP_MANUAL_ARCHIVES) -> None:
    """Manual archives only, newest `keep` kept. Daily archives and key archives stay."""
    names = _manual_names(dest, keys=False)
    names.sort(reverse=True)
    for n in names[keep:]:
        try:
            os.unlink(os.path.join(dest, n))
        except OSError:
            pass


def export_archive(out_dir: str, dest: str, cal_root: str | None = None,
                   now: datetime | None = None, *, keys_rig_id: str | None = None,
                   password: str = "", daily: bool = False) -> dict:
    """Write one tar. Safe while a game is in progress (SQLite online backup).

    `keys_rig_id` set = a key archive for that rig id (manual export only): the key files
    go in under keys/, or sealed in keys.enc when `password` is given, and the file is 0600.
    """
    dest = check_dir(dest, out_dir, cal_root)
    want_keys = keys_rig_id is not None
    if want_keys and not _RIG_ID_RE.fullmatch(keys_rig_id or ""):
        raise BackupError("this board's rig id cannot be written into a backup")
    if password and not want_keys:
        raise BackupError("a key password only applies to a backup with keys")
    found = _collect_keys(out_dir) if want_keys else []
    sealed = seal(_keys_tar(found), password) if (want_keys and password) else None
    cal_root = cal_root or os.path.join(out_dir, "calibration")
    src_db = os.path.join(out_dir, "stats.db")
    if not os.path.isfile(src_db):
        raise BackupError("no games database on this board")
    stamp = now or datetime.now(timezone.utc)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    stamp = stamp.astimezone(timezone.utc)
    if not daily:
        _refuse_recent_manual(dest, stamp, keys=want_keys)
        if want_keys:
            _refuse_full_key_folder(dest)
    name, stamp = _pick_name(dest, stamp, keys=want_keys)
    partial = os.path.join(dest, name + ".partial")
    final = os.path.join(dest, name)
    _clear_partials(dest)
    tmp = tempfile.mkdtemp(prefix="trainer-backup-")
    left_household = 0
    left_residents = 0
    try:
        db_copy = os.path.join(tmp, "stats.db")
        _sqlite_backup(src_db, db_copy)
        games, throws = _counts(db_copy)
        manifest = {
            "created_ts": stamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "games": games,
            "throws": throws,
            "version": 1,
            "trigger": "daily" if daily else "manual",
        }
        if want_keys:
            manifest["rig_id"] = keys_rig_id
            manifest["keys"] = "sealed" if sealed is not None else "plain"
            manifest["key_files"] = len(found)
        raw = json.dumps(manifest).encode("utf-8")
        # A key archive is 0600 from its first byte; a daily one keeps the umask's mode.
        mode = 0o600 if want_keys else 0o644
        fd = os.open(partial, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode)
        with os.fdopen(fd, "wb") as fh, tarfile.open(fileobj=fh, mode="w:") as tar:
            tar.add(db_copy, arcname="stats.db", recursive=False)
            for member in _JSON_MEMBERS:
                src = os.path.join(out_dir, member)
                if os.path.isfile(src) and not os.path.islink(src):
                    tar.add(src, arcname=member, recursive=False)
            _add_calibration(tar, cal_root)
            left_household = _add_household(tar, out_dir, int(stamp.timestamp()))
            left_residents = _add_residents(tar, out_dir, int(stamp.timestamp()))
            if sealed is not None:
                enc = tarfile.TarInfo(_KEYS_ENC)
                enc.size, enc.mode, enc.mtime = len(sealed), 0o600, int(stamp.timestamp())
                tar.addfile(enc, io.BytesIO(sealed))
            elif want_keys:
                for src, arc in found:
                    tar.add(src, arcname=arc, recursive=False)
            info = tarfile.TarInfo("manifest.json")
            info.size = len(raw)
            info.mtime = int(stamp.timestamp())
            tar.addfile(info, io.BytesIO(raw))
        os.replace(partial, final)
    except Exception:
        if os.path.exists(partial):
            try:
                os.unlink(partial)
            except OSError:
                pass
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if daily:
        _prune_archives(dest)
    else:
        _prune_manual_archives(dest)
    if left_household:
        print("[trainer] backup left out %d household record%s" % (
            left_household, "" if left_household == 1 else "s"), flush=True)
    if left_residents:
        print("[trainer] backup left out %d resident record%s" % (
            left_residents, "" if left_residents == 1 else "s"), flush=True)
    out = {"name": name, "games": games, "throws": throws,
           "bytes": os.path.getsize(final), "created_ts": manifest["created_ts"]}
    if left_household:
        out["household_left_out"] = left_household
    if left_residents:
        out["residents_left_out"] = left_residents
    if want_keys:
        arcs = {arc for _, arc in found}
        out["keys"] = {
            "rig_id": keys_rig_id, "sealed": sealed is not None,
            "board_key": _KEY_TOKEN in arcs, "pairing": _KEY_PAIR in arcs,
            "players": sum(1 for a in arcs if _player_key(a)),
            # A hand-provisioned token lives in config.env, which no backup carries.
            "board_key_in_config": bool((os.environ.get("DT_CENTRAL_TOKEN") or "").strip()),
        }
    return out


def _members_upto_cap(tar: tarfile.TarFile) -> list:
    """Read headers until the member cap is passed, then refuse. Does not build a longer list."""
    members = []
    for member in tar:
        members.append(member)
        if len(members) > _MAX_MEMBERS:
            raise BackupError("backup has too many files")
    return members


def _read_manifest(path: str) -> dict:
    with tarfile.open(path, "r:") as tar:
        member = None
        for found in _members_upto_cap(tar):
            if found.name == "manifest.json":
                member = found
        if member is None:
            raise BackupError("backup has no manifest")
        if not member.isfile():
            raise BackupError("backup manifest is not a file")
        fh = tar.extractfile(member)
        if fh is None:
            raise BackupError("backup manifest is unreadable")
        doc = json.loads(fh.read(65536).decode("utf-8"))
    if not isinstance(doc, dict):
        raise BackupError("backup manifest is not an object")
    return doc


def list_archives(dest: str) -> list[dict]:
    if not dest or not os.path.isdir(dest):
        return []
    names = sorted((n for n in os.listdir(dest) if _name_ok(n)), reverse=True)
    out = []
    for n in names:
        path = os.path.join(dest, n)
        item = {"name": n, "bytes": os.path.getsize(path),
                "games": None, "throws": None, "created_ts": None,
                "keys": None, "rig_id": None}
        try:
            man = _read_manifest(path)
            item["games"] = man.get("games")
            item["throws"] = man.get("throws")
            item["created_ts"] = man.get("created_ts")
            if man.get("keys") in ("plain", "sealed"):
                item["keys"] = man["keys"]
                item["rig_id"] = man.get("rig_id")
        except PermissionError:
            item["unreadable"] = True          # e.g. copied in with sudo: the UI says how to fix it
        except (OSError, ValueError, tarfile.TarError, BackupError):
            pass
        out.append(item)
    return out


_STAMP_RE = re.compile(r"^trainer-backup-(\d{8}-\d{6})")
_KEYS_STAMP_RE = re.compile(r"^trainer-backup-(\d{8}-\d{6})-keys\.tar$")


def newer_key_backup(dest: str, name: str) -> bool:
    """A key backup (`-keys.tar`) in `dest` written after the archive `name`: it may hold player keys
    the plain archive's records do not know left the board (never-left IDs).
    Judged by the names' stamps (one clock wrote them); a locked one cannot be looked into, so any
    such file counts."""
    m = _STAMP_RE.match(name or "")
    if not m or not dest or not os.path.isdir(dest):
        return False
    for n in os.listdir(dest):
        k = _KEYS_STAMP_RE.match(n)
        if k and n != name and k.group(1) > m.group(1):
            return True
    return False


def _member_parts(member: tarfile.TarInfo) -> list[str]:
    """The member's path segments. An empty segment, `.` or `..` is refused.

    A directory name may end in `/`; a file name may not. `//` is never allowed.
    """
    name = member.name.replace("\\", "/")
    if name.startswith("/"):
        raise BackupError("archive contains an absolute path")
    parts = name.split("/")
    if member.isdir() and parts and parts[-1] == "":
        parts = parts[:-1]
    if not parts or any(p == "" or p in ("..", ".") for p in parts):
        raise BackupError("archive path is not allowed")
    return parts


def _member_name(member: tarfile.TarInfo) -> str:
    return "/".join(_member_parts(member))


def _inside(root: str, path: str) -> str:
    """`path` when its real location stays inside `root`; otherwise refuse."""
    root_real = os.path.realpath(root)
    parent = os.path.dirname(path) or root
    parent_real = os.path.realpath(parent)
    base = os.path.basename(path)
    if base in ("", ".", ".."):
        raise BackupError("archive path is not allowed")
    target = os.path.join(parent_real, base)
    if os.path.lexists(path) and not os.path.islink(path):
        target = os.path.realpath(path)
    if target != root_real and not target.startswith(root_real + os.sep):
        raise BackupError("archive path is not allowed")
    return path


def _member_kind(member: tarfile.TarInfo) -> str | None:
    """What this member is, or None when this version does not know it.

    Unsafe members raise before that: an absolute path, an empty segment, `..` or `.`,
    a link, a special file, and a household-shaped member over the size cap. None means
    skip, never extract.
    """
    parts = _member_parts(member)
    if member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
        raise BackupError("archive contains a link or special file")
    if member.isdir():
        if parts[0] == "calibration" or parts in (
                ["keys"], ["keys", "identities"], ["keys", "identities", _RETIRED],
                ["keys", "identities", _BEFORE_RENAME],
                ["keys", "rig-aside"], [_HOUSEHOLD_DIR], [_RESIDENTS_DIR]):
            return "dir"
        return None
    if len(parts) == 1 and (parts[0] in _FILE_MEMBERS or parts[0] == _KEYS_ENC):
        return parts[0]
    if parts[0] == "calibration" and len(parts) >= 2:
        return "cal"
    if len(parts) == 2 and parts[0] == _HOUSEHOLD_DIR and _HOUSEHOLD_NAME_RE.fullmatch(parts[1]):
        if member.size > _HOUSEHOLD_MAX:
            raise BackupError("a household pass in the backup is too large")
        return "household"
    if len(parts) == 2 and parts[0] == _RESIDENTS_DIR and _RESIDENT_NAME_RE.fullmatch(parts[1]):
        if member.size > _HOUSEHOLD_MAX:
            raise BackupError("a resident pass in the backup is too large")
        return "resident"
    if "/".join(parts) in (_KEY_TOKEN, _KEY_PAIR, _KEY_RIG, _KEY_RIG_NEXT, _KEY_ADVERTISED):
        return "key"
    if len(parts) == 3 and parts[:2] == ["keys", "rig-aside"] and _ASIDE_NAME_RE.fullmatch(parts[2]):
        return "key"
    if len(parts) == 3 and parts[:2] == ["keys", "identities"] and (
            _NSEC_NAME_RE.fullmatch(parts[2]) or _WORDS_NAME_RE.fullmatch(parts[2])):
        return "key"
    if len(parts) == 4 and parts[:3] == ["keys", "identities", _RETIRED] and (
            _NSEC_NAME_RE.fullmatch(parts[3]) or _WORDS_NAME_RE.fullmatch(parts[3])):
        return "key"
    if len(parts) == 4 and parts[:3] == ["keys", "identities", _BEFORE_RENAME] and (
            _NSEC_NAME_RE.fullmatch(parts[3]) or _WORDS_NAME_RE.fullmatch(parts[3])):
        return "key"
    return None


def resolve_archive(dest: str, name: str) -> str:
    """Basename matching the pattern, and the real path stays inside `dest`."""
    if not name or os.path.basename(name) != name or not _name_ok(name):
        raise BackupError("unknown backup")
    if not dest or not os.path.isdir(dest):
        raise BackupError("backup folder does not exist")
    root = os.path.realpath(dest)
    path = os.path.realpath(os.path.join(root, name))
    if os.path.dirname(path) != root or not os.path.isfile(path) or os.path.islink(os.path.join(root, name)):
        raise BackupError("backup is outside the backup folder")
    return path


def _extract(path: str, dest: str, password: str = "") -> dict:
    """Validate every member, then copy the known files into `dest`.

    A link, `..`, `.`, an absolute path or a special file rejects the archive, and so does a
    known member that is damaged, repeated, truncated or over the size cap. A regular file or
    directory this version does not know is skipped: not extracted, and no directory created
    for it. Key files land 0600. Sealed keys are opened with `password` and checked the same
    way; a known member in there that is not a key rejects the archive.
    """
    size = os.path.getsize(path)
    if size > MAX_BYTES:
        raise BackupError("backup is larger than 512 MB")
    try:
        tar = tarfile.open(path, "r:")
    except PermissionError as e:
        # A key backup is 0600; copied in with `sudo cp` it belongs to root.
        raise BackupError("this board's user %s cannot read %s. On the Pi: sudo chown %s: %s"
                          % (_user(), os.path.basename(path), _user(), path)) from e
    except tarfile.TarError as e:
        raise BackupError("backup is not a tar archive") from e
    skipped = _Skipped()
    with tar:
        seen = _copy_members(tar, dest, skipped)
    if "stats.db" not in seen:
        raise BackupError("backup has no games database")
    if _KEYS_ENC in seen:
        if any(n.startswith("keys/") for n in seen):
            raise BackupError("backup has both locked and open keys")
        blob = unseal(open(os.path.join(dest, _KEYS_ENC), "rb").read(), password)
        os.unlink(os.path.join(dest, _KEYS_ENC))
        try:
            inner = tarfile.open(fileobj=io.BytesIO(blob), mode="r:")
        except tarfile.TarError as e:
            raise BackupError("the locked keys in this backup are damaged") from e
        with inner:
            keys = _copy_members(inner, dest, skipped, only_keys=True)
        seen.discard(_KEYS_ENC)
        seen |= keys
    return {"files": [m for m in _JSON_MEMBERS if m in seen],
            "has_cal": any(n.startswith("calibration/") for n in seen),
            "has_household": any(n.startswith(_HOUSEHOLD_DIR + "/") for n in seen),
            "has_residents": any(n.startswith(_RESIDENTS_DIR + "/") for n in seen),
            "keys": sorted(n for n in seen if n.startswith("keys/")),
            "left_out": skipped}


def _copy_members(tar: tarfile.TarFile, dest: str, skipped: _Skipped, only_keys: bool = False) -> set:
    total = 0
    seen: set = set()
    root = os.path.realpath(dest)
    members = _members_upto_cap(tar)
    for member in members:
        kind = _member_kind(member)
        if kind is None:
            skipped.note_member(member)          # not read, not created, not in `seen`
            continue
        if only_keys and not (kind == "key" or (kind == "dir" and _is_key_dir(member))):
            raise BackupError("the locked keys in this backup hold something else")
        if kind == "dir":
            continue
        parts = _member_parts(member)
        norm = "/".join(parts)
        if norm in seen:
            raise BackupError("archive repeats a member")
        seen.add(norm)
        if member.size < 0 or member.size > MAX_BYTES:
            raise BackupError("backup is larger than 512 MB")
        total += member.size
        if total > MAX_BYTES:
            raise BackupError("backup is larger than 512 MB")
        out = _dest_for(root, parts)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        parent = os.path.realpath(os.path.dirname(out))
        if parent != root and not parent.startswith(root + os.sep):
            raise BackupError("archive path is not allowed")
        fh = tar.extractfile(member)
        if fh is None:
            raise BackupError("archive member is unreadable")
        left = member.size
        secret = kind in ("key", _KEYS_ENC, "household", "resident")
        fd = os.open(out, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600 if secret else 0o644)
        with os.fdopen(fd, "wb") as f:
            while left:
                chunk = fh.read(min(1024 * 1024, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left:
            raise BackupError("archive member is truncated")
    return seen


def _dest_for(root: str, parts: list[str]) -> str:
    """Join `parts` under `root`, refusing a symlink that would write outside it."""
    if not parts or any(p == "" or p in ("..", ".") for p in parts):
        raise BackupError("archive path is not allowed")
    cur = root
    for p in parts[:-1]:
        cur = os.path.join(cur, p)
        if os.path.islink(cur):
            raise BackupError("archive path is not allowed")
    return _inside(root, os.path.join(cur, parts[-1]))


def _integrity(db_path: str) -> tuple[int, int]:
    """A readable BackupError (400) for any database SQLite cannot open — never a raw
    sqlite3 error, which the route would turn into a bare 500."""
    try:
        con = sqlite3.connect(db_path)
        try:
            row = con.execute("PRAGMA integrity_check").fetchone()
            if row is None or row[0] != "ok":
                raise BackupError("backup database failed its integrity check")
            names = {r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if "games" not in names or "throws" not in names:
                raise BackupError("backup database has no games")
            return _counts(db_path)
        finally:
            con.close()
    except sqlite3.Error as e:
        raise BackupError("backup database is damaged or not a database") from e


def _load_json(path: str, name: str):
    try:
        return json.loads(open(path, encoding="utf-8").read())
    except (OSError, UnicodeError, ValueError) as e:
        raise BackupError("%s is not JSON" % name) from e


def _check_players(doc) -> bool:
    return isinstance(doc, list) and all(
        isinstance(row, dict) and isinstance(row.get("name"), str) for row in doc)


def _check_highscores(doc) -> bool:
    """{game_mode: [row, ...]} — the shape LocalLeaderboard reads and sorts."""
    return isinstance(doc, dict) and all(
        isinstance(mode, str) and isinstance(rows, list)
        and all(isinstance(r, dict) and "metric" in r for r in rows)
        for mode, rows in doc.items())


def _check_bindings(doc) -> bool:
    """{"names": {name: {"npub": "npub1…", …}}} — public data only (trainer.bindings)."""
    from trainer.bindings import check_file
    return check_file(doc)


def _check_groups(doc) -> bool:
    """[{hash, name}] — Groups matches and removes rows by `hash`."""
    return isinstance(doc, list) and all(
        isinstance(row, dict) and isinstance(row.get("hash"), str) for row in doc)


_CHECKS = {
    "players.json": (_check_players, "players.json is not a player list"),
    "highscores.json": (_check_highscores, "highscores.json is not a highscore table"),
    "groups.json": (_check_groups, "groups.json is not a group list"),
    "bindings.json": (_check_bindings, "bindings.json is not a name list"),
}


def _check_member(path: str, name: str) -> None:
    if name == "settings.json":
        # A damaged choice is restored as written; the board then reads sending as off.
        return
    ok, why = _CHECKS[name]
    if not ok(_load_json(path, name)):
        raise BackupError(why)


def _check_calibration(root: str) -> None:
    found = False
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
        for fn in filenames:
            full = os.path.join(dirpath, fn)
            if os.path.islink(full):
                raise BackupError("calibration file is a link")
            found = True
            try:
                json.loads(open(full, encoding="utf-8").read())
            except (OSError, UnicodeError, ValueError) as e:
                raise BackupError("calibration file is not JSON") from e
    if not found:
        raise BackupError("backup calibration is empty")


def _advertised_ok(text: str) -> bool:
    """Pubkey and a unix second, the shape ``rig_key`` writes. Not a secret."""
    lines = text.splitlines()
    if len(lines) != 2 or not _ADVERTISED_PUB_RE.fullmatch(lines[0]):
        return False
    return lines[1].isdigit() and len(lines[1]) <= 16


def holds_consent(out_dir: str) -> bool:
    """True when this board holds a consent pass: a phone pass, or a resident pass.

    A play-only pass (empty content) does not count. An unreadable file does not count.
    """
    return (_dir_has_consent(os.path.join(out_dir, _HOUSEHOLD_DIR), _HOUSEHOLD_NAME_RE)
            or _dir_has_consent(os.path.join(out_dir, _RESIDENTS_DIR), _RESIDENT_NAME_RE)
            or _dir_has_consent(os.path.join(out_dir, "guests"), re.compile(r"^[0-9a-f]{32}\.json$")))


def _dir_has_consent(root: str, name_re: re.Pattern) -> bool:
    if not os.path.isdir(root) or os.path.islink(root):
        return False
    try:
        names = os.listdir(root)
    except OSError:
        return False
    for fn in names:
        if not name_re.fullmatch(fn):
            continue
        path = os.path.join(root, fn)
        if os.path.islink(path) or not os.path.isfile(path):
            continue
        if _file_consents(path):
            return True
    return False


def _file_consents(path: str) -> bool:
    try:
        raw = open(path, encoding="utf-8").read(_HOUSEHOLD_MAX)
        rec = json.loads(raw)
    except (OSError, UnicodeError, ValueError):
        return False
    if not isinstance(rec, dict):
        return False
    if rec.get("consent") is True:
        return True
    evt = rec.get("event")
    content = evt.get("content") if isinstance(evt, dict) else None
    return isinstance(content, str) and content.startswith("ocd-consent:v1:")


def _check_keys(tmp: str, names: list[str]) -> str:
    """Every key file has the shape the board writes; returns the archive's rig id."""
    if not names:
        return ""
    man = _load_json(os.path.join(tmp, "manifest.json"), "manifest.json")
    rig_id = man.get("rig_id") if isinstance(man, dict) else None
    if not isinstance(rig_id, str) or not _RIG_ID_RE.fullmatch(rig_id):
        raise BackupError("backup has keys but no board id")
    for n in names:
        try:
            text = open(os.path.join(tmp, n), encoding="utf-8").read().strip()
        except (OSError, UnicodeError) as e:
            raise BackupError("a key file in this backup is unreadable") from e
        if n == _KEY_TOKEN and not _TOKEN_RE.fullmatch(text):
            raise BackupError("the board key in this backup is damaged")
        if n == _KEY_ADVERTISED and not _advertised_ok(text):
            raise BackupError("the advertise record in this backup is damaged")
        if n == _KEY_RIG or n == _KEY_RIG_NEXT or n.startswith(_KEY_RIG_ASIDE):
            from trainer import identity
            try:
                identity.from_nsec(text)
            except ValueError:
                raise BackupError("the rig key in this backup is damaged") from None
        if n == _KEY_PAIR:
            try:
                doc = json.loads(text)
            except ValueError:
                doc = None
            if not isinstance(doc, dict):
                raise BackupError("the dart-room pairing in this backup is damaged")
        if n.startswith(_KEY_IDENT) and n.endswith(".words"):
            if not _WORDS_RE.fullmatch(text):
                raise BackupError("a player key in this backup is damaged")
        elif n.startswith(_KEY_IDENT) and not _NSEC_RE.fullmatch(text):
            raise BackupError("a player key in this backup is damaged")
    return rig_id


def _key_dest(out_dir: str, arc: str) -> str:
    if not arc or arc.startswith("/") or "//" in arc or arc.endswith("/"):
        raise BackupError("archive path is not allowed")
    if any(p in ("", ".", "..") for p in arc.split("/")):
        raise BackupError("archive path is not allowed")
    if arc == _KEY_TOKEN:
        dest = os.path.join(out_dir, _TOKEN_FILE)
    elif arc == _KEY_PAIR:
        dest = os.path.join(out_dir, _PAIR_FILE)
    elif arc == _KEY_RIG:
        dest = os.path.join(out_dir, _RIG_KEY_FILE)
    elif arc == _KEY_ADVERTISED:
        dest = os.path.join(out_dir, _ADVERTISED_FILE)
    elif arc == _KEY_RIG_NEXT:
        dest = os.path.join(out_dir, _RIG_NEXT_FILE)
    elif arc.startswith(_KEY_RIG_ASIDE):
        dest = os.path.join(out_dir, _RIG_ASIDE_DIR, arc[len(_KEY_RIG_ASIDE):])
    else:
        dest = os.path.join(out_dir, _IDENT_DIR, arc[len(_KEY_IDENT):])
    return _inside(out_dir, dest)


def _key_plan(names: list[str], archive_id: str, rig_id: str | None, rig_id_auto: bool) -> dict:
    """Which keys go in, and what happens to the board id.

    same       — the archive is this board's own: everything goes in.
    restore    — this board's id is derived (DT_RIG_ID=auto): everything goes in and the
                 archive's id is recorded for the next start.
    set_config — DT_RIG_ID names a different board. The board key, the rig key and pairing
                 would be refused under that name, so only player keys go in; the person sets
                 DT_RIG_ID to the archive's id and imports again. A working board is never
                 switched to credentials that cannot work.
    """
    if not names:
        return {"action": "none", "install": []}
    if rig_id is None or archive_id == rig_id:
        return {"action": "same", "install": list(names)}
    if rig_id_auto:
        return {"action": "restore", "install": list(names)}
    return {"action": "set_config",
            "install": [n for n in names if n.startswith(_KEY_IDENT)]}


def _arc_npub(tmp: str, arc: str) -> str | None:
    """The npub of a player key file (nsec) or of kept words (words) in the extracted archive;
    None when it cannot be read here (no crypto libraries, or a damaged file)."""
    try:
        from trainer import identity
        if not identity.AVAILABLE:
            return None
        text = open(os.path.join(tmp, arc), encoding="utf-8").read().strip()
        ident = identity.from_nsec(text) if arc.endswith(".nsec") else identity.from_mnemonic(text)
        return ident.npub
    except Exception:  # noqa: BLE001 — unreadable means "cannot judge", never a failed import
        return None


def _key_homes(tmp: str, out_dir: str, install: list[str], bindings_path: str) -> dict:
    """Which incoming player keys must NOT go back under a name.

    A key backup can be older than the board's bindings: a plain restore continued a never-left ID
    under a new npub (bindings.continue_as, the old binding retired as `continued`), or the name was
    freed or given to the same person's own ID. Such a key would overwrite the name's current key
    and its kept words, while the binding names the new npub. It goes to identities/retired/ instead
    (kept, 0600, never a player's key) and the name keeps its newer ID. A key goes aside when its npub
    is bound to no name here AND (it was retired from a name here, or the name its file is named
    after belongs to another npub). Anything else installs as before.

    Returns {arc: {"name": the name (as shown) that kept its newer ID or None, "npub": the key's npub,
    "kept": that name's npub or None}}. Npubs stay inside the board: the caller logs short keys only."""
    try:
        with open(bindings_path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        raw = {}
    raw = raw if isinstance(raw, dict) else {}
    got_names, got_retired = raw.get("names"), raw.get("retired")
    names = {k: v for k, v in got_names.items() if isinstance(v, dict) and isinstance(v.get("npub"), str)} \
        if isinstance(got_names, dict) else {}
    retired = [r for r in got_retired if isinstance(r, dict)] if isinstance(got_retired, list) else []

    def current(npub: str) -> str | None:
        return next((v.get("name") or k for k, v in names.items()
                     if v["npub"] == npub and v.get("alias_of") is None), None)

    from trainer.identity import key_path
    by_file = {}
    for k, v in names.items():                     # the key file each bound name (current or old) owns
        for shown in {k, v.get("name") or k}:
            by_file.setdefault(os.path.basename(key_path(out_dir, shown)), v["npub"])
    out = {}
    for arc in install:
        if not arc.startswith(_KEY_IDENT) or arc.startswith(_KEY_RETIRED) \
                or arc.startswith(_KEY_BEFORE) \
                or not (arc.endswith(".nsec") or arc.endswith(".words")):
            continue
        npub = _arc_npub(tmp, arc)
        if npub is None or any(v["npub"] == npub for v in names.values()):
            continue                               # its own name, or nothing to judge by: as before
        owner = by_file.get(arc[len(_KEY_IDENT):].rsplit(".", 1)[0] + ".nsec")
        gone = [r for r in retired if r.get("npub") == npub]
        if owner is not None and owner != npub:
            out[arc] = {"name": current(owner), "npub": npub, "kept": owner}
        elif gone:
            r = max(gone, key=lambda r: r.get("retired_ts") or 0)
            holder = names.get(str(r.get("name") or ""), {}).get("npub")
            out[arc] = {"name": current(holder) if holder else None, "npub": npub, "kept": holder}
    return out


def _retired_dests(out_dir: str, arcs, stamp: int) -> dict:
    """{arc: identities/retired/<stem>-<stamp>.<ext>}, the shape identity.set_aside writes. A key
    and its words share one stem; never an existing file."""
    d = os.path.join(out_dir, _IDENT_DIR, _RETIRED)
    taken: set = set()
    bases: dict = {}
    out = {}
    for arc in sorted(arcs):
        stem, ext = arc[len(_KEY_IDENT):].rsplit(".", 1)
        if stem not in bases:
            n = 0
            while True:
                cand = "%s-%d" % (stem, stamp) + ("" if n == 0 else "-%d" % n)
                if cand not in taken and not os.path.lexists(os.path.join(d, cand + ".nsec")) \
                        and not os.path.lexists(os.path.join(d, cand + ".words")):
                    break
                n += 1
            bases[stem] = cand
            taken.add(cand)
        out[arc] = _inside(out_dir, os.path.join(d, bases[stem] + "." + ext))
    return out


def _aside_dir(out_dir: str) -> str:
    ts = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    path = os.path.join(out_dir, "replaced-" + ts)
    n = 0
    while os.path.exists(path):
        n += 1
        path = os.path.join(out_dir, "replaced-%s-%d" % (ts, n))
    os.makedirs(path)
    return path


def _clear_path(path: str) -> None:
    if os.path.islink(path) or os.path.isfile(path):
        os.unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)


def _private_mode(path: str) -> bool:
    """True when `path` is a file that group and others cannot read."""
    try:
        return os.path.isfile(path) and (os.stat(path).st_mode & 0o077) == 0
    except OSError:
        return False


def _copy_restored(src: str, dest: str) -> None:
    """Copy `src` to `dest`. A private source is 0600 from the first byte."""
    if os.path.lexists(dest):
        os.unlink(dest)
    if _private_mode(src):
        fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as out, open(src, "rb") as inp:
            shutil.copyfileobj(inp, out)
        shutil.copystat(src, dest)
        os.chmod(dest, 0o600)
        return
    shutil.copy2(src, dest)


def _replace_file(src: str, dest: str, aside: str, undo: list) -> None:
    """Copy `dest` to `aside` when it exists, then atomic-replace it from `src`.

    The incoming file is written beside `dest` so the replace stays on one filesystem.
    A private file is 0600 from the first byte of that incoming copy.
    """
    if os.path.islink(dest):
        raise BackupError("refusing to replace a link")
    if ".." in dest.replace("\\", "/").split("/"):
        raise BackupError("archive path is not allowed")
    had = os.path.isfile(dest)
    if had:
        os.makedirs(os.path.dirname(aside), exist_ok=True)
        _copy_restored(dest, aside)
    incoming = dest + ".incoming"
    _copy_restored(src, incoming)

    def _undo(dest=dest, aside=aside, had=had, incoming=incoming):
        if os.path.exists(incoming):
            os.unlink(incoming)
        if had and os.path.isfile(aside):
            inc = dest + ".incoming"
            _copy_restored(aside, inc)
            os.replace(inc, dest)
        elif not had and os.path.isfile(dest):
            os.unlink(dest)

    undo.append(_undo)
    os.replace(incoming, dest)


def _retire_sidecars(db_path: str, aside_dir: str, undo: list) -> None:
    """Copy -wal/-shm aside, then delete them. A leftover WAL is applied to whatever
    file is opened next — including the database just swapped in."""
    for suffix in ("-wal", "-shm"):
        side = db_path + suffix
        if not os.path.lexists(side):
            continue
        if not os.path.islink(side) and os.path.isfile(side):
            shutil.copy2(side, os.path.join(aside_dir, os.path.basename(side)))
        os.unlink(side)

    def _undo(db_path=db_path):
        for suffix in ("-wal", "-shm"):
            p = db_path + suffix
            if os.path.lexists(p):
                os.unlink(p)

    undo.append(_undo)


def _replace_tree(src: str, dest: str, aside: str, undo: list) -> None:
    if os.path.islink(dest):
        raise BackupError("calibration path is a link")
    if ".." in dest.replace("\\", "/").split("/"):
        raise BackupError("archive path is not allowed")
    if os.path.lexists(dest) and not os.path.isdir(dest):
        raise BackupError("calibration path is not a directory")
    incoming = dest + ".incoming"
    _clear_path(incoming)
    shutil.copytree(src, incoming, symlinks=False)
    had = os.path.isdir(dest)
    moved = False
    if had:
        os.makedirs(os.path.dirname(aside), exist_ok=True)
        try:
            os.rename(dest, aside)
            moved = True
        except OSError:
            shutil.copytree(dest, aside, symlinks=False)
            shutil.rmtree(dest)

    def _undo(dest=dest, aside=aside, had=had, moved=moved, incoming=incoming):
        _clear_path(incoming)
        if os.path.isdir(dest):
            shutil.rmtree(dest)
        if not had:
            return
        if moved and os.path.isdir(aside):
            os.rename(aside, dest)
        elif os.path.isdir(aside):
            shutil.copytree(aside, dest, dirs_exist_ok=True)

    undo.append(_undo)
    os.rename(incoming, dest)


def _run_undo(undo: list) -> None:
    errors = []
    for fn in reversed(undo):
        try:
            fn()
        except Exception as e:  # noqa: BLE001 — one failed step must not skip the rest
            errors.append(e)
    if errors:
        raise BackupError(
            "import failed and the previous copies could not be put back", status=500)


def _rig_key_choice(out_dir: str, tmp: str, install: list[str]) -> str:
    """What this import does with ``keys/rig.nsec``.

    installed      — the plan includes it, and the board's file is absent or a regular
                     file that can be read. Written before household records are checked.
                     The previous file, when there was one, is kept under replaced-*/.
                     A key that has signed is installed too.
    kept           — a link, a file that is not regular, or one that cannot be read.
                     It stays. The secret is not logged.
    not_installed  — the plan does not include the rig key (no key archive, or set_config).
    """
    if _KEY_RIG not in install:
        return "not_installed"
    dest = os.path.join(out_dir, _RIG_KEY_FILE)
    if not os.path.lexists(dest):
        return "installed"
    # isfile follows a link; a link is not this board's key file.
    if os.path.islink(dest) or not os.path.isfile(dest):
        return "kept"
    try:
        open(dest, encoding="utf-8").read()
        open(os.path.join(tmp, _KEY_RIG), encoding="utf-8").read()
    except (OSError, UnicodeError):
        return "kept"
    return "installed"


def _rig_text(path: str) -> str | None:
    """The secret as text, or None when it cannot be read. Never logged."""
    try:
        return open(path, encoding="utf-8").read().strip()
    except (OSError, UnicodeError):
        return None


def _displaces_rig_key(out_dir: str, tmp: str) -> bool:
    """True when the archive's rig key is a different secret from the file on the board."""
    dest = os.path.join(out_dir, _RIG_KEY_FILE)
    if os.path.islink(dest) or not os.path.isfile(dest):
        return False
    here = _rig_text(dest)
    incoming = _rig_text(os.path.join(tmp, _KEY_RIG))
    if here is None or incoming is None:
        return False
    return here != incoming


def _park_rig_next(out_dir: str, tmp: str, undo: list) -> None:
    """Move ``.rig-key-next`` into the temp dir so a later adopt cannot retire the restored key.

    The undo puts the same bytes back. The stash copies them into ``replaced-*/`` at 0600.
    """
    nxt = os.path.join(out_dir, _RIG_NEXT_FILE)
    if os.path.islink(nxt) or not os.path.isfile(nxt):
        return
    parked = os.path.join(tmp, "previous-rig-key-next")
    _copy_restored(nxt, parked)
    os.chmod(parked, 0o600)
    os.unlink(nxt)

    def _undo(nxt=nxt, parked=parked):
        if os.path.isfile(parked) and not os.path.lexists(nxt):
            _copy_restored(parked, nxt)
            os.chmod(nxt, 0o600)

    undo.append(_undo)


def _rig_pubkey(out_dir: str):
    """The public key now on disk, or None. Does not create a key and does not log it."""
    try:
        from trainer import rig_key
        key = rig_key.load(out_dir)
    except Exception:  # noqa: BLE001 — no key to check against; the record is left out
        return None
    if key is None:
        return None
    pub = getattr(key, "pubkey", None)
    if not isinstance(pub, str) or len(pub) != 64:
        return None
    return pub


def _check_residents(root: str, skipped: _Skipped, rig_pk, rig_id) -> int:
    """Leave out a resident record that does not verify. Returns how many remain.

    None verified means the caller does not replace the tree: a local resident stays.
    """
    kept = 0
    for fn in sorted(os.listdir(root)):
        if not _RESIDENT_NAME_RE.fullmatch(fn):
            raise BackupError("unexpected archive member")
        path = os.path.join(root, fn)
        try:
            raw = open(path, encoding="utf-8").read(_HOUSEHOLD_MAX + 1)
            if len(raw) > _HOUSEHOLD_MAX:
                raise _LeaveOut()
            _accept_resident(json.loads(raw), fn, rig_pk, rig_id)
        except _LeaveOut:
            try:
                os.unlink(path)
            except OSError as e:
                raise BackupError("a resident pass in the backup could not be left out") from e
            skipped.note_resident(_RESIDENTS_DIR + "/" + fn)
            continue
        os.chmod(path, 0o600)
        kept += 1
    return kept


def _accept_resident(rec, fn: str, rig_pk, rig_id) -> None:
    """Shape, the file name, the signer npub, then check_board_resident. Else leave this one out."""
    _resident_shape(rec, fn)
    if not isinstance(rig_pk, str) or not rig_pk or not isinstance(rig_id, str) or not rig_id:
        raise _LeaveOut()
    evt = rec.get("event")
    pubkey = evt.get("pubkey") if isinstance(evt, dict) else None
    if not isinstance(pubkey, str):
        raise _LeaveOut()
    try:
        from trainer.identity import bech32_encode
        signer = bech32_encode("npub", bytes.fromhex(pubkey))
    except (OSError, ValueError) as e:
        raise _LeaveOut() from e
    if signer != rec.get("npub"):
        raise _LeaveOut()
    try:
        from trainer.guest_pass import check_board_resident
        check_board_resident(evt, rig_pk=rig_pk, rig_id=str(rig_id))
    except (OSError, ValueError, ImportError) as e:
        raise _LeaveOut() from e


def _place_rig_key(out_dir: str, tmp: str) -> list:
    """Write the archive's rig key to ``.rig-key`` at 0600. Returns the undo steps.

    The previous bytes, when there were any, sit at ``tmp/previous-rig-key`` until
    ``_stash_previous_rig_key`` copies them into the import's aside folder.
    """
    undo: list = []
    dest = os.path.join(out_dir, _RIG_KEY_FILE)
    try:
        if _displaces_rig_key(out_dir, tmp):
            _park_rig_next(out_dir, tmp, undo)
        _replace_file(os.path.join(tmp, _KEY_RIG), dest,
                      os.path.join(tmp, "previous-rig-key"), undo)
        os.chmod(dest, 0o600)
    except Exception:
        _run_undo(undo)
        raise  # noqa: BLE001 — undo the partial write, then keep the original error
    return undo


def _place_advertised(out_dir: str, tmp: str) -> list:
    """Restore ``.rig-key-advertised`` with the rig key, or clear it when the archive has none.

    The previous file, when there was one, sits at ``tmp/previous-rig-advertised`` until
    ``_stash_previous_rig_key`` copies it into the import's aside folder. Exact bytes
    when the archive has the record. No record means no prompt: the live file is moved
    aside and nothing is written in its place.
    """
    undo: list = []
    dest = os.path.join(out_dir, _ADVERTISED_FILE)
    src = os.path.join(tmp, _KEY_ADVERTISED)
    try:
        if os.path.isfile(src) and not os.path.islink(src):
            _replace_file(src, dest, os.path.join(tmp, "previous-rig-advertised"), undo)
            os.chmod(dest, 0o644)
            return undo
        if os.path.islink(dest) or not os.path.isfile(dest):
            return undo
        parked = os.path.join(tmp, "previous-rig-advertised")
        _copy_restored(dest, parked)
        os.unlink(dest)

        def _undo(dest=dest, parked=parked):
            if os.path.isfile(parked) and not os.path.lexists(dest):
                _copy_restored(parked, dest)
                os.chmod(dest, 0o644)

        undo.append(_undo)
    except Exception:
        _run_undo(undo)
        raise  # noqa: BLE001 — undo the partial write, then keep the original error
    return undo


def _stash_parked(tmp: str, aside: str, parked: str, dest_name: str) -> None:
    """Copy one parked file into the aside folder at 0600. A failed copy does not fail the import."""
    prev = os.path.join(tmp, parked)
    if not aside or os.path.islink(prev) or not os.path.isfile(prev):
        return
    try:
        data = open(prev, "rb").read()
    except OSError:
        return
    name = dest_name
    n = 0
    while os.path.lexists(os.path.join(aside, name)):
        n += 1
        name = dest_name + "-%d" % n
    try:
        fd = os.open(os.path.join(aside, name), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
    except OSError:
        return


def _stash_previous_rig_key(tmp: str, aside: str) -> None:
    """Keep the previous rig key, and a staged replacement of it, before the temp dir goes away.

    The live key is already the one this import chose. Neither file is logged.
    """
    _stash_parked(tmp, aside, "previous-rig-key", _RIG_KEY_FILE)
    _stash_parked(tmp, aside, "previous-rig-key-next", _RIG_NEXT_FILE)
    _stash_parked(tmp, aside, "previous-rig-advertised", _ADVERTISED_FILE)


def _retired_here(out_dir: str) -> bool:
    """True when the key now on disk matches one Replace board key moved under ``rig-keys-aside/``.

    The match is the file name, which is the public key. The secret is not read and not logged.
    """
    pub = _rig_pubkey(out_dir)
    if pub is None:
        return False
    root = os.path.join(out_dir, _RIG_ASIDE_DIR)
    if not os.path.isdir(root):
        return False
    try:
        names = os.listdir(root)
    except OSError:
        return False
    prefix = pub + "-"
    exact = pub + ".nsec"
    return any(name == exact or (name.startswith(prefix) and name.endswith(".nsec"))
               for name in names)


def import_archive(out_dir: str, dest: str, name: str, stats, *,
                   roster=None, leaderboard=None, groups=None, bindings=None,
                   cal_root: str | None = None, on_calibration=None, on_household=None,
                   rig_id: str | None = None, rig_id_auto: bool = True,
                   password: str = "", guests=None, elog=None) -> dict:
    """Replace stats.db, and players.json / highscores.json / groups.json / calibration
    when the archive has them.

    `stats.offline` holds the store lock across the file swap. The in-memory roster,
    leaderboard and groups, and the calibration, are reloaded only after that swap
    succeeds. Caller has already refused a live game.
    """
    cal_root = cal_root or os.path.join(out_dir, "calibration")
    path = resolve_archive(dest, name)
    tmp = tempfile.mkdtemp(prefix="trainer-import-")
    try:
        flags = _extract(path, tmp, password)
        games, throws = _integrity(os.path.join(tmp, "stats.db"))
        for member in flags["files"]:
            _check_member(os.path.join(tmp, member), member)
        if flags["has_cal"]:
            _check_calibration(os.path.join(tmp, "calibration"))
        # The rig key is a board credential and an identity. It is placed (or explicitly
        # kept) before household records are validated. A later failure undoes
        # only a key this import wrote.
        archive_id = _check_keys(tmp, flags["keys"])
        plan = _key_plan(flags["keys"], archive_id, rig_id, rig_id_auto)
        rig_choice = _rig_key_choice(out_dir, tmp, plan["install"])
        rig_undo: list = []
        if rig_choice == "installed":
            rig_undo = _place_rig_key(out_dir, tmp)
            try:
                rig_undo.extend(_place_advertised(out_dir, tmp))
            except Exception:
                _run_undo(rig_undo)
                raise
            plan["install"] = [n for n in plan["install"]
                               if n not in (_KEY_RIG, _KEY_ADVERTISED)]
        elif rig_choice == "kept":
            plan["install"] = [n for n in plan["install"]
                               if n not in (_KEY_RIG, _KEY_ADVERTISED)]
        else:
            plan["install"] = [n for n in plan["install"] if n != _KEY_ADVERTISED]
        try:
            if flags["has_household"]:
                _check_household(os.path.join(tmp, _HOUSEHOLD_DIR), flags["left_out"])
                os.chmod(os.path.join(tmp, _HOUSEHOLD_DIR), 0o700)
                _keep_removals(os.path.join(tmp, _HOUSEHOLD_DIR),
                               os.path.join(out_dir, _HOUSEHOLD_DIR))
            flags["residents_ok"] = False
            if flags["has_residents"]:
                check_id = archive_id if plan["action"] == "restore" and archive_id else rig_id
                if _check_residents(os.path.join(tmp, _RESIDENTS_DIR), flags["left_out"],
                                    _rig_pubkey(out_dir), check_id):
                    os.chmod(os.path.join(tmp, _RESIDENTS_DIR), 0o700)
                    flags["residents_ok"] = True
            if "bindings.json" in flags["files"]:
                from trainer.bindings import merge_into
                merge_into(os.path.join(tmp, "bindings.json"),
                           os.path.join(out_dir, "bindings.json"))
            if "players.json" in flags["files"]:
                from trainer.roster import keep_newer_answers
                keep_newer_answers(os.path.join(tmp, "players.json"),
                                   os.path.join(out_dir, "players.json"))
            # player keys whose name now belongs to a newer ID go to identities/retired/, never back
            # under the name; a key and its words move together
            merged = (os.path.join(tmp, "bindings.json") if "bindings.json" in flags["files"]
                      else os.path.join(out_dir, "bindings.json"))
            homes = _key_homes(tmp, out_dir, plan["install"], merged)
            stems = {a[len(_KEY_IDENT):].rsplit(".", 1)[0] for a in homes}
            set_aside = [a for a in plan["install"] if a.startswith(_KEY_IDENT)
                         and not a.startswith(_KEY_RETIRED) and not a.startswith(_KEY_BEFORE)
                         and a[len(_KEY_IDENT):].rsplit(".", 1)[0] in stems]
            if set_aside:
                plan["install"] = [a for a in plan["install"] if a not in set_aside]
            arrived = sorted({n for a in plan["install"] + set_aside if _player_key(a)
                              and (n := _arc_npub(tmp, a)) is not None})
            if plan["action"] == "restore":
                with open(os.path.join(tmp, RESTORED_RIG_ID), "w") as f:
                    f.write(archive_id + "\n")
            holder: dict = {}

            def swap():
                aside = _aside_dir(out_dir)
                holder["aside"] = aside
                undo: list = []
                try:
                    db_path = os.path.join(out_dir, "stats.db")
                    _retire_sidecars(db_path, aside, undo)
                    _replace_file(os.path.join(tmp, "stats.db"), db_path,
                                  os.path.join(aside, "stats.db"), undo)
                    from trainer.photo_pref import keep_off_settings, stored_is_off
                    was_off = stored_is_off(os.path.join(out_dir, "settings.json"))
                    for member in flags["files"]:
                        _replace_file(os.path.join(tmp, member), os.path.join(out_dir, member),
                                      os.path.join(aside, member), undo)
                    dest_settings = os.path.join(out_dir, "settings.json")
                    if was_off and "settings.json" in flags["files"] and not stored_is_off(dest_settings):
                        keep_off_settings(dest_settings)
                    if flags["has_cal"]:
                        _replace_tree(os.path.join(tmp, "calibration"), cal_root,
                                      os.path.join(aside, "calibration"), undo)
                    if flags["has_household"]:
                        _replace_tree(os.path.join(tmp, _HOUSEHOLD_DIR),
                                      os.path.join(out_dir, _HOUSEHOLD_DIR),
                                      os.path.join(aside, _HOUSEHOLD_DIR), undo)
                    if flags.get("residents_ok"):
                        _replace_tree(os.path.join(tmp, _RESIDENTS_DIR),
                                      os.path.join(out_dir, _RESIDENTS_DIR),
                                      os.path.join(aside, _RESIDENTS_DIR), undo)
                        os.chmod(os.path.join(out_dir, _RESIDENTS_DIR), 0o700)
                    for arc in plan["install"]:
                        target = _key_dest(out_dir, arc)
                        if os.path.dirname(target) != out_dir:
                            os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
                        _replace_file(os.path.join(tmp, arc), target,
                                      os.path.join(aside, os.path.relpath(target, out_dir)), undo)
                        if (arc.startswith(_KEY_RIG_ASIDE) or arc == _KEY_RIG_NEXT
                                or arc.startswith(_KEY_BEFORE)):
                            os.chmod(target, 0o600)
                    for arc, target in _retired_dests(out_dir, set_aside, int(time.time())).items():
                        os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
                        _replace_file(os.path.join(tmp, arc), target,
                                      os.path.join(aside, os.path.relpath(target, out_dir)), undo)
                        os.chmod(target, 0o600)
                    if plan["action"] == "restore":
                        _replace_file(os.path.join(tmp, RESTORED_RIG_ID),
                                      os.path.join(out_dir, RESTORED_RIG_ID),
                                      os.path.join(aside, RESTORED_RIG_ID), undo)
                except BackupError:
                    _run_undo(undo)
                    raise
                except Exception as e:
                    try:
                        _run_undo(undo)
                    except BackupError:
                        raise
                    raise BackupError(
                        "import failed; the previous copies are back on the board") from e

            if stats is None:
                raise BackupError("local stats are unavailable", status=503)
            stats.offline(swap)
        except Exception:
            # The rig key is already on the board. Put the previous one back (or remove
            # the one this import wrote) before the error leaves.
            _run_undo(rig_undo)
            raise
        _stash_previous_rig_key(tmp, holder.get("aside", ""))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    aside = holder.get("aside", "")
    reload = {"players.json": roster, "highscores.json": leaderboard, "groups.json": groups,
              "bindings.json": bindings, "settings.json": None}
    for member in flags["files"]:
        holder_of = reload[member]
        if holder_of is not None:
            holder_of.reload()
    if flags["has_cal"] and on_calibration is not None:
        try:
            on_calibration()
        except Exception as e:  # noqa: BLE001 — the files are already the backup; reload is best-effort
            print("[trainer] backup calibration reload failed: %s" % e, flush=True)
    if flags["has_household"] and on_household is not None:
        try:
            on_household()
        except Exception as e:  # noqa: BLE001 — the files are already the backup; reload is best-effort
            print("[trainer] backup household reload failed: %s" % e, flush=True)
    out = {"name": name, "games": games, "throws": throws,
           "aside": os.path.basename(aside),
           "replaced": ["stats.db"] + flags["files"]
           + (["calibration"] if flags["has_cal"] else [])
           + (["household"] if flags["has_household"] else [])
           + (["residents"] if flags.get("residents_ok") else [])}
    if plan["action"] != "none":
        put = plan["install"]
        out["keys"] = {
            "action": plan["action"], "rig_id": archive_id,
            "board_key": _KEY_TOKEN in put, "pairing": _KEY_PAIR in put,
            "players": sum(1 for a in put if _player_key(a)),
            # installed: the plan includes it and the file could be written. kept: a link
            # or a file that could not be read. not_installed: set_config, or no rig key.
            "rig_key": rig_choice,
            # Player keys and the board id are read at start-up. The rig key is read from
            # disk on each sign, so a restored K is the one the running board signs with.
            # The rig key is taken out of `put` once it has been written on its own. A restore
            # still records the archive's rig id, so it asks for a restart either way.
            "restart": bool(put) or rig_choice == "installed" or plan["action"] == "restore",
            # A DT_CENTRAL_TOKEN in config.env outranks the restored .central-token.
            "config_token_wins": bool((os.environ.get("DT_CENTRAL_TOKEN") or "").strip()),
        }
        if rig_choice == "kept":
            print("[trainer] backup kept this board's rig key; the backup holds a different one",
                  flush=True)
        elif rig_choice == "installed" and _retired_here(out_dir):
            # Still installed. Central refuses a key this board already retired until an admin rebind.
            out["keys"]["rig_key_note"] = "retired_here"
            print("[trainer] backup installed a rig key this board had already retired",
                  flush=True)
            if callable(elog):
                try:
                    elog("rig_key_restored", note="retired_here")
                except Exception:  # noqa: BLE001 — the import is done; the line must not undo it
                    pass
        if rig_choice == "installed" and guests is not None:
            drop = getattr(guests, "drop_displaced_challenge", None)
            if callable(drop):
                try:
                    dropped = drop() is True
                except Exception:  # noqa: BLE001 — a slot that cannot be dropped must not undo the import
                    dropped = False
                if dropped and callable(elog):
                    try:
                        elog("guest_slot_dropped", reason="rig_key_restored")
                    except Exception:  # noqa: BLE001
                        pass
        # For the caller only (popped before the answer leaves the board: they carry npubs): the
        # keys set aside because their name kept a newer ID, and every player key that came in.
        out["_set_aside"] = [homes[a] for a in set_aside if a in homes and a.endswith(".nsec")]
        out["_arrived"] = arrived
    report = flags["left_out"].report()
    if report:
        out["left_out"] = report
    try:
        from trainer.identity import migrate_key_files
        migrate_key_files(out_dir, elog=elog if callable(elog) else None)
    except Exception:  # noqa: BLE001 — a restore that landed must not fail over a rename
        pass
    return out


def run_daily(out_dir: str) -> int:
    """Timer entry. Exit 0 when there is nothing to do (no folder, daily off, USB absent).

    A real failure — the database not copying, the disk filling — still raises, and
    `main` turns that into a non-zero status so the journal shows a failed unit.
    """
    cfg = load_config(out_dir)
    if not cfg["daily"]:
        print("backup: daily is off", flush=True)
        return 0
    dest = cfg["dir"]
    if not dest:
        print("backup: no directory set", flush=True)
        return 0
    if not dir_ok(dest, out_dir):
        print("backup: directory missing or not writable", flush=True)
        return 0
    info = export_archive(out_dir, dest, daily=True)
    print("backup: wrote %s (%s games, %s throws)" % (
        info["name"], info["games"], info["throws"]), flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Write the daily ocd-core backup")
    p.add_argument("--out-dir", default=os.environ.get("DT_OUT_DIR", "/var/lib/ocd-core"))
    args = p.parse_args(argv)
    try:
        return run_daily(args.out_dir)
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
