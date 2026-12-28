"""Client to the central dataset service (highscores + throw collection) + a
Submitter that is local-first and offline-tolerant via the Outbox.

CentralClient does the HTTP (httpx, lazily imported so the rest works without it).
Submitter is what the server uses; it duck-types `client`, so tests inject a fake.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import time
import threading
from collections.abc import Callable, Iterable
from pathlib import Path

from trainer.outbox import write_atomic
from trainer.params import env_num
from trainer.perf import lower_thread_priority
from trainer import frames_io


def build_throw_upload(meta: dict, throw_dir: str, jpeg3: bool) -> tuple:
    """(multipart files, metadata) for one throw or reference folder.

    A camera stored as a picture goes as "camN.median" (png first — what the rig writes since 0.5.7
    — then .webp, a spill queued by an older build). A camera stored as its JPEG burst goes, to a
    central that takes them (`jpeg3`), as its three original files "camN.burst.<k>" with its
    `frames` entry in the metadata; to any other central as the picture those frames make. The
    entry is read from DISK here: the job's meta was queued before the save thread wrote the burst
    (and a reference keeps it in frames.json). `meta` itself is never changed. A camera whose burst
    is incomplete is left out — never sent in another form."""
    mimes = {".png": "image/png", ".webp": "image/webp"}
    files, entries = [], {}
    for cam in (0, 1, 2):
        e = frames_io.entry(throw_dir, cam)
        if e is None:
            for p in frames_io.cam_files(throw_dir, cam, prefer=("png", "webp")):
                files.append(("files", ("cam%d.median" % cam, p.read_bytes(), mimes[p.suffix])))
            continue
        paths = frames_io.cam_files(throw_dir, cam)
        if not paths:
            continue
        if jpeg3:
            for k, p in enumerate(paths):
                files.append(("files", ("cam%d.burst.%d" % (cam, k), p.read_bytes(), "image/jpeg")))
            entries["cam%d" % cam] = e
        else:
            img = frames_io.read_cam(throw_dir, cam)
            if img is not None:
                import cv2
                ok, buf = cv2.imencode(".png", img)
                if ok:
                    files.append(("files", ("cam%d.median" % cam, buf.tobytes(), "image/png")))
    return files, ({**meta, "frames": entries} if entries else meta)


def _has_burst(throw_dir: str) -> bool:
    return any(frames_io.entry(throw_dir, cam) is not None for cam in (0, 1, 2))


def _read_throw_files(throw_dir: str) -> list:
    """The picture upload of a folder (every camera as "camN.median") — what any central takes."""
    return build_throw_upload({}, throw_dir, jpeg3=False)[0]


class AlreadyEnrolled(Exception):
    """The rig_id already has a live token (trust-on-first-use: central will never mint a second
    one for the same rig_id). A rig that lost its token file cannot re-enroll itself this way —
    it needs a human to issue a new token."""


BIG_PHOTO_MAX = 8 * 1024 * 1024
_JPEG_MAGIC = b"\xff\xd8\xff"
_PHOTO_REDIRECTS = frozenset({301, 302, 303, 307, 308})


def _inet_aton_ipv4(host: str):
    """The IPv4 address inet_aton would read from `host`, or None. No DNS."""
    import ipaddress
    import socket

    try:
        packed = socket.inet_aton(host)
    except OSError:
        return None
    return ipaddress.IPv4Address(packed)


_CGNAT = None


def _cgnat():
    global _CGNAT
    if _CGNAT is None:
        import ipaddress
        _CGNAT = ipaddress.ip_network("100.64.0.0/10")
    return _CGNAT


def _address_blocked(text: str) -> bool:
    """True when `text` is not a public unicast address this fetch may contact."""
    import ipaddress

    raw = (text or "").split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return True
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_unspecified
            or ip.is_multicast or ip.is_reserved):
        return True
    if ip.version == 4 and ip in _cgnat():
        return True
    if ip.version == 6 and (ip.is_site_local or ip in ipaddress.ip_network("fc00::/7")):
        return True
    return False


def _normalise_photo_host(host: str) -> str | None:
    """The hostname the HTTP client will connect to, or None when it does not normalise cleanly.

    IDNA / UTS-46 first, then lowercase, and one trailing dot stripped. A host that does
    not normalise to ASCII is refused."""
    if not host:
        return None
    try:
        import idna
        encoded = idna.encode(host, uts46=True).decode("ascii").lower()
    except Exception:
        return None
    if encoded.endswith("."):
        encoded = encoded[:-1]
    if not encoded or not encoded.isascii():
        return None
    # UTS-46 drops format and control characters. A dropped character must not
    # turn a bad name into a public one.
    import unicodedata
    if any(unicodedata.category(ch) in ("Cf", "Cc", "Cs", "Cn") for ch in host):
        return None
    return encoded


def _resolve_photo_host(host: str) -> list[str]:
    import socket

    found: list[str] = []
    for info in socket.getaddrinfo(host, None):
        addr = str(info[4][0])
        if addr not in found:
            found.append(addr)
    return found


def _photo_redirect_target(location: str, resolve=None) -> str | None:
    """The one hop a 180 photo may follow, or None. Absolute https, no userinfo. The host is
    normalised the way the HTTP client will see it before any local-name or address check.
    Every DNS answer must be a public address. A name that does not resolve is refused."""
    from urllib.parse import urlsplit
    from trainer.json_body import host_allowed
    import ipaddress

    raw = (location or "").strip()
    if not raw:
        return None
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return None
    host = parts.hostname
    try:
        literal = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        literal = None
    if literal is not None:
        if _address_blocked(str(literal)):
            return None
        check_host = str(literal)
    else:
        check_host = _normalise_photo_host(host)
        if check_host is None:
            return None
        parsed = _inet_aton_ipv4(check_host)
        if parsed is not None and _address_blocked(str(parsed)):
            return None
        header = check_host
        if parts.port is not None:
            header = "%s:%d" % (header, parts.port)
        if host_allowed(header, extra_hosts=()):
            return None
    lookup = resolve if resolve is not None else _resolve_photo_host
    try:
        answers = list(lookup(check_host) or [])
    except Exception:
        return None
    if not answers:
        return None
    for answer in answers:
        if _address_blocked(str(answer)):
            return None
    return raw


def _explain(e: Exception) -> str:
    """httpx's message is "Client error '403 Forbidden' for url ..." — useless. Central actually
    replies with the answer ("this token may only write for rig 'rig-5e5e5e5e5e5e'"). Keep it."""
    r = getattr(e, "response", None)
    if r is None:
        return str(e)
    try:
        d = r.json().get("detail")
    except Exception:
        d = (r.text or "").strip()[:200]
    return "HTTP %s: %s" % (r.status_code, d or "(no detail)")


def _is_rejection(e: Exception) -> bool:
    """401/403 = central will refuse this rig FOREVER until a human intervenes. Not a blip."""
    r = getattr(e, "response", None)
    return r is not None and r.status_code in (401, 403)


def _http_status(err: BaseException) -> int | None:
    status = getattr(getattr(err, "response", None), "status_code", None)
    if type(status) is int and not isinstance(status, bool):
        return status
    return None


def _http_reason(err: BaseException) -> str:
    """Central's ``reason``. FastAPI nests it under ``detail``; a bare body is accepted too."""
    response = getattr(err, "response", None)
    if response is None:
        return ""
    try:
        body = response.json() or {}
    except Exception:  # noqa: BLE001 — no body, or not JSON
        return ""
    if type(body) is not dict:
        return ""
    detail = body.get("detail")
    if type(detail) is dict:
        nested = detail.get("reason")
        if type(nested) is str:
            return nested
    reason = body.get("reason")
    return reason if type(reason) is str else ""


def _pipeline_backoff(e: Exception) -> float | None:
    """Seconds to wait after HTTP 503, or None if this failure is not a stuck throw pipeline.

    Central ACKs a throw once the bytes are spooled, and answers 503 when that pipeline has
    stopped completing stores. The bytes of this attempt were not accepted. Retrying the next
    queued throw immediately would upload it into the same refusal."""
    r = getattr(e, "response", None)
    if r is None or getattr(r, "status_code", None) != 503:
        return None
    raw = None
    headers = getattr(r, "headers", None)
    if headers is not None:
        try:
            raw = headers.get("retry-after")
        except Exception:
            raw = None
    try:
        delay = float(raw) if raw is not None else 30.0
    except (TypeError, ValueError):
        delay = 30.0
    return max(1.0, min(120.0, delay))


# Removed-dart reasons an older central would read as phantoms (its is_phantom ignores the reason):
# sent only to a central whose /v1/caps lists them.
NEW_REMOVED_REASONS = frozenset({"undone", "cleared", "superseded", "refused"})


def _whole(n) -> bool:
    return type(n) is int and n >= 0


def match_average_of(body, player_key: str) -> dict | None:
    """The asked player's row, ranked first, else provisional. Anything else is None."""
    if type(body) is not dict or type(player_key) is not str or player_key == "":
        return None
    min_legs = body.get("min_legs")
    ranked = body.get("ranked")
    provisional = body.get("provisional")
    if not _whole(min_legs) or min_legs < 1:
        return None
    if type(ranked) is not list or type(provisional) is not list:
        return None
    for is_ranked, rows in ((True, ranked), (False, provisional)):
        for row in rows:
            if type(row) is not dict or row.get("player_key") != player_key:
                continue
            avg = row.get("avg_x100")
            legs = row.get("legs")
            if not _whole(avg) or not _whole(legs) or legs < 1:
                return None
            return {"avg_x100": avg, "legs": legs, "min_legs": min_legs, "ranked": is_ranked}
    return None


