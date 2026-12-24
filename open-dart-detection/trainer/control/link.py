"""The board's control link: which one controller may drive it.

Consent rule: an unlinked board can be linked by any app on the LAN with no
tap; a linked board changes controller only through its controller (a hand-over with its token) or
after an Unlink. An Unlink without a token is the board's own Settings action. On a board with a
PIN it needs an admin's PIN. On a board with no PIN it is accepted from the LAN.

Only the token's sha256 is stored, in <out_dir>/control_link.json (0600). One lock: of two links at
once exactly one wins.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import threading
from typing import Callable

FILE = "control_link.json"


class Linked(Exception):
    """The board already has a controller and the caller did not present its token."""


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class LinkStore:
    def __init__(self, out_dir: str):
        self.path = os.path.join(out_dir, FILE)
        self._lock = threading.Lock()
        self._listeners: list[Callable[[dict], None]] = []
        self._data = self._load()

    def _load(self) -> dict:
        try:
            with open(self.path) as f:
                d = json.load(f)
            return d if isinstance(d, dict) and d.get("token_sha256") else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        d = os.path.dirname(self.path) or "."
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".control_link.")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(data, f)
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def state(self) -> dict:
        d = self._data
        return {"linked": bool(d), "controller_name": d.get("controller_name"),
                "controller_kind": d.get("controller_kind"), "linked_since": d.get("linked_since")}

    def check(self, presented: str | None) -> bool:
        h = self._data.get("token_sha256")
        return bool(h and presented and hmac.compare_digest(h, _sha(presented)))

    def on_change(self, cb: Callable[[dict], None]) -> None:
        self._listeners.append(cb)

    def _announce(self) -> None:
        st = self.state()
        for cb in list(self._listeners):
            try:
                cb(st)
            except Exception:
                pass      # a listener must never break a link

    def link(self, name: str, kind: str, presented: str | None) -> str:
        with self._lock:
            if self._data and not self.check(presented):
                raise Linked()
            token = secrets.token_urlsafe(32)
            self._data = {"controller_name": str(name)[:80], "controller_kind": str(kind)[:40],
                          "token_sha256": _sha(token),
                          "linked_since": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")}
            self._write(self._data)
        self._announce()
        return token

    def migrate(self, name: str, kind: str) -> str | None:
        """Link an already-paired controller on upgrade; a no-op when a link exists."""
        try:
            return self.link(name, kind, presented=None)
        except Linked:
            return None

    def unlink(self, presented: str | None, *, at_board: bool) -> bool:
        with self._lock:
            if not self._data:
                return False
            if not at_board and not self.check(presented):
                return False
            self._data = {}
            try:
                os.unlink(self.path)
            except OSError:
                pass
        self._announce()
        return True
