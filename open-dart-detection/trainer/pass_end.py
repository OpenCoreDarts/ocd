"""Pass ends (kind 1703) and board-key retirement (kind 1716).

Stored in the signed-event ledger and queued. Nothing here sends. A
``delegation_end`` job is ``{"end": <1703>}`` and is enqueued with the default
ordering: ``first`` stays false and ``at`` stays unset, so the file name is the
current epoch milliseconds. Jobs already on disk have an earlier name, so the
end sorts after that pass's pending results. A ``rig_key_bind`` job is
``{"retirement": <1716>}`` with ``first=True``, so it sorts ahead of every
normal job, including those ends. The kind-27235 bind proof is not in the job:
it is signed when the job is sent, so its clock window still holds.

``1716.created_at`` is ``max(now, the newest created_at of this K's own 1701
and 1706)``. A kind-1703 just signed at ``now`` does not move that
floor.
"""
from __future__ import annotations

import json
import os
import time

from trainer import board_residents, identity, ocd_verify, rig_key
from trainer.ocd_verify import RulesError, consent_of
from trainer.outbox import Outbox

JOB_END = "delegation_end"
JOB_BIND = "rig_key_bind"
_RESULT_KINDS = (1701, 1706)


class PassEndError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def attach(ctx: object) -> None:
    """Wire guest confirm/end to a board-signed 1703. Safe to call once at startup."""
    guests = getattr(ctx, "guests", None)
    if guests is None:
        return

    def ended(evt: dict, now: float) -> None:
        board_end(ctx, evt, now)

    def replaced(npub: str, keep: str, now: float) -> None:
        end_for_npub(ctx, npub, now, keep=keep)

    guests.on_pass_ended = ended
    guests.on_pass_replaced = replaced


def outbox_of(ctx: object) -> Outbox:
    """The board's outbox. A submitter that has one wins; otherwise one on ``out_dir``."""
    sub = getattr(ctx, "submitter", None)
    box = getattr(sub, "outbox", None)
    if isinstance(box, Outbox):
        return box
    held = getattr(ctx, "_pass_outbox", None)
    if isinstance(held, Outbox):
        return held
    root = _out_dir(ctx)
    made = Outbox(root)
    setattr(ctx, "_pass_outbox", made)
    return made


def board_end(ctx: object, pass_evt: object, now: float) -> dict | None:
    """One board-signed 1703 for a live consent pass naming this K, or None.

    Play-only (empty content), a pass whose consent names another key, an expired
    pass, another board's venue, and a pass that already has a 1703 are skipped.
    The event is stored, then queued if that id is not already a pending job.
    """
    if not isinstance(pass_evt, dict):
        return None
    key = _live_key(ctx)
    if key is None:
        return None
    try:
        named = consent_of(pass_evt.get("content"))
    except RulesError:
        return None
    if named is None or named != key.pubkey:
        return None
    venue = _tag(pass_evt.get("tags"), "venue")
    rig = getattr(ctx, "rig_id", None)
    if venue is None or not isinstance(rig, str) or venue != rig:
        return None
    exp = _expiration(pass_evt.get("tags"))
    if exp is not None and exp <= int(now):
        return None
    pass_id = pass_evt.get("id")
    if not isinstance(pass_id, str) or len(pass_id) != 64:
        return None
    stats = _stats(ctx)
    if stats is None or stats.pass_has_end(pass_id):
        return None
    created = max(int(now), _created(pass_evt))
    if created < 0:
        return None
    try:
        event = key.sign(1703, [["e", pass_id], ["venue", venue]], "", created)
    except ValueError:
        return None
    try:
        ocd_verify.check_pass_end(event, pass_evt)
    except RulesError:
        return None
    try:
        stats.add_signed_event(event, received_ts=float(now), source="local")
    except RulesError:
        return None
    _queue(ctx, JOB_END, "end", event)
    return event


