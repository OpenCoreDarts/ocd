"""The board's own name: ONE source for every place the board says it.

`DT_BOARD_NAME` when it is set (blank counts as unset), else the board's rig id. Never the Pi's
hostname: most rigs keep the image's "autodarts", which is another product's name (player:
the image hostname is another product's name and is never shown) — a configured name or rig id that IS the hostname (or
`<hostname>.local`, any case) is passed over. The control API's hello, the guest challenge, the QR
fragment `n=`, the guest page and the LAN announcement all read it from here.
"""
from __future__ import annotations

import os
import socket

FALLBACK = "OCD board"


def _not_the_hostname(name: str | None) -> str:
    name = (name or "").strip()
    try:
        host = (socket.gethostname() or "").strip().lower()
    except OSError:
        host = ""
    if host and name.lower() in (host, host + ".local"):
        return ""
    return name


def board_name(rig_id: str | None) -> str:
    return (_not_the_hostname(os.environ.get("DT_BOARD_NAME")) or _not_the_hostname(rig_id)
            or FALLBACK)
