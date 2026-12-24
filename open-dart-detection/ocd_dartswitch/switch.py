"""ocd-dartswitch — the always-on toggle between the autodarts stack and our ocd-core detector.

A dartboard Pi can run one OR the other, never both (they fight for the three USB cameras). This
service flips between them and serves a one-tap web page for a non-technical user.

Standard library ONLY: it must run even on a box where the trainer's libraries (fastapi/uvicorn)
are missing or broken. It runs as the unprivileged `opendarts` user; what it needs root for comes
from the scoped /etc/sudoers.d/ocd-dartswitch.

autodarts is never named as a unit here. v1 is a system unit and v2 a *user* unit under whichever
account installed it, and a board can move from one to the other at any time (the v2 installer
deletes the v1 unit) — so every autodarts verb goes through autodarts-ctl, which looks each time.

THE INVARIANT: this file never enables or disables a unit. autodarts stays enabled and ocd-core
is never enabled. On a board that has autodarts, every reboot lands on autodarts. On a board with
only OCD installed, ocd-dartswitch starts the trainer at its own start when neither detector is
running. The switch only ever does runtime start/stop.
"""
from __future__ import annotations

import base64
import fcntl
import hashlib
import hmac
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


def _trainer_root() -> str | None:
    """The directory that holds the trainer package, in the repo or on an installed board."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for root in (here, "/opt/ocd-core"):
        if os.path.isfile(os.path.join(root, "trainer", "admins_file.py")):
            return root
    return None


def _load_trainer_admins():
    """Bind the trainer's admins reader. The package sits beside this tree or under the install prefix."""
    root = _trainer_root()
    if root and root not in sys.path:
        sys.path.insert(0, root)
    from trainer.admins_file import ADMINS_PATH, file_protected, store_damaged
    return ADMINS_PATH, file_protected, store_damaged


ADMINS_PATH, file_protected, store_damaged = _load_trainer_admins()

ALLOWED_TARGETS = ("autodarts", "trainer", "off")

# Shut the Pi down or restart it from the tablet (the board hangs on a wall
# with no keyboard, and pulling the plug is the alternative). Absolute paths, each listed exactly
# in the sudoers. After "shutdown" the Pi only comes back by cutting and restoring power.
POWER_COMMANDS = {
    "shutdown": ["sudo", "/usr/bin/systemctl", "poweroff"],
    "restart": ["sudo", "/usr/bin/systemctl", "reboot"],
}
# The answer has to leave before the machine goes down, or the tablet only ever sees a timeout.
POWER_DELAY_S = 1.5

# The trainer keeps its decision log (why each dart or pull was accepted or refused) on a ramdisk,
# so a restart or shutdown erases it — and with it the evidence for the day's play. Before the
# board goes down the log files are copied to the SD card. Only the log: the staged camera frames
# are far too big to copy on the way down. DT_STAGE_DIR='' means the trainer already writes to the
# SD card, and there is nothing to save.
STAGE_DIR = os.environ.get("DT_STAGE_DIR", "/dev/shm/ocd-core")
LOG_KEEP_DIR = os.environ.get("DT_SWITCH_LOG_KEEP_DIR", "/var/lib/ocd-core/decision-logs")
LOG_KEEP_DAYS = float(os.environ.get("DT_SWITCH_LOG_KEEP_DAYS", "14"))
# Never fill the card for a log: leave at least this much free after a copy.
LOG_KEEP_FREE_BYTES = 200 * 1024 * 1024

# Root-owned, shipped by this package, granted per verb in the sudoers — see its header.
AUTODARTS_CTL = "/usr/lib/ocd-dartswitch/autodarts-ctl"

TRAINER_URL = "http://127.0.0.1:%s/status" % os.environ.get("DT_PORT", "8788")

_MIN_FPS = 25.0
# The trainer takes a while to come up after a switch. Until this runs out, not answering yet is
# "starting", not a problem: the page used to show a red error on every single switch.
START_GRACE_S = float(os.environ.get("DT_SWITCH_START_GRACE_S", "90"))
# On a board with only OCD installed, start the trainer when ocd-dartswitch comes up and nothing
# is running. Set to 0 to leave that board off until someone taps Trainer.
START_TRAINER_WHEN_ALONE = os.environ.get("DT_SWITCH_START_TRAINER_WHEN_ALONE", "1")

SWITCH_PORT = int(os.environ.get("SWITCH_PORT", "8090"))
_PAGE_PATH = Path(__file__).with_name("switch_ui.html")

# One switch at a time. The server is threaded (status polls must stay live during a hand-off), so
# without this two POSTs interleave their unit stop/starts and the first to finish clears the
# shared `switching` flag while the second is still mid-swap.
_SWITCH_LOCK = threading.Lock()


def _is_json(content_type) -> bool:
    """True for `application/json` (any parameters, e.g. charset). Anything else — notably the
    text/plain a cross-site "simple" form/fetch may send WITHOUT a CORS preflight — is refused, so
    a random page on the LAN cannot flip the board."""
    return (content_type or "").split(";")[0].strip().lower() == "application/json"


def current_mode(is_active) -> str:
    """Which detector owns the board right now. Prefer trainer if both read active (transient swap).
    Neither active = OFF — a first-class mode the user can choose, not a failure."""
    if is_active("ocd-core"):
        return "trainer"
    if is_active("autodarts"):
        return "autodarts"
    return "off"


