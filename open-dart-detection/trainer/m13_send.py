"""Sending the signed-result jobs, and which seats stay off Global and Ranked.

The three new outbox kinds are ``rig_key_bind``, ``run_result`` and
``delegation_end``. A central that does not list the capability, or that
answers 404 / 405 / 410, keeps the job. Nothing here drops one.

``result_event`` is attached when a highscore or an elo job is sent, from the
run's current version in ``signed_events``: the latest ``created_at``, and on
a tie the lower event id. A finished run that this board will still sign stays
queued until 120 seconds after it ended, then goes out without the event.

A consenting seat is
unmarked only when this central advertises ``delegation`` and the clock is
reliable. ``tu`` (a board that holds K and a clock that is not reliable) keeps
every seat, including a resident, off Global and Ranked. A board with no K
keeps today's marks.
"""
from __future__ import annotations

import json
import os
import time

from trainer.ocd_verify import RulesError, base_run, consent_of

RESULT_WAIT_S = 120.0
CAP_DEFER_S = 600.0
_BIND_SUFFIX = "/v1/rigs/key"
_CONFIRMED = ".rig-key-confirmed"
M1_RANKED = "_m1_ranked"
_CONSENT_FLAG = M1_RANKED


def bind_url(base: str) -> str:
    """The proof's ``u`` tag. One trailing slash on the board's central URL is not part of it."""
    return base.rstrip("/") + _BIND_SUFFIX


def confirmed_path(out_dir: str) -> str:
    return os.path.join(out_dir, _CONFIRMED)


def read_confirmed(out_dir: str) -> str | None:
    """The pubkey central last accepted for this board, or None. Not a secret."""
    path = confirmed_path(out_dir)
    try:
        text = open(path, encoding="utf-8").read().strip()
    except OSError:
        return None
    if len(text) == 64:
        try:
            int(text, 16)
        except ValueError:
            return None
        return text
    return None


def write_confirmed(out_dir: str, pubkey: str) -> None:
    """Remember the pubkey central accepted. The file holds no secret."""
    if len(pubkey) != 64:
        return
    path = confirmed_path(out_dir)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(pubkey + "\n")
        os.replace(tmp, path)
    except OSError:
        return


def base_gid(run_id: object) -> str | None:
    if type(run_id) is not str or run_id == "":
        return None
    try:
        return base_run(run_id)
    except RulesError:
        return None


def content_body(value: object) -> dict[str, object] | None:
    """A result's content. A signed event stores it as canonical JSON."""
    raw = value
    if type(raw) is str:
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if type(raw) is not dict:
        return None
    out: dict[str, object] = {}
    for key, item in raw.items():
        if type(key) is not str:
            return None
        out[key] = item
    return out


def event_tu(event: object) -> bool:
    if type(event) is not dict:
        return False
    body = content_body(event.get("content"))
    if body is not None and body.get("tu") is True:
        return True
    tags = event.get("tags")
    if type(tags) is not list:
        return False
    for tag in tags:
        if type(tag) is list and tag == ["tu", "1"]:
            return True
    return False


def pass_ids(event: object) -> list[str]:
    """``e`` tags on a result or a 1703, in order, without duplicates."""
    if type(event) is not dict:
        return []
    tags = event.get("tags")
    if type(tags) is not list:
        return []
    out: list[str] = []
    for tag in tags:
        if type(tag) is not list or len(tag) != 2 or tag[0] != "e":
            continue
        pid = tag[1]
        if type(pid) is str and len(pid) == 64 and pid not in out:
            out.append(pid)
    return out


def consenting_result(event: object) -> bool:
    """True when the result names a seat with a pass (an ``e`` tag or a non-anon ``pl``)."""
    if pass_ids(event):
        return True
    if type(event) is not dict:
        return False
    body = content_body(event.get("content"))
    if body is None:
        return False
    pl = body.get("pl")
    if type(pl) is not list:
        return False
    for seat in pl:
        if type(seat) is not dict or seat.get("anon") is True:
            continue
        pk = seat.get("pk")
        if type(pk) is str and pk != "":
            return True
    return False