def accept_player_end(ctx: object, evt: object, now: float) -> dict:
    """A phone's own 1703 on the LAN. Stops the pass and queues that exact event.

    ``|now - created_at| <= 120``, the signer is the pass's signer, and the event
    is accepted once. A second post is ``replayed``. This does not add a
    board-signed 1703 beside it.
    """
    guests = getattr(ctx, "guests", None)
    if guests is None or not isinstance(evt, dict):
        raise PassEndError("bad_event")
    try:
        checked = ocd_verify.check_event(evt, kinds={1703})
    except RulesError:
        raise PassEndError("bad_event") from None
    if checked.get("content") != "":
        raise PassEndError("bad_event")
    pass_id = _tag(checked.get("tags"), "e")
    if pass_id is None:
        raise PassEndError("bad_event")
    entry = guests.entry_by_event(pass_id)
    if entry is None:
        raise PassEndError("unknown_pass")
    pass_evt = guests.event(entry.grant_id)
    if not isinstance(pass_evt, dict):
        raise PassEndError("unknown_pass")
    signer = checked.get("pubkey")
    if not isinstance(signer, str) or signer != pass_evt.get("pubkey"):
        raise PassEndError("wrong_signer")
    try:
        ocd_verify.check_pass_end(checked, pass_evt)
    except RulesError as e:
        raise PassEndError(e.code) from None
    created = checked.get("created_at")
    if type(created) is not int or abs(float(now) - created) > 120:
        raise PassEndError("stale")
    end_id = checked.get("id")
    if not isinstance(end_id, str):
        raise PassEndError("bad_event")
    stats = _stats(ctx)
    if stats is None:
        raise PassEndError("bad_event")
    if stats.has_signed_id(end_id) or stats.pass_has_end(pass_id):
        raise PassEndError("replayed")
    try:
        inserted = stats.add_signed_event(checked, received_ts=float(now), source="local")
    except RulesError:
        raise PassEndError("bad_event") from None
    if not inserted or guests.remember_end(end_id, now):
        raise PassEndError("replayed")
    _queue(ctx, JOB_END, "end", checked)
    if entry.ended_ts is None:
        guests.end(entry.grant_id, now)
    return checked


def end_for_npub(ctx: object, npub: str | None, now: float, *, keep: str = "") -> list[dict]:
    """Board-sign a 1703 for each live consent pass of this npub, except ``keep``."""
    if not isinstance(npub, str) or not npub:
        return []
    signed: list[dict] = []
    for evt in _events_of(ctx, npub):
        eid = evt.get("id")
        if isinstance(eid, str) and eid == keep:
            continue
        got = board_end(ctx, evt, now)
        if got is not None:
            signed.append(got)
    return signed


def end_resident(ctx: object, npub: str | None, now: float) -> list[dict]:
    """End the passes this board signed for a resident. A pass from their own phone stays: it lets
    them play here."""
    found = _resident_events(ctx, npub) if isinstance(npub, str) and npub else []
    return [got for got in (board_end(ctx, evt, now) for evt in found) if got is not None]


def end_if_key_gone(ctx: object, npub: str | None, now: float) -> list[dict]:
    """End that resident's consent passes once no ``identities/*.nsec`` still holds the npub.

    A rename writes the same key under the new name before it drops the old file, so
    the pass stays. A key moved to ``identities/retired/`` is gone from ``key_files``.
    """
    if not isinstance(npub, str) or not npub:
        return []
    root = _out_dir(ctx)
    for path in identity.key_files(root):
        held = identity.load_file(path)
        if held is not None and held.npub == npub:
            return []
    return end_for_npub(ctx, npub, now)