def unit_command(verb: str, target: str):
    """The sudo argv for one start/stop of one side. autodarts goes through autodarts-ctl (v1 or v2,
    whichever is installed); ocd-core is always our own system unit."""
    if target == "autodarts":
        return ["sudo", AUTODARTS_CTL, verb]
    return ["sudo", "systemctl", verb, "ocd-core"]


def switch_commands(target: str):
    """The ordered sudo argv lists to reach `target`. start/stop ONLY — never enable.

    For "off" the ORDER is load-bearing: ocd-core's ExecStopPost hands the board back by
    STARTING autodarts, so the trainer must be stopped first and autodarts stopped after —
    settle_off() then catches the case where the handoff's start lands late."""
    if target not in ALLOWED_TARGETS:
        raise ValueError("unknown target: %r" % (target,))
    if target == "off":
        return [unit_command("stop", "trainer"), unit_command("stop", "autodarts")]
    other = "trainer" if target == "autodarts" else "autodarts"
    return [unit_command("stop", other), unit_command("start", target)]


def settle_off(is_active, run):
    """After the two OFF stops, re-stop anything still (or again) alive. ocd-core's
    ExecStopPost starts autodarts as part of the camera hand-back — exactly what OFF doesn't
    want — and that start can land after our stop. One verification pass closes the race;
    OFF stays runtime-only, so a reboot still lands on autodarts."""
    for unit, target in (("ocd-core", "trainer"), ("autodarts", "autodarts")):
        if is_active(unit):
            run(unit_command("stop", target))


TRAINER_BASE = TRAINER_URL.rsplit("/", 1)[0]


def post_json(url, payload, timeout=20.0, headers=None):
    """POST JSON -> (status, parsed body or {}). Never raises: (0, {}) when unreachable. The timeout
    covers a wake (the trainer answers at once, but a sleep joins its camera threads)."""
    data = json.dumps(payload).encode()
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, method="POST", headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except Exception:
            return e.code, {}
    except Exception:
        return 0, {}


