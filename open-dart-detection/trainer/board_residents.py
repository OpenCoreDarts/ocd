"""Board self-issued resident passes.

For each player key in ``identities/*.nsec`` (not a subdirectory, so ``identities/retired/``
and ``identities/before-rename/`` stay out), the board signs a kind-31210 with that player's key. The guest tag is the
board's own public key K. K never signs this event. The file is
``<out_dir>/residents/<sha256(npub)>.json``, separate from ``household/``.

A pass with 30 days or more left is left as it is. With less than 30 days left, and the
``.nsec`` still on disk, it is renewed. The previous signed event stays under ``earlier``.
A player whose ``.nsec`` is gone is not minted and not renewed, and an existing file is
not deleted. Ending that pass with a rig-signed 1703 is the outbox, not this module.

Nothing here creates K. Advertising the board key is what creates it.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
from collections.abc import Callable
from typing import Any

from trainer import guest_pass as gp
from trainer import identity, rig_key

RESIDENT_LIFE_S = 365 * 86400
RENEW_WITHIN_S = 30 * 86400
_CONSENT = "ocd-consent:v1:"


def resident_name(npub: str) -> str:
    """The file name under ``residents/``: sha256 of the bech32 npub, hex."""
    return hashlib.sha256(npub.encode("utf-8")).hexdigest() + ".json"


def names_from(ctx: object) -> Callable[[str, str], str]:
    """npub, file stem -> the name to sign. Shown binding, else a roster row, else the stem.

    A board-made key is included: this is every ``identities/*.nsec``, not the resident
    list that approves a household pass.
    """
    bindings = getattr(ctx, "bindings", None)
    roster = getattr(ctx, "roster", None)
    by_npub: dict[str, str] = {}
    try:
        rows = roster.recent(10_000) if roster is not None and hasattr(roster, "recent") else []
    except Exception:
        rows = []
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            npub = row.get("npub")
            name = row.get("name")
            if row.get("guest") or not isinstance(npub, str) or not isinstance(name, str):
                continue
            if name.strip():
                by_npub.setdefault(npub, name.strip())

    def name_of(npub: str, stem: str) -> str:
        shown: object = None
        if bindings is not None and hasattr(bindings, "display_of"):
            try:
                shown = bindings.display_of(npub)
            except Exception:
                shown = None
        if isinstance(shown, str) and shown.strip():
            return shown.strip()
        roster_name = by_npub.get(npub)
        if roster_name:
            return roster_name
        return stem

    return name_of


def ensure_for(ctx: Any, now: float) -> list[str]:
    """ensure() for a running board: only the players who said their games may be sent."""
    from trainer import send_consent
    stats = getattr(ctx, "stats", None)
    return ensure(ctx.out_dir, ctx.rig_id, now, name_of=names_from(ctx),
                  may=lambda npub: send_consent.shares_key(ctx, npub),
                  ended=getattr(stats, "pass_has_end", None))


def ensure(out_dir: str, rig_id: str, now: float, *,
           name_of: Callable[[str, str], str] | None = None,
           may: Callable[[str], bool] | None = None,
           ended: Callable[[str], bool] | None = None) -> list[str]:
    """Mint or renew one resident pass per player key on disk. Returns those npubs.

    ``may`` leaves out a player whose key may not sign for this board. A pass that was
    ``ended`` is not held any more: the player gets a new one.

    No key on disk, or no crypto: nothing is written and K is not created. A player key
    that is K itself is skipped (K does not sign a player pass).
    """
    try:
        key = rig_key.load(out_dir)
    except (OSError, ValueError):
        return []
    if key is None:
        return []
    rig_pk = key.pubkey
    held: list[str] = []
    for path in identity.key_files(out_dir):
        ident = identity.load_file(path)
        if ident is None:
            continue
        player_pk = ident.pubkey_xonly.hex()
        if player_pk == rig_pk:
            continue
        npub = ident.npub
        if may is not None and not may(npub):
            continue
        stem = os.path.basename(path)[:-len(".nsec")]
        name = _name(name_of, npub, stem)
        if not name:
            continue
        dest = os.path.join(out_dir, "residents", resident_name(npub))
        prior = _read(dest)
        if _still_good(prior, rig_pk, rig_id, now) and not _was_ended(prior, ended):
            held.append(npub)
            continue
        signed = _mint(ident, rig_pk, rig_id, name, now)
        if signed is None:
            continue
        try:
            gp.check_board_resident(signed, rig_pk=rig_pk, rig_id=rig_id)
        except gp.PassError:
            continue
        try:
            _store(dest, npub, name, signed, prior)
        except OSError:
            continue
        held.append(npub)
    return held


def _name(name_of: Callable[[str, str], str] | None, npub: str, stem: str) -> str:
    chosen = stem
    if name_of is not None:
        try:
            got = name_of(npub, stem)
        except Exception:
            got = stem
        if isinstance(got, str) and got.strip():
            chosen = got.strip()
    return chosen.strip()


def _mint(ident: identity.Identity, rig_pk: str, rig_id: str, name: str, now: float) -> dict | None:
    created = int(now)
    if created < 0:
        return None
    exp = created + RESIDENT_LIFE_S
    tags = gp.build_tags(
        secrets.token_hex(16), rig_pk, rig_id, exp, name, secrets.token_hex(16),
    )
    unsigned = {
        "kind": gp.KIND_PASS, "created_at": created, "content": _CONSENT + rig_pk, "tags": tags,
    }
    try:
        signed = identity.sign_event(ident, unsigned)
    except (OSError, ValueError):
        return None
    if not isinstance(signed, dict) or signed.get("pubkey") == rig_pk:
        return None
    return signed


def _still_good(prior: dict | None, rig_pk: str, rig_id: str, now: float) -> bool:
    if prior is None:
        return False
    evt = prior.get("event")
    if not isinstance(evt, dict):
        return False
    try:
        passed = gp.check_board_resident(evt, rig_pk=rig_pk, rig_id=rig_id)
    except gp.PassError:
        return False
    if passed.exp is None:
        return False
    return (passed.exp - now) >= RENEW_WITHIN_S


def _was_ended(prior: dict | None, ended: Callable[[str], bool] | None) -> bool:
    evt = (prior or {}).get("event")
    pass_id = evt.get("id") if isinstance(evt, dict) else None
    return ended is not None and isinstance(pass_id, str) and ended(pass_id)


def _read(path: str) -> dict | None:
    """The record, or a one-key dict holding the raw text when it is not an object.

    A missing file is None. Unreadable bytes are left for the caller to keep: a renew
    does not throw away what was there.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read()
    except OSError:
        return None
    try:
        rec = json.loads(raw)
    except ValueError:
        return {"_previous_text": raw}
    if isinstance(rec, dict):
        return rec
    return {"_previous_text": raw}


def _store(path: str, npub: str, name: str, event: dict, prior: dict | None) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    owned = {"npub", "name", "event", "earlier"}
    base = prior if isinstance(prior, dict) else {}
    rec = {k: v for k, v in base.items() if k not in owned}
    rec["npub"] = npub
    rec["name"] = name
    rec["event"] = event
    old = base.get("event")
    if isinstance(old, dict) and old is not event:
        earlier = base.get("earlier")
        kept: list[object] = list(earlier) if isinstance(earlier, list) else []
        if not isinstance(earlier, list) and "earlier" in base:
            kept.append(earlier)
        kept.append(old)
        rec["earlier"] = kept
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(rec, fh)
    os.replace(tmp, path)