def current_version(events: object) -> dict[str, object] | None:
    """Latest ``created_at``. A tie keeps the lower event id, not the later row."""
    if type(events) is not list:
        return None
    best: dict[str, object] | None = None
    best_at = 0
    best_id = ""
    for event in events:
        if type(event) is not dict:
            continue
        created = event.get("created_at")
        eid = event.get("id")
        if type(created) is not int or isinstance(created, bool):
            continue
        if type(eid) is not str or eid == "":
            continue
        copied: dict[str, object] = {}
        bad_key = False
        for key, item in event.items():
            if type(key) is not str:
                bad_key = True
                break
            copied[key] = item
        if bad_key:
            continue
        if best is None or created > best_at or (created == best_at and eid < best_id):
            best = copied
            best_at = created
            best_id = eid
    return best


def _events(stats: object, gid: str) -> list[object]:
    ask = getattr(stats, "signed_events_for_gid", None)
    if not callable(ask):
        return []
    try:
        rows = ask(gid)
    except Exception:
        return []
    return rows if type(rows) is list else []


def _ended(stats: object, gid: str) -> float | None:
    ask = getattr(stats, "run_ended_ts", None)
    if not callable(ask):
        return None
    try:
        ended = ask(gid)
    except Exception:
        return None
    if isinstance(ended, bool) or not (type(ended) is int or type(ended) is float):
        return None
    return float(ended)


def still_expected(stats: object, run_id: object, now: float, has_key: bool) -> bool:
    """The board holds K, the run has ended, and no result is stored yet, inside 120 s."""
    if not has_key or stats is None:
        return False
    gid = base_gid(run_id)
    if gid is None:
        return False
    if current_version(_events(stats, gid)) is not None:
        return False
    ended = _ended(stats, gid)
    if ended is None:
        return False
    return now - ended < RESULT_WAIT_S


def version_for(stats: object, run_id: object) -> dict[str, object] | None:
    gid = base_gid(run_id)
    if gid is None or stats is None:
        return None
    return current_version(_events(stats, gid))


def with_noglobal(payload: dict[str, object]) -> dict[str, object]:
    tags = payload.get("tags")
    copied = list(tags) if type(tags) is list else []
    if "noglobal" not in copied:
        copied.append("noglobal")
    return {**payload, "tags": copied}


def public_payload(payload: dict[str, object]) -> dict[str, object]:
    """The body central sees. The consent-ranked flag never leaves the board."""
    return {key: value for key, value in payload.items() if key != _CONSENT_FLAG}


def carries_pass(payload: dict[str, object]) -> bool:
    """The queued highscore names a pass. Play-only and consent both do."""
    return type(payload.get("player_pass")) is dict


def shape_upload(kind: str, payload: dict[str, object], stats: object, now: float,
                 has_key: bool) -> tuple[str, dict[str, object] | None]:
    """``wait`` leaves the job queued. ``post`` is the body to send. ``close`` is an
    elo job that must not be posted.

    A run this board will still sign stays queued and is looked at again on the next
    flush, so a signature a few seconds later is not held for the rest of the 120 s.
    After that window a highscore is posted without an event, and a pass seat's row
    gets ``noglobal`` back. An elo event that says ``tu``, or a consent-only elo
    whose event never arrived, is not posted.
    """
    if not has_key or stats is None:
        if kind != "elo" and carries_pass(payload):
            return ("post", with_noglobal(public_payload(payload)))
        if _CONSENT_FLAG in payload:
            return ("post", public_payload(payload))
        return ("post", payload)
    if still_expected(stats, payload.get("run_id"), now, True):
        return ("wait", None)
    event = version_for(stats, payload.get("run_id"))
    if kind == "elo":
        if event is not None and not event_tu(event):
            return ("post", {**public_payload(payload), "result_event": event})
        if event is not None or payload.get(_CONSENT_FLAG) is True:
            return ("close", None)
        return ("post", payload)
    attach = event is not None
    mark = (event is None or event_tu(event)) and carries_pass(payload)
    if not attach and not mark:
        return ("post", payload)
    body = public_payload(payload)
    if attach and event is not None:
        body = {**body, "result_event": event}
    if mark:
        body = with_noglobal(body)
    return ("post", body)