def fetch_json(url, timeout=2.0):
    """GET a JSON URL, or None on any error/timeout. Never raises — health must degrade, not crash."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def uptime_from(out: bytes, now: float):
    """Seconds since the unit became active, from `systemctl show -p ActiveEnterTimestampMonotonic
    --value` (microseconds on the monotonic clock; 0 = never). None when it cannot be told."""
    try:
        usec = int((out or b"").strip())
    except ValueError:
        return None
    if usec <= 0:
        return None
    return max(0.0, now - usec / 1e6)


def _trainer_up_for():
    try:
        r = subprocess.run(["systemctl", "show", "-p", "ActiveEnterTimestampMonotonic", "--value",
                            "ocd-core"], capture_output=True, timeout=5)
        return uptime_from(r.stdout, time.monotonic()) if r.returncode == 0 else None
    except Exception:
        return None


def started_recently(up_for, grace=None) -> bool:
    """The trainer unit became active less than the start grace ago — whoever started it. A switch
    through this service is one way; an update, a crash restart or `systemctl restart` are others,
    and the tablet used to be told "not responding" for all of those."""
    grace = START_GRACE_S if grace is None else grace
    t = up_for()
    return t is not None and t < grace


def off_problem(which_lines):
    """Why OFF is not a real choice, or None. `which_lines` is autodarts-ctl's `which` output.

    A v2 bundle whose service was never installed is the case this exists for: the board then only
    runs while someone has `ad` open, so tapping AUTODARTS has nothing to start and the page would
    otherwise sit calmly on "off" forever."""
    if not which_lines:
        return None   # could not ask — say nothing rather than something wrong
    kinds = {line.split()[0] for line in which_lines if line.strip()}
    if kinds & {"v1", "v2"}:
        return None
    if "v2-no-service" in kinds:
        return "autodarts v2 has no service yet — on the board run `ad` and install it under Service"
    if "none" in kinds:
        return "autodarts is not installed on this board"
    return None


def trainer_port() -> int:
    """The port in TRAINER_URL, which follows DT_PORT."""
    return int(TRAINER_URL.rsplit(":", 1)[1].split("/", 1)[0])


def build_status(is_active, fetch=fetch_json, switching=False, which=lambda: None,
                 starting=False) -> dict:
    """The full /api/mode payload: mode, a plain healthy bool, and mode-specific detail.
    `starting`: the trainer was started moments ago, so not being healthy yet is still coming up.
    A bool, or a callable asked only when the answer matters (a trainer that is not healthy)."""
    out = _build_status(is_active, fetch, switching, which, starting)
    out["trainer_port"] = trainer_port()
    return out


def _build_status(is_active, fetch=fetch_json, switching=False, which=lambda: None,
                  starting=False) -> dict:
    def is_starting():
        return bool(starting() if callable(starting) else starting)

    if switching:
        return {"mode": "switching", "healthy": False, "detail": {}}

    mode = current_mode(is_active)

    if mode == "trainer":
        s = fetch(TRAINER_URL)
        if not s:
            return {"mode": mode, "healthy": False, "starting": is_starting(),
                    "detail": {"reason": "detector starting or not responding"}}
        fps = s.get("fps") or {}
        cams = s.get("camera_state")      # None: a trainer from before camera standby
        detail = {"fps": fps, "model_version": s.get("model_version"),
                  "central_rejected": s.get("central_rejected", "")}
        if cams is not None:
            detail["camera_state"] = cams
        if cams in ("asleep", "waking"):
            # Camera standby: cameras off on purpose, or coming up — a calm state, not a fault.
            ok = bool(s.get("model_version"))
            return {"mode": mode, "healthy": ok, "starting": False, "detail": detail}
        if cams == "failed":
            detail["reason"] = "a camera did not start — try again"
            return {"mode": mode, "healthy": False, "starting": False, "detail": detail}
        ok = bool(fps) and all(v >= _MIN_FPS for v in fps.values()) and bool(s.get("model_version"))
        return {"mode": mode, "healthy": ok, "starting": (not ok) and is_starting(),
                "detail": detail}

    if mode == "autodarts":
        # We only reach here because the autodarts unit is active. We do not probe the closed stack's
        # internals (no reliable endpoint; it has its own tablet UI for detection health).
        return {"mode": mode, "healthy": True, "detail": {}}

    # OFF: both units stopped on purpose. Calm state, not a problem — and never persisted:
    # nothing was enabled/disabled, so the next reboot still lands on autodarts. Unless there is no
    # autodarts service to go back to, which is worth saying (only asked here, never per poll in
    # the other modes).
    problem = off_problem(which())
    if problem:
        return {"mode": "off", "healthy": False, "detail": {"reason": problem}}
    return {"mode": "off", "healthy": True, "detail": {"reason": "board is off"}}


# The trainer unit writes this file. ocd-dartswitch reads the same path, with no environment
# override. The verifiers are not logged.


def _power_refusal(code, seconds=0):
    """One shape for every power refusal: error, code, seconds. The PIN is never in it."""
    if code == "wrong_pin":
        return {"error": "Wrong PIN. Try again.", "code": "wrong_pin", "seconds": 0}
    if code == "wait":
        try:
            seconds = int(seconds)
        except (TypeError, ValueError):
            seconds = 1
        seconds = max(1, seconds)
        if seconds > 60:
            error = "Wrong PIN. Try again in %d minutes." % ((seconds + 59) // 60)
        elif seconds == 60:
            error = "Wrong PIN. Try again in 1 minute."
        else:
            error = "Wrong PIN. Try again in %d seconds." % seconds
        return {"error": error, "code": "wait", "seconds": seconds}
    return {"error": "An admin approves this: enter your PIN.", "code": "admin_pin", "seconds": 0}


def _presented_admin(headers) -> str:
    if not headers:
        return ""
    for key, value in headers.items():
        if str(key).lower() == "x-ocd-admin":
            return str(value or "")
    return ""


def _admins_have_pin(path) -> bool:
    """True when the admins file shows some admin has a PIN, using the trainer's reader.
    Only a missing file reads as open. An unreadable or damaged file fails closed."""
    return file_protected(path)


def _clean_verifier(v) -> bool:
    """True when `v` is a scrypt verifier this board can check."""
    if not isinstance(v, dict) or v.get("alg") != "scrypt":
        return False
    try:
        n, r, p = int(v["n"]), int(v["r"]), int(v["p"])
        salt = base64.b64decode(v["salt"], validate=True)
        h = base64.b64decode(v["hash"], validate=True)
    except (KeyError, ValueError, TypeError):
        return False
    if not (2 ** 10 <= n <= 2 ** 14 and (n & (n - 1)) == 0
            and 1 <= r <= 16 and p == 1 and 128 * n * r <= _SCRYPT_MAX_MEM):
        return False
    return 1 <= len(salt) <= 64 and len(h) == 32


def _trainer_protected():
    """The trainer's own protected answer, or None when it does not answer.

    Asked only while the ocd-core unit is active. In autodarts or off mode
    any local process can bind the trainer port, so that answer is ignored."""
    if not _is_active("ocd-core"):
        return None
    body = fetch_json(TRAINER_BASE + "/api/admin/v1/state")
    if not isinstance(body, dict) or "protected" not in body:
        return None
    return body.get("protected") is True


def _pin_protected(deps) -> bool:
    """A test may say so directly. The trainer is asked only while its unit is active.
    The trainer's answer never makes the board less protected than admins.json: if the
    file says protected and the trainer says open, protected wins. Otherwise
    only an admins_path the caller set is read. route() with neither keeps today's answer,
    so a unit test that never mentions a PIN does not look at this machine's admins file.
    A missing file is open only when the trainer did not say the board is protected.
    A file that is there and cannot be read stays closed."""
    if "pin_protected" in deps:
        flag = deps["pin_protected"]
        try:
            return bool(flag() if callable(flag) else flag)
        except Exception:
            return True
    path = deps.get("admins_path")
    file_says = bool(path) and _admins_have_pin(path)
    if file_says:
        return True
    ask = deps.get("trainer_protected")
    if ask is not None:
        try:
            answer = ask() if callable(ask) else ask
        except Exception:
            answer = None
        if answer is True or answer is False:
            return bool(answer)
    if not path:
        return False
    return file_says


def _power_allowed(deps, headers) -> bool:
    if not _pin_protected(deps):
        return True
    checker = deps.get("power_ok")
    if checker is None:
        return False
    try:
        return bool(checker(_presented_admin(headers)))
    except Exception:
        return False


def _presented_pin(payload):
    """A non-empty PIN string, or None. Blank is not an attempt. The value is not logged."""
    if not isinstance(payload, dict):
        return None
    pin = payload.get("pin")
    if not isinstance(pin, str):
        return None
    pin = pin.strip()
    return pin or None


def _ask_power_pin(deps, pin, client=None):
    """("ok"|"wrong"|"wait"|"down", seconds). A missing checker or any error is "down":
    the board stays up. The PIN is handed to the checker and nowhere else."""
    checker = deps.get("power_pin")
    if checker is None:
        return "down", 0
    try:
        result = checker(pin, client)
    except TypeError:
        try:
            result = checker(pin)
        except Exception:
            return "down", 0
    except Exception:
        return "down", 0
    if not (isinstance(result, tuple) and len(result) == 2):
        return "down", 0
    verdict, seconds = result
    if verdict == "ok":
        return "ok", 0
    if verdict == "wrong":
        return "wrong", 0
    if verdict == "wait":
        try:
            seconds = int(seconds)
        except (TypeError, ValueError):
            seconds = 1
        return "wait", max(1, seconds)
    return "down", 0


_PIN_RX = re.compile(r"[0-9]{4,6}")
_WRONG_MAX = 5
_WAIT_S = 60
_WAIT_SCHEDULE_S = (60, 300, 900, 3600)
_CEILING_WRONG_MAX = 50
_CEILING_WINDOW_S = 3600
_CEILING_WAIT_S = 3600
_OFFLINE_PIN_LOCK = threading.Lock()


def _wait_for_failures(n: int) -> int:
    idx = max(0, (n // _WRONG_MAX) - 1)
    return _WAIT_SCHEDULE_S[min(idx, len(_WAIT_SCHEDULE_S) - 1)]


_SCRYPT_MAX_MEM = 16 * 1024 * 1024


def _verify_scrypt(pin: str, v: dict) -> bool:
    if not isinstance(v, dict) or v.get("alg") != "scrypt":
        return False
    try:
        n, r, p = int(v["n"]), int(v["r"]), int(v["p"])
        if not (2 ** 10 <= n <= 2 ** 14 and (n & (n - 1)) == 0
                and 1 <= r <= 16 and p == 1 and 128 * n * r <= _SCRYPT_MAX_MEM):
            return False
        salt = base64.b64decode(v["salt"], validate=True)
        want = base64.b64decode(v["hash"], validate=True)
        got = hashlib.scrypt(pin.encode(), salt=salt, n=n, r=r, p=p, dklen=len(want))
    except (KeyError, ValueError, TypeError):
        return False
    return hmac.compare_digest(got, want)


def _empty_fail() -> dict:
    return {"legacy_n": 0, "legacy_wait": 0.0, "devices": {},
            "window_start": 0.0, "window_n": 0, "ceiling_until": 0.0}


def _parse_fail_row(row):
    """Old files store [wrong, wait] and those counts apply to every device."""
    if isinstance(row, list) and len(row) == 2:
        try:
            return {"legacy_n": int(row[0]), "legacy_wait": float(row[1]), "devices": {},
                    "window_start": 0.0, "window_n": 0, "ceiling_until": 0.0}
        except (TypeError, ValueError):
            return None
    if not isinstance(row, dict):
        return None
    devices = {}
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


def _device_count(row, device):
    held = row["devices"].get(device)
    if held is not None:
        return int(held[0]), float(held[1])
    return int(row["legacy_n"]), float(row["legacy_wait"])


def _wait_left(fails, npub, device, now) -> int:
    row = fails.get(npub)
    if row is None:
        return 0
    if row["ceiling_until"] > now:
        return int(-(-(row["ceiling_until"] - now) // 1))
    _n, until = _device_count(row, device)
    if until > now:
        return int(-(-(until - now) // 1))
    return 0


def _check_pin_offline(admins_path: str, pin: str, now: float | None = None,
                       device: str = "") -> tuple[str, int]:
    """Verify a PIN directly against admins.json + admins.fails.json when ocd-core is down.
    Shares the exact scrypt and persisted lockout format of trainer/admins.py. The lockout is
    decided before any scrypt runs; a guess that is checked verifies every unlocked admin who
    has a PIN. A locked admin's verifier is never checked."""
    now = time.time() if now is None else now
    device = str(device or "")
    fails_path = os.path.join(os.path.dirname(admins_path) or ".", "admins.fails.json")
    with _OFFLINE_PIN_LOCK:
        lock_fd = os.open(fails_path + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            os.fchmod(lock_fd, 0o600)
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            return _check_pin_offline_body(admins_path, pin, now, device, fails_path)
        finally:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(lock_fd)


def _check_pin_offline_body(admins_path: str, pin: str, now: float, device: str,
                            fails_path: str) -> tuple[str, int]:
        try:
            with open(admins_path) as f:
                raw = json.load(f)
        except (OSError, ValueError):
            return ("down", 0)
        if store_damaged(raw):
            return ("down", 0)
        rows = [a for a in raw.get("admins") or []
                if isinstance(a, dict) and isinstance(a.get("npub"), str) and isinstance(a.get("pin"), dict)]
        if not rows:
            return ("down", 0)
        fails: dict = {}
        try:
            with open(fails_path) as f:
                fraw = json.load(f)
            if isinstance(fraw, dict):
                for k, row in fraw.items():
                    parsed = _parse_fail_row(row) if isinstance(k, str) else None
                    if parsed is not None:
                        fails[k] = parsed
        except (OSError, ValueError):
            pass

        def _store():
            tmp = fails_path + ".tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "w") as fh:
                    json.dump(fails, fh, sort_keys=True)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            os.replace(tmp, fails_path)

        def _note_wrong(npub: str) -> tuple[str, int]:
            row = fails.get(npub) or _empty_fail()
            fails[npub] = row
            n, _until = _device_count(row, device)
            n += 1
            if row["window_start"] <= 0 or now - row["window_start"] >= _CEILING_WINDOW_S:
                row["window_start"] = now
                row["window_n"] = 0
            row["window_n"] = int(row["window_n"]) + 1
            wait_s = 0
            until = 0.0
            if n % _WRONG_MAX == 0:
                wait_s = _wait_for_failures(n)
                until = now + wait_s
            row["devices"][device] = [n, until]
            if row["window_n"] >= _CEILING_WRONG_MAX:
                row["ceiling_until"] = now + _CEILING_WAIT_S
                wait_s = max(wait_s, _CEILING_WAIT_S)
            _store()
            if wait_s:
                return ("wait", wait_s)
            return ("wrong", 0)

        waits = [_wait_left(fails, row["npub"], device, now) for row in rows]
        if all(w > 0 for w in waits):
            return ("wait", min(waits))
        matched = None
        form_ok = _PIN_RX.fullmatch(pin) is not None
        for row, wait in zip(rows, waits):
            if wait:
                continue
            if form_ok and _verify_scrypt(pin, row["pin"]) and matched is None:
                matched = row["npub"]
        if matched is not None:
            held = fails.get(matched) or _empty_fail()
            held["devices"][device] = [0, 0.0]
            fails[matched] = held
            _store()
            return ("ok", 0)
        saw_wrong = False
        soonest: int | None = None
        for row, wait in zip(rows, waits):
            if wait:
                if soonest is None or wait < soonest:
                    soonest = wait
                continue
            verdict, seconds = _note_wrong(row["npub"])
            if verdict == "wrong":
                saw_wrong = True
            elif verdict == "wait" and seconds > 0 and (soonest is None or seconds < soonest):
                soonest = seconds
        if saw_wrong:
            return ("wrong", 0)
        if soonest is not None:
            return ("wait", soonest)
        return ("down", 0)


def _check_admin(deps, payload, headers, *, client=None):
    """Enforce the trainer's admin PIN on PIN-protected boards. Returns None when allowed,
    else a (403, content_type, body_bytes) refusal tuple.

    A trainer that answers stays authoritative. No answer falls back to admins.json, so a
    hung or still-starting trainer cannot lock an admin out of :8090."""
    if not _pin_protected(deps):
        return None
    presented = _presented_pin(payload)
    if presented is not None:
        verdict, seconds = _ask_power_pin(deps, presented, client)
        if verdict == "down" and deps.get("admins_path"):
            verdict, seconds = _check_pin_offline(deps["admins_path"], presented, device=client or "")
        if verdict == "ok":
            return None
        kind = {"wrong": "wrong_pin", "wait": "wait"}.get(verdict, "admin_pin")
        return 403, "application/json", json.dumps(_power_refusal(kind, seconds)).encode()
    if _power_allowed(deps, headers):
        return None
    return 403, "application/json", json.dumps(_power_refusal("admin_pin")).encode()


_MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_LOCAL_SUFFIXES = (".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain")
_LABEL_RX = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_CGNAT = ipaddress.ip_network("100.64.0.0/10")


def _parse_host(raw: str) -> tuple[str, int | None] | None:
    s = (raw or "").strip()
    if not s or any(ch.isspace() or ch in "/@\\?" for ch in s):
        return None
    port: int | None = None
    if s.startswith("["):
        end = s.find("]")
        if end < 0:
            return None
        host = s[1:end]
        rest = s[end + 1:]
        if rest:
            if not rest.startswith(":") or not rest[1:].isdigit():
                return None
            port = int(rest[1:])
    elif ":" in s:
        if s.count(":") != 1:
            return None
        host, port_s = s.split(":", 1)
        if not port_s.isdigit():
            return None
        port = int(port_s)
    else:
        host = s
    if port is not None and not (1 <= port <= 65535):
        return None
    host = host.lower().rstrip(".")
    if not host:
        return None
    return host, port


def _extra_allowed_hosts() -> tuple[str, ...]:
    raw = os.environ.get("DT_ALLOWED_HOSTS", "")
    if not raw.strip():
        return ()
    return tuple(p.strip().lower().rstrip(".") for p in raw.split(",") if p.strip())


def _labels_valid(host: str) -> bool:
    parts = host.split(".")
    return bool(parts) and all(_LABEL_RX.fullmatch(part) is not None for part in parts)


def host_allowed(raw_host: str, *, extra_hosts=None) -> bool:
    """True when Host is a local/private IP, single-label/local hostname, or listed in DT_ALLOWED_HOSTS."""
    parsed = _parse_host(raw_host)
    if parsed is None:
        return False
    host, _port = parsed
    extras = tuple(extra_hosts) if extra_hosts is not None else _extra_allowed_hosts()
    for pat in extras:
        p = pat.strip().lower().rstrip(".")
        if not p:
            continue
        if p == host:
            return True
        if p.startswith("*.") and host.endswith(p[1:]) and len(host) > len(p) - 1:
            return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if ip.is_loopback or ip.is_private or ip.is_link_local:
            return True
        return ip.version == 4 and ip in _CGNAT
    if "." not in host:
        return _LABEL_RX.fullmatch(host) is not None
    if any(host.endswith(sfx) for sfx in _LOCAL_SUFFIXES):
        return _labels_valid(host)
    return False


def origin_allowed(raw_origin: str, raw_host: str) -> bool:
    """True when an Origin header matches the request's Host header."""
    s = (raw_origin or "").strip()
    if not s or s.lower() == "null":
        return False
    try:
        parts = urlsplit(s)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return False
    if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username or parts.password:
        return False
    orig = _parse_host(parts.netloc)
    req = _parse_host(raw_host)
    if orig is None or req is None:
        return False
    orig_host, orig_port = orig
    req_host, req_port = req
    if orig_host != req_host:
        return False
    eff_orig_port = orig_port if orig_port is not None else (443 if parts.scheme == "https" else 80)
    if req_port is not None:
        return eff_orig_port == req_port
    return eff_orig_port in (80, 443)


def _check_host_origin(method: str, headers) -> tuple[int, str, bytes] | None:
    """Block DNS-rebinding (invalid Host) and cross-origin mutating requests (Origin != Host)."""
    if headers is None:
        return None
    hdrs = {str(k).lower(): str(v) for k, v in headers.items()}
    if "host" not in hdrs or not host_allowed(hdrs["host"]):
        return 400, "application/json", b'{"error":"Invalid Host header"}'
    if method in _MUTATING and "origin" in hdrs:
        if not origin_allowed(hdrs["origin"], hdrs.get("host", "")):
            return 403, "application/json", b'{"error":"Cross-origin request refused"}'
    return None


def route(method, path, body, deps, content_type=None, headers=None, client=None):
    """Pure request dispatch -> (http_status, content_type, body_bytes). No sockets, so unit-testable.

    `content_type` is the request's Content-Type header; a POST must be application/json.
    `client` is the peer address, used as the lockout device."""
    bad = _check_host_origin(method, headers)
    if bad is not None:
        return bad
    if method == "GET" and path == "/":
        return 200, "text/html; charset=utf-8", deps["page"]

    if method == "GET" and path == "/api/mode":
        st = build_status(deps["is_active"], deps["fetch"], which=deps.get("which", lambda: None),
                          starting=deps.get("in_start_grace", lambda: False))
        return 200, "application/json", json.dumps(st).encode()

    if method == "POST" and path == "/api/mode":
        if not _is_json(content_type):
            return 415, "application/json", b'{"error":"Content-Type must be application/json"}'
        try:
            payload = json.loads(body or b"{}")
            target = payload.get("mode") if isinstance(payload, dict) else None
            if not isinstance(target, str):
                raise ValueError("unknown target: %r" % (target,))
            cmds = switch_commands(target)
        except ValueError:
            return 400, "application/json", b'{"error":"bad target"}'
        refused = _check_admin(deps, payload, headers, client=client)
        if refused is not None:
            return refused
        lock = deps.get("switch_lock", _SWITCH_LOCK)
        if not lock.acquire(blocking=False):
            # Another switch is mid-hand-off. Answer with the same "switching" status a poll gets
            # (so the page keeps showing "Switching…") plus the reason, and never queue a second
            # stop/start sequence behind the first.
            st = build_status(deps["is_active"], deps["fetch"], switching=True)
            st["error"] = "busy"
            return 409, "application/json", json.dumps(st).encode()
        try:
            deps["set_switching"](True)
            try:
                for cmd in cmds:
                    deps["run"](cmd)
                if target == "off":
                    settle_off(deps["is_active"], deps["run"])
            except Exception:
                return 500, "application/json", b'{"error":"switch failed"}'
            finally:
                deps["set_switching"](False)
            deps.get("mark_switched", lambda: None)()
        finally:
            lock.release()
        st = build_status(deps["is_active"], deps["fetch"], which=deps.get("which", lambda: None),
                          starting=deps.get("in_start_grace", lambda: False))
        return 200, "application/json", json.dumps(st).encode()

    if method == "POST" and path == "/api/cameras":
        # Camera standby: the trainer's cameras off / on. JSON only, like a mode
        # switch. The trainer decides: it refuses "off" while a game is on (409, passed through).
        if not _is_json(content_type):
            return 415, "application/json", b'{"error":"Content-Type must be application/json"}'
        try:
            payload = json.loads(body or b"{}")
        except ValueError:
            payload = None
        want = payload.get("state") if isinstance(payload, dict) else None
        if want not in ("asleep", "on"):
            return 400, "application/json", b'{"error":"state must be asleep or on"}'
        # Camera standby stays open on a PIN board, matching :8788 /cameras/sleep and /cameras/wake.
        if current_mode(deps["is_active"]) != "trainer":
            return 409, "application/json", b'{"error":"the board is not in trainer mode"}'
        s = deps["fetch"](TRAINER_URL)
        if not s:
            return 503, "application/json", b'{"error":"the trainer is not responding"}'
        if "camera_state" not in s:
            return 404, "application/json", b'{"error":"update the trainer to turn its cameras off"}'
        code, out = deps.get("post", post_json)(
            TRAINER_BASE + ("/cameras/sleep" if want == "asleep" else "/cameras/wake"), {})
        if code == 0:
            return 503, "application/json", b'{"error":"the trainer is not responding"}'
        return code, "application/json", json.dumps(out).encode()

    if method == "POST" and path == "/api/power":
        # Same guard as a mode switch: JSON only, so a cross-site form post cannot do this.
        if not _is_json(content_type):
            return 415, "application/json", b'{"error":"Content-Type must be application/json"}'
        try:
            payload = json.loads(body or b"{}")
        except ValueError:
            payload = None
        action = payload.get("action") if isinstance(payload, dict) else None
        cmd = POWER_COMMANDS.get(action) if isinstance(action, str) else None
        if cmd is None:
            return 400, "application/json", b'{"error":"action must be shutdown or restart"}'
        # No PIN set: same as before, even if the trainer is down, and a pin in the body is
        # ignored. A PIN set: a pin in the body is an alternative to X-OCD-Admin. The trainer
        # is asked on loopback; if it does not answer, admins.json is checked directly.
        # 403, never 409 — the tablet reads 409 as "busy". The PIN is not logged.
        refused = _check_admin(deps, payload, headers, client=client)
        if refused is not None:
            return refused
        lock = deps.get("switch_lock", _SWITCH_LOCK)
        if not lock.acquire(blocking=False):
            # mid hand-off the units are half stopped, half started — let it finish first
            return 409, "application/json", b'{"error":"busy"}'
        lock.release()
        def go_down():
            # Saving the log must never be able to stop the board from going down.
            try:
                deps.get("save_logs", lambda: 0)()
            except Exception:
                pass
            deps["run"](cmd)
        deps["later"](go_down)
        return 202, "application/json", json.dumps({"power": action}).encode()

    return 404, "text/plain", b"not found"


def save_decision_logs(stage=None, dest=None, keep_days=None, now=None, free_bytes=None) -> int:
    """Copy the trainer's decision log files from the ramdisk to the SD card; returns how many were
    copied. Files older than `keep_days` in `dest` are removed first. Every failure is swallowed
    per file: this runs on the way to a shutdown and must not hold it up."""
    stage = STAGE_DIR if stage is None else stage
    dest = LOG_KEEP_DIR if dest is None else dest
    keep_days = LOG_KEEP_DAYS if keep_days is None else keep_days
    now = time.time() if now is None else now
    if not stage:
        return 0
    # the trainer falls back to a uid-suffixed ramdisk dir when the plain one is not its own
    stages = [Path(stage), Path("%s-%d" % (stage.rstrip("/"), os.getuid()))]
    logs = [f for d in stages if d.is_dir() for f in sorted(d.glob("events-*.jsonl"))]
    if not logs:
        return 0
    out = Path(dest)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("events-*.jsonl*"):
        try:
            if now - old.stat().st_mtime > keep_days * 86400:
                old.unlink()
        except OSError:
            pass
    copied = 0
    for f in logs:
        try:
            free = shutil.disk_usage(out).free if free_bytes is None else free_bytes
            if free - f.stat().st_size < LOG_KEEP_FREE_BYTES:
                continue
            tmp = out / (f.name + ".part")
            shutil.copy2(f, tmp)
            os.replace(tmp, out / f.name)
            copied += 1
        except OSError:
            pass
    return copied


def _run_cmd(cmd):
    subprocess.run(cmd, check=False, timeout=20)


def _is_active(unit):
    # ocd-core is a plain system unit anyone may query; autodarts may be another account's
    # user unit, which only root can see — hence sudo, for the one verb the sudoers grants.
    if unit == "autodarts":
        argv = ["sudo", "-n", AUTODARTS_CTL, "is-active"]
    else:
        argv = ["systemctl", "is-active", "--quiet", unit]
    try:
        return subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=10).returncode == 0
    except Exception:
        return False


