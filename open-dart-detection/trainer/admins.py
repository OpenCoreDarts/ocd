"""The board's owner and admins.

The board serves on the local network. A PIN protects admin actions. It does
not hide the board from a device that is already on the network.

- A board is OPEN while no admin has a PIN: everything answers exactly as before admins existed,
  residents' taps included. It is PIN-PROTECTED once some admin has one: the gated routes
  (`require_admin`) then ask for an admin's PIN.
- The PIN: 4 to 6 digits, not all one digit and not a straight run. Stored only here, as
  scrypt (n=2**14, r=8, p=1) with its salt and parameters per PIN. Five wrong PINs in a row for one
  admin from one device: that admin waits one minute for that device, then 5 / 15 / 60 minutes on
  further failed batches. The device is the client address. Fifty wrong PINs for one admin in an
  hour, from every device together, lock that admin for every device for an hour. The count is
  written next to this file (`admins.fails.json`, the same atomic 0600 write), so a trainer
  restart does not clear it. A right PIN clears that device's count. A guess while locked out
  does no scrypt work. A guess that is checked verifies every admin who has a PIN
  and is not locked out for this device. A PIN that matches only a locked admin is
  counted as a wrong guess against the unlocked ones.
- An unlock gives a token (in memory only), sent as `X-OCD-Admin`. It serves the screen that typed the
  PIN until TOKEN_IDLE_S pass without a use, like sudo. What hands out a secret, removes a Player ID
  or changes a PIN takes only a token that was typed for exactly that: just now, and used for nothing yet.

File: <data dir>/admins.json, mode 0600, written atomically, read again when it changes on disk (the
reset on the Pi writes it). Its absence means "never settled": the owner rule runs once
(`settle_owner`). A file that is there and cannot be read as this shape is damaged: the board
treats itself as protected and does not rewrite the file until the reset on the Pi. It is not
in backups.

    {"v": 1,
     "owner": null | {"npub", "since", "how": "first_id"|"update"|"claimed"|"handover"|"copied"|"admin_reset"},
     "admins": [{"npub", "name", "since", "by", "pin": null | {"alg": "scrypt", "n", "r", "p",
                                                              "salt", "hash", "set_ts"}}],
     "lock_on_play": false,
     "suggested": {"pin": <unix s>},      # the one-time owner line was answered
     "copied_from": null | {"board", "ts"}}
"""
from __future__ import annotations

import base64
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

from trainer.params import _env_s

FILE = "admins.json"
FAILS_FILE = "admins.fails.json"          # wrong-PIN counts, beside the admins file, never a PIN
RESET_MARKER = "admin-reset.marker"
HOWS = ("first_id", "update", "claimed", "handover", "copied", "admin_reset")
_UNREADABLE = object()                   # os.stat failed for a reason other than a missing file

SCRYPT_N, SCRYPT_R, SCRYPT_P, SCRYPT_LEN = 2 ** 14, 8, 1, 32
WRONG_MAX = 5           # wrong PINs per batch for one admin from one device...
WAIT_S = 60             # ...first wait is a minute
WAIT_SCHEDULE_S = (60, 300, 900, 3600)  # escalating backoff: 1m -> 5m -> 15m -> 60m
CEILING_WRONG_MAX = 50  # wrong PINs for one admin in CEILING_WINDOW_S, every device together
CEILING_WINDOW_S = 3600
CEILING_WAIT_S = 3600   # then that admin waits an hour for every device
TOKEN_IDLE_S = int(_env_s("DT_ADMIN_PIN_KEEP_S", 900))     # a token slides this long from its last use
TOKEN_CAP_S = max(TOKEN_IDLE_S, 12 * 3600)      # and a screen that is never left alone asks again after half a day
FRESH_S = 120           # a PIN typed for one thing counts as just typed for this long
HEADER = "x-ocd-admin"