def board_pubkey(ctx: object) -> str | None:
    root = getattr(ctx, "out_dir", None)
    if type(root) is not str or root == "":
        return None
    try:
        from trainer import rig_key
        key = rig_key.load(root)
    except Exception:
        return None
    if key is None:
        return None
    pk = key.pubkey
    if type(pk) is str and len(pk) == 64:
        return pk
    return None


def delegation_on(submitter: object) -> bool:
    """True only when this central's caps list ``delegation``. Unknown stays false.

    The game thread asks this, so it reads what the outbox already fetched and
    never waits for the network.
    """
    client = getattr(submitter, "client", None)
    ask = getattr(client, "known_capability", None) or getattr(client, "has_capability", None)
    if not callable(ask):
        return False
    try:
        return ask("delegation") is True
    except Exception:
        return False


def time_reliable(ctx: object) -> bool:
    """The unified tu rule at the moment a row is stamped, not only at signing."""
    st = getattr(ctx, "st", None)
    if st is None:
        return False
    from trainer.clock import clock_synced
    from trainer.pipeline.core import _clock_covers
    run = getattr(st, "run_id", "")
    stamped = getattr(st, "clock_synced_run", "")
    covers = (
        type(run) is str and type(stamped) is str and _clock_covers(stamped, run))
    if not covers or getattr(st, "clock_synced_at_start", False) is not True:
        return False
    if not clock_synced():
        return False
    played = getattr(st, "game_started_ts", None)
    if isinstance(played, bool) or not (type(played) is int or type(played) is float):
        return False
    return time.time() >= float(played)


def _pass_event(ctx: object, name: object) -> dict[str, object] | None:
    upload = getattr(ctx, "upload_identity", None)
    if not callable(upload):
        return None
    try:
        who = upload(name)
    except Exception:
        return None
    if type(who) is not dict:
        return None
    evt = who.get("player_pass")
    if type(evt) is not dict:
        return None
    out: dict[str, object] = {}
    for key, item in evt.items():
        if type(key) is not str:
            return None
        out[key] = item
    return out


def consent_id(ctx: object, name: object) -> str | None:
    """The play-time pass id when its content consents to this board's K, else None."""
    pk = board_pubkey(ctx)
    if pk is None:
        return None
    evt = _pass_event(ctx, name)
    if evt is None:
        return None
    try:
        named = consent_of(evt.get("content"))
    except RulesError:
        return None
    if named != pk:
        return None
    eid = evt.get("id")
    if type(eid) is str and len(eid) == 64:
        return eid
    return None


def consent_fields(ctx: object, name: object, played: object) -> dict[str, object]:
    """``player_pass_id`` and ``played_ts`` for a consenting seat. Both, or neither."""
    pid = consent_id(ctx, name)
    if pid is None:
        return {}
    if isinstance(played, bool) or not (type(played) is int or type(played) is float):
        return {}
    return {"player_pass_id": pid, "played_ts": int(played)}


def off_global(ctx: object, player: object, *, npub: str, roster_off: bool,
               on_pass: bool) -> bool:
    """True when this seat's upload carries ``noglobal``.

    ``roster_off``: the player has not said yes to Global on this board, whatever
    their pass allows. Consent for this K drops the pass mark only when the clock
    is reliable and central advertises ``delegation``. A board with K and a clock
    that is not reliable marks every seat (``tu``).
    No K keeps today's marks, residents included.
    """
    has_k = board_pubkey(ctx) is not None
    reliable = time_reliable(ctx)
    if (has_k and not reliable) or roster_off:
        return True
    if consent_id(ctx, player) is not None and reliable and delegation_on(
            getattr(ctx, "submitter", None)):
        return npub == ""
    return npub == "" or on_pass


def _on_pass(ctx: object, name: object) -> bool:
    guest = getattr(ctx, "player_is_guest", None)
    if callable(guest):
        try:
            if guest(name) is True:
                return True
        except Exception:
            return True
    house = getattr(ctx, "player_is_household", None)
    if not callable(house):
        return False
    started = getattr(getattr(ctx, "st", None), "game_started_ts", None)
    try:
        return house(name, started_ts=started) is True
    except TypeError:
        try:
            return house(name) is True
        except Exception:
            return True
    except Exception:
        return True