def _which():
    try:
        r = subprocess.run(["sudo", "-n", AUTODARTS_CTL, "which"], capture_output=True, text=True,
                           timeout=10)
        return r.stdout.splitlines() if r.returncode == 0 else None
    except Exception:
        return None


def _trainer_power_ok(token) -> bool:
    """Ask the trainer, on loopback, whether this admin token may power the board off.

    Two seconds, not the wake timeout: a down trainer while a PIN is set must refuse, not hang
    the shutdown button. (0, {}) from post_json is a refusal.
    Asked only while the ocd-core unit is active, so another local process on the
    trainer port cannot approve a power action."""
    if not _is_active("ocd-core"):
        return False
    code, body = post_json(
        TRAINER_BASE + "/api/admin/v1/power-check", {}, timeout=2.0,
        headers={"X-OCD-Admin": token or ""})
    return code == 200 and isinstance(body, dict) and body.get("ok") is True


def _trainer_power_pin(pin, client=None):
    """Ask the trainer, on loopback, whether this PIN may power the board off.

    ("ok"|"wrong"|"wait"|"down", seconds). The PIN goes in the body and is not logged.
    The original client address is sent so the trainer counts the lockout against that device.
    Anything that is not a clear answer, including a down trainer, is "down"."""
    if not _is_active("ocd-core"):
        return ("down", 0)
    payload = {"pin": pin}
    if client:
        payload["client"] = str(client)
    code, body = post_json(
        TRAINER_BASE + "/api/admin/v1/power-pin", payload, timeout=2.0)
    if code == 200 and isinstance(body, dict) and body.get("ok") is True:
        return ("ok", 0)
    if not isinstance(body, dict):
        return ("down", 0)
    kind = body.get("code")
    if kind == "wrong_pin":
        return ("wrong", 0)
    if kind in ("wait", "pin_wait"):
        seconds = body.get("seconds", body.get("wait_s", 1))
        try:
            seconds = int(seconds)
        except (TypeError, ValueError):
            seconds = 1
        return ("wait", max(1, seconds))
    return ("down", 0)