def wait_for_failures(n: int) -> int:
    """Lockout wait in seconds for the n-th cumulative wrong PIN (multiples of WRONG_MAX)."""
    idx = max(0, (n // WRONG_MAX) - 1)
    return WAIT_SCHEDULE_S[min(idx, len(WAIT_SCHEDULE_S) - 1)]

_PIN_RX = re.compile(r"^[0-9]{4,6}$")


class PinError(ValueError):
    """`code`: pin_form (not 4 to 6 digits) or pin_weak (all one digit, a straight run)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def pin_problem(pin) -> str | None:
    """None for a PIN the board takes; else the code. Never echoes the PIN."""
    if not isinstance(pin, str) or not _PIN_RX.fullmatch(pin):
        return "pin_form"
    if len(set(pin)) == 1:
        return "pin_weak"
    steps = {int(b) - int(a) for a, b in zip(pin, pin[1:])}
    if steps in ({1}, {-1}):
        return "pin_weak"
    return None


def _hash(pin: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(pin.encode(), salt=salt, n=n, r=r, p=p, dklen=SCRYPT_LEN)


def make_verifier(pin: str, now: float) -> dict:
    salt = secrets.token_bytes(16)
    return {"alg": "scrypt", "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P,
            "salt": base64.b64encode(salt).decode(),
            "hash": base64.b64encode(_hash(pin, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)).decode(),
            "set_ts": int(now)}


def _verify(pin: str, v: dict) -> bool:
    try:
        salt = base64.b64decode(v["salt"])
        want = base64.b64decode(v["hash"])
        got = _hash(pin, salt, int(v["n"]), int(v["r"]), int(v["p"]))
    except (KeyError, ValueError, TypeError):
        return False
    return hmac.compare_digest(got, want)


_SCRYPT_MAX_MEM = 16 * 1024 * 1024   # safely inside OpenSSL's default 32 MiB maxmem


def _scrypt_params_ok(n: int, r: int, p: int) -> bool:
    return (2 ** 10 <= n <= 2 ** 14
            and (n & (n - 1)) == 0
            and 1 <= r <= 16
            and p == 1
            and 128 * n * r <= _SCRYPT_MAX_MEM)


def _safe_int(val, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


def clean_verifier(v) -> dict | None:
    """A stored or copied verifier, or None when it is not one this board can check."""
    if not isinstance(v, dict) or v.get("alg") != "scrypt":
        return None
    try:
        n, r, p = int(v["n"]), int(v["r"]), int(v["p"])
        salt = base64.b64decode(v["salt"], validate=True)
        h = base64.b64decode(v["hash"], validate=True)
    except (KeyError, ValueError, TypeError):
        return None
    if not _scrypt_params_ok(n, r, p):
        return None
    if not (1 <= len(salt) <= 64 and len(h) == SCRYPT_LEN):
        return None
    return {"alg": "scrypt", "n": n, "r": r, "p": p, "salt": str(v["salt"]), "hash": str(v["hash"]),
            "set_ts": _safe_int(v.get("set_ts"), 0)}


def _empty() -> dict:
    return {"v": 1, "owner": None, "admins": [], "lock_on_play": False, "suggested": {},
            "copied_from": None}


def _clean(raw) -> dict:
    out = _empty()
    if not isinstance(raw, dict):
        return out
    o = raw.get("owner")
    if isinstance(o, dict) and isinstance(o.get("npub"), str) and o["npub"].startswith("npub1"):
        out["owner"] = {"npub": o["npub"], "since": _safe_int(o.get("since"), 0),
                        "how": o.get("how") if o.get("how") in HOWS else "update"}
    seen = set()
    for a in raw.get("admins") or []:
        if not (isinstance(a, dict) and isinstance(a.get("npub"), str) and a["npub"].startswith("npub1")):
            continue
        if a["npub"] in seen:
            continue
        seen.add(a["npub"])
        out["admins"].append({"npub": a["npub"], "name": str(a.get("name") or "")[:64],
                              "since": _safe_int(a.get("since"), 0),
                              "by": a.get("by") if isinstance(a.get("by"), str) else None,
                              "pin": clean_verifier(a.get("pin"))})
    if out["owner"] is not None and out["owner"]["npub"] not in seen:
        out["admins"].insert(0, {"npub": out["owner"]["npub"], "name": "", "since": out["owner"]["since"],
                                 "by": None, "pin": None})
    out["lock_on_play"] = raw.get("lock_on_play") is True
    sug = raw.get("suggested")
    out["suggested"] = {k: _safe_int(v, 0) for k, v in sug.items() if isinstance(k, str) and isinstance(v, (int, float))} \
        if isinstance(sug, dict) else {}
    cf = raw.get("copied_from")
    if isinstance(cf, dict) and isinstance(cf.get("board"), str):
        out["copied_from"] = {"board": cf["board"][:64], "ts": _safe_int(cf.get("ts"), 0)}
    return out


def _empty_fail() -> dict:
    return {"legacy_n": 0, "legacy_wait": 0.0, "devices": {},
            "window_start": 0.0, "window_n": 0, "ceiling_until": 0.0}


def _parse_fail_row(row) -> dict | None:
    """Old files store [wrong, wait] and those counts apply to every device."""
    if isinstance(row, list) and len(row) == 2:
        try:
            return {"legacy_n": int(row[0]), "legacy_wait": float(row[1]), "devices": {},
                    "window_start": 0.0, "window_n": 0, "ceiling_until": 0.0}
        except (TypeError, ValueError):
            return None
    if not isinstance(row, dict):
        return None
    devices: dict[str, list] = {}
    raw_dev = row.get("devices")
    if isinstance(raw_dev, dict):
        for device, pair in raw_dev.items():
            if isinstance(device, str) and isinstance(pair, list) and len(pair) == 2:
                try:
                    devices[device] = [int(pair[0]), float(pair[1])]
                except (TypeError, ValueError):
                    continue
    try:
        return {"legacy_n": int(row.get("legacy_n") or 0),
                "legacy_wait": float(row.get("legacy_wait") or 0),
                "devices": devices,
                "window_start": float(row.get("window_start") or 0),
                "window_n": int(row.get("window_n") or 0),
                "ceiling_until": float(row.get("ceiling_until") or 0)}
    except (TypeError, ValueError):
        return None


class Admins:
    def __init__(self, out_dir: str, clock=time.time):
        self.out_dir = out_dir
        self.path = os.path.join(out_dir, FILE)
        self.clock = clock
        self._lock = threading.RLock()
        self._body = _empty()
        self._exists = False
        self._key = None
        self._fails: dict[str, dict] = {}          # npub -> per-device counts, ceiling, old shared count
        self._tokens: dict[str, dict] = {}         # token -> {npub, made, used}
        self._damaged = False
        self._load()
        self._load_fails()

    # ── file ──────────────────────────────────────────────────────────────────────────────────
    def _stat_key(self):
        try:
            s = os.stat(self.path)
        except FileNotFoundError:
            return None
        except OSError:
            return _UNREADABLE
        return (s.st_ino, s.st_mtime_ns, s.st_size)

    def _load(self) -> None:
        key = self._stat_key()
        if key is None:
            self._body, self._exists, self._key, self._damaged = _empty(), False, None, False
            return
        if key is _UNREADABLE:
            # the file is there and cannot be stated: treat it as damaged, not as "no admins"
            self._body, self._exists, self._key, self._damaged = _empty(), True, key, True
            return
        raw = None
        damaged = False
        try:
            with open(self.path) as f:
                raw = json.load(f)
        except FileNotFoundError:
            self._body, self._exists, self._key, self._damaged = _empty(), False, None, False
            return
        except (OSError, ValueError):
            damaged = True
        if not damaged:
            from trainer.admins_file import store_damaged
            damaged = store_damaged(raw)
        if damaged:
            self._body, self._exists, self._key, self._damaged = _empty(), True, key, True
            return
        self._body, self._exists, self._key, self._damaged = _clean(raw), True, key, False

    def _fresh(self) -> None:
        """Read the file again when it changed on disk (the reset on the Pi)."""
        if self._stat_key() != self._key:
            self._load()

    def _save(self) -> None:
        os.makedirs(self.out_dir or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(self._body, f, indent=1, sort_keys=True)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        os.replace(tmp, self.path)
        self._exists, self._key, self._damaged = True, self._stat_key(), False

    def _fails_path(self) -> str:
        return os.path.join(self.out_dir, FAILS_FILE)

    def _fails_lock(self):
        """Exclusive lock shared with ocd-dartswitch, so both writers see one counter."""
        os.makedirs(self.out_dir or ".", exist_ok=True)
        fd = os.open(self._fails_path() + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            os.fchmod(fd, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)
        except BaseException:
            os.close(fd)
            raise
        return fd

    def _fails_unlock(self, fd: int) -> None:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def _load_fails(self) -> None:
        """The lockout counter. A missing or unreadable file is a fresh count, never a crash."""
        try:
            with open(self._fails_path()) as f:
                raw = json.load(f)
        except (OSError, ValueError):
            self._fails = {}
            return
        out: dict[str, dict] = {}
        if isinstance(raw, dict):
            for npub, row in raw.items():
                parsed = _parse_fail_row(row) if isinstance(npub, str) else None
                if parsed is not None:
                    out[npub] = parsed
        self._fails = out

    def _store_fails(self) -> None:
        """Write the lockout counter the way the admins file is written: 0600, then rename."""
        os.makedirs(self.out_dir or ".", exist_ok=True)
        path = self._fails_path()
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(self._fails, f, sort_keys=True)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        os.replace(tmp, path)

    def _write(self, change, *, repair: bool = False) -> None:
        """Apply `change(body)` to a copy and save it; the store keeps the old state if saving fails.
        A damaged file is left as it is, except the reset that repairs it."""
        with self._lock:
            self._fresh()
            if self._damaged and not repair:
                raise DamagedStore()
            old = json.loads(json.dumps(self._body))
            try:
                change(self._body)
                if not any(a["pin"] for a in self._body["admins"]):
                    # the lock unlocks only with an admin's PIN: an open board has none
                    self._body["lock_on_play"] = False
                self._save()
            except BaseException:
                self._body = old
                raise

    # ── reading ───────────────────────────────────────────────────────────────────────────────
    def exists(self) -> bool:
        with self._lock:
            self._fresh()
            return self._exists

    def damaged(self) -> bool:
        """The file is there and is not a store this board can read."""
        with self._lock:
            self._fresh()
            return self._damaged

    def owner(self) -> dict | None:
        with self._lock:
            self._fresh()
            return dict(self._body["owner"]) if self._body["owner"] else None

    def admins(self) -> list[dict]:
        """Admin rows without their verifiers, the owner first, then by `since`."""
        with self._lock:
            self._fresh()
            return [self._public(a) for a in self._ordered()]

    def admin(self, npub: str | None) -> dict | None:
        with self._lock:
            self._fresh()
            a = self._row(npub)
            return self._public(a) if a else None

    def is_admin(self, npub: str | None) -> bool:
        return self.admin(npub) is not None

    def protected(self) -> bool:
        """PIN-protected: some admin has a PIN. A damaged file counts as protected."""
        with self._lock:
            self._fresh()
            return self._damaged or any(a["pin"] for a in self._body["admins"])

    def lock_on_play(self) -> bool:
        with self._lock:
            self._fresh()
            return bool(self._body["lock_on_play"])

    def suggested(self) -> dict:
        with self._lock:
            self._fresh()
            return dict(self._body["suggested"])

    def copied_from(self) -> dict | None:
        with self._lock:
            self._fresh()
            return dict(self._body["copied_from"]) if self._body["copied_from"] else None

    def view(self) -> dict:
        """Public state: never a salt, a hash or a token."""
        with self._lock:
            self._fresh()
            return {"owner": dict(self._body["owner"]) if self._body["owner"] else None,
                    "admins": [self._public(a) for a in self._ordered()],
                    "protected": self._damaged or any(a["pin"] for a in self._body["admins"]),
                    "lock_on_play": bool(self._body["lock_on_play"]),
                    "copied_from": dict(self._body["copied_from"]) if self._body["copied_from"] else None,
                    "damaged": self._damaged,
                    "damaged_detail": DAMAGED_SENTENCE if self._damaged else None}

    def export(self) -> dict:
        """The copy for another board: owner, admins WITH their verifiers, Lock on Play."""
        with self._lock:
            self._fresh()
            return {"owner": dict(self._body["owner"]) if self._body["owner"] else None,
                    "admins": [{"npub": a["npub"], "name": a["name"], "since": a["since"],
                                "pin": dict(a["pin"]) if a["pin"] else None} for a in self._ordered()],
                    "lock_on_play": bool(self._body["lock_on_play"])}

    def _ordered(self) -> list[dict]:
        own = (self._body["owner"] or {}).get("npub")
        return sorted(self._body["admins"], key=lambda a: (a["npub"] != own, a["since"], a["npub"]))

    def _row(self, npub) -> dict | None:
        return next((a for a in self._body["admins"] if a["npub"] == npub), None) if npub else None

    def _public(self, a: dict) -> dict:
        own = (self._body["owner"] or {}).get("npub")
        return {"npub": a["npub"], "name": a["name"], "since": a["since"], "by": a["by"],
                "has_pin": a["pin"] is not None, "owner": a["npub"] == own}

    # ── changing ──────────────────────────────────────────────────────────────────────────────
    def write_initial(self, owner_npub: str | None, name: str | None, how: str | None) -> None:
        """The first start of v1 (or the first ID on a board with none): the file, once."""
        now = int(self.clock())

        def change(b):
            b.clear()
            b.update(_empty())
            if owner_npub:
                b["owner"] = {"npub": owner_npub, "since": now, "how": how or "update"}
                b["admins"] = [{"npub": owner_npub, "name": name or "", "since": now, "by": None, "pin": None}]
        self._write(change)

    def set_owner(self, npub: str, name: str, how: str, by: str | None = None) -> None:
        """`npub` owns the board (an admin row is added when it has none)."""
        now = int(self.clock())

        def change(b):
            b["owner"] = {"npub": npub, "since": now, "how": how if how in HOWS else "handover"}
            row = next((a for a in b["admins"] if a["npub"] == npub), None)
            if row is None:
                b["admins"].append({"npub": npub, "name": name or "", "since": now, "by": by, "pin": None})
            elif name:
                row["name"] = name
        self._write(change)

    def clear_owner(self) -> None:
        self._write(lambda b: b.__setitem__("owner", None))

    def add_admin(self, npub: str, name: str, by: str | None) -> None:
        now = int(self.clock())

        def change(b):
            row = next((a for a in b["admins"] if a["npub"] == npub), None)
            if row is None:
                b["admins"].append({"npub": npub, "name": name or "", "since": now, "by": by, "pin": None})
            elif name:
                row["name"] = name
        self._write(change)

    def remove_admin(self, npub: str) -> None:
        def change(b):
            b["admins"] = [a for a in b["admins"] if a["npub"] != npub]
            if b["owner"] and b["owner"]["npub"] == npub:
                b["owner"] = None
        self._write(change)
        self._drop_tokens(npub)

    def rename_admin(self, npub: str, name: str) -> None:
        def change(b):
            row = next((a for a in b["admins"] if a["npub"] == npub), None)
            if row is not None:
                row["name"] = name
        self._write(change)

    def set_pin(self, npub: str, pin, *, keep_token: str | None = None) -> None:
        code = pin_problem(pin)
        if code is not None:
            raise PinError(code)
        v = make_verifier(pin, self.clock())

        def change(b):
            row = next((a for a in b["admins"] if a["npub"] == npub), None)
            if row is None:
                raise KeyError("not an admin")
            row["pin"] = v
        self._write(change)
        with self._lock:
            fd = self._fails_lock()
            try:
                self._load_fails()
                self._fails.pop(npub, None)
                self._store_fails()
            finally:
                self._fails_unlock(fd)
            for tok in [t for t, r in self._tokens.items()
                        if r["npub"] == npub and t != keep_token]:
                self._tokens.pop(tok, None)

    def clear_pin(self, npub: str) -> None:
        def change(b):
            for a in b["admins"]:
                if a["npub"] == npub:
                    a["pin"] = None
        self._write(change)
        self._drop_tokens(npub)

    def clear_pins(self) -> None:
        def change(b):
            for a in b["admins"]:
                a["pin"] = None
        self._write(change)
        with self._lock:
            self._tokens.clear()
            fd = self._fails_lock()
            try:
                self._fails.clear()
                self._store_fails()
            finally:
                self._fails_unlock(fd)

    def clear(self) -> None:
        """Owner and admins removed: an open board with no owner (admin-reset --clear).
        A damaged file is replaced with a fresh open store."""
        repair = self.damaged()

        def change(b):
            if repair:
                b.clear()
                b.update(_empty())
            else:
                b["owner"], b["admins"] = None, []
        self._write(change, repair=repair)
        with self._lock:
            self._tokens.clear()
            fd = self._fails_lock()
            try:
                self._fails.clear()
                self._store_fails()
            finally:
                self._fails_unlock(fd)

    def set_lock_on_play(self, on: bool) -> None:
        self._write(lambda b: b.__setitem__("lock_on_play", bool(on)))

    def dismiss(self, what: str) -> None:
        now = int(self.clock())
        self._write(lambda b: b["suggested"].__setitem__(what, now))

    def apply_copy(self, copy: dict, board: str) -> None:
        """A copy from another board: its owner and admins (with their verifiers) replace
        this board's, and Lock on Play is taken over. The last copy wins."""
        seen = set()
        for a in copy.get("admins") or []:
            npub = a.get("npub") if isinstance(a, dict) else None
            if not isinstance(npub, str) or npub in seen:
                raise ValueError("a copy cannot repeat an admin")
            seen.add(npub)
        now = int(self.clock())

        def change(b):
            o = copy.get("owner")
            b["owner"] = {"npub": o["npub"], "since": now, "how": "copied"} if o else None
            b["admins"] = [{"npub": a["npub"], "name": a.get("name") or "", "since": _safe_int(a.get("since"), now) or now,
                            "by": None, "pin": clean_verifier(a.get("pin"))} for a in copy.get("admins") or []]
            if o and not any(a["npub"] == o["npub"] for a in b["admins"]):
                b["admins"].insert(0, {"npub": o["npub"], "name": "", "since": now, "by": None, "pin": None})
            b["lock_on_play"] = copy.get("lock_on_play") is True
            b["copied_from"] = {"board": str(board)[:64], "ts": now}
        self._write(change)
        with self._lock:
            self._tokens.clear()
            fd = self._fails_lock()
            try:
                self._fails.clear()
                self._store_fails()
            finally:
                self._fails_unlock(fd)

    # ── the PIN ───────────────────────────────────────────────────────────────────────────────
    def _fail_row(self, npub: str) -> dict:
        row = self._fails.get(npub)
        if row is None:
            row = _empty_fail()
            self._fails[npub] = row
        return row

    def _device_count(self, row: dict, device: str) -> tuple[int, float]:
        held = row["devices"].get(device)
        if held is not None:
            return int(held[0]), float(held[1])
        return int(row["legacy_n"]), float(row["legacy_wait"])

    def _wait_left(self, npub: str, device: str, now: float) -> int:
        row = self._fails.get(npub)
        if row is None:
            return 0
        if row["ceiling_until"] > now:
            return int(-(-(row["ceiling_until"] - now) // 1))
        _n, until = self._device_count(row, device)
        if until > now:
            return int(-(-(until - now) // 1))
        return 0

    def _clear_device(self, npub: str, device: str) -> None:
        row = self._fails.get(npub)
        if row is None:
            return
        row["devices"][device] = [0, 0.0]
        if not row["legacy_n"] and not row["legacy_wait"] and not row["window_n"] and not row["ceiling_until"]:
            if all(pair[0] == 0 and pair[1] == 0 for pair in row["devices"].values()):
                self._fails.pop(npub, None)

    def _note_wrong(self, npub: str, device: str, now: float) -> tuple[str, int]:
        row = self._fail_row(npub)
        n, _until = self._device_count(row, device)
        n += 1
        if row["window_start"] <= 0 or now - row["window_start"] >= CEILING_WINDOW_S:
            row["window_start"] = now
            row["window_n"] = 0
        row["window_n"] = int(row["window_n"]) + 1
        wait_s = 0
        until = 0.0
        if n % WRONG_MAX == 0:
            wait_s = wait_for_failures(n)
            until = now + wait_s
        row["devices"][device] = [n, until]
        if row["window_n"] >= CEILING_WRONG_MAX:
            row["ceiling_until"] = now + CEILING_WAIT_S
            wait_s = max(wait_s, CEILING_WAIT_S)
        self._store_fails()
        if wait_s:
            return ("wait", wait_s)
        return ("wrong", 0)

    def check_pin(self, npub: str | None, pin, device: str = "") -> tuple[str, int]:
        """("ok" | "wrong" | "wait" | "no_pin" | "no_admin", seconds to wait). Wrong tries are
        counted per admin and per device and written next to the admins file: five in a row waits
        a minute, then 5 / 15 / 60 minutes on further failed batches. Fifty wrong tries for one
        admin in an hour, from every device together, lock that admin for every device for an hour.
        A restart of the trainer does not clear the count. A right PIN clears that device's count.
        A guess while locked out does no verification."""
        device = str(device or "")
        with self._lock:
            self._fresh()
            if self._damaged:
                return ("no_pin", 0)
            row = self._row(npub)
            if row is None:
                return ("no_admin", 0)
            if row["pin"] is None:
                return ("no_pin", 0)
            fd = self._fails_lock()
            try:
                self._load_fails()
                now = self.clock()
                wait = self._wait_left(row["npub"], device, now)
                if wait:
                    return ("wait", wait)
                ok = isinstance(pin, str) and _PIN_RX.fullmatch(pin) is not None and _verify(pin, row["pin"])
                if ok:
                    self._clear_device(row["npub"], device)
                    self._store_fails()
                    return ("ok", 0)
                return self._note_wrong(row["npub"], device, now)
            finally:
                self._fails_unlock(fd)

    def check_pin_any(self, pin, device: str = "") -> tuple[str, int]:
        """A power request names no admin. Either admin's PIN is enough.

        The lockout is decided before any scrypt runs. A guess while every admin is locked out
        for this device does no verification. Otherwise every unlocked admin who has a PIN is
        verified, so the work does not depend on which unlocked admin matches. A locked admin's
        verifier is never checked. A PIN that matches only a locked admin is a miss for every
        unlocked admin who has one, the same answer as any other wrong guess. The PIN is not
        logged.
        """
        device = str(device or "")
        with self._lock:
            self._fresh()
            if self._damaged:
                return ("no_pin", 0)
            rows: list[tuple[str, dict]] = []
            for a in self._body["admins"]:
                verifier = a.get("pin")
                if isinstance(verifier, dict):
                    rows.append((a["npub"], dict(verifier)))
            if not rows:
                return ("no_pin", 0)
            fd = self._fails_lock()
            try:
                self._load_fails()
                now = self.clock()
                waits = [self._wait_left(npub, device, now) for npub, _v in rows]
                if all(w > 0 for w in waits):
                    return ("wait", min(waits))
                matched: str | None = None
                form_ok = isinstance(pin, str) and _PIN_RX.fullmatch(pin) is not None
                for (npub, verifier), wait in zip(rows, waits):
                    if wait:
                        continue
                    if form_ok and _verify(pin, verifier) and matched is None:
                        matched = npub
                if matched is not None:
                    self._clear_device(matched, device)
                    self._store_fails()
                    return ("ok", 0)
                saw_wrong = False
                soonest: int | None = None
                for (npub, _verifier), wait in zip(rows, waits):
                    if wait:
                        if soonest is None or wait < soonest:
                            soonest = wait
                        continue
                    result, seconds = self._note_wrong(npub, device, now)
                    if result == "wrong":
                        saw_wrong = True
                    elif result == "wait" and seconds > 0 and (soonest is None or seconds < soonest):
                        soonest = seconds
                if saw_wrong:
                    return ("wrong", 0)
                if soonest is not None:
                    return ("wait", soonest)
                return ("no_pin", 0)
            finally:
                self._fails_unlock(fd)

    # ── tokens ────────────────────────────────────────────────────────────────────────────────
    def unlock(self, npub: str | None, pin, device: str = "") -> tuple[str, int] | None:
        """A token for a right PIN, else None (check_pin says why)."""
        if self.check_pin(npub, pin, device=device)[0] != "ok":
            return None
        return self.issue(str(npub))

    def issue(self, npub: str, action: str = "") -> tuple[str, int]:
        """`action`: what the PIN was typed for, "" when the caller does not say."""
        now = self.clock()
        tok = secrets.token_urlsafe(24)
        with self._lock:
            for t in [t for t, d in self._tokens.items() if not self._alive(d, now)]:
                del self._tokens[t]
            self._tokens[tok] = {"npub": npub, "made": now, "used": now, "spent": False, "for": action}
        return tok, TOKEN_IDLE_S

    def _alive(self, d: dict, now: float) -> bool:
        return now - d["used"] <= TOKEN_IDLE_S and now - d["made"] <= TOKEN_CAP_S

    def token_admin(self, tok: str | None, *, approve: bool = False, fresh_for: str | None = None) -> dict | None:
        """The admin a live token belongs to (and the token slides), else None. A token dies with
        its admin's PIN. `approve`: it approves something now, and is not a new one any more. `fresh_for`:
        only a token that was typed just now, for this action, and has approved nothing yet; any other stays as it is."""
        if not tok:
            return None
        now = self.clock()
        with self._lock:
            self._fresh()
            d = self._tokens.get(tok)
            if d is None:
                return None
            row = self._row(d["npub"])
            if not self._alive(d, now) or row is None or row["pin"] is None:
                self._tokens.pop(tok, None)
                return None
            if fresh_for and (d["spent"] or now - d["made"] > FRESH_S or d["for"] not in ("", fresh_for)):
                return None
            d["used"] = now
            d["spent"] = d["spent"] or approve
            return self._public(row)

    def lock(self, tok: str | None) -> None:
        with self._lock:
            self._tokens.pop(tok or "", None)

    def _drop_tokens(self, npub: str) -> None:
        with self._lock:
            for t in [t for t, d in self._tokens.items() if d["npub"] == npub]:
                del self._tokens[t]

    # ── the reset on the Pi ───────────────────────────────────────────────────────────────────
    def reset_marked(self) -> bool:
        return os.path.exists(os.path.join(self.out_dir, RESET_MARKER))

    def clear_reset_mark(self) -> None:
        try:
            os.unlink(os.path.join(self.out_dir, RESET_MARKER))
        except OSError:
            pass


# ── who owns the board  ─────────────────────────────────────────────────────────────────
def pick_owner(ctx) -> tuple[str, str] | None:
    """The update rule, without writing: the resident whose npub is earliest here (the minimum
    `since` over every name of that npub in bindings.json; an npub with no stamp counts as latest),
    ties to the lower npub. None where nobody lives (a fresh board, or only board-made IDs)."""
    residents = ctx.residents()
    if not residents:
        return None
    b = getattr(ctx, "bindings", None)

    def rank(r):
        since = b.first_since(r["npub"]) if b is not None else None
        return (since if since is not None else float("inf"), r["npub"])
    best = min(residents, key=rank)
    name = (b.display_of(best["npub"]) if b is not None else None) or best["name"]
    return best["npub"], name


def settle_owner(ctx) -> None:
    """At start: the first start of v1 writes admins.json once, with the owner the update rule picks
    (or none). Never runs again: the file's presence says it was settled."""
    a = ctx.admins
    if a is None or a.exists() or a.damaged():
        return
    pick = pick_owner(ctx)
    if pick is None:
        a.write_initial(None, None, None)          # settled, no owner: nothing to log
        return
    a.write_initial(pick[0], pick[1], "update")
    ctx.elog("admin_owner_set", how="update", owner=pick[1])


def settle_after_restore(ctx) -> None:
    """A backup restored onto a new card: its first start found nobody, the restore brought
    the residents back, so the owner is picked like an updated board's. A board that already has an
    owner or admins is left as it is."""
    a = ctx.admins
    if a is None or a.damaged() or a.owner() is not None or a.admins():
        return
    pick = pick_owner(ctx)
    if pick is None:
        return
    a.write_initial(pick[0], pick[1], "update")
    ctx.elog("admin_owner_set", how="update", owner=pick[1], why="restore")


def first_id(ctx, npub: str, name: str) -> None:
    """A Player ID was added through Players (a new ID, words, a scanned code): on a board with no
    owner it is the owner at once. Never called for a name minted at game start."""
    a = getattr(ctx, "admins", None)
    if a is None or a.damaged() or a.owner() is not None:
        return
    a.set_owner(npub, name, "first_id")
    ctx.elog("admin_owner_set", how="first_id", owner=name)


def still_here(ctx, npub: str) -> bool:
    """This npub still has a Player ID on the board: a key file (board-made or not) or a live
    household or guest pass."""
    ident_mod = getattr(ctx, "identity", None)
    if ident_mod is not None and getattr(ident_mod, "AVAILABLE", False):
        for path in ident_mod.key_files(ctx.out_dir):
            ident = ident_mod.load_file(path)
            if ident is not None and ident.npub == npub:
                return True
    guests = getattr(ctx, "guests", None)
    if guests is not None:
        now = time.time()
        if any(g.parent_npub == npub for g in guests.members(now)):
            return True
        live_guests = getattr(guests, "live_guests", None)
        if live_guests is not None and any(g.parent_npub == npub for g in live_guests(now)):
            return True
    return False


def admin_left(ctx, npub: str | None) -> None:
    """An admin's ID left the board (key removed, household pass ended): that admin's row goes
    too, so a PIN does not stay behind. If the leaver was the owner, the longest-serving admin
    with a PIN is the owner; with none, the board has no owner. A non-owner leaving leaves the
    owner as they are. With no PIN left the board is open again. Logged either way."""
    a = getattr(ctx, "admins", None)
    if a is None or a.damaged() or not npub:
        return
    if still_here(ctx, npub):
        return
    own = a.owner()
    is_owner = own is not None and own["npub"] == npub
    if a.admin(npub) is None and not is_owner:
        return
    a.remove_admin(npub)
    if not is_owner:
        ctx.elog("admin_left")
        return
    nxt = next((r for r in sorted(a.admins(), key=lambda r: (r["since"], r["npub"])) if r["has_pin"]), None)
    if nxt is None:
        ctx.elog("admin_owner_left", next=None)
        return
    a.set_owner(nxt["npub"], nxt["name"], "handover")
    ctx.elog("admin_owner_left", next=nxt["name"])


# ── copy to another board  ──────────────────────────────────────────────────────────────
COPY_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"     # no 0/O, 1/I/L: read aloud or typed
COPY_CODE_LEN = 12
COPY_PROTOCOL = 3
COPY_TTL_S = 600
COPY_WRONG_MAX = 5                                     # wrong codes a minute from one device, then 429
COPY_WRONG_CEILING = 50                                # wrong codes a minute from every device together
COPY_MAX_BYTES = 64 * 1024
COPY_FETCH_S = 5.0
COPY_KEY_PREFIX = b"ocd-admin-copy-key-v3:"
COPY_AAD = b"ocd-admin-copy-v3"
COPY_UPDATE_BOTH = "Update both boards."


class CopyCryptoError(RuntimeError):
    """Raised when python3-cryptography is not available for encrypted board copy."""


def copy_code_ok(code: str) -> bool:
    raw = str(code or "").strip().upper().replace(" ", "").replace("-", "")
    return len(raw) == COPY_CODE_LEN and all(ch in COPY_ALPHABET for ch in raw)


def copy_lookup_id(code: str, salt: bytes) -> str:
    """One-way scrypt lookup token for POST /api/admin/v1/copy/{token}. Only this hash is used to fetch."""
    norm = str(code or "").strip().upper().replace(" ", "").replace("-", "")
    return hashlib.scrypt(norm.encode("ascii"), salt=salt,
                          n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=16).hex()


def _copy_aesgcm():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as e:
        raise CopyCryptoError(
            "this board cannot encrypt or decrypt board copies: python3-cryptography is not installed"
        ) from e
    return AESGCM


def seal_copy(body: dict, code: str, salt: bytes) -> bytes:
    """Encrypt a board-copy payload with AES-256-GCM keyed from the one-time code and transfer salt."""
    aesgcm_cls = _copy_aesgcm()
    if not isinstance(salt, (bytes, bytearray)) or len(salt) != 16:
        raise ValueError("copy salt must be 16 bytes")
    norm = str(code or "").strip().upper().replace(" ", "").replace("-", "")
    nonce = secrets.token_bytes(12)
    key = hashlib.scrypt(norm.encode("ascii"), salt=COPY_KEY_PREFIX + salt,
                         n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    pt = json.dumps(body, separators=(",", ":")).encode("utf-8")
    ct = aesgcm_cls(key).encrypt(nonce, pt, COPY_AAD)
    env = {"v": COPY_PROTOCOL, "enc": "scrypt-aes256gcm", "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P,
           "salt": base64.b64encode(salt).decode("ascii"),
           "nonce": base64.b64encode(nonce).decode("ascii"),
           "ct": base64.b64encode(ct).decode("ascii")}
    return json.dumps(env, separators=(",", ":")).encode("utf-8")


def copy_envelope_version(raw: bytes) -> int | None:
    try:
        env = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return None
    if isinstance(env, dict) and isinstance(env.get("v"), int):
        return env["v"]
    return None


def open_copy(raw: bytes, code: str) -> dict | None:
    """Decrypt a board-copy envelope using the one-time code, or None on mismatch/bad format."""
    aesgcm_cls = _copy_aesgcm()
    try:
        env = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(env, dict) or env.get("v") != COPY_PROTOCOL or env.get("enc") != "scrypt-aes256gcm":
        return None
    try:
        n, r, p = int(env["n"]), int(env["r"]), int(env["p"])
        if not _scrypt_params_ok(n, r, p):
            return None
        salt = base64.b64decode(env["salt"], validate=True)
        nonce = base64.b64decode(env["nonce"], validate=True)
        ct = base64.b64decode(env["ct"], validate=True)
        if len(salt) != 16 or len(nonce) != 12 or len(ct) < 16:
            return None
        norm = str(code or "").strip().upper().replace(" ", "").replace("-", "")
        key = hashlib.scrypt(norm.encode("ascii"), salt=COPY_KEY_PREFIX + salt,
                             n=n, r=r, p=p, dklen=32)
        pt = aesgcm_cls(key).decrypt(nonce, ct, COPY_AAD)
        parsed = json.loads(pt.decode("utf-8"))
    except Exception:
        return None
    return parsed if isinstance(parsed, dict) else None


class CopyCodes:
    """One-time codes for a copy: 12 characters, 10 minutes, used once; in memory only.
    One live code at a time: make() ends every earlier code. Indexed by
    copy_lookup_id(code, salt); only that one-way lookup hash is used to fetch."""

    def __init__(self, clock):
        self.clock = clock
        self._lock = threading.Lock()
        self._codes: dict[str, tuple[str, bytes, float]] = {}
        self._wrong: dict[str, list[float]] = {}
        self._wrong_all: list[float] = []

    def make(self) -> str:
        now = self.clock()
        code = "".join(secrets.choice(COPY_ALPHABET) for _ in range(COPY_CODE_LEN))
        salt = secrets.token_bytes(16)
        lookup = copy_lookup_id(code, salt)
        with self._lock:
            self._codes.clear()
            self._codes[lookup] = (code, salt, now + COPY_TTL_S)
        return code

    def live_salt(self) -> bytes | None:
        """The salt of the live code, or None when no copy is waiting."""
        now = self.clock()
        with self._lock:
            live = [(t, salt) for _c, salt, t in self._codes.values() if t > now]
            if not live:
                return None
            live.sort()
            return live[-1][1]

    def take(self, lookup: str, device: str = "", salt: bytes | None = None) -> tuple[str, str | None, bytes | None]:
        """("ok", code, salt) (and the code is gone), ("gone", None, None), or ("slow_down", None, None).
        Wrong lookups count per device, with a ceiling across every device in the same minute."""
        now = self.clock()
        key = str(lookup or "").strip().lower()
        device = str(device or "")
        with self._lock:
            held = [t for t in self._wrong.get(device, []) if now - t < 60]
            self._wrong[device] = held
            self._wrong_all = [t for t in self._wrong_all if now - t < 60]
            if len(held) >= COPY_WRONG_MAX or len(self._wrong_all) >= COPY_WRONG_CEILING:
                return ("slow_down", None, None)
            entry = self._codes.get(key)
            if entry is not None and entry[2] > now and (salt is None or entry[1] == salt):
                del self._codes[key]
                return ("ok", entry[0], entry[1])
            held.append(now)
            self._wrong_all.append(now)
            return ("gone", None, None)


def fetch_copy(url: str, body: bytes | None = None) -> tuple[int, bytes]:
    """The target board fetches the copy from the source over the LAN: stdlib only, 5 s, 64 KB.
    Redirects are refused so a LAN host cannot bounce the board to loopback, link-local, or public URLs."""
    import urllib.error
    import urllib.request

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(_NoRedirect())
    req = urllib.request.Request(
        url, data=b"{}" if body is None else body, method="POST",
        headers={"Accept": "application/json", "Content-Type": "application/json"})
    try:
        with opener.open(req, timeout=COPY_FETCH_S) as r:   # noqa: S310 — http on the LAN by design
            return r.status, r.read(COPY_MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        return e.code, e.read(COPY_MAX_BYTES + 1)


# ── the gate  ───────────────────────────────────────────────────────────────────────────
AT_BOARD = "Change this at the board."
ASK_PIN = "An admin approves this: enter your PIN."
DAMAGED_SENTENCE = "The admins file is damaged. On the Pi run: sudo ocd-core admin-reset --clear"


class DamagedStore(Exception):
    """A write was refused because admins.json is damaged. The file is left as it is."""


class AdminRefusal(Exception):
    """A gated route's answer when no admin approved: `response` is what the client gets. The app
    turns it into that response (trainer.server)."""

    def __init__(self, response):
        super().__init__(getattr(response, "status_code", 409))
        self.response = response


def is_hosted(request) -> bool:
    """The hosted page's requests carry `x-dt-source: hosted`, set by the plugin that relays them."""
    return request is not None and (request.headers.get("x-dt-source") or "").strip().lower() == "hosted"


def at_board():
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=403, content={"code": "at_board", "detail": AT_BOARD})


def pin_admins(ctx) -> list[dict]:
    """The admins who can approve now (they have a PIN), named as the board shows them."""
    return [{"npub": r["npub"], "name": shown_name(ctx, r)} for r in ctx.admins.admins() if r["has_pin"]]


def shown_name(ctx, row: dict) -> str:
    b = getattr(ctx, "bindings", None)
    return ((b.display_of(row["npub"]) if b is not None else None) or row.get("name") or "").strip() \
        or row["npub"][:12]


def admin_pin_response(ctx, action: str, **extra):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=409, content={"code": "admin_pin", "detail": ASK_PIN, "action": action,
                                                  "admins": pin_admins(ctx), **extra})


def damaged_store_response():
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=409, content={"code": "admin_store_damaged", "detail": DAMAGED_SENTENCE})


def token_of(request) -> str | None:
    return (request.headers.get(HEADER) or "").strip() or None if request is not None else None


def require_admin(request, ctx, action: str, *, hosted_when_open: bool = False, fresh: bool = False) -> dict | None:
    """The gate every gated route calls first. A hosted request gets 403 `at_board`, PIN or not,
    except the two routes that pass hosted_when_open: on a board with no PIN those still answer.
    An OPEN board (no admin has a PIN): None, and the caller keeps today's path, residents'
    taps included. A PIN-protected board: no or a dead token gets 409 `admin_pin` with the
    admins who may approve; a live token's admin is returned and the approval logged (never a
    PIN, never a token). `fresh`: the PIN is typed for this action, every time; a screen whose token is
    still good for the rest is told so (`again`). Raises AdminRefusal with the answer."""
    a = getattr(ctx, "admins", None)
    if a is None:
        return None
    if a.damaged():
        raise AdminRefusal(damaged_store_response())
    if is_hosted(request) and not (hosted_when_open and not a.protected()):
        raise AdminRefusal(at_board())
    if not a.protected():
        return None
    who = a.token_admin(token_of(request), approve=True, fresh_for=action if fresh else None)
    if who is None:
        again = {"again": True} if fresh and a.token_admin(token_of(request)) else {}
        raise AdminRefusal(admin_pin_response(ctx, action, **again))
    ctx.elog("admin_approved", action=action, admin=shown_name(ctx, who), method="pin")
    return who


def plugin_gate(request, ctx, action: str):
    """The gate offered to plugins (`ctx.admin_gate`): None to go on, else the response to answer."""
    try:
        require_admin(request, ctx, action)
    except AdminRefusal as e:
        return e.response
    return None
