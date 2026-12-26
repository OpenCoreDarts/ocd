"""OTA model updates (no apt): ask the central registry what this board should be running, download
it, verify its sha, atomically replace the local weights, load the new source OFF the request path,
and hand it to the server to hot-swap when idle. Version is tracked in a `<weights>.version` sidecar
so it survives restarts.

**Two sources, one mechanism** (trainer/model_pref.py holds the choice):

- ``stable`` (default) — follow the promoted head, ``GET /v1/models/latest``. Publishing no longer
  moves this; someone has to promote on the registry server.
- ``manual`` — pin one published version by name, ``GET /v1/models/{version}``. The registry list
  is in the settings pane, so a candidate can be field-tested from the board itself instead of
  side-loading an .onnx over ssh (which is what this replaces).

Local hard lock (``DT_MODEL_PIN=1``, rig config file): freeze the installed weights outright. OTA
does not download or swap, and the in-app preference cannot override it — a field A/B must not be
ended by whoever walks up to the board. Central upload of throws is unaffected. A locked rig that
has NO model yet still fetches one: the lock freezes what you have, and freezing nothing is just a
rig that never scores.
"""
from __future__ import annotations

import hashlib
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from trainer.model_pref import MANUAL, ModelPref
from trainer.model_version import sha256_ok, version_ok
from trainer.params import env_flag


def model_pin_enabled(env: dict | None = None) -> bool:
    """True when local config freezes the installed model (no OTA pull)."""
    return env_flag("DT_MODEL_PIN", False, env)


# A board's model is about 1 MB. Anything far beyond that is not one, and is not read into memory.
MODEL_MAX = 64 * 1024 * 1024


def fetch_model(url: str, headers: dict, timeout: float = 120.0) -> tuple[int, bytes | None]:
    """(status, the file). None instead of the file for any other status than 200, and for a file
    larger than MODEL_MAX."""
    import httpx
    with httpx.stream("GET", url, headers=headers, timeout=timeout) as r:
        if r.status_code != 200:
            return r.status_code, None
        buf = bytearray()
        for chunk in r.iter_bytes():
            buf.extend(chunk)
            if len(buf) > MODEL_MAX:
                return r.status_code, None
        return r.status_code, bytes(buf)


def load_model(load: Callable[[str], Any], path: str, packaged: str) -> tuple[Any, str]:
    """The model at `path`, or the packaged one when that file cannot be loaded: a broken download must
    not keep the board from starting. The broken file stays beside it under another name and without
    a version, so the next check downloads it again. Returns the source and the file it came from."""
    try:
        return load(path), path
    except Exception as err:
        if path == packaged or not os.path.exists(packaged):
            raise
        try:
            source = load(packaged)
        except Exception:
            raise err from None                 # not the model's fault: say what went wrong first
        print("[trainer] the downloaded model does not load (%s: %s), using the packaged one"
              % (type(err).__name__, str(err)[:160]), flush=True)
        try:
            os.replace(path, path + ".broken")
            Path(path + ".version").unlink(missing_ok=True)
        except OSError as e:
            print("[trainer] could not move the broken model away: %s" % e, flush=True)
        return source, packaged