# A cross-site page can POST here. The body is a small JSON command; anything larger, or a
# length that is not a count of bytes, is refused before it is read.
_MAX_BODY = 64 * 1024


def body_length(raw):
    """(n, error). error is 400 or 413 when n must not be read."""
    if raw is None:
        return 0, None
    text = str(raw).strip()
    if text == "":
        return 0, None
    try:
        n = int(text)
    except (TypeError, ValueError):
        return None, 400
    if n < 0:
        return None, 400
    if n > _MAX_BODY:
        return None, 413
    return n, None


def make_server(port, host="0.0.0.0", **overrides):
    """Build (not start) the switch server. `overrides` replace the real unit runner / probes —
    tests drive the threaded server end to end with a fake `run` and never touch systemd."""
    switching = {"v": False}
    switched_at = {"t": None}
    deps = {
        "mark_switched": lambda: switched_at.__setitem__("t", time.monotonic()),
        "in_start_grace": lambda: ((switched_at["t"] is not None
                                    and time.monotonic() - switched_at["t"] < START_GRACE_S)
                                   or started_recently(deps["trainer_up_for"])),
        "trainer_up_for": _trainer_up_for,
        "is_active": _is_active,
        "which": _which,
        "fetch": fetch_json,
        "post": post_json,
        "run": _run_cmd,
        "save_logs": save_decision_logs,
        "later": lambda fn: threading.Timer(POWER_DELAY_S, fn).start(),
        "admins_path": ADMINS_PATH,
        "trainer_protected": _trainer_protected,
        "power_ok": _trainer_power_ok,
        "power_pin": _trainer_power_pin,
        "page": overrides.pop("page", None) or _PAGE_PATH.read_bytes(),
        "timeout": overrides.pop("timeout", 30),
        "set_switching": lambda v: switching.__setitem__("v", v),
        "switch_lock": threading.Lock(),
    }
    deps.update(overrides)

    class Handler(BaseHTTPRequestHandler):
        timeout = deps["timeout"]

        def _send(self, code, ctype, out):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(out)))
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(out)

        def _dispatch(self, method):
            hdrs = {k.lower(): v for k, v in self.headers.items()}
            bad = _check_host_origin(method, hdrs)
            if bad is not None:
                code, ctype, out = bad
                self._send(code, ctype, out)
                return
            length, err = body_length(self.headers.get("Content-Length"))
            if err is not None:
                self._send(err, "application/json", b'{"error":"content-length"}')
                return
            try:
                body = self.rfile.read(length) if length else b""
            except TimeoutError:
                return
            try:
                # a POST is in flight -> report switching on concurrent GETs
                if method == "GET" and self.path == "/api/mode" and switching["v"]:
                    st = build_status(deps["is_active"], deps["fetch"], switching=True)
                    payload = (200, "application/json", json.dumps(st).encode())
                else:
                    peer = self.client_address[0]
                    payload = route(method, self.path, body, deps,
                                    content_type=self.headers.get("Content-Type"),
                                    headers=hdrs, client=peer)
            except Exception:
                # defense in depth: never kill the request thread with a broken/reset connection.
                payload = (500, "application/json", b'{"error":"internal error"}')
            code, ctype, out = payload
            self._send(code, ctype, out)

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def log_message(self, format, *args):
            pass   # quiet; journald already timestamps the unit

    return ThreadingHTTPServer((host, port), Handler)