def elo_gate(ctx: object, players: object, any_off: bool, detached: bool) -> str:
    """``local`` posts nothing. ``consent`` posts because every pass seat consented.
    ``today`` is a match with no pass seat, as the board already posts it.

    A player whose games stay on this board, or who has not said yes to Global,
    keeps the whole match here: the ranking is a list everyone sees.

    ``tu`` on a board that holds K is ``local`` for every seat, residents included.
    A central that does not advertise ``delegation`` leaves a pass seat local.
    """
    if any_off or detached:
        return "local"
    names = players if type(players) is list else []
    from trainer import send_consent
    if any(send_consent.stays_here(ctx, getattr(ctx, "st", None), name)
           or send_consent.off_global_here(ctx, getattr(ctx, "st", None), name) for name in names):
        return "local"
    passed = [_on_pass(ctx, name) for name in names]
    has_k = board_pubkey(ctx) is not None
    reliable = time_reliable(ctx)
    if any(passed):
        if not (reliable and delegation_on(getattr(ctx, "submitter", None))):
            return "local"
        for name, on in zip(names, passed):
            if on and consent_id(ctx, name) is None:
                return "local"
        return "consent"
    if has_k and not reliable:
        return "local"
    return "today"


def note_board_run(submitter: object, payload: object) -> None:
    """Remember that this base run queued a highscore or an elo job."""
    if type(payload) is not dict:
        return
    gid = base_gid(payload.get("run_id"))
    if gid is None:
        return
    noted = getattr(submitter, "board_runs", None)
    if type(noted) is not set:
        return
    noted.add(gid)


def _produced(submitter: object, gid: str) -> bool:
    noted = getattr(submitter, "board_runs", None)
    if type(noted) is set and gid in noted:
        return True
    box = getattr(submitter, "outbox", None)
    pending = getattr(box, "pending", None)
    load = getattr(box, "load", None)
    if not callable(pending) or not callable(load):
        return False
    try:
        paths = pending()
    except Exception:
        return False
    if type(paths) is not list:
        return False
    for path in paths:
        try:
            job = load(path)
        except Exception:
            continue
        if type(job) is not dict or job.get("kind") not in ("highscore", "elo"):
            continue
        payload = job.get("payload")
        if type(payload) is not dict:
            continue
        if base_gid(payload.get("run_id")) == gid:
            return True
    return False


def _result_queued(box: object, gid: str) -> bool:
    pending = getattr(box, "pending", None)
    load = getattr(box, "load", None)
    if not callable(pending) or not callable(load):
        return False
    try:
        paths = pending()
    except Exception:
        return True
    if type(paths) is not list:
        return False
    for path in paths:
        try:
            job = load(path)
        except Exception:
            continue
        if type(job) is not dict or job.get("kind") != "run_result":
            continue
        payload = job.get("payload")
        if type(payload) is dict and payload.get("gid") == gid:
            return True
    return False


def queue_run_result(ctx: object, event: object) -> None:
    """Queue ``run_result`` for a signed consenting run that queued no board or elo job.

    That is an abandoned run, a mode with no board row (Golf and the shared-state
    party modes, and a teams or stats-off finish that never called ``post_board``
    or ``post_elo``), when the signed event names a consenting seat. A run that
    queued a highscore or an elo job is not queued again. Play-only events,
    opening and bull-off (never signed), and a board with no central are skipped.
    """
    if not consenting_result(event) or type(event) is not dict:
        return
    body = content_body(event.get("content"))
    gid = body.get("gid") if body is not None else None
    if type(gid) is not str or gid == "":
        return
    sub = getattr(ctx, "submitter", None)
    if sub is None or getattr(sub, "configured", True) is False:
        return
    box = getattr(sub, "outbox", None)
    if box is None or not callable(getattr(box, "enqueue", None)):
        return
    if _produced(sub, gid) or _result_queued(box, gid):
        return
    try:
        ask = getattr(sub, "asked_for", None)
        box.enqueue("run_result", {"gid": gid}, asked=ask() if callable(ask) else "")
    except Exception:
        return
