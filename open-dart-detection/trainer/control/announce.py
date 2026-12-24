"""Announce the board on the LAN as `_opendarts._tcp` while the trainer runs.

Uses `avahi-publish-service` when the board has it (Raspberry Pi OS does); no new Python dependency.
Without avahi it does nothing — a controller app also scans the subnet for /api/control/v1/hello.
The announcement lives exactly as long as this process, so a stopped trainer is never announced.
"""
from __future__ import annotations

import shutil
import subprocess
import sys

SERVICE = "_opendarts._tcp"


class Announcer:
    def __init__(self, port: int, name: str, run=subprocess.Popen, which=shutil.which):
        self.port, self.name = int(port), str(name)[:60] or "OCD board"
        self._run, self._which = run, which
        self._proc = None

    def start(self) -> None:
        if not self._which("avahi-publish-service"):
            print("control: avahi-publish-service not found; not announced (the app scans instead)",
                  file=sys.stderr)
            return
        try:
            self._proc = self._run(["avahi-publish-service", self.name, SERVICE, str(self.port), "api=1"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            print("control: announce failed: %s" % e, file=sys.stderr)
            self._proc = None

    def stop(self) -> None:
        p, self._proc = self._proc, None
        if p is not None:
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                pass
