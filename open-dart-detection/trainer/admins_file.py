"""One reader for admins.json, shared by the trainer and ocd-dartswitch.

Stdlib only. A missing file is an open board that has never been settled.
A file that is there and cannot be read as this shape is damaged: the board
stays protected. A row the cleaner would drop is the same damage, because
dropping it can hide the only PIN or change who may act.
"""
from __future__ import annotations

import json

FILE = "admins.json"
# The trainer unit always starts with this data directory. ocd-dartswitch reads
# the same file, with no environment override.
DATA_DIR = "/var/lib/ocd-core"
ADMINS_PATH = DATA_DIR + "/" + FILE


def _owner_ok(owner) -> bool:
    return (isinstance(owner, dict) and isinstance(owner.get("npub"), str)
            and owner["npub"].startswith("npub1"))


def store_damaged(raw) -> bool:
    """True when `raw` is not an admins store this board can trust."""
    from trainer.admins import clean_verifier

    if not isinstance(raw, dict) or not isinstance(raw.get("admins"), list):
        return True
    if "owner" in raw and raw.get("owner") is not None and not _owner_ok(raw.get("owner")):
        return True
    seen = set()
    for row in raw["admins"]:
        if not (isinstance(row, dict) and isinstance(row.get("npub"), str)
                and row["npub"].startswith("npub1")):
            return True
        if row["npub"] in seen:
            return True
        seen.add(row["npub"])
        if "pin" in row and row["pin"] is not None and clean_verifier(row["pin"]) is None:
            return True
    return False


def file_protected(path) -> bool:
    """True when the file shows a PIN, or is there and damaged. Missing is open."""
    try:
        with open(path) as f:
            raw = json.load(f)
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    if store_damaged(raw):
        return True
    return any(isinstance(row, dict) and row.get("pin") for row in raw["admins"])