def _boot_start_enabled(raw=None) -> bool:
    text = START_TRAINER_WHEN_ALONE if raw is None else raw
    return str(text).strip().lower() not in ("0", "false", "off", "no")


def _autodarts_unit_exists() -> bool:
    """True when the autodarts system unit or a login account's user unit is on disk."""
    for folder in ("/etc/systemd/system", "/usr/lib/systemd/system", "/lib/systemd/system"):
        if os.path.isfile(os.path.join(folder, "autodarts.service")):
            return True
    try:
        import pwd
        for ent in pwd.getpwall():
            if 1000 <= ent.pw_uid < 60000:
                path = os.path.join(ent.pw_dir, ".config/systemd/user/autodarts.service")
                if os.path.isfile(path):
                    try:
                        if os.stat(path).st_uid == ent.pw_uid:
                            return True
                    except OSError:
                        continue
    except Exception:
        return False
    return False


def autodarts_installed(which_lines, unit_exists=_autodarts_unit_exists) -> bool:
    """Whether this board has autodarts. Prefer autodarts-ctl `which`; if that cannot be asked,
    the unit file the switch already handles is enough."""
    if which_lines:
        kinds = {line.split()[0] for line in which_lines if line.strip()}
        if kinds & {"v1", "v2", "v2-no-service"}:
            return True
        if "none" in kinds:
            return False
    return bool(unit_exists())