class CentralClient:
    """Real HTTP client to the dataset service (extended with /v1/highscores,
    /v1/leaderboard, /v1/throws)."""

    def __init__(self, base_url: str, token: str, timeout: float = 10.0,
                 caps_path: str | None = None):
        self.base = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.transport = None               # tests pass an httpx transport; production uses the default
        self.photo_resolver = None          # tests pass a resolver; production uses DNS
        self.last_big_photo_reason = None   # short reason when the last photo fetch returned nothing
        self._caps: dict | None = None      # GET /v1/caps, once it answered
        self._caps_asked = float("-inf")    # when it was last asked for (monotonic), answered or not
        self._caps_absent = False           # the last first read was 404 / 405
        self._caps_answered = False         # the last ask got an answer
        self._caps_path = caps_path         # last answer on disk, for known_capability only
        self._caps_kept: dict | None = None
        self._caps_kept_read = False

    CAPS_FILE_MAX = 64 * 1024

    CAPS_FIRST_S = 60.0                     # none held yet: the outbox asks this often
    CAPS_REASK_S = 600.0                    # an older central may be updated while we run
    CAPS_REFRESH_S = 3600.0                 # the outbox re-reads a document this old: it says what this board may promise

    def caps_document(self) -> dict | None:
        """The held ``/v1/caps`` body. Fetches only when none is held.

        A held document is returned as it is, however old: the askers run on threads
        that must not wait, and the outbox is what re-reads. None means the ask
        failed and nothing is held. A 404 / 405 with nothing held is an empty
        document, so every asker reads a no.
        """
        if self._caps is not None:
            return self._caps
        return self._read_caps(keep=False)

    def refresh_caps(self) -> bool:
        """Re-read ``/v1/caps``. True when central answered. A failed re-read keeps the
        document already held."""
        return self._read_caps(keep=True) is not None and self._caps_answered

    def caps_due(self, *, outage: bool = False) -> bool:
        """Is it time for the outbox to read ``/v1/caps``?

        None held, or central was away since: at once, then every minute while nothing
        answers. A central without the route: after ten minutes. A held document: after
        an hour.
        """
        if self._caps is None or outage:
            wait = self.CAPS_FIRST_S
        elif self._caps_absent:
            wait = self.CAPS_REASK_S
        else:
            wait = self.CAPS_REFRESH_S
        return time.monotonic() - self._caps_asked >= wait

    def _read_caps(self, *, keep: bool) -> dict | None:
        import httpx
        held = self._caps
        self._caps_answered = False
        self._caps_asked = time.monotonic()
        try:
            r = httpx.get("%s/v1/caps" % self.base, headers=self._headers(), timeout=self.timeout)
            if r.status_code in (404, 405):
                self._caps_answered = True
                if keep and held is not None:
                    return held
                self._caps = {}
                self._caps_absent = True
                self._store_caps(self._caps)
                return self._caps
            r.raise_for_status()
            raw = r.json()
            body = raw if type(raw) is dict else {}
            self._caps = body
            self._caps_absent = False
            self._caps_answered = True
            if type(raw) is dict:
                self._store_caps(self._caps)
            return self._caps
        except Exception:  # noqa: BLE001 — offline or a 5xx
            if keep and held is not None:
                return held
            return None

    def takes_jpeg3(self) -> bool:
        """Does this central store a camera's original JPEGs? A held document is read
        as it is. "No such route" (an older central) is a no, a failure to ask is
        not remembered — and either way the answer is the safe one: send the picture."""
        caps = self.caps_document()
        if caps is None:
            return False
        return "jpeg3" in (caps.get("frames") or [])

    def takes_removed(self) -> bool | None:
        """Does this central have POST /v1/removed-darts (its /v1/caps lists "removed_dart" under
        "records")? None = could not ask. A held document is read as it is."""
        caps = self.caps_document()
        if caps is None:
            return None
        return "removed_dart" in (caps.get("records") or [])

    def takes_removed_reason(self, reason) -> bool | None:
        """May a removed dart with this `reason` go to this central? The three reasons it was built
        with need only the endpoint (takes_removed). A later reason needs a central that lists it
        under "removed_reasons" in /v1/caps: one that does not would count it as a phantom.
        None = could not ask. A held document is read as it is."""
        if reason not in NEW_REMOVED_REASONS:
            return self.takes_removed()
        caps = self.caps_document()
        if caps is None:
            return None
        return reason in (caps.get("removed_reasons") or [])

    def has_capability(self, name: str) -> bool | None:
        """Does ``/v1/caps`` list ``name`` under ``capabilities``?

        A held document is read as it is. A document that lacks the name, or a 404 /
        405, is False. A failure to ask is None and is not remembered: the job stays
        queued and the next flush asks again.
        """
        caps = self.caps_document()
        if caps is None:
            return None
        return name in (caps.get("capabilities") or [])

    def known_capability(self, name: str) -> bool | None:
        """``has_capability`` from the held document only. Never waits for the network,
        so the game may ask it. None when nothing is held yet. A stored answer from
        the last start may answer while this process holds none of its own."""
        caps = self._caps
        if caps is None:
            caps = self._kept_caps()
        if caps is None:
            return None
        return name in (caps.get("capabilities") or [])

    def _kept_caps(self) -> dict | None:
        """The last stored ``/v1/caps`` body, or None. Read once. Only ``known_capability`` uses it."""
        if self._caps_kept_read:
            return self._caps_kept
        self._caps_kept_read = True
        path = self._caps_path
        if not path:
            return None
        try:
            info = os.lstat(path)
            if not stat.S_ISREG(info.st_mode) or info.st_size > self.CAPS_FILE_MAX:
                return None
            held = json.loads(Path(path).read_text())
        except Exception:  # noqa: BLE001 — a damaged file is as if nothing were stored
            return None
        if type(held) is not dict or held.get("base") != self.base:
            return None
        doc = held.get("document")
        if type(doc) is not dict:
            return None
        self._caps_kept = doc
        return doc

    def _store_caps(self, document: dict) -> None:
        """Keep the answer central just gave. A write that fails is not an error."""
        path = self._caps_path
        if not path or type(document) is not dict:
            return
        try:
            text = json.dumps({"base": self.base, "document": document},
                              separators=(",", ":"), sort_keys=True)
            dest = Path(path)
            try:
                if dest.is_file() and not dest.is_symlink() and dest.read_text() == text:
                    os.chmod(dest, 0o600)
                    return
            except Exception:  # noqa: BLE001
                pass
            write_atomic(dest, text)
            os.chmod(dest, 0o600)
        except Exception:  # noqa: BLE001 — keeping the answer must not fail the ask
            return

    def _headers(self) -> dict:
        return {"Authorization": "Bearer %s" % self.token}

    def enroll(self, rig_id: str, label: str = "") -> dict:
        """POST {rig_id, label} to /v1/rigs/enroll. The call is open: no auth.
        A 200 response carries the token once ({"rig_id", "token", "trusted", "note"}).
        A 409 raises AlreadyEnrolled and does not mint a second token for that rig_id."""
        import httpx
        r = httpx.post("%s/v1/rigs/enroll" % self.base, json={"rig_id": rig_id, "label": label},
                       timeout=self.timeout)
        if r.status_code == 409:
            raise AlreadyEnrolled(rig_id)
        r.raise_for_status()
        return r.json()

    def post_highscore(self, payload: dict) -> dict:
        """POST a completed-game highscore to the central dataset service."""
        import httpx
        r = httpx.post("%s/v1/highscores" % self.base, json=payload,
                       headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def post_elo(self, payload: dict) -> dict:
        """POST a head-to-head match result (winner/loser) for central Elo rating."""
        import httpx
        r = httpx.post("%s/v1/elo" % self.base, json=payload,
                       headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def post_rig_key(self, payload: dict) -> dict:
        """POST ``/v1/rigs/key``. The body is the kind-27235 proof and, on a replacement, the 1716."""
        import httpx
        r = httpx.post("%s/v1/rigs/key" % self.base, json=payload,
                       headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def post_result(self, payload: dict) -> dict:
        """POST ``/v1/results``. The body carries ``result_event`` and, when stored, ``result_scope``."""
        import httpx
        r = httpx.post("%s/v1/results" % self.base, json=payload,
                       headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def post_delegation_end(self, payload: dict) -> dict:
        """POST ``/v1/rigs/delegation-end``. The body is exactly ``{"end": <1703>}``."""
        import httpx
        r = httpx.post("%s/v1/rigs/delegation-end" % self.base, json=payload,
                       headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def get_identity_challenge(self) -> str:
        import httpx
        r = httpx.get("%s/v1/identity/challenge" % self.base, headers=self._headers(),
                      timeout=self.timeout)
        r.raise_for_status()
        return r.json()["challenge"]

    def post_identity_claim(self, payload: dict) -> dict:
        import httpx
        r = httpx.post("%s/v1/identity/claim" % self.base, json=payload,
                       headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def post_identity_prove(self, payload: dict) -> dict:
        import httpx
        r = httpx.post("%s/v1/identity/prove" % self.base, json=payload,
                       headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def post_identity_unprove(self, payload: dict) -> dict:
        import httpx
        r = httpx.post("%s/v1/identity/unprove" % self.base, json=payload,
                       headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def post_identity_restore(self, payload: dict) -> dict:
        import httpx
        r = httpx.post("%s/v1/identity/restore" % self.base, json=payload,
                       headers=self._headers(), timeout=self.timeout * 4)   # big JSON
        r.raise_for_status()
        return r.json()

    def submit_throw(self, meta: dict, throw_dir: str) -> dict:
        """Upload one throw's metadata + per-camera images as a multipart capture."""
        import httpx
        # Only a folder that holds a burst needs the question at all (a picture rig never asks).
        jpeg3 = _has_burst(throw_dir) and self.takes_jpeg3()
        files, meta = build_throw_upload(meta, throw_dir, jpeg3)
        # A throw is ~6 MB of frames; the flat 10 s timeout that suits JSON cannot upload it
        # over anything but a fast link, and a request that can NEVER succeed queues forever
        # (a 5.9 MB job on a 49 kB/s uplink with a 10 s timeout stalled 37 jobs).
        # Scale with payload size, assuming a deliberately pessimistic floor, and cap it so a
        # dead link still fails in bounded time rather than pinning the worker.
        nbytes = sum(len(f[1][1]) for f in files) if files else 0
        timeout = max(self.timeout, min(300.0, self.timeout + nbytes / _SLOW_LINK_BPS))
        r = httpx.post("%s/v1/throws" % self.base, data={"metadata": json.dumps(meta)},
                       files=files, headers=self._headers(), timeout=timeout)
        r.raise_for_status()
        return r.json()

    def submit_removed(self, meta: dict, throw_dir: str) -> dict:
        """Upload one removed held dart (a 👻 phantom) to its OWN endpoint.
        Same multipart frame forms as a throw; the folder may hold no camera at all (an auto bounce
        or a typed-in dart has no frames), and central takes that."""
        import httpx
        jpeg3 = _has_burst(throw_dir) and self.takes_jpeg3()
        files, meta = build_throw_upload(meta, throw_dir, jpeg3)
        nbytes = sum(len(f[1][1]) for f in files) if files else 0
        timeout = max(self.timeout, min(300.0, self.timeout + nbytes / _SLOW_LINK_BPS))
        r = httpx.post("%s/v1/removed-darts" % self.base, data={"metadata": json.dumps(meta)},
                       files=files or None, headers=self._headers(), timeout=timeout)
        r.raise_for_status()
        return r.json()

    def post_calibration(self, payload: dict) -> dict:
        """POST calibration snapshot (for flush of queued "calibration" jobs)."""
        import httpx
        r = httpx.post("%s/v1/calibrations" % self.base, json=payload,
                       headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def post_health(self, payload: dict) -> dict:
        """POST a rig heartbeat (version/model/calibration/fps/disk/camera geometry)."""
        import httpx
        r = httpx.post("%s/v1/rig-health" % self.base, json=payload,
                       headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def post_events(self, payload: dict) -> dict:
        """POST a batch of decision-log lines (hold/ignore/takeout/error)."""
        import httpx
        r = httpx.post("%s/v1/rig-events" % self.base, json=payload,
                       headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def post_feedback(self, payload: dict) -> dict:
        """POST user feedback + the screen they were looking at (multipart)."""
        import httpx
        # the outbox persists jobs as JSON on disk, so the image travels base64 (raw bytes would
        # not serialize) and is decoded only here, at the wire.
        import base64
        b64 = payload.get("screenshot_b64")
        shot = base64.b64decode(b64) if b64 else None
        files = {"screenshot": ("screen.png", shot, "image/png")} if shot else {}
        a64 = payload.get("audio_b64")
        if a64:   # central reads the container from the bytes; the name and type are not trusted
            files["audio"] = ("voice", base64.b64decode(a64), "application/octet-stream")
        context = dict(payload.get("context") or {})
        if payload.get("ref"):
            context["feedback_ref"] = payload["ref"]     # the reference the board showed the player
        data = {"rig_id": payload.get("rig_id", ""), "text": payload.get("text", ""),
                "player": payload.get("player", ""), "context": json.dumps(context)}
        r = httpx.post("%s/v1/feedback" % self.base, data=data, files=files or None,
                       headers=self._headers(), timeout=max(self.timeout, 30.0))
        r.raise_for_status()
        return r.json()

    def post_feedback_note(self, central_id: int, note: str) -> dict:
        """The words a player added later on a PC to a report this board already delivered."""
        import httpx
        r = httpx.post("%s/v1/feedback/%d/note" % (self.base, int(central_id)), json={"note": note},
                       headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def list_models(self) -> list:
        """The model registry: every published version with its metrics, provenance and field
        results. RIG_READ on central, so a rig token reaches it — the settings pane renders this
        list so a candidate can be pinned from the board instead of side-loaded over ssh."""
        import httpx
        r = httpx.get("%s/v1/models" % self.base, headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json().get("models", [])

    def get_leaderboard(self, mode: str, limit: int = 20, tag: str | list[str] | None = None,
                        scope: str | None = None, since: float | None = None) -> list:
        """Fetch the cross-rig top entries for a game mode (optional board:/group: tag scope). `scope` tells central
        which board this is: only "global" applies the anti-cheat gates.
        A list of tags goes as a repeated `tag`, which central ANDs (scope tag first, variant last).
        `since` (epoch seconds) is the time window of the 180s count; central ignores it for every other mode."""
        import httpx
        params = {"mode": mode, "limit": limit}
        if since:
            params["since"] = since
        if tag:
            params["tag"] = tag
        if scope:
            params["scope"] = scope
        r = httpx.get("%s/v1/leaderboard" % self.base, params=params,
                      headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def get_big_visits(self, *, scope: str, tag: str | None = None, since: float | None = None,
                       player: str | None = None, player_key: str | None = None, limit: int = 50) -> list:
        """One player's 180s in a 180s-board scope, newest first (180s photos)."""
        import httpx
        params = {"scope": scope, "limit": limit}
        for k, v in (("tag", tag), ("since", since), ("player", player), ("player_key", player_key)):
            if v:
                params[k] = v
        r = httpx.get("%s/v1/leaderboard/x01_180/visits" % self.base, params=params,
                      headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def get_big_photo(self, capture_id: str, camera: str) -> bytes | None:
        """The picture after a 180's third dart, or None (central answers only for the last dart of a 180).

        Central may answer with one redirect. That hop is followed only when Location is an
        absolute https URL with no userinfo, the host normalises the way the HTTP client will
        see it, and every DNS answer is a public address. The second request carries no
        Authorization and follows no further redirect. A body larger than 8 MiB, or one that
        is not a JPEG, is no photo."""
        self.last_big_photo_reason = None
        url = "%s/v1/leaderboard/x01_180/photo/%s/%s" % (self.base, capture_id, camera)
        try:
            status, location, body = self._photo_get(url, self._headers())
        except Exception:
            self.last_big_photo_reason = "fetch"
            return None
        if status in _PHOTO_REDIRECTS:
            target = _photo_redirect_target(location or "", resolve=self.photo_resolver)
            if target is None:
                self.last_big_photo_reason = "redirect"
                return None
            try:
                status, location, body = self._photo_get(target, {})
            except Exception:
                self.last_big_photo_reason = "fetch"
                return None
            if status in _PHOTO_REDIRECTS:
                self.last_big_photo_reason = "redirect"
                return None
        elif status == 404:
            return None
        if status != 200:
            self.last_big_photo_reason = "status"
            return None
        if body is False:
            self.last_big_photo_reason = "too_big"
            return None
        if not isinstance(body, (bytes, bytearray)) or not bytes(body).startswith(_JPEG_MAGIC):
            self.last_big_photo_reason = "not_jpeg"
            return None
        return bytes(body)

    def _photo_get(self, url: str, headers: dict):
        """One GET, no redirect follow. Returns (status, location, body). body is False when the
        stream passed the cap, else the bytes on 200, else None."""
        import httpx
        if self.transport is not None:
            client_cm = httpx.Client(timeout=self.timeout, follow_redirects=False, transport=self.transport)
        else:
            client_cm = httpx.Client(timeout=self.timeout, follow_redirects=False)
        with client_cm as client:
            with client.stream("GET", url, headers=headers) as r:
                location = r.headers.get("location")
                if r.status_code != 200:
                    return r.status_code, location, None
                buf = bytearray()
                for chunk in r.iter_bytes():
                    buf.extend(chunk)
                    if len(buf) > BIG_PHOTO_MAX:
                        return r.status_code, location, False
                return r.status_code, location, bytes(buf)

    def get_profile(self, player: str, player_key: str | None = None) -> dict:
        """Fetch a player's gamification profile (XP/level, streak, badges)."""
        import httpx
        params = {"player": player}
        if player_key is not None:
            params["player_key"] = player_key
        r = httpx.get("%s/v1/profile" % self.base, params=params,
                      headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def get_match_average(self, player_key: str) -> dict:
        """Fetch one player's match 3-dart average. Same reach as ``/v1/profile``."""
        import httpx
        r = httpx.get("%s/v1/match-3da" % self.base,
                      params={"algo": "ppr30", "player_key": player_key},
                      headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def get_elo(self, limit: int = 20) -> list:
        """Fetch the central head-to-head Elo rankings."""
        import httpx
        r = httpx.get("%s/v1/elo" % self.base, params={"limit": limit},
                      headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def get_elo_match(self, run_id: str) -> dict:
        """Did this ranked match count yet? (central GET /v1/elo/match/{run_id})."""
        import httpx
        from urllib.parse import quote
        r = httpx.get("%s/v1/elo/match/%s" % (self.base, quote(run_id, safe="")),
                      headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def read_orientation(self, images: dict) -> dict:
        """Calibration orientation autodetect: POST annotated per-cam board images
        ({cam: jpeg_bytes}) to the central VLM, return {cam: {slot: number}}."""
        import httpx
        files = [("files", ("%s.jpg" % cam, jpg, "image/jpeg")) for cam, jpg in images.items()]
        r = httpx.post("%s/v1/orientation" % self.base, files=files,
                       headers=self._headers(), timeout=90.0)
        r.raise_for_status()
        return r.json().get("cams", {})


# How many consecutive job failures before a flush concludes central is unreachable and
# stops for this cycle. Low enough not to hammer a dead server, high enough that one
# poison job (an oversized throw, a corrupt payload) cannot wall off the queue behind it.
_GIVE_UP_AFTER = 3
# After central refuses this rig (401/403) the queue is retried at these growing intervals, not
# every 5 s: a refusal needs a human, and a refused board once sent 2,484 calibration uploads
# in 3 hours (observed in field testing). Nothing is dropped; a success resets it.
_REFUSED_BACKOFF_S = (60.0, 120.0, 240.0, 480.0, 900.0)
class _CentralLacksRoute(Exception):
    """Central answered 404/405 for an endpoint newer than itself: keep the job for later."""


_DROP_STATUSES = (400, 404, 405, 410, 422)   # central will NEVER accept this payload: drop, do not retry

# Pessimistic uplink assumption for sizing a throw upload's timeout: 50 kB/s is what the dev
# rig actually measured (a Pi whose TX had degraded). Sizing for the bad case
# costs nothing on a fast link — the request finishes long before the timeout.
_SLOW_LINK_BPS = 50_000.0


ORPHAN_AFTER_S = 600.0     # a throw job whose frames are gone, or never finished saving, this long after queueing can never send


def _free_update_folder(td) -> None:
    """An update owns no pictures. Drop a folder that only held the label for the send."""
    d = Path(td)
    if not d.is_dir():
        return
    from trainer.photo_pref import pictures_left
    if pictures_left(d):
        return
    shutil.rmtree(d, ignore_errors=True)


def _row_of(job: dict) -> dict | None:
    """The part of a waiting score or dart that names its players; None for any other job."""
    body = job.get("payload") or {}
    if job.get("kind") == "highscore":
        return body
    meta = body.get("meta") if job.get("kind") == "throw" else None
    return meta if isinstance(meta, dict) else None


def _queued_ts(job: dict) -> float:
    """When this job was queued. A job that was postponed carries a later time: nobody knows, so never."""
    if "defer_until" in (job.get("payload") or {}):
        return float("-inf")
    try:
        return int(str(job.get("id")).split("-")[0]) / 1000.0
    except ValueError:
        return float("-inf")


def _with_row(job: dict, row: dict) -> dict:
    if job.get("kind") == "highscore":
        return {**job, "payload": row}
    return {**job, "payload": {**(job.get("payload") or {}), "meta": row}}


def _off_global(job: dict) -> dict:
    """A waiting score or dart with the mark that keeps it off the Global board."""
    from trainer.m13_send import with_noglobal
    row = _row_of(job)
    if row is None:
        return job
    if job.get("kind") == "highscore":
        return _with_row(job, with_noglobal(row))
    return _with_row(job, {**row, "context": {**(row.get("context") or {}), "noglobal": True}})


def _about(name: str, npub: str | None, old_names: Iterable[str] = ()) -> Callable[..., bool]:
    """Is one of these values this player, by Player ID, by name or by a name they had before?"""
    from trainer.identity import normalize_player
    names = {name, *old_names}
    return lambda *values: any(isinstance(v, str) and v and (normalize_player(v) in names or v == npub)
                               for v in values)


# Whose job it is, by kind: the fields with a name or a Player ID.
_WHOSE = {
    "highscore": ("player", "player_id", "player_npub"),
    "throw": ("player_id", "player_npub"),
    "elo": ("winner", "loser", "winner_npub", "loser_npub"),
    "identity_claim": ("player",),
    "identity_unprove": ("npub",),
}


def _is_reference(meta: dict, td) -> bool:
    """The empty-board reference of a round: it has NO label.json by design.

    Ask the METADATA, which cannot be renamed (dart_index 0 IS the reference); the directory name
    is only a fallback — _spill_to_disk flattens it to "session-...-r0045-ref"."""
    return (meta.get("dart_index") == 0
            or str(meta.get("capture_id") or "").endswith(("-ref", "reference"))
            or str(td).rstrip("/").endswith(("reference", "-ref")))


def _is_saved(job: dict) -> bool:
    """True when a throw job's frames are complete: a reference or a post-commit update (both carry no
    label.json), or a throw whose label.json exists. save_throw writes label.json LAST, after every
    camera frame, so its presence is the one "fully saved" signal."""
    payload = job.get("payload") or {}
    meta = payload.get("meta") or {}
    td = payload.get("throw_dir", "")
    return bool(meta.get("update")) or _is_reference(meta, td) or (Path(td) / "label.json").exists()

# Keep at least this fraction of the ramdisk free: below it, queued throws' frames move to the SD
# card, oldest first, before the next upload. Frames used to leave the ramdisk only once uploaded
# (or after upload failures), so a long backlog filled /dev/shm and the next game could not save
# its empty-board reference (a board then failed to start with "could not start (camera?)" and 500 queued throws).
RAMDISK_MIN_FREE = env_num("DT_RAMDISK_MIN_FREE", 0.35)


class Submitter:
    """Local-first, NON-BLOCKING, offline-tolerant. Every submit just enqueues to the on-disk
    Outbox (instant) and a background worker uploads — so the game loop (takeout, throw) never
    waits on the network. Leaderboard falls back to the last cached value when offline."""
    configured = True                       # a central exists (reachable or not); see NullCentral

    unconnected: str = ""                   # NullCentral's field: a Submitter is connected or says why

    def __init__(self, client, outbox, auto_flush: bool = True, locked: str = "",
                 rig_id: str | None = None):
        # Latched when central hard-rejects this rig (401/403). Surfaced in /status so the UI can
        # tell the player their throws are going nowhere, instead of the rig cheerfully binning them.
        self.rejected: str = locked
        # `locked` = this board has no key central will accept (its rig id is enrolled elsewhere,
        # and this card never had the token). Everything is QUEUED, nothing is sent: the queue
        # uploads after the key is restored and the trainer restarts. It replaces NullCentral for
        # that case, which threw every throw and every report away.
        self.locked: str = locked
        # The id this board uploads as. A queued job stamped with ANOTHER id (queued before a key
        # import or a DT_RIG_ID change renamed the board) is refused by central for ever ("this
        # token may only write for rig X") and, at the head of the queue, walls off everything
        # behind it. Such a job is set aside, never re-stamped: which board
        # threw it is a fact about the data, not something to rewrite.
        self.rig_id = rig_id
        self._refusals = 0                  # consecutive refused flushes -> _REFUSED_BACKOFF_S
        self._retry_at = 0.0
        self._pipeline_retry_at = 0.0       # HTTP 503: the throw pipeline asked us to wait
        self.client = client
        self.outbox = outbox
        # Base runs that queued a highscore or an elo job. A signed run that is not here,
        # and has no such job still pending, is the one `run_result` is for.
        self.board_runs: set[str] = set()
        # Pass ids whose 1703 was already queued when a result for them was sent.
        self._ends_seen: set[str] = set()
        self._lb_cache: dict = {}
        self._wake = threading.Event()
        self._stats = None
        self._elog = None
        self._caps_outage = False
        self._feedback_history = None
        if auto_flush:                      # background uploader (daemon; drains on wake or every 5s)
            threading.Thread(target=self._worker, daemon=True).start()

    def attach_stats(self, store) -> None:
        """Optional wiring: lets the elo flush write central's rating
        response into the match run's summary. create_app calls this when supported."""
        self._stats = store

    def attach_elog(self, elog) -> None:
        """The decision log. An upload refused for want of a yes, and a scope central never stores, are named there."""
        self._elog = elog

    def attach_feedback_history(self, history) -> None:
        """The board's recent reports (trainer.feedback_history). With it, a report's words are read
        at send time, so a note typed on a PC while the report waits in the queue goes with it, and
        a note added after delivery follows as a `feedback_note` job."""
        self._feedback_history = history

    def _worker(self):
        lower_thread_priority()                 # never steal CPU from detection
        while True:
            self._wake.wait(timeout=5.0)
            self._wake.clear()
            try:
                self.tick()
            except Exception as e:
                # NEVER silent. This bare `except: pass` is why a 37-job stall ran for
                # 17 minutes with not one line in the journal. The uploader
                # is the only path data takes off this rig; if it is broken we say so.
                print("[central] flush crashed (%s: %s) — outbox depth %d"
                      % (type(e).__name__, str(e)[:160], self.outbox.count()), flush=True)

    def tick(self, now: float | None = None) -> int:
        """One worker pass: flush, unless this rig is locked or central refused it recently. While
        waiting, queued frames still move off the ramdisk so a power cut cannot take them."""
        now = time.time() if now is None else now
        if (self.locked or (self.rejected and now < self._retry_at)
                or now < self._pipeline_retry_at):
            self.relieve_ramdisk()
            self._spill_all_pending()
            return 0
        sent = self.flush()
        if self.rejected:
            step = _REFUSED_BACKOFF_S[min(self._refusals, len(_REFUSED_BACKOFF_S) - 1)]
            self._refusals += 1
            self._retry_at = now + step
            print("[central] refused — next upload attempt in %ds (%d queued, kept)"
                  % (step, self.outbox.count()), flush=True)
        else:
            self._refusals, self._retry_at = 0, 0.0
        return sent

    # name -> the npub of a player whose key file is on this board, "" for everyone else (a guest,
    # household or local player: central then never files them under an ID), None = unknown
    # (no identity support here: central falls back to its name binding). Set by the context.
    identity_of = None

    # Who said yes to sending (trainer.send_consent.attach). Every caller asks before it queues; these
    # are the last check, so a caller that forgets sends nothing. Unset: a sender without a board.
    may_send: Callable[[object], bool] | None = None        # by player name
    without_names: Callable[[dict], dict] | None = None     # a dart, its line-up as it may be sent
    shares_key: Callable[[str], bool] | None = None         # by npub: this Player ID said yes
    refused_key: Callable[[str], bool] | None = None        # by npub: this Player ID said no
    on_global: Callable[[object], bool] | None = None       # by player name: yes to the Global board
    had_said_yes: Callable[[object, float], bool] | None = None   # by name: yes now, and already at that time
    said_no: Callable[..., bool] | None = None              # by name, old name or npub: a no to sending
    said_no_global: Callable[[object], bool] | None = None  # the same for the Global board
    clean_report: Callable[[dict], dict] | None = None      # a report as it may be sent now

    def _kept_here(self, kind: str, *names) -> bool:
        if self.may_send is None or all(self.may_send(n) for n in names):
            return False
        if callable(self._elog):
            self._elog("upload_kept_here", kind=kind)
        return True

    def _queue(self, kind: str, payload: dict, **kw) -> None:
        """Queue a job about a player who said yes, and let it say to which server (see _old_job)."""
        self.outbox.enqueue(kind, payload, asked=self.asked_for(), **kw)

    def asked_for(self) -> str:
        """The server the players of a job queued now were asked about. "" on a sender without a board."""
        from trainer.send_consent import host_of
        if self.may_send is None:
            return ""
        return host_of(getattr(self.client, "base", None)) or "this server"

    def _set_aside(self, path, job: dict, reason: str) -> None:
        """Keep a job on this board for good. A match that will not be sent says so on its result."""
        self._aside(path, reason)
        if job.get("kind") == "elo":
            self._close_elo(job.get("payload") or {})

    def _rename_waiting(self, job: dict, path, stays_away: Callable[[str], bool]) -> dict | None:
        """A waiting score or dart whose other players may not be named calls them by their seat.
        None when the job is not waiting any more."""
        from trainer.send_consent import rename_seats, seats_of
        row = _row_of(job)
        seats = seats_of(row, stays_away) if row is not None else {}
        if row is None or not seats:
            return job

        def rename(now: dict) -> dict:
            row = _row_of(now)
            return now if row is None else _with_row(now, rename_seats(row, seats))
        return self.outbox.change(path, rename)

    def _whose(self, job: dict) -> list:
        """The names and Player IDs of the players this job is about. The others in a row's line-up
        are not among them: they lose their name there, and the row still goes."""
        kind, body = job.get("kind"), job.get("payload") or {}
        if kind == "identity_prove":
            from trainer.identity import load_file
            ident = load_file(str(Path(self.outbox.dir).parent / "identities" / str(body.get("file"))))
            return [ident.npub] if ident is not None else []
        if kind == "elo_status":
            kind, body = "elo", body.get("payload") or {}
        row = _row_of(job) or body
        return [row.get(k) for k in _WHOSE.get(str(kind), ())]

    def waiting_names(self) -> list[tuple[str, str | None]]:
        """The players whose scores, darts, matches or signed results wait: name and, where somebody
        elsewhere may be named too, the Player ID ("" when the job holds none). Read again only when a
        job came or went: the players list asks each time it is drawn."""
        try:
            now = self.outbox.dir.stat().st_mtime_ns
        except OSError:
            return []
        if self._waiting_seen[0] != now:
            names: dict[tuple[str, str | None], None] = {}
            for path in self.outbox.pending():
                try:
                    job = self.outbox.load(path)
                except (OSError, ValueError):
                    continue
                kind, body = job.get("kind"), job["payload"]
                if kind == "elo":
                    names.update(((body.get(side), str(body.get(side + "_npub") or "")), None)
                                 for side in ("winner", "loser") if isinstance(body.get(side), str))
                elif kind == "run_result":
                    names.update((seat, None) for seat in self._signed_seats(body.get("gid")))
                elif kind in ("highscore", "throw"):
                    names.update(((w, None), None) for w in self._whose(job)
                                 if isinstance(w, str) and w and not w.startswith("npub1"))
            self._waiting_seen = (now, list(names))
        return self._waiting_seen[1]

    _waiting_seen: tuple[int, list[tuple[str, str | None]]] = (0, [])

    def _signed_seats(self, gid: object) -> list[tuple[str, str | None]]:
        """The players a signed result names: name and Player ID."""
        from trainer.identity import bech32_encode
        from trainer.m13_send import content_body, version_for
        event = version_for(self._stats, gid)
        content = content_body(event.get("content")) if event is not None else None
        seats = content.get("pl") if content is not None else None
        out: list[tuple[str, str | None]] = []
        for seat in seats if isinstance(seats, list) else []:
            name, pk = (seat.get("name"), seat.get("pk")) if isinstance(seat, dict) else (None, None)
            if isinstance(name, str) and name and isinstance(pk, str) and re.fullmatch("[0-9a-f]{64}", pk):
                out.append((name, bech32_encode("npub", bytes.fromhex(pk))))
        return out

    def _last_look(self, job: dict, path) -> dict | None:
        """The job as it may go this minute, or None when it may not. A no already set the player's
        waiting jobs aside; this asks once more, right before a job goes, so that nothing goes out
        against a no whatever happened to the queue in between."""
        no, off = self.said_no, self.said_no_global
        if no is None:
            return job
        from trainer.send_consent import is_seat
        whose = self._whose(job)
        if any(no(w) for w in whose):
            self._set_aside(path, job, "the player said no to sending")
            return None
        if any(is_seat(w) for w in whose):       # queued by an older version
            self._set_aside(path, job, "nobody can say yes for a seat without a name")
            return None
        if off is not None and any(off(w) for w in whose):
            if job.get("kind") == "elo":
                self._set_aside(path, job, "a player said no to the Global board")
                return None
            marked = self.outbox.change(path, _off_global)
            if marked is None:
                return None
            job = marked
        return self._rename_waiting(job, path, no)

    def _old_job(self, job: dict, path) -> dict | None:
        """A job queued before its players were asked about this server, as it may be sent now. None
        when it may not: it is set aside. A yes counts from the next game on, so no job waits for one."""
        kind, body = job.get("kind"), job.get("payload") or {}
        if self.may_send is None or job.get("asked") == self.asked_for():
            return job
        queued = _queued_ts(job)

        def yes(name: object) -> bool:
            assert self.may_send is not None
            return self.had_said_yes(name, queued) if self.had_said_yes is not None else self.may_send(name)
        if kind == "identity_prove":
            from trainer.identity import load_file
            ident = load_file(str(Path(self.outbox.dir).parent / "identities" / str(body.get("file"))))
            ok = ident is None or self.shares_key is None or self.shares_key(ident.npub)
        elif kind == "elo":
            ok = all(yes(n) and (self.on_global is None or self.on_global(n))
                     for n in (body.get("winner"), body.get("loser")))
        elif kind == "identity_unprove":
            ok = self.shares_key is None or self.shares_key(str(body.get("npub")))
        elif kind in ("feedback", "feedback_note", "run_result", "delegation_end") and job.get("asked"):
            self._set_aside(path, job, "written for another server")
            ref = body.get("ref")
            if ref and self._feedback_history is not None:
                self._feedback_history.mark_refused(ref, "this board was set to another server before it was sent")
            return None
        elif kind in ("highscore", "throw", "identity_claim"):
            row = _row_of(job) or body
            who = row.get("player_id") or row.get("player")
            npub = row.get("player_npub")
            ok = yes(who) and not (npub and self.refused_key is not None and self.refused_key(npub))
            if ok and kind != "identity_claim" and self.on_global is not None and not self.on_global(who):
                marked = self.outbox.change(path, _off_global)
                if marked is None:
                    return None
                job = marked
        else:
            return job
        if not ok:
            self._set_aside(path, job, "queued before the player was asked")
            return None
        may_send = self.may_send
        return self._rename_waiting(job, path, lambda p: not may_send(p))

    def keep_off_global(self, name: str, npub: str | None, old_names: Iterable[str] = ()) -> int:
        """This player said no to Global: their waiting scores and darts say so, and a waiting ranked
        match stays here. Returns how many jobs changed."""
        theirs, changed = _about(name, npub, old_names), 0
        for path in self.outbox.pending():
            try:
                job = self.outbox.load(path)
                if job.get("kind") not in ("elo", "highscore", "throw") or not theirs(*self._whose(job)):
                    continue
                if job["kind"] == "elo":
                    self._set_aside(path, job, "a player said no to the Global board")
                else:
                    self.outbox.change(path, _off_global)
                changed += 1
            except (OSError, ValueError):
                continue                       # sent or moved in the meantime
        return changed

    def hold_player(self, name: str, npub: str | None, old_names: Iterable[str] = ()) -> int:
        """This player said no: their jobs still waiting are set aside (kept, never sent), the waiting
        rows of others call them by their seat, and a waiting report loses their name for good: a later
        yes does not put it back. Returns how many were set aside."""
        theirs, clean = _about(name, npub, old_names), self.clean_report
        held = 0
        for path in self.outbox.pending():
            try:
                job = self.outbox.load(path)
                if theirs(*self._whose(job)):
                    self._set_aside(path, job, "the player said no to sending")
                    held += 1
                elif job.get("kind") == "feedback":
                    if clean is not None:
                        self.outbox.change(path, lambda now: {**now, "payload": clean(now["payload"])})
                else:
                    self._rename_waiting(job, path, theirs)
            except (OSError, ValueError):
                continue                       # sent or moved in the meantime
        return held

    def _names_refused(self, event: object, job: dict) -> bool:
        """A signed result names a player who has said no since the game began, whatever they said
        after it, or, in a job from before the question, one who was never asked."""
        from trainer.identity import bech32_encode
        from trainer.m13_send import content_body
        from trainer.send_consent import is_seat
        if type(event) is not dict:
            return False
        content = content_body(event.get("content"))
        gid = content.get("gid") if isinstance(content, dict) else None
        ask = getattr(self._stats, "run_started_ts", None)
        began = ask(gid) if callable(ask) and isinstance(gid, str) else None
        old = job.get("asked") != self.asked_for()

        def refused(npub: str) -> bool:
            return ((self.said_no is not None and self.said_no(npub, began))
                    or (old and self.refused_key is not None and self.refused_key(npub)))
        seats = content.get("pl") if isinstance(content, dict) else None
        for seat in seats if isinstance(seats, list) else []:
            pk = seat.get("pk") if isinstance(seat, dict) else None
            if isinstance(pk, str) and len(pk) == 64 and refused(bech32_encode("npub", bytes.fromhex(pk))):
                return True
        # a result signed by an older version lists the sides of a team game by name
        mp = content.get("mp") if isinstance(content, dict) else None
        sides = mp.get("teams") if isinstance(mp, dict) else None
        signed = {s.get("name") for s in seats if isinstance(s, dict)} if isinstance(seats, list) else set()
        names = [n for side in sides if isinstance(side, list) for n in side] if isinstance(sides, list) else []
        return self.may_send is not None and any(
            n not in signed and not is_seat(n)
            and (not self.may_send(n) or (self.said_no is not None and self.said_no(n, began)))
            for n in names)

    def _npub(self, name):
        if self.identity_of is None:
            return None
        try:
            return self.identity_of(name)
        except Exception:
            return None

    def _stamp(self, payload: dict, field: str, name) -> dict:
        """A COPY with the player's npub (the caller's dict also feeds the local board)."""
        if field in payload:
            return payload
        npub = self._npub(name)
        return payload if npub is None else {**payload, field: npub}

    def _key_param(self, name):
        npub = self._npub(name)
        if npub is None:
            return None
        from trainer.identity import central_key
        return central_key(npub) if npub else ""

    def prove_identities(self) -> None:
        """Queue one proof per key file on this board (at start): central files a player's uploads
        under their ID only for a board that signed for it. By key file, never by name (the file
        name is lossy); deduplicated against proofs still queued; sent before any upload. Only for
        players who said yes to sending."""
        from trainer.identity import key_files, load_file
        queued = set()
        for p in self.outbox.pending():
            if not p.name.startswith("0000000000000-"):
                break                                  # first-jobs sort ahead of everything else
            try:
                job = self.outbox.load(p)
            except (OSError, ValueError):
                continue
            if job.get("kind") == "identity_prove":
                queued.add(job["payload"].get("file"))
        for path in key_files(str(Path(self.outbox.dir).parent)):
            name = Path(path).name
            if self.shares_key is not None:
                ident = load_file(path)
                if ident is None or not self.shares_key(ident.npub):
                    continue
            if name not in queued:
                self._queue("identity_prove", {"file": name}, first=True)
        self._wake.set()

    def post_identity_unprove(self, npub: str) -> None:
        """Queue "this board no longer holds that key" (removed). In ORDER, behind the uploads already
        queued (proof is fixed at play time): the games played with the key carry
        its npub, and central files them under it only while this board's proof stands. Uploads
        queued after it carry no npub for that name (the key is gone), so nothing needs it first.
        A player who never said yes is not known there: nothing to say about them."""
        if self.shares_key is not None and not self.shares_key(npub):
            return
        self._queue("identity_unprove", {"npub": npub})
        self._wake.set()

    def drop_unprove(self, npub: str) -> int:
        """The key is back on this board before its queued unprove went out: drop that unprove, or it
        would land after the board proves the key again (proofs go first) and central would file the
        board's new uploads under no ID. Returns how many were dropped."""
        dropped = 0
        for p in self.outbox.pending():
            try:
                job = self.outbox.load(p)
            except Exception:
                continue
            if job.get("kind") == "identity_unprove" and (job.get("payload") or {}).get("npub") == npub:
                self.outbox.remove(p)
                dropped += 1
        return dropped

    def post_highscore(self, payload: dict) -> None:
        """Queue a highscore for background upload (returns immediately)."""
        if self._kept_here("highscore", payload.get("player_id") or payload.get("player")):
            return None
        payload = self._stamp(payload, "player_npub", payload.get("player_id") or payload.get("player"))
        from trainer.m13_send import note_board_run
        note_board_run(self, payload)
        self._queue("highscore", payload)   # queue + wake -> uploaded in background
        self._wake.set()
        return None

    def post_elo(self, payload: dict) -> None:
        """Queue a match result for background Elo upload (returns immediately). `payload` is
        what central's /v1/elo takes: winner, loser, rig_id, legs_to_win, legs, start, run_id."""
        if self._kept_here("elo", payload.get("winner"), payload.get("loser")):
            return None
        payload = self._stamp(payload, "winner_npub", payload.get("winner"))
        payload = self._stamp(payload, "loser_npub", payload.get("loser"))
        from trainer.m13_send import note_board_run
        note_board_run(self, payload)
        self._queue("elo", payload)
        self._wake.set()
        return None

    def post_identity_claim(self, player_id: str) -> None:
        """Queue the npub<->name binding. The payload holds ONLY the player id — the key is
        loaded from its file at send time, and a FRESH challenge is fetched then (they expire
        in 5 minutes; a challenge in the payload would always be stale)."""
        if self._kept_here("identity_claim", player_id):
            return None
        self._queue("identity_claim", {"player": player_id})
        self._wake.set()
        return None

    def restore_identity(self, identity) -> dict:
        """Synchronous (the UI waits): challenge -> signed restore -> the record."""
        from trainer.identity import sign_challenge
        ch = self.client.get_identity_challenge()
        return self.client.post_identity_restore(
            {"npub": identity.npub, "challenge": ch,
             "sig": sign_challenge(identity, ch, "restore")})

    def read_orientation(self, images: dict) -> dict:
        """Synchronous VLM orientation read (the calibrate UI waits on it); {} if offline/unconfigured."""
        try:
            return self.client.read_orientation(images)
        except Exception:
            return {}

    def submit_throw(self, meta: dict, throw_dir: str) -> None:
        """Queue a throw (metadata + staged frames) for background upload (returns immediately)."""
        if self._kept_here("throw", meta.get("player_id")):
            return None
        meta = dict(self._stamp(meta, "player_npub", meta.get("player_id")))
        # Local stamps stay on the board. The queued job is the throw itself.
        meta.pop("central_queued", None)
        meta.pop("central_skipped", None)
        if self.without_names is not None:
            meta = self.without_names(meta)
        self._queue("throw", {"meta": meta, "throw_dir": str(throw_dir)})
        self._wake.set()
        return None

    def post_calibration(self, payload: dict) -> None:
        """Queue a calibration snapshot (rig_id + content-id + full cams) for background upload.
        Idempotent on central by calibration_id."""
        self.outbox.enqueue("calibration", payload)
        self._wake.set()
        return None

    def _fire_and_forget(self, fn, payload, what: str):
        """Telemetry NEVER enters the outbox: a failing health beat must not be able to stall the
        throw queue behind it, and a rig that was offline for a week must not come back and upload
        its life story. Dropped on failure — the ABSENCE of beats is itself the signal."""
        if self.locked:                            # no key: telemetry is dropped, as offline
            return

        def run():
            try:
                fn(payload)
                self.rejected = ""                 # a success clears a previous rejection
            except Exception as e:
                detail = _explain(e)
                if _is_rejection(e):
                    # 403/401 is NOT a transient blip. It means central will refuse EVERYTHING this
                    # rig sends, forever, until a human fixes it — and the rig would otherwise keep
                    # playing happily, scoring darts and binning every one of them. Latch it so the
                    # UI can scream. (Real case: a rig that enrolled, then had DT_RIG_ID changed to a
                    # friendly name — its token stays bound to the OLD id, so every write 403s while
                    # model downloads keep working, because reads are not rig-bound.)
                    self.rejected = detail
                    print("[central] !! %s REJECTED — central is refusing this rig's uploads. "
                          "NOTHING is being saved. %s" % (what, detail), flush=True)
                else:
                    print("[central] %s dropped (%s)" % (what, detail), flush=True)
        threading.Thread(target=run, daemon=True).start()

    def post_health(self, payload: dict) -> None:
        self._fire_and_forget(self.client.post_health, payload, "health beat")

    def post_events(self, payload: dict) -> None:
        self._fire_and_forget(self.client.post_events, payload, "event batch")

    def post_feedback(self, payload: dict) -> None:
        """A human typed this — it goes through the outbox and IS retried (unlike telemetry)."""
        self._queue("feedback", payload)
        self._wake.set()
        return None

    def post_feedback_note(self, ref: str) -> None:
        """Send the words now on board report `ref` to central. Queued like the report itself; the
        job reads the note when it sends, so one job carries the latest words however often they
        were edited in between."""
        self._queue("feedback_note", {"ref": ref})
        self._wake.set()
        return None

    def get_leaderboard(self, mode: str, limit: int = 20, tag: str | list[str] | None = None,
                        scope: str | None = None, since: float | None = None) -> list:
        """Fetch the leaderboard, caching untagged (global) results; on failure return cache.
        A windowed read (`since`) is not cached: the cache holds the all-time board."""
        if self.locked:                            # central answers no reads without a key
            return self._lb_cache.get(mode, []) if (tag is None and not since) else []
        try:
            kw: dict[str, str | float] = {"scope": scope} if scope else {}
            if since:
                kw["since"] = since
            lb = self.client.get_leaderboard(mode, limit, tag=tag, **kw)
            if since:
                return lb
            if tag is None:
                self._lb_cache[mode] = lb
            return lb
        except Exception:
            if tag is None:
                return self._lb_cache.get(mode, [])
            return []

    def get_big_visits(self, *, scope: str, tag: str | None = None, since: float | None = None,
                       player: str | None = None, player_key: str | None = None, limit: int = 50) -> list | None:
        """A player's 180s, or None when central cannot be asked (locked, offline)."""
        if self.locked:
            return None
        try:
            return self.client.get_big_visits(scope=scope, tag=tag, since=since, player=player,
                                              player_key=player_key, limit=limit)
        except Exception:
            return None

    def get_big_photo(self, capture_id: str, camera: str) -> bytes | None:
        if self.locked:
            return None
        try:
            return self.client.get_big_photo(capture_id, camera)
        except Exception:
            return None

    def known_capability(self, name: str) -> bool | None:
        """What central last said it can do. Never waits for the network."""
        ask = getattr(self.client, "known_capability", None)
        return ask(name) if callable(ask) else None

    def list_models(self) -> list | None:
        """The registry list, or None when central cannot be reached.

        None and [] mean different things to the pane: None is could not ask (show the
        current model and say so), [] is "asked, nothing published". Collapsing them would render
        an empty picker on a rig that is merely offline, which reads as the model is gone.
        """
        try:
            return self.client.list_models()
        except Exception:
            return None

    def get_profile(self, player: str) -> dict:
        """Fetch a player's profile; empty dict if central is unreachable. An ID holder is asked
        for by key, everyone else with player_key="" (read only what was filed without an ID)."""
        k = self._key_param(player)
        try:
            if k is None:
                return self.client.get_profile(player)
            return self.client.get_profile(player, player_key=k)
        except Exception:
            return {}

    def get_match_average(self, player: str) -> dict | None:
        """One player's match average, or None. Asks only with a key and a held capability."""
        k = self._key_param(player)
        if not k:
            return None
        ask = getattr(self.client, "known_capability", None)
        if not callable(ask):
            return None
        try:
            if ask("plane_a_v2") is not True:
                return None
        except Exception:  # noqa: BLE001
            return None
        fetch = getattr(self.client, "get_match_average", None)
        if not callable(fetch):
            return None
        try:
            body = fetch(k)
        except Exception:  # noqa: BLE001 — a miss is no line
            return None
        return match_average_of(body, k)

    def get_elo(self, limit: int = 20) -> list:
        """Fetch the Elo rankings; empty list if central is unreachable."""
        try:
            return self.client.get_elo(limit)
        except Exception:
            return []

    def _persist_elo(self, payload: dict, resp) -> None:
        """Central's rating response -> the match run's summary (before = rating - delta),
        so the recap shows deltas. Best-effort by contract: the
        upload already succeeded; nothing here may fail the flush."""
        try:
            store, run_id = self._stats, (payload or {}).get("run_id")
            if store is None or not run_id or not isinstance(resp, dict):
                return
            patch = {}
            status = resp.get("status")
            if status is None and any((resp.get(s) or {}).get("rating") is not None for s in ("winner", "loser")):
                status = "counted"                      # a central from before the rating guard
            if status is not None:
                # every reply says where the rating stands — pending, rejected and why, counted
                patch.update(elo_status=status, elo_reason=resp.get("reason"))
            elo = {}
            for side in ("winner", "loser"):
                e = resp.get(side) or {}
                name = (e.get("player") or payload.get(side) or "").strip().lower()
                if name and e.get("rating") is not None:
                    delta = float(e.get("delta") or 0.0)
                    elo[name] = {"before": round(float(e["rating"]) - delta, 1),
                                 "after": round(float(e["rating"]), 1)}
            if elo:
                patch["elo"] = elo
            if patch:
                store.patch_summary(run_id, patch)
        except Exception:
            pass

    def pending(self) -> int:
        """Queued (un-sent) jobs in the outbox — surfaced in the game view (/status)."""
        return self.outbox.count()

    def oldest_age_s(self) -> float | None:
        """Age of the oldest queued job in seconds (None if empty) — see Outbox.oldest_age_s.

        A job deferred on purpose (a removed dart waiting for a central that has its endpoint) is
        not a stalled queue, so it is not aged: a rig ahead of central must not look stuck."""
        try:
            now = time.time()
            for p in sorted(self.outbox.pending(), key=lambda q: q.stat().st_mtime):
                try:
                    job = self.outbox.load(p)
                except (OSError, ValueError):
                    return now - p.stat().st_mtime
                if float((job.get("payload") or {}).get("defer_until") or 0) > now:
                    continue
                return now - p.stat().st_mtime
            return None
        except Exception:
            return None

    REMOVED_DEFER_S = 3600.0       # a central without /v1/removed-darts is asked again hourly

    def _central_takes_removed(self, reason=None) -> bool:
        """Does central say it has /v1/removed-darts? A client that cannot tell (a test double, an
        offline /v1/caps) is tried, and a 404 then defers it anyway.

        A later reason fails CLOSED instead: a central that has the endpoint but does not list
        the reason would store it as a phantom, and a 200 cannot tell us that happened. So it
        is sent only on a clear yes."""
        if reason in NEW_REMOVED_REASONS:
            ask = getattr(self.client, "takes_removed_reason", None)
            if ask is None:
                return False
            try:
                return ask(reason) is True
            except Exception:  # noqa: BLE001
                return False
        ask = getattr(self.client, "takes_removed", None)
        if ask is None:
            return True
        try:
            ans = ask()
        except Exception:  # noqa: BLE001
            return True
        return ans is not False

    def _defer_removed(self, job: dict, path, now: float) -> None:
        """Keep a removed-dart job queued for later: its frames go to durable storage now (it may
        wait days for a central deploy, across reboots), and it is not retried until defer_until.
        It is re-filed AT defer_until, so every throw queued meanwhile sorts ahead of it."""
        try:
            self._spill_to_disk(job, path)
            job = self.outbox.load(path)               # the spill may have re-pointed throw_dir
        except FileNotFoundError:
            return                                     # set aside meanwhile: the player said no
        except Exception as e:  # noqa: BLE001
            print("[central] could not spill deferred removed dart %s (%s)" % (Path(path).name, e),
                  flush=True)
        until = now + self.REMOVED_DEFER_S
        payload = {**job["payload"], "defer_until": until}
        self.outbox.enqueue(job.get("kind", "throw"), payload, at=until, asked=str(job.get("asked") or ""))
        self.outbox.remove(path)

    def get_elo_match(self, run_id: str) -> dict | None:
        """Did this ranked match count yet? None if central is unreachable."""
        try:
            return self.client.get_elo_match(run_id)
        except Exception:
            return None

    ELO_RECHECK_S = 300            # a pending rating is asked about at most every 5 minutes...
    ELO_GIVE_UP_S = 48 * 3600      # ...and for two days at most

    def _out_root(self) -> str:
        return str(Path(self.outbox.dir).parent)

    def _board_key(self):
        """This board's K, or None. Never creates one."""
        try:
            from trainer import rig_key
            return rig_key.load(self._out_root())
        except Exception:  # noqa: BLE001 — a key that will not load is not a key to bind
            return None

    def _capability(self, name: str) -> bool | None:
        """True, False, or None when this central could not be asked. None defers."""
        ask = getattr(self.client, "has_capability", None)
        if not callable(ask):
            return None
        try:
            ans = ask(name)
        except Exception:  # noqa: BLE001
            return None
        if ans is True:
            return True
        if ans is False:
            return False
        return None

    def _past_defer(self, job: dict, now: float) -> bool:
        raw = (job.get("payload") or {}).get("defer_until") or 0
        try:
            return now < float(raw)
        except (TypeError, ValueError):
            return False

    def _defer_cap(self, job: dict, path, now: float, *, first: bool = False) -> None:
        """Keep a caps-gated job. A central without the route is asked again in ten minutes."""
        from trainer.m13_send import CAP_DEFER_S
        until = now + CAP_DEFER_S
        payload = dict(job.get("payload") or {})
        payload["defer_until"] = until
        self.outbox.enqueue(job.get("kind", "run_result"), payload, first=first, at=until,
                            asked=str(job.get("asked") or ""))
        self.outbox.remove(path)

    def _ensure_key_bind(self) -> None:
        """Queue ``rig_key_bind`` first while central has not confirmed this board's K.

        A bind already queued, including one that carries a 1716, is left as it is: a second
        job would post the new key without that retirement.
        """
        try:
            from trainer.m13_send import read_confirmed
            key = self._board_key()
            if key is None:
                return
            pubkey = key.pubkey
            if type(pubkey) is not str or read_confirmed(self._out_root()) == pubkey:
                return
            for path in self.outbox.pending():
                job = self.outbox.load(path)
                if job.get("kind") == "rig_key_bind":
                    return
            self.outbox.enqueue("rig_key_bind", {}, first=True)
        except Exception as err:  # noqa: BLE001 — a bind that cannot be queued must not stop the flush
            print("[central] could not queue the board-key bind (%s)" % type(err).__name__,
                  flush=True)

    def _note_ends(self, event: object) -> None:
        """A result's passes already have their 1703 queued. Do not queue another."""
        from trainer.m13_send import pass_ids
        wanted = pass_ids(event)
        if not wanted:
            return
        queued: set[str] = set()
        for path in self.outbox.pending():
            try:
                job = self.outbox.load(path)
            except (OSError, ValueError):
                continue
            if job.get("kind") != "delegation_end":
                continue
            end = (job.get("payload") or {}).get("end")
            for pid in pass_ids(end):
                queued.add(pid)
        seen = self._ends_seen
        has = getattr(self._stats, "pass_has_end", None) if self._stats is not None else None
        for pid in wanted:
            if pid in queued:
                seen.add(pid)
                continue
            stored = False
            if callable(has):
                try:
                    stored = has(pid) is True
                except Exception:  # noqa: BLE001
                    stored = False
            if stored:
                print("[central] pass end %s is stored and not queued — not added again"
                      % pid[:8], flush=True)

    def _aside(self, path, reason: str) -> None:
        try:
            self._spill_to_disk(self.outbox.load(path), path, require_saved=False)
        except Exception as err:  # noqa: BLE001 — the set-aside still happens
            print("[central] could not spill %s (%s)" % (Path(path).name, err), flush=True)
        self.outbox.set_aside(path, reason)

    def _send_rig_key(self, job: dict, path, now: float) -> int:
        """Sign the 27235 at send time and post it. Returns 1 when central accepted it."""
        from trainer.m13_send import bind_url, write_confirmed
        if self._past_defer(job, now):
            return 0
        if self._capability("rig_key") is not True:
            self._defer_cap(job, path, now, first=True)
            return 0
        key = self._board_key()
        base = getattr(self.client, "base", None)
        rig = getattr(self, "rig_id", None)
        if key is None or type(base) is not str or base == "" or type(rig) is not str or rig == "":
            self._defer_cap(job, path, now, first=True)
            return 0
        url = bind_url(base)
        proof = key.sign(
            27235, [["u", url], ["method", "POST"], ["rig", rig]], "", int(time.time()))
        body: dict = {"proof": proof}
        retirement = (job.get("payload") or {}).get("retirement")
        if type(retirement) is dict:
            body["retirement"] = retirement
        try:
            self.client.post_rig_key(body)
        except Exception as err:
            status = _http_status(err)
            reason = _http_reason(err)
            if status in (404, 405, 410):
                self._defer_cap(job, path, now, first=True)
                return 0
            if status == 409:
                why = reason or "key_bound"
                self._aside(path, why)
                if why == "key_bound":
                    print("[central] rig key already bound — an admin must rebind this board",
                          flush=True)
                return 0
            if status == 400 and reason == "bad_tags":
                self._aside(path, "bad_tags: %s" % url)
                print("[central] rig key refused (bad_tags) for %s" % url, flush=True)
                return 0
            if status == 400 and reason == "outside_window":
                raise
            if status == 400:
                self._aside(path, reason or "bad_event")
                return 0
            raise
        write_confirmed(self._out_root(), key.pubkey)
        self.outbox.remove(path)
        return 1

    def _send_result_job(self, job: dict, path, now: float, *, kind: str) -> int:
        """``run_result`` or ``delegation_end``. A missing capability, or 404/405/410, defers."""
        from trainer.m13_send import version_for
        if self._past_defer(job, now):
            return 0
        if self._capability("delegation") is not True:
            self._defer_cap(job, path, now)
            return 0
        payload = job.get("payload") or {}
        if kind == "delegation_end":
            end = payload.get("end")
            if type(end) is not dict:
                self._aside(path, "bad_event")
                return 0
            body = {"end": end}
            send = self.client.post_delegation_end
        else:
            gid = payload.get("gid")
            event = version_for(self._stats, gid)
            if event is None:
                self._defer_cap(job, path, now)
                return 0
            if self._names_refused(event, job):
                self._aside(path, "the player said no to sending")
                return 0
            self._note_ends(event)
            body = {"result_event": event}
            ready = self._scope_ready(body, gid)
            if ready is None:
                return 0
            body = ready
            send = self.client.post_result
        try:
            resp = send(body)
        except Exception as err:
            status = _http_status(err)
            if status in (404, 405, 410):
                self._defer_cap(job, path, now)
                return 0
            if status in (400, 422):
                if "result_scope" in body:
                    takes = self._still_takes_scope()
                    if takes is None:
                        self._defer_cap(job, path, now)
                        return 0
                    if takes is False:
                        return self._send_result_job(job, path, now, kind=kind)
                why = _http_reason(err) or "bad_event"
                self._aside(path, why)
                return 0
            raise
        self.outbox.remove(path)
        if kind != "delegation_end":
            self._note_scope(body, resp, now)
        return 1

    def _close_elo(self, payload: dict) -> None:
        """An elo job that must not be posted. The match stays on this board."""
        store = self._stats
        run_id = payload.get("run_id")
        if store is None or type(run_id) is not str:
            return
        try:
            store.patch_summary(run_id, {"elo_status": "local"})
        except Exception:  # noqa: BLE001
            pass

    def _send_scored(self, job: dict, path, now: float) -> int:
        """A highscore or an elo job, with the run's current version attached when one exists."""
        from trainer.m13_send import carries_pass, shape_upload, with_noglobal
        kind = job["kind"]
        payload = job.get("payload") or {}
        if self._past_defer(job, now):
            return 0
        has_key = self._board_key() is not None
        if has_key:
            # The signed result travels only to a central that advertises `delegation` (every
            # signed upload is caps-gated). Without it the job goes out as today: no event, the pass seat
            # keeps the noglobal it was queued with. Caps not answered yet: stay queued.
            ask = getattr(self.client, "has_capability", None)
            deleg = ask("delegation") if callable(ask) else False
            if deleg is None:
                return 0
            has_key = deleg is True
        action, body = shape_upload(kind, payload, self._stats, now, has_key)
        if action == "wait":
            return 0
        if action == "close" or body is None:
            self._close_elo(payload)
            self.outbox.remove(path)
            return 0
        if self._names_refused(body.get("result_event"), job):
            body = {k: v for k, v in body.items() if k != "result_event"}
            if kind != "elo" and carries_pass(payload):
                body = with_noglobal(body)
        if type(body.get("result_event")) is dict:
            self._note_ends(body["result_event"])
            ready = self._scope_ready(body, payload.get("run_id"))
            if ready is None:
                return 0
            body = ready
        if kind == "elo":
            resp = self.client.post_elo(body)
            self._persist_elo(payload, resp)
            self.outbox.remove(path)
            self._note_scope(body, resp, now)
            if isinstance(resp, dict) and resp.get("status") == "pending":
                self.outbox.enqueue("elo_status", {"payload": payload, "first_ts": now,
                                                   "next_ts": now + self.ELO_RECHECK_S})
            return 1
        resp = self.client.post_highscore(body)
        self.outbox.remove(path)
        self._note_scope(body, resp, now)
        return 1

    def _scope_ready(self, body: dict, run_id: object) -> dict | None:
        """The body to send. None keeps the job queued while ``result_scope`` cannot be asked.

        A central that does not list the capability gets today's body. A run with no
        stored scope is sent without the field.
        """
        from trainer.result_scope import SCOPE_CAP, attach_scope, stored_scope
        ask = self._capability(SCOPE_CAP)
        if ask is None:
            return None
        if ask is not True:
            return body
        if stored_scope(self._stats, run_id) is None:
            return body
        return attach_scope(body, self._stats, run_id)

    def _still_takes_scope(self) -> bool | None:
        """Ask central again after it refused a body with ``result_scope``.

        A central put back to an older version refuses the field, and the held answer may be
        hours old. None: it could not be asked.
        """
        from trainer.result_scope import SCOPE_CAP
        refresh = getattr(self.client, "refresh_caps", None)
        try:
            if callable(refresh) and refresh() is not True:
                return None
        except Exception:  # noqa: BLE001 — not an answer
            return None
        return self._capability(SCOPE_CAP)

    @staticmethod
    def _body_gid(body: dict) -> str | None:
        from trainer.m13_send import base_gid, content_body
        event = body.get("result_event")
        if type(event) is dict:
            content = content_body(event.get("content"))
            raw = content.get("gid") if content is not None else None
            if type(raw) is str and raw:
                return raw
        return base_gid(body.get("run_id"))

    def _queue_unsent_scopes(self) -> None:
        """Results that went out before central took ``result_scope`` go once more with it."""
        from trainer.result_scope import SCOPE_CAP
        try:
            ask = getattr(self._stats, "unsent_scopes", None)
            mark = getattr(self._stats, "mark_scope_unsent", None)
            gids = ask() if callable(ask) and callable(mark) else []
            if not callable(mark) or not gids or self._capability(SCOPE_CAP) is not True:
                return
            for gid in gids:
                if not self._result_queued(gid):
                    self.outbox.enqueue("run_result", {"gid": gid})
                mark(gid, False)
        except Exception:  # noqa: BLE001 — the flags are still there for the next flush
            return

    def _note_scope(self, body: dict, resp: object, now: float) -> None:
        """Central stored the result and not the scope: send the result again later."""
        from trainer.m13_send import CAP_DEFER_S
        from trainer.result_scope import SCOPE_TRIES, scope_answer, stored_scope
        if type(body) is not dict or type(body.get("result_event")) is not dict:
            return
        gid = self._body_gid(body)
        if gid is None:
            return
        store = self._stats
        if "result_scope" not in body:
            mark = getattr(store, "mark_scope_unsent", None)
            if callable(mark) and stored_scope(store, gid) is not None:
                try:
                    mark(gid, True)
                except Exception:  # noqa: BLE001 — the result itself was sent
                    pass
            return
        if scope_answer(resp) != "failed":
            return
        tries = 0
        bump = getattr(store, "bump_scope_tries", None) if store is not None else None
        if callable(bump):
            try:
                tries = int(bump(gid))
            except Exception:
                tries = SCOPE_TRIES
        else:
            tries = SCOPE_TRIES
        if tries > SCOPE_TRIES:
            return
        if tries >= SCOPE_TRIES:
            elog = self._elog
            if callable(elog):
                try:
                    elog("result_scope_failed", gid=gid, tries=tries)
                except Exception:
                    pass
            return
        if self._result_queued(gid):
            return
        try:
            self.outbox.enqueue("run_result", {"gid": gid, "defer_until": now + CAP_DEFER_S},
                                at=now + CAP_DEFER_S)
        except Exception:
            return

    def _result_queued(self, gid: str) -> bool:
        try:
            paths = self.outbox.pending()
        except Exception:
            return True
        for path in paths:
            try:
                job = self.outbox.load(path)
            except Exception:
                continue
            if type(job) is not dict or job.get("kind") != "run_result":
                continue
            payload = job.get("payload")
            if type(payload) is dict and payload.get("gid") == gid:
                return True
        return False

    def _refresh_caps(self) -> None:
        """Read caps when it is time to, or after central could not be reached.

        A board without a token asks nothing here.
        """
        client = self.client
        due, refresh = getattr(client, "caps_due", None), getattr(client, "refresh_caps", None)
        if not callable(due) or not callable(refresh) or not getattr(client, "token", ""):
            return
        try:
            if due(outage=self._caps_outage) and refresh():
                self._caps_outage = False
        except Exception:
            return

    def wake(self) -> None:
        """Ask the outbox loop to flush now. A signed result must not wait for the 5 s poll."""
        self._wake.set()
        return None

    def flush(self, now: float | None = None) -> int:
        """Drain the outbox; stop on first failure (still offline). On success, delete the
        throw's staged frames (central is now the durable copy). On failure, spill ramdisk-staged
        frames to SD first so a reboot can't lose them. Returns number of jobs sent."""
        import time as _t
        now = _t.time() if now is None else now
        sent = 0
        failures = 0
        removed_route_missing = False      # latched for this pass by the first 404 on /v1/removed-darts
        self.relieve_ramdisk()
        self._refresh_caps()
        self._ensure_key_bind()
        self._queue_unsent_scopes()
        for path in self.outbox.pending():
            try:
                job = self.outbox.load(path)
            except OSError:
                continue                           # set aside since the list was made, or a bad card
            except ValueError:
                print("[central] %s holds no job — set aside" % path.name, flush=True)
                self.outbox.set_aside(path, "unreadable")
                continue
            if self._stamped_elsewhere(job, path):
                continue
            job = self._old_job(job, path)
            job = self._last_look(job, path) if job is not None else None
            if job is None:
                continue
            try:
                if job["kind"] == "highscore":
                    sent += self._send_scored(job, path, now)
                elif job["kind"] == "elo":
                    sent += self._send_scored(job, path, now)
                elif job["kind"] == "elo_status":
                    p = job["payload"]
                    if now - float(p.get("first_ts", now)) > self.ELO_GIVE_UP_S:
                        self._persist_elo(p["payload"], {"status": "unconfirmed", "reason": None})
                        self.outbox.remove(path)
                        continue
                    if now < float(p.get("next_ts", 0)):
                        continue                    # not yet: never a failure, never blocks others
                    resp = self.client.get_elo_match(p["payload"]["run_id"])
                    self._persist_elo(p["payload"], resp)
                    if isinstance(resp, dict) and resp.get("status") == "pending":
                        later = {"next_ts": now + self.ELO_RECHECK_S}
                        self.outbox.change(path, lambda j: {**j, "payload": {**j["payload"], **later}})
                    else:
                        self.outbox.remove(path)
                        sent += 1
                elif job["kind"] == "throw":
                    td = job["payload"]["throw_dir"]
                    meta = job["payload"].get("meta") or {}
                    # A reference (the empty board) has NO label.json by design and is written
                    # synchronously, so it is always ready; only a real throw can still be mid-save.
                    # This used to sniff the DIRECTORY NAME for "reference" — and _spill_to_disk
                    # flattens a failed job's path to "session-...-r0045-ref". So the moment an upload
                    # failed once (offline, or a token rotation), the spill RENAMED the directory,
                    # is_ref went False, the code demanded a label.json that a reference never has,
                    # and the job was skipped on every flush FOREVER. The empty-board reference — the
                    # baseline every incremental dart diff is measured against — was lost silently.
                    # Three of them were sitting in the outbox on a development board.
                    # Ask the METADATA, which cannot be renamed (_is_reference).
                    is_ref = _is_reference(meta, td)
                    # A post-commit /correct re-enqueues this SAME "throw" shape with an explicit
                    # meta["update"]=True marker (trainer/routes/throws.py /correct) for a throw
                    # whose visit already flushed. By the time it sends, td's frames are usually
                    # already GONE — the ORIGINAL job uploaded them and rmtree'd td below — so the
                    # "saved yet" gate would read "not ready" FOREVER (the directory never comes
                    # back) and silently strand the correction at the head of nothing, forever.
                    # An update conveys the corrected label; it never needs frames to be honest.
                    is_update = bool(meta.get("update"))
                    if not is_update and is_ref and not Path(td).exists():
                        # A reference skips the label gate (it has no label.json), so one whose folder
                        # is gone was SENT with no files at all, and central's form check 422'd it
                        # (duplicate empty-board refs sent with no files). Same rule as a gone throw below.
                        if self._frames_gone_for_good(path, td, meta):
                            continue
                    if not is_update and not is_ref and not (Path(td) / "label.json").exists():
                        # Not saved yet -> SKIP (don't stall the queue). But a folder that does not exist at all
                        # and an old job means the frames are gone for good (a reboot wiped /dev/shm before they
                        # sent): set it aside so it stops reading as pending forever (14 such
                        # jobs, the oldest 76 days, pinned the stalled-queue age signal). Kept, never deleted.
                        if not Path(td).exists():
                            self._frames_gone_for_good(path, td, meta)
                        else:
                            self._save_incomplete(path, td, meta)
                        continue
                    # A throw payload central will NEVER accept (e.g. a bounce bug
                    # where confirmed_mm=null 422'd against central's non-Optional schema) is
                    # DROPPED, not retried forever: a poisoned job heads the queue and walls off
                    # EVERY throw behind it.
                    # The job is removed BEFORE its frames are freed: a crash in between leaks
                    # disk (harmless), not data (re-upload is idempotent on capture_id). An update
                    # job owns no frames — the ORIGINAL job's send already freed them (or will);
                    # deleting td here would be a stray rmtree racing that job for the same dir.
                    if meta.get("record") == "removed_dart":
                        # A removed dart (👻 phantom) is NEVER posted as a throw: its own endpoint, and a
                        # central that does not have it yet (404/405) keeps it queued — deferred, never
                        # dropped, never walling off the throws behind it.
                        if now < float(job["payload"].get("defer_until") or 0):
                            continue
                        # Ask first (/v1/caps), and after one 404 in this pass do not upload the rest of
                        # a backlog's frames into the same refusal.
                        if removed_route_missing or not self._central_takes_removed(meta.get("reason")):
                            self._defer_removed(job, path, now)
                            continue

                        def _send_removed(meta=meta, td=td):
                            try:
                                self.client.submit_removed(meta, td)
                            except Exception as e:
                                st_ = getattr(getattr(e, "response", None), "status_code", None)
                                if st_ in (404, 405):
                                    raise _CentralLacksRoute() from e
                                raise
                        try:
                            sent += self._send_or_drop(
                                path, "removed dart (capture_id=%s)" % meta.get("capture_id"),
                                _send_removed, on_sent=lambda td=td: shutil.rmtree(td, ignore_errors=True))
                        except _CentralLacksRoute:
                            removed_route_missing = True
                            self._defer_removed(job, path, now)
                        continue
                    sent += self._send_or_drop(
                        path, "throw job (capture_id=%s)" % meta.get("capture_id"),
                        lambda: self.client.submit_throw(job["payload"]["meta"], td),
                        on_sent=(lambda td=td: _free_update_folder(td)) if is_update else (
                            lambda: shutil.rmtree(td, ignore_errors=True)))
                elif job["kind"] == "calibration":
                    # Best-effort: snapshots must NEVER wall off the throw queue behind them.
                    sent += self._send_or_drop(
                        path, "calibration job", lambda: self.client.post_calibration(job["payload"]))
                elif job["kind"] == "feedback":
                    # Best-effort like calibration; a report too big for central (413) is dropped too.
                    sent += self._send_feedback(path, job["payload"])
                elif job["kind"] == "feedback_note":
                    sent += self._send_feedback_note(path, job["payload"])
                elif job["kind"] == "identity_claim":
                    # Best-effort with a twist: 409 means the name/npub is genuinely taken —
                    # retrying forever would wall off the queue behind an unwinnable claim.
                    from trainer.identity import load as _load_identity, sign_challenge
                    player = job["payload"]["player"]
                    ident = _load_identity(str(Path(self.outbox.dir).parent), player)
                    if ident is None:                      # key replaced/removed since queueing
                        self.outbox.remove(path)
                        continue
                    claimer = ident                        # narrowed: the closure keeps this one

                    def _claim():
                        ch = self.client.get_identity_challenge()
                        self.client.post_identity_claim(
                            {"npub": claimer.npub, "player_id": player, "challenge": ch,
                             "sig": sign_challenge(claimer, ch, "claim:%s" % player)})
                    sent += self._send_or_drop(
                        path, "identity_claim for %r" % player, _claim,
                        also_drop={409: "name or npub already bound"})
                elif job["kind"] == "identity_prove":
                    from trainer.identity import load_file, sign_challenge
                    ident = load_file(str(Path(self.outbox.dir).parent / "identities" / job["payload"]["file"]))
                    if ident is None:                      # the key left the board since queueing
                        self.outbox.remove(path)
                        continue
                    def _prove():
                        ch = self.client.get_identity_challenge()
                        self.client.post_identity_prove(
                            {"npub": ident.npub, "challenge": ch, "sig": sign_challenge(ident, ch, "prove")})
                    sent += self._send_or_drop(path, "identity_prove", _prove,
                                               also_drop={403: "signature refused"})
                elif job["kind"] == "identity_unprove":
                    npub = job["payload"]["npub"]
                    sent += self._send_or_drop(path, "identity_unprove",
                                               lambda: self.client.post_identity_unprove({"npub": npub}))
                elif job["kind"] == "rig_key_bind":
                    # Caps-gated. A central without rig_key, or 404/405/410, keeps the job.
                    sent += self._send_rig_key(job, path, now)
                elif job["kind"] in ("run_result", "delegation_end"):
                    sent += self._send_result_job(job, path, now, kind=job["kind"])
                else:
                    self.outbox.remove(path)                # unknown kind -> drop (do not count as sent)
            except Exception as e:
                delay = _pipeline_backoff(e)
                if delay is not None:
                    # The pipeline is not taking throws. Stop this flush on the first 503 — the
                    # jobs behind this one would get the same answer — and wait out Retry-After.
                    # The throw stays queued. This is not a rig rejection: nothing is wrong with
                    # the token, and the UI must not say central is refusing the board.
                    self._pipeline_retry_at = time.time() + delay
                    self._spill_to_disk(job, path)
                    print("[central] upload pipeline stuck (HTTP 503) — next attempt in %ds "
                          "(%d queued, kept)" % (int(delay), self.outbox.count()), flush=True)
                    break
                if _is_rejection(e):
                    # Throws are NOT lost — they stay in the outbox and survive a reboot. But central
                    # will keep refusing them until a human fixes the rig's identity, so the queue
                    # grows forever while the player thinks everything is fine. Latch it and shout.
                    self.rejected = _explain(e)
                    print("[central] !! uploads REJECTED — central refuses this rig. Throws are "
                          "queuing locally and NOTHING is reaching the server. %s"
                          % self.rejected, flush=True)
                # DATA SAFETY FIRST: spill this job, then keep going. A job that cannot be
                # sent must never wall off the ones behind it — a 5.9 MB throw
                # against a 10 s timeout stopped the queue dead at 37 jobs, and because the
                # 29 behind it were never REACHED they were never spilled either: 146 MB of
                # training frames sat in a ramdisk, one power cut from gone, with nothing
                # logged (the worker's `except: pass` swallowed it).
                self._spill_to_disk(job, path)
                failures += 1
                if _http_status(e) is None:
                    self._caps_outage = True
                print("[central] job %s failed (%s: %s) — %d consecutive"
                      % (job.get("id", "?"), type(e).__name__, str(e)[:120], failures), flush=True)
                if failures >= _GIVE_UP_AFTER:
                    # Probably offline/down: stop trying, but NOT before making every
                    # ramdisk-staged job that is still queued durable.
                    self._spill_all_pending(skip=path)
                    print("[central] giving up this flush after %d failures; %d job(s) still "
                          "queued (all ramdisk frames spilled to durable storage)"
                          % (failures, len(self.outbox.pending())), flush=True)
                    break
                continue
        if sent:
            self.rejected = ""                  # central took a job: the refusal is over
        return sent

    def _stamped_elsewhere(self, job: dict, path) -> bool:
        """Set aside a job stamped with a rig id other than this board's; True when it was."""
        mine = getattr(self, "rig_id", None)     # tests build a bare Submitter via __new__
        if not mine:
            return False
        payload = job.get("payload") or {}
        raw_meta = payload.get("meta")
        meta = raw_meta if isinstance(raw_meta, dict) else {}
        stamped = payload.get("rig_id") or meta.get("rig_id")
        if not stamped or stamped == mine:
            return False
        try:
            self._spill_to_disk(job, path, require_saved=False)
        except Exception as e:                      # the set-aside must still happen
            print("[central] could not spill %s (%s)" % (Path(path).name, e), flush=True)
        self.outbox.set_aside(path, "stamped for rig %r; this board uploads as %r"
                              % (stamped, mine))
        print("[central] set aside %s %s: stamped for rig %r, this board is %r (kept in "
              "outbox/orphaned)" % (job.get("kind", "job"), Path(path).name, stamped, mine),
              flush=True)
        return True

    def _send_feedback(self, path, payload: dict) -> int:
        """One report. Its words are the board's CURRENT note for it (a PC may have added them
        while it waited); central's id goes back into the history, and if the words changed again
        during the send, a note job follows."""
        hist, ref = self._feedback_history, payload.get("ref")
        entry = hist.get(ref) if (hist is not None and ref) else None
        if self.clean_report is not None:
            payload = self.clean_report(payload)       # a player may have said no since it was written
        if entry is not None:
            payload = {**payload, "text": entry["note"]}
        got: dict = {}

        def _send():
            resp = self.client.post_feedback(payload)
            if isinstance(resp, dict):
                got.update(resp)

        def _delivered():
            if hist is None or not ref:
                return
            cid = got.get("id")
            now = hist.mark_delivered(ref, cid if isinstance(cid, int) else None, payload.get("text", ""))
            if payload.get("audio_b64") and got.get("audio") is not True:
                # A central from before voice notes takes the report and ignores the clip.
                now = hist.mark_audio_lost(ref, "the feedback server did not keep the voice note "
                                                "(it may need an update)")
            if now is not None and now["note"] != now["sent_note"] and now["central_id"] is not None:
                self.post_feedback_note(ref)
        n = self._send_or_drop(path, "feedback job", _send,
                               also_drop={413: "too large", 415: "not an audio file central takes"},
                               on_sent=_delivered)
        if n == 0 and hist is not None and ref:
            hist.mark_refused(ref, "the feedback server refused this report")
        return n

    def _send_feedback_note(self, path, payload: dict) -> int:
        """A note added after the report was delivered. Nothing to send (the report is gone from
        the history, was never delivered, or central already has these words) removes the job."""
        hist, ref = self._feedback_history, payload.get("ref")
        if hist is None or not ref:
            self.outbox.remove(path)
            return 0
        entry = hist.get(ref)
        if entry is None or entry.get("central_id") is None or entry["note"] == entry.get("sent_note"):
            self.outbox.remove(path)
            return 0
        note, cid = entry["note"], int(entry["central_id"])

        def _noted():
            now = hist.mark_note_sent(ref, note)
            if now is not None and now["note"] != note:          # edited again while this one sent
                self.post_feedback_note(ref)
        n = self._send_or_drop(path, "feedback note (#%d)" % cid,
                               lambda: self.client.post_feedback_note(cid, note), on_sent=_noted)
        if n == 0:
            hist.mark_refused(ref, "the feedback server refused the note (it may need an update)")
        return n

    def _send_or_drop(self, path, what: str, send, *, also_drop: dict | None = None,
                      on_sent=None) -> int:
        """Send one best-effort job; returns 1 if it went, 0 if it was dropped.

        A reproducible client error (_DROP_STATUSES, plus this kind's `also_drop` {status: why})
        means central will NEVER accept the payload — 404/405 is a central not yet upgraded,
        400/410/422 a payload it refuses — so the job is removed instead of retried forever at
        the head of the queue. Dropped != sent. Anything else re-raises to flush()'s
        spill/break: transient failures (timeout, 5xx) retry, and 401/403 keep the job, because
        a bad token blocks every job with the same credentials and a token fix would deliver
        it. `on_sent` runs after the job is removed."""
        extra = also_drop or {}
        try:
            send()
        except Exception as e:
            response = getattr(e, "response", None)      # requests' HTTPError carries one
            status = getattr(response, "status_code", None)
            if status not in _DROP_STATUSES and status not in extra:
                raise
            why = (" — %s" % extra[status]) if status in extra else ""
            # Central's own sentence travels with a set-aside job (e.g. "frames_sha_mismatch: …"):
            # months later it is the only record of WHY this throw never went.
            try:
                detail = (str((response.json() or {}).get("detail") or "")[:200]
                          if response is not None else "")
            except Exception:  # noqa: BLE001 — no body, not JSON
                detail = ""
            if detail and not why:
                why = " — %s" % detail
            print("[central] setting aside %s (HTTP %s, reproducible%s)" % (what, status, why),
                  flush=True)
            # Never throw away data: a refused job is KEPT in outbox/orphaned/ (out of the queue,
            # so it cannot wall it off) with its frames moved off the ramdisk — a 4xx used to
            # delete the job and leave its frames on /dev/shm until a reboot wiped them.
            try:
                # Set aside whatever its state: the frames are kept even if the save never finished.
                self._spill_to_disk(self.outbox.load(path), path, require_saved=False)
            except Exception as spill_err:              # the set-aside must still happen
                print("[central] could not spill refused job %s (%s)" % (Path(path).name, spill_err),
                      flush=True)
            self.outbox.set_aside(path, "refused: HTTP %s%s" % (status, why))
            return 0
        self.outbox.remove(path)
        if on_sent is not None:
            on_sent()
        return 1

    def relieve_ramdisk(self, min_free: float | None = None) -> int:
        """Move queued throws' frames from the ramdisk to durable storage, oldest first, until at
        least `min_free` (default RAMDISK_MIN_FREE) of the ramdisk is free. Only frames that are
        fully saved move (a reference, or a throw with its label.json); returns how many moved.
        Called before every upload pass, and by /game/new when a frame could not be written."""
        floor = RAMDISK_MIN_FREE if min_free is None else min_free
        moved = 0
        for p in self.outbox.pending():
            try:
                job = self.outbox.load(p)
            except (OSError, ValueError):
                continue
            if job.get("kind") != "throw":
                continue
            td = Path(job["payload"]["throw_dir"])
            meta = job["payload"].get("meta") or {}
            if meta.get("update") or not self._on_ramdisk(td):
                continue
            if not _is_saved(job):
                continue                                   # still being saved: never copy half a throw
            try:
                du = shutil.disk_usage(td)
            except OSError:
                continue
            if du.free >= floor * du.total:
                break
            self._spill_to_disk(job, p)
            moved += 1
        if moved:
            print("[central] ramdisk low: moved %d queued throw(s) to durable storage" % moved,
                  flush=True)
        return moved

    @staticmethod
    def _queued_long_enough(path) -> bool:
        try:
            return time.time() - Path(path).stat().st_mtime >= ORPHAN_AFTER_S
        except OSError:
            return False

    def _save_incomplete(self, path, td, meta: dict) -> bool:
        """A queued throw whose folder exists but still has no label.json ORPHAN_AFTER_S after queueing
        never finished saving, and never will: a frame write failed part-way (a full ramdisk), or
        its folder was copied mid-save. Uploading it would give central a dart with a camera
        missing; waiting kept it "pending" forever (60 such jobs, each with 0-2
        of 3 camera frames, held the upload counter at 60). Set it aside — kept with whatever
        frames it has, moved off the ramdisk, never uploaded. True when it was set aside."""
        if not self._queued_long_enough(path):
            return False
        try:
            self._spill_to_disk(self.outbox.load(path), path, require_saved=False)
        except Exception as e:                          # the set-aside must still happen
            print("[central] could not spill incomplete throw %s (%s)" % (Path(path).name, e), flush=True)
        self.outbox.set_aside(path, "save_incomplete")
        print("[central] throw job set aside: its save never finished (%s, capture_id=%s)"
              % (td, meta.get("capture_id")), flush=True)
        return True

    def _frames_gone_for_good(self, path, td, meta: dict) -> bool:
        """A queued throw whose frame folder is gone, ORPHAN_AFTER_S after queueing: set it aside
        (kept, never deleted) so it stops reading as pending forever. True when it was set aside."""
        if not self._queued_long_enough(path):
            return False
        self.outbox.set_aside(path, "frames_gone")
        print("[central] throw job set aside: frames gone (%s, capture_id=%s)"
              % (td, meta.get("capture_id")), flush=True)
        return True

    def _on_ramdisk(self, td: Path) -> bool:
        """True when td exists on a different filesystem than the durable outbox (the ramdisk)."""
        try:
            return td.exists() and td.stat().st_dev != self.outbox.dir.stat().st_dev
        except OSError:
            return False

    def _spill_all_pending(self, skip=None) -> int:
        """Copy the frames of EVERY still-queued ramdisk-staged throw to durable storage.

        Data safety must not depend on the queue reaching a job. _spill_to_disk is a no-op
        for anything already on durable storage, so this is cheap and idempotent."""
        n = 0
        for p in self.outbox.pending():
            if skip is not None and p == skip:
                continue
            try:
                self._spill_to_disk(self.outbox.load(p), p)
                n += 1
            except Exception as e:                     # one unreadable job must not stop the rest
                print("[central] could not spill queued job %s (%s: %s)"
                      % (Path(p).name, type(e).__name__, str(e)[:120]), flush=True)
        return n

    def _spill_to_disk(self, job: dict, path, require_saved: bool = True) -> None:
        """If an un-sent throw's frames are still only on a ramdisk, copy them to durable storage
        (next to the outbox) and re-point the job, so an offline reboot can't lose them. The ramdisk
        is detected by filesystem device id (st_dev) — robust to any tmpfs mount, not a hardcoded
        /dev/shm path string.

        A throw that is not fully saved yet (no label.json) is NOT copied: the copy would freeze it
        half-written — and the ramdisk original, which the save thread is still filling, is deleted
        right after. It stays on the ramdisk and is copied on a later pass once saved. Only a job
        being set aside (it will never send) is copied as it is (`require_saved=False`)."""
        if job.get("kind") != "throw":
            return
        td = Path(job["payload"]["throw_dir"])
        if not self._on_ramdisk(td):
            return                                         # already durable, moved, or gone
        if require_saved and not _is_saved(job):
            return                                         # still being saved: never copy half a throw
        cid = job["payload"].get("meta", {}).get("capture_id") or td.name
        dest = self.outbox.dir.parent / "spill" / cid
        # Copy into `.partial` and rename into place, so `dest` existing MEANS a complete copy: a
        # copytree that died halfway (SD full, I/O error) used to leave `dest` behind, and every
        # later spill returned early on it while the job still pointed at the ramdisk.
        if not dest.exists():
            tmp = dest.with_name(dest.name + ".partial")
            try:
                shutil.rmtree(tmp, ignore_errors=True)
                shutil.copytree(td, tmp)
                tmp.rename(dest)
            except Exception as e:
                shutil.rmtree(tmp, ignore_errors=True)
                print("[central] spill failed for %s (%s: %s) — frames are still only on the "
                      "ramdisk; retrying next flush" % (cid, type(e).__name__, str(e)[:120]),
                      flush=True)
                return
        try:
            kept = self.outbox.change(path, lambda now: {**now, "payload": {**now["payload"], "throw_dir": str(dest)}})
        except Exception as e:
            print("[central] spill of %s copied but the job was not re-pointed (%s: %s)"
                  % (cid, type(e).__name__, str(e)[:120]), flush=True)
            return
        if kept is None:
            return                                         # sent or set aside while the copy was made
        job["payload"]["throw_dir"] = str(dest)            # retry now reads the durable copy
        # The job now points at the durable copy, so the ramdisk original is only taking space.
        # It used to stay until a reboot: every spill leaked its frames on /dev/shm.
        shutil.rmtree(td, ignore_errors=True)


class NullCentral:
    """Default submitter when no central server is configured (local-only play).
    (Named _NoCentral before the 0.5.x decomposition.)

    The same surface as Submitter, signature for signature (test_null_central_matches_submitter
    pins it): a wrong-arity call must fail here too, not only once a rig has a central."""
    configured = False                      # no central: callers say so instead of pretending
    rejected: str = ""                      # never rejected: there is nobody to refuse us
    locked: str = ""                        # never locked: there is no key to be missing
    # Why a board WITH a central address plays local-only this run (sign-up failed at start); ""
    # on a board with no address. Said on the status line. Retention ignores it.
    unconnected: str = ""

    def attach_stats(self, store) -> None: return None
    def attach_elog(self, elog) -> None: return None
    def submit_throw(self, meta: dict, throw_dir: str) -> None: return None
    def post_health(self, payload: dict) -> None: return None
    def post_events(self, payload: dict) -> None: return None
    def post_feedback(self, payload: dict) -> None: return None
    def post_feedback_note(self, ref: str) -> None: return None
    def attach_feedback_history(self, history) -> None: return None
    def post_highscore(self, payload: dict) -> None: return None
    def post_elo(self, payload: dict) -> None: return None
    def post_calibration(self, payload: dict) -> None: return None
    def post_identity_claim(self, player_id: str) -> None: return None
    def get_elo_match(self, run_id: str) -> dict | None: return None
    def prove_identities(self) -> None: return None
    def post_identity_unprove(self, npub: str) -> None: return None
    def drop_unprove(self, npub: str) -> int: return 0
    def asked_for(self) -> str: return ""
    def waiting_names(self) -> list[tuple[str, str | None]]: return []
    def hold_player(self, name: str, npub: str | None, old_names: Iterable[str] = ()) -> int: return 0
    def keep_off_global(self, name: str, npub: str | None, old_names: Iterable[str] = ()) -> int: return 0
    def restore_identity(self, identity) -> dict: raise RuntimeError("no central configured")
    def read_orientation(self, images: dict) -> dict: return {}
    def get_leaderboard(self, mode: str, limit: int = 20, tag: str | list[str] | None = None,
                        scope: str | None = None, since: float | None = None) -> list: return []
    def get_big_visits(self, *, scope: str, tag: str | None = None, since: float | None = None,
                       player: str | None = None, player_key: str | None = None,
                       limit: int = 50) -> list | None: return None
    def get_big_photo(self, capture_id: str, camera: str) -> bytes | None: return None
    def known_capability(self, name: str) -> bool | None: return None
    def list_models(self) -> list | None: return None      # no central -> no registry to browse
    def get_profile(self, player: str) -> dict: return {}
    def get_match_average(self, player: str) -> dict | None: return None
    def get_elo(self, limit: int = 20) -> list: return []
    def wake(self) -> None: return None
    def flush(self, now: float | None = None) -> int: return 0
    def tick(self, now: float | None = None) -> int: return 0
    def relieve_ramdisk(self, min_free: float | None = None) -> int: return 0
    def pending(self) -> int: return 0
    def oldest_age_s(self) -> float | None: return None
