"""Rig-native blind A/B arm client.

Polls central for an active plan naming this rig, pre-stages BOTH arm models into a local cache
(a swap must never download during play), and exposes the desired arm through desired(). The
request path applies it at an idle boundary via ctx.maybe_apply_fieldab() — network lives only
on this thread; nothing here may ever block or delay play.

Participation (DT_FIELDAB gates construction in __main__): an explicit DT_FIELDAB wins. When it
is unset, the board participates only if its apt source for this repository lists the beta
component — the test fleet. A stable install, and a tree with no apt list, stays off. After that,
_stands_down still honours DT_MODEL_PIN, then the user's manual pref: the user always wins,
and participation resumes when the pref returns to stable.
"""
from __future__ import annotations

import hashlib
import os
import threading
import time

from trainer.model_pref import MANUAL
from trainer.model_version import sha256_ok, version_ok
from trainer.params import env_flag

# The sources file the installer writes for this repository's packages.
# Test boards list `beta` on that line; a stable install does not.
_APT_SOURCES = "/etc/apt/sources.list.d/ocdarts.list"


def _sources_list_beta(text: str) -> bool:
    """True when a deb line (or a deb822 Components line) lists the component `beta`.

    The component is a whole token after the suite. A host or a comment that contains
    the letters does not count, and options in [brackets] are not components.
    """
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.lower().startswith("components:"):
            if "beta" in line.split(":", 1)[1].split():
                return True
            continue
        if not line.lower().startswith("deb"):
            continue
        while "[" in line and "]" in line:
            line = line[:line.index("[")] + " " + line[line.index("]") + 1:]
        parts = line.split()
        # deb [uri suite components...] — components start at token 3
        if len(parts) >= 4 and "beta" in parts[3:]:
            return True
    return False


def tracks_beta(sources_text: str | None = None, path: str | None = None) -> bool:
    """Whether this board is enrolled for testing: its apt source lists `beta`.

    A missing file (from source, or no apt repo yet) is not enrolled. `sources_text`
    skips the disk read; otherwise `path` defaults to this repository's apt list.
    """
    if sources_text is None:
        try:
            with open(path or _APT_SOURCES, encoding="utf-8") as fh:
                sources_text = fh.read()
        except OSError:
            return False
    return _sources_list_beta(sources_text)


def fieldab_enabled(env: dict | None = None, sources_text: str | None = None,
                    path: str | None = None) -> bool:
    """Explicit DT_FIELDAB on or off wins. Unset, empty or unrecognised keeps the
    enrollment default: on when the board tracks beta, off otherwise."""
    return env_flag("DT_FIELDAB", tracks_beta(sources_text, path), env)


class FieldabClient:
    def __init__(self, base_url, token, rig_id, make_source, cache_dir, pref, pinned,
                 interval_s: float = 900.0, get_json=None, get_bytes=None):
        self.base = base_url.rstrip("/")
        self.token = token
        self.rig_id = rig_id
        self.make_source = make_source
        self.cache_dir = cache_dir
        self.pref = pref
        self.pinned = bool(pinned)
        self.interval = interval_s
        self._get_json = get_json or self._httpx_json
        self._get_bytes = get_bytes or self._httpx_bytes
        self._sources: dict = {}          # version -> loaded throw source (kept across checks)
        self._desired = None              # (fieldab_id, version) | None
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._last_check = 0.0

    # -- network (thread only) ------------------------------------------------
    def _headers(self):
        return {"Authorization": "Bearer %s" % self.token}

    def _httpx_json(self, url):
        import httpx
        r = httpx.get(url, headers=self._headers(), timeout=15.0)
        r.raise_for_status()
        return r.json()

    def _httpx_bytes(self, url):
        from trainer.model_sync import fetch_model
        status, content = fetch_model(url, self._headers())
        if content is None:
            raise RuntimeError("download %s" % ("too large" if status == 200 else "status %s" % status))
        return content

    # -- public ---------------------------------------------------------------
    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def wake_if_stale(self, min_gap_s: float = 60.0):
        """Between-games immediate check, bounded: at most one network poll a minute even when
        the idle /poll tick calls this continuously."""
        if time.time() - self._last_check >= min_gap_s:
            self._wake.set()

    def desired(self):
        """(fieldab_id, version, source) to serve, or None. None until BOTH arms are staged —
        an unswappable arm must not start a plan."""
        with self._lock:
            if self._desired is None:
                return None
            fid, ver = self._desired
            src = self._sources.get(ver)
            return (fid, ver, src) if src is not None else None

    # -- loop -----------------------------------------------------------------
    def _loop(self):
        try:
            self._check()
        except Exception as e:
            print("[fieldab] first check failed: %s" % e, flush=True)
        while True:
            self._wake.wait(self.interval)
            self._wake.clear()
            try:
                self._check()
            except Exception as e:
                print("[fieldab] poll failed: %s" % e, flush=True)

    def _stands_down(self):
        if self.pinned:
            return "DT_MODEL_PIN"
        if self.pref is not None and self.pref.mode == MANUAL:
            return "manual pref"
        return None

    def _check(self):
        self._last_check = time.time()
        why = self._stands_down()
        if why is not None:
            with self._lock:
                if self._desired is not None:
                    print("[fieldab] standing down (%s)" % why, flush=True)
                self._desired = None
            return
        body = self._get_json("%s/v1/fieldab/active?rig=%s" % (self.base, self.rig_id))
        if not body.get("active"):
            with self._lock:
                self._desired = None
            return
        ok = True
        for v in (body["version"], body["other_version"]):
            ok = self._ensure_staged(v) and ok
        with self._lock:
            self._desired = (body["fieldab_id"], body["version"]) if ok else None

    def _ensure_staged(self, version) -> bool:
        # The version is interpolated into the URL and the cache filename.
        if not version_ok(version):
            print("[fieldab] refusing version — skipping", flush=True)
            return False
        if version in self._sources:
            return True
        try:
            meta = self._get_json("%s/v1/models/%s" % (self.base, version))
            content = self._get_bytes("%s/v1/models/%s/file" % (self.base, version))
            sha = meta.get("sha256") if isinstance(meta, dict) else None
            digest = hashlib.sha256(content).hexdigest()
            if not sha256_ok(sha) or digest != str(sha).lower():
                print("[fieldab] sha missing or mismatch for %s — skipping" % version, flush=True)
                return False
            os.makedirs(self.cache_dir, exist_ok=True)
            path = os.path.join(self.cache_dir, "tipnet-%s.onnx" % version)
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(content)
            os.replace(tmp, path)
            self._sources[version] = self.make_source(path)
            print("[fieldab] staged arm model %s" % version, flush=True)
            return True
        except Exception as e:
            print("[fieldab] staging %s failed: %s" % (version, e), flush=True)
            return False