def replace_board_key(ctx: object, now: float | None = None) -> dict[str, object]:
    """Old K ends every live consent pass, then retires in favour of a new K.

    The new key is not installed as ``.rig-key`` until the 1716 is stored. A call
    that finds that 1716 and still has the old key live finishes the swap and does
    not sign a second retirement.
    """
    now_f = time.time() if now is None else float(now)
    root = _out_dir(ctx)
    try:
        key = rig_key.load(root)
    except (OSError, ValueError):
        raise PassEndError("no_key") from None
    if key is None:
        raise PassEndError("no_key")
    stats = _stats(ctx)
    if stats is None:
        raise PassEndError("no_key")
    found = stats.retirement_by(key.pubkey)
    if found is not None:
        new_pk = _named_key(found)
        if new_pk is None:
            raise PassEndError("no_key")
        _adopt(root, new_pk)
        _mark(ctx, key.pubkey, now_f)
        renew_residents(ctx, now_f)
        _queue(ctx, JOB_BIND, "retirement", found, first=True)
        return {"ok": True, "resumed": True, "ends": 0, "pubkey": new_pk}
    ends = _end_naming(ctx, key.pubkey, now_f)
    new_pk, _retirement = _sign_retirement(ctx, key, now_f)
    _adopt(root, new_pk)
    _mark(ctx, key.pubkey, now_f)
    renew_residents(ctx, now_f)
    return {"ok": True, "resumed": False, "ends": len(ends), "pubkey": new_pk}


def _end_naming(ctx: object, old_pk: str, now: float) -> list[dict]:
    signed: list[dict] = []
    for evt in _all_passes(ctx):
        got = board_end(ctx, evt, now)
        if got is not None and got.get("pubkey") == old_pk:
            signed.append(got)
    _mark(ctx, old_pk, now)
    return signed


def _sign_retirement(ctx: object, key: rig_key.RigKey, now: float) -> tuple[str, dict]:
    """Stage the next key, then let the still-live key sign the 1716.

    Staging first means a crash after the file exists and before the 1716 reuses
    that file. ``load`` still returns the old key until ``adopt_next``.
    """
    root = _out_dir(ctx)
    rig = getattr(ctx, "rig_id", None)
    if not isinstance(rig, str) or not rig:
        raise PassEndError("no_key")
    try:
        nxt = rig_key.stage_next(root)
    except (OSError, ValueError):
        raise PassEndError("no_key") from None
    if nxt.pubkey == key.pubkey:
        raise PassEndError("no_key")
    stats = _stats(ctx)
    if stats is None:
        raise PassEndError("no_key")
    newest = stats.newest_created_at(key.pubkey, _RESULT_KINDS)
    created = int(now) if newest is None else max(int(now), newest)
    if created < 0:
        raise PassEndError("no_key")
    try:
        event = key.sign(1716, [["p", nxt.pubkey], ["venue", rig]], "", created)
    except ValueError:
        raise PassEndError("no_key") from None
    try:
        ocd_verify.check_retirement(
            event, old_k=key.pubkey, rig_id=rig,
            max_result_ts=newest,
        )
    except RulesError:
        raise PassEndError("no_key") from None
    try:
        stats.add_signed_event(event, received_ts=float(now), source="local")
    except RulesError:
        raise PassEndError("no_key") from None
    _queue(ctx, JOB_BIND, "retirement", event, first=True)
    return nxt.pubkey, event


def _mark(ctx: object, old_pk: str, now: float) -> None:
    """Stop games on consent passes naming ``old_pk``, and flag phone Home passes."""
    guests = getattr(ctx, "guests", None)
    if guests is None:
        return
    rows = []
    stored = getattr(guests, "_guests", None), getattr(guests, "_household", None)
    for group in stored:
        if isinstance(group, dict):
            rows.extend(group.values())
    for g in rows:
        evt = guests.event(g.grant_id)
        if not isinstance(evt, dict) or not _names(evt, old_pk):
            continue
        if g.ended_ts is None and g.aside is None:
            guests.end(g.grant_id, now)
        if g.permanent:
            guests.mark_rescan_key(g.grant_id)


def renew_residents(ctx: object, now: float) -> None:
    """Mint or renew the resident passes. Without a board key nothing is written and none is made."""
    if not isinstance(getattr(ctx, "rig_id", None), str) or not isinstance(getattr(ctx, "out_dir", None), str):
        return
    try:
        board_residents.ensure_for(ctx, now)
    except OSError:
        return


def _adopt(root: str, new_pk: str) -> None:
    try:
        rig_key.adopt_next(root, new_pk)
    except (OSError, ValueError):
        raise PassEndError("no_key") from None