def start_trainer_if_alone(is_active=None, which=None, run=None, unit_exists=None, enabled=None):
    """At ocd-dartswitch start, start the trainer on an OCD-only board when nothing is running.

    Boards that have autodarts keep the reboot-to-autodarts behaviour. A detector that is
    already active is left alone. A start failure is logged and does not stop the switch."""
    try:
        if enabled is None:
            enabled = _boot_start_enabled()
        if not enabled:
            return
        is_active = _is_active if is_active is None else is_active
        which = _which if which is None else which
        run = _run_cmd if run is None else run
        unit_exists = _autodarts_unit_exists if unit_exists is None else unit_exists
        if current_mode(is_active) != "off":
            return
        if autodarts_installed(which(), unit_exists):
            return
        for cmd in switch_commands("trainer"):
            run(cmd)
    except Exception as e:
        print("ocd-dartswitch: could not start the trainer: %s" % e, flush=True)


def serve(port=None):
    """Start the always-on switch server. Camera hand-off is a few seconds; ThreadingHTTPServer keeps
    the status poll responsive while a POST is swapping units."""
    # Off the serving path: :8090 answers while the trainer is still starting.
    threading.Thread(target=start_trainer_if_alone, name="boot-trainer", daemon=True).start()
    port = SWITCH_PORT if port is None else port
    srv = make_server(port)
    print("ocd-dartswitch listening on :%d" % port, flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    serve()