class ModelSync:
    def __init__(self, base_url: str, token: str, model_path: str, on_ready, make_source,
                 interval_s: float = 900.0, pinned: bool = False, pref: ModelPref | None = None):
        self.base = base_url.rstrip("/")
        self.token = token
        self.model_path = Path(model_path)
        self.version_path = Path(str(model_path) + ".version")
        self.on_ready = on_ready            # callback(source, version) — loaded, awaiting hot-swap
        self.make_source = make_source      # callable(path) -> throw source (ModelThrowSource)
        self.interval = interval_s
        self.pinned = bool(pinned)
        self.pref = pref
        # Set by /models/select so a switch is visible in seconds. Waiting on it instead of
        # sleeping means the player does not stare at an unchanged screen for a poll interval
        # and conclude the button is broken.
        self._wake = threading.Event()

    def current_version(self) -> str:
        try:
            return self.version_path.read_text().strip()
        except Exception:
            return "unknown"

    def pin_binds(self) -> bool:
        """The pin freezes what we HAVE — so it only binds once something is installed.

        With nothing to freeze it would strand the rig with no model and no way to get one: the
        exact silent brick `_loop`'s first check exists to prevent (see below). An env copied off a
        pinned rig onto a fresh board is all it takes. So a pinned rig with no weights still fetches
        ONE model, and the pin binds from then on."""
        return self.pinned and self.current_version() != "unknown"

    def start(self):
        if self.pin_binds():
            print("[modelsync] PINNED (DT_MODEL_PIN) — OTA disabled; keeping local %s (%s)"
                  % (self.model_path, self.current_version()), flush=True)
            return
        if self.pinned:
            print("[modelsync] PINNED (DT_MODEL_PIN) but no local model yet — fetching one first, "
                  "then the pin takes effect", flush=True)
        threading.Thread(target=self._loop, daemon=True).start()

    def wake(self):
        """Run a check now instead of at the next interval — called when the preference changes."""
        self._wake.set()

    def _loop(self):
        # A rig with NO model at all must not wait a full poll interval (15 min) to get one. It has
        # no dart detection until then, the UI hides the Detect button, and nothing explains why —
        # which is what happens on a brand-new board: three cameras running, no model, no clue.
        # So: check IMMEDIATELY when we have nothing, then settle into the normal interval.
        if self.current_version() == "unknown":
            try:
                self._check()
            except Exception as e:
                print("[modelsync] first check failed: %s" % e, flush=True)
        while True:
            # wait(), not sleep(): one check per interval as before, but /models/select can cut the
            # wait short. Returns True when woken, which we don't care about — either way we check.
            self._wake.wait(self.interval)
            self._wake.clear()
            try:
                self._check()
            except Exception as e:
                print("[modelsync] poll failed: %s" % e, flush=True)

    def _target(self, h) -> tuple[str, str, str]:
        """(version, sha256, file_url) this board should be running, per the current preference.

        Manual asks for one named version, so an unknown/withdrawn name 404s here and the poll just
        fails and retries — the rig keeps the model it already has rather than falling back to
        stable, because silently un-pinning a board mid-A/B is worse than staying put.
        """
        import httpx
        if self.pref is not None and self.pref.mode == MANUAL and self.pref.version:
            # The id is interpolated into the URL. A stored path is not requested.
            if not version_ok(self.pref.version):
                return "", "", ""
            url = "%s/v1/models/%s" % (self.base, self.pref.version)
            resp = httpx.get(url, headers=h, timeout=10.0)
            self._require_ok(resp)
            meta = resp.json()
            return meta.get("version") or "", meta.get("sha256") or "", url + "/file"
        resp = httpx.get("%s/v1/models/latest" % self.base, headers=h, timeout=10.0)
        self._require_ok(resp)
        meta = resp.json()
        return (meta.get("version") or "", meta.get("sha256") or "",
                "%s/v1/models/latest/file" % self.base)

    @staticmethod
    def _require_ok(resp) -> None:
        """A non-200 registry response is a failure, not a model description."""
        status = getattr(resp, "status_code", None)
        if status != 200:
            raiser = getattr(resp, "raise_for_status", None)
            if callable(raiser):
                raiser()
            raise RuntimeError("registry status %s" % status)
        raiser = getattr(resp, "raise_for_status", None)
        if callable(raiser):
            raiser()

    def _check(self):
        if self.pin_binds():        # defense in depth: never replace a locked model
            return
        h = {"Authorization": "Bearer %s" % self.token}
        ver, sha, file_url = self._target(h)
        # An id that is not a registry version is not downloaded and not recorded.
        if not version_ok(ver) or ver == self.current_version():
            return
        # No digest means the bytes cannot be checked. Do not write them.
        if not sha256_ok(sha):
            print("[modelsync] sha missing — skipping", flush=True)
            return
        print("[modelsync] new model %s (have %s) — downloading" % (ver, self.current_version()), flush=True)
        status, content = fetch_model(file_url, h)
        if content is None:
            print("[modelsync] download %s — skipping"
                  % ("too large" if status == 200 else "status %s" % status), flush=True)
            return
        if hashlib.sha256(content).hexdigest() != str(sha).lower():
            print("[modelsync] sha mismatch — skipping", flush=True)
            return
        # Load it BEFORE it takes the installed model's place, and off the request path. A file that
        # does not load would stop the next start. And a board without a calibration cannot load any
        # model yet: with the version already recorded, the next check would skip this one for good.
        tmp = str(self.model_path) + ".tmp.onnx"        # the extension picks the loader
        os.makedirs(os.path.dirname(str(self.model_path)) or ".", exist_ok=True)
        try:
            with open(tmp, "wb") as f:
                f.write(content)
            src = self.make_source(tmp)
            # No version while the two files do not belong together: a stop in between must not leave the new
            # model under the old one's version. Without a version the next check fetches it again.
            self.version_path.unlink(missing_ok=True)
            os.replace(tmp, self.model_path)            # atomic; survives restart
        finally:
            Path(tmp).unlink(missing_ok=True)
        self.version_path.write_text(ver)
        self.on_ready(src, ver)
        print("[modelsync] loaded model %s — pending hot-swap when idle" % ver, flush=True)