def _queue(ctx: object, kind: str, field: str, event: dict, *, first: bool = False) -> None:
    """Queue ``event`` unless a pending job of ``kind`` already carries its id.

    ``delegation_end`` uses the defaults (not ``first``, not a backdated ``at``).
    """
    eid = event.get("id")
    box = outbox_of(ctx)
    if isinstance(eid, str) and _pending_has(box, kind, eid):
        return
    if first:
        box.enqueue(kind, {field: event}, first=True)
    else:
        # The end of a pass names its player: it is for the server that knows the pass.
        ask = getattr(getattr(ctx, "submitter", None), "asked_for", None)
        box.enqueue(kind, {field: event}, asked=ask() if callable(ask) else "")


def _pending_has(box: Outbox, kind: str, event_id: str) -> bool:
    for path in box.pending():
        try:
            job = box.load(path)
        except (OSError, ValueError):
            continue
        if job.get("kind") != kind:
            continue
        payload = job.get("payload")
        if not isinstance(payload, dict):
            continue
        body = payload.get("end") if kind == JOB_END else payload.get("retirement")
        if isinstance(body, dict) and body.get("id") == event_id:
            return True
    return False


def _all_passes(ctx: object) -> list[dict]:
    found: list[dict] = []
    guests = getattr(ctx, "guests", None)
    if guests is not None and hasattr(guests, "stored_events"):
        found.extend(guests.stored_events())
    found.extend(_resident_events(ctx, None))
    return found


def _events_of(ctx: object, npub: str) -> list[dict]:
    found: list[dict] = []
    guests = getattr(ctx, "guests", None)
    if guests is not None and hasattr(guests, "stored_events"):
        for evt in guests.stored_events():
            if _npub_of(evt) == npub:
                found.append(evt)
    found.extend(_resident_events(ctx, npub))
    return found


def _resident_events(ctx: object, npub: str | None) -> list[dict]:
    root = getattr(ctx, "out_dir", None)
    if not isinstance(root, str) or not root:
        return []
    folder = os.path.join(root, "residents")
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    out: list[dict] = []
    for name in names:
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                rec = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict):
            continue
        if npub is not None and rec.get("npub") != npub:
            continue
        evt = rec.get("event")
        if isinstance(evt, dict):
            out.append(evt)
        earlier = rec.get("earlier")
        if isinstance(earlier, list):
            for item in earlier:
                if isinstance(item, dict):
                    out.append(item)
    return out


def _names(evt: dict, rig_pk: str) -> bool:
    try:
        return consent_of(evt.get("content")) == rig_pk
    except RulesError:
        return False


def _npub_of(evt: dict) -> str | None:
    pub = evt.get("pubkey")
    if not isinstance(pub, str) or len(pub) != 64:
        return None
    try:
        return identity.bech32_encode("npub", bytes.fromhex(pub))
    except ValueError:
        return None


def _named_key(evt: dict) -> str | None:
    raw = _tag(evt.get("tags"), "p")
    if raw is None or len(raw) != 64:
        return None
    return raw


def _tag(tags: object, name: str) -> str | None:
    if not isinstance(tags, list):
        return None
    for tag in tags:
        if isinstance(tag, list) and len(tag) >= 2 and tag[0] == name and isinstance(tag[1], str):
            return tag[1]
    return None


def _expiration(tags: object) -> int | None:
    raw = _tag(tags, "expiration")
    if raw is None or not raw.isdigit():
        return None
    return int(raw)


def _created(evt: dict) -> int:
    raw = evt.get("created_at")
    if type(raw) is int and raw >= 0:
        return raw
    return 0


def _live_key(ctx: object) -> rig_key.RigKey | None:
    try:
        return rig_key.load(_out_dir(ctx))
    except (OSError, ValueError):
        return None


def _stats(ctx: object):
    stats = getattr(ctx, "stats", None)
    if stats is None or not hasattr(stats, "add_signed_event"):
        return None
    return stats


def _out_dir(ctx: object) -> str:
    root = getattr(ctx, "out_dir", None)
    if not isinstance(root, str) or not root:
        raise PassEndError("no_key")
    return root
