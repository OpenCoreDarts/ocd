"""A dart removed from the review card becomes an uploaded record. Before, a 👻 Phantom left only a `review_remove` decision-log event: central never saw it, so the
acceptance meter could not count a phantom and training could not see its frames as the labelled
negative they are. Now it is written next to the round's throws as `removed-<ms>/` and queued in
the same outbox as a throw — so the ramdisk spill, the set-aside and the never-throw-away rules
cover it — but it goes to its own endpoint (POST /v1/removed-darts) and is shaped so that it can
NEVER validate as a throw: no `game_mode`, no `dart_index`. A removed dart is not a dart of the
game: it advances nothing, it is no throw in stats.db, it is never replayed or trained on as a dart.

One record, two sinks (offline stats): the same metadata is also a row of stats.db's
`removed_darts` table, written whether or not a central exists, so the board can count its own
phantoms (trainer.stats.detection_local). The frames are not needed for any count."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

RECORD = "removed_dart"


def _never_sent(ctx, st, player_id) -> bool:
    """True when this seat must never reach central: Stats OFF, or the player's games stay here."""
    from trainer import send_consent
    return send_consent.seat_never_sent(ctx, st, player_id)


def photos_leave_now(ctx) -> bool:
    from trainer.photo_pref import photos_leave
    return photos_leave(ctx)


def _next_dir(round_dir: Path, now: float) -> tuple[str, Path]:
    """Reserve a removed-<ms> folder (mkdir now, so an async save can never collide). The id is the
    removal time, never "the first free number": the uploader frees a sent folder and the spill
    moves a deferred one, so a free-slot counter would hand the next removal of the round the SAME
    capture id — central would call it idempotent and the second phantom would be lost."""
    ms = int(now * 1000)
    while True:
        tag = "%013d" % ms
        td = round_dir / ("removed-%s" % tag)
        try:
            td.mkdir(parents=True)
            return tag, td
        except FileExistsError:
            ms += 1


def _board_before(st, sess: str, idx: int) -> str | None:
    """The capture of the board this dart was seen against, when it can be named for sure: the
    round's empty reference for the first dart of the visit, the last committed dart when ✓ Confirm
    committed some first. A later card slot was diffed against a held dart that has no capture yet
    (or never will), so it is None — never a guess."""
    if idx != 0:
        return None
    if not st.throw_in_visit:
        return "%s-r%04d-ref" % (sess, st.round_idx)
    if st.record_round == str(st.round_dir) and st.record_last:
        return "%s-r%04d-t%02d" % (sess, st.round_idx, st.record_last)
    return None


def removed_meta(st, ctx, d: dict, idx: int, reason: str, tag: str, removed_ts: float) -> dict:
    """The upload metadata of one removed held dart `d` that sat at card slot `idx`."""
    from trainer.pipeline.events import throw_run_id
    from trainer.pipeline.origin import origin_facts
    from trainer.stats.model_version import resolve_throw_model_version
    g = st.game
    mode = getattr(g, "name", None) or st.mode or ""
    sess = st.session_dir.name
    conf, mm = d.get("confidence"), d.get("miss_mass")
    ctx_extra = {}
    if d.get("arb"):
        ctx_extra["arb"] = d["arb"]
    if d.get("proposal_frames"):
        ctx_extra["proposal_frames"] = str(d["proposal_frames"])
    if d.get("uncertain"):
        ctx_extra["uncertain"] = True
    if d.get("occlusion"):
        # taken off by the board itself: the takeout that followed it came too soon to be a pull
        ctx_extra["occlusion"] = True
    if d.get("multi_dart_suspect"):
        # a flagged dart the player took off the card: its pictures still show two darts
        ctx_extra["multi_dart_suspect"] = True
        if isinstance(d["multi_dart_suspect"], dict):
            ctx_extra["multi_dart"] = dict(d["multi_dart_suspect"])
    meta = {
        "record": RECORD,
        "capture_id": "%s-r%04d-rm%s" % (sess, st.round_idx, tag),
        "session_id": sess, "rig_id": ctx.rig_id,
        "player_id": getattr(g, "current_player", None) or st.player,
        "mode": mode, "round": st.round_idx,
        # held_idx is the dart's CARD SLOT at removal; committed_before is how many darts of this
        # visit ✓ Confirm had already committed (they stood on the board before the card's slot 0)
        "held_idx": int(idx), "committed_before": int(st.throw_in_visit or 0),
        "prev_capture_id": _board_before(st, sess, idx),
        # a dart brought back by ↩ Revert pull is ALREADY a throw on central: name that throw
        "was_flushed": bool(d.get("flushed_capture_id")),
        "voided_capture_id": d.get("flushed_capture_id"),
        "reason": str(reason or "remove"), "trigger": d.get("source"),
        "dart_origin": origin_facts(d.get("source"), d.get("bounce"),
                                    d.get("confirmed") is not None)["dart_origin"],
        "proposed_mm": d.get("proposed"), "shown_mm": d.get("confirmed"),
        "bounce": bool(d.get("bounce")), "no_position": bool(d.get("no_position")),
        "confidence": round(float(conf), 4) if conf is not None else None,
        "miss_mass": round(float(mm), 4) if mm is not None else None,
        "model_version": resolve_throw_model_version(d.get("model_version"), st.model_version),
        "calibration_id": st.calibration_id,
        "run_id": throw_run_id(st),
        "held_ts": d.get("held_ts"), "removed_ts": removed_ts,
        "trainer_version": getattr(ctx, "app_version", "") or "",
        "session_origin": st.origin,
        "has_frames": d.get("frames") is not None,
        "context": ctx_extra,
        "tags": ["trainer", "removed", str(reason or "remove"), mode],
    }
    # whose dart, as recorded at the game's start ("" = no ID), never looked up at send time
    play_npub = getattr(ctx, "play_npub", None)
    if play_npub is not None:
        meta["player_npub"] = play_npub(meta["player_id"])
    return meta


def _save(td: Path, frames, meta: dict, elog) -> None:
    """Frames first, label.json LAST and atomically: its presence is the uploader's "saved" signal."""
    try:
        entries = {}
        if frames:
            from trainer import throw_store
            entries = throw_store._write_cams(td, frames)
        label = {k: meta[k] for k in ("record", "reason", "trigger", "dart_origin", "proposed_mm",
                                      "shown_mm", "bounce", "no_position", "confidence", "miss_mass",
                                      "held_idx", "committed_before", "prev_capture_id",
                                      "was_flushed", "voided_capture_id", "calibration_id",
                                      "model_version")}
        if frames:
            label["cameras"] = ["cam%s" % c for c in sorted(frames)]
        if entries:
            label["frames"] = entries
        tmp = td / "label.json.tmp"
        tmp.write_text(json.dumps(label, indent=2))
        os.replace(tmp, td / "label.json")
    except Exception as e:  # noqa: BLE001 — a lost record is logged, never a failed review tap
        if elog is not None:
            elog("error", where="save_removed_dart", err="%s: %s" % (type(e).__name__, e), dir=str(td))


def _keep_local(ctx, meta: dict) -> None:
    """The record as a row of the board's own stats.db. Synchronous (the row is tiny) and through
    stats_safe: a stats.db error is logged and shown, and never costs the review tap."""
    safe = getattr(ctx, "stats_safe", None)
    if safe is None or getattr(ctx, "stats", None) is None:
        return
    safe(lambda: ctx.stats.add_removed(meta))


def flushed_capture_id(td: str) -> str | None:
    """The capture id a throw folder was uploaded under (score.throw_meta: <session>-rRRRR-tNN),
    read off its path — for a flushed throw whose meta the rig no longer holds. None if the path
    is not a throw folder (never a guess)."""
    p = Path(td)
    try:
        rnd = int(p.parent.name.split("-")[1])
        rec = int(p.name.split("-")[1])
    except (IndexError, ValueError):
        return None
    if not (p.name.startswith("throw-") and p.parent.name.startswith("round-")):
        return None
    return "%s-r%04d-t%02d" % (p.parent.parent.name, rnd, rec)


def record_undone(ctx, meta: dict | None, td: str, reason: str = "undone") -> dict | None:
    """/undo took back a throw that central already has (or will — its upload job is queued): queue
    a void for it (reason "undone", 0.11.43). `meta` is the throw's flushed upload meta, or None
    when the rig no longer holds it. Frameless — the frames are the throw's own — and it names no
    card slot and no board picture. Never raises."""
    st, elog = ctx.st, ctx.elog
    try:
        if st.session_dir is None or st.game is None:
            elog("removed_dart_unrecorded", why="no_session", reason=reason)
            return None
        m = meta or {}
        voided = m.get("capture_id") or flushed_capture_id(td)
        if not voided:
            elog("removed_dart_unrecorded", why="no_capture_id", reason=reason, td=str(td))
            return None
        d = {"source": m.get("source"), "bounce": m.get("bounce"),
             "confirmed": m.get("confirmed_mm"), "proposed": m.get("proposed_mm"),
             "no_position": m.get("no_position"), "confidence": m.get("confidence"),
             "miss_mass": m.get("miss_mass"), "model_version": m.get("model_version"),
             "held_ts": m.get("captured_ts"), "flushed_capture_id": voided, "frames": None}
        if (m.get("context") or {}).get("arb"):
            d["arb"] = m["context"]["arb"]
        if (m.get("context") or {}).get("multi_dart_suspect"):
            d["multi_dart_suspect"] = m["context"].get("multi_dart") or True
        now = time.time()
        round_dir = Path(td).parent
        tag, rdir = _next_dir(round_dir, now)
        out = removed_meta(st, ctx, d, 0, reason, tag, now)
        rnd = m.get("round")
        if rnd is None:
            try:
                rnd = int(round_dir.name.split("-")[1])
            except (IndexError, ValueError):
                rnd = st.round_idx
        out.update({"capture_id": "%s-r%04d-rm%s" % (st.session_dir.name, int(rnd), tag),
                    "round": int(rnd), "held_idx": None, "committed_before": None,
                    "prev_capture_id": None,
                    # the origin of the throw as central has it (a correction may have re-derived it)
                    "dart_origin": m.get("dart_origin") or out["dart_origin"],
                    "player_id": m.get("player_id") or out["player_id"],
                    # the undone throw's own play-time npub when it has one
                    "player_npub": m["player_npub"] if "player_npub" in m else out.get("player_npub", ""),
                    "run_id": m.get("run_id") or out["run_id"],
                    "calibration_id": m.get("calibration_id", out["calibration_id"])})
        from trainer.photo_pref import central_has, kept_here, pictures_may_leave
        held_back = kept_here(td) or not photos_leave_now(ctx)
        _save(rdir, None, out, elog)
        _keep_local(ctx, out)
        # Never void on central what was never uploaded (Stats OFF, or a visit that never left).
        # A throw that already left still gets its void, even if photos were turned off since.
        never_sent = bool(m.get("central_skipped")) or _never_sent(ctx, st, out.get("player_id"))
        already = central_has(m)
        queued = False
        if not never_sent and (already or (not held_back and (m.get("capture_id") or pictures_may_leave(ctx, td)))):
            ctx.submitter.submit_throw(out, str(rdir))
            queued = True
        if queued or never_sent:
            (getattr(st, "revert_open", None) or {}).pop(voided, None)
        elog("removed_dart_recorded", capture_id=out["capture_id"], reason=reason,
             voided=voided, dart_origin=out["dart_origin"], has_frames=False)
        return out
    except Exception as e:  # noqa: BLE001 — a lost record is logged, never a failed undo
        elog("error", where="record_undone", err="%s: %s" % (type(e).__name__, e))
        return None


def record_removed(ctx, d: dict, idx: int, reason: str) -> dict | None:
    """Write + queue the record of a held dart the player just took off the card. Never raises."""
    from trainer.photo_pref import QUEUE_LOCK
    with QUEUE_LOCK:
        return _record_removed(ctx, d, idx, reason)


def _record_removed(ctx, d: dict, idx: int, reason: str) -> dict | None:
    st, elog = ctx.st, ctx.elog
    try:
        if st.round_dir is None or st.session_dir is None or st.game is None:
            elog("removed_dart_unrecorded", why="no_round", reason=reason)
            return None
        now = time.time()
        tag, td = _next_dir(Path(st.round_dir), now)
        meta = removed_meta(st, ctx, d, idx, reason, tag, now)
        frames = d.get("frames")
        voided = meta.get("voided_capture_id")
        owed = (getattr(st, "revert_open", None) or {}).get(voided) if voided else None
        prev = (owed or {}).get("meta") if isinstance(owed, dict) else None
        from trainer.photo_pref import (board_outbox, central_has, held_folders, kept_here,
                                        pictures_may_leave, release_pictures)
        skipped_original = bool(d.get("central_skipped")) or (isinstance(prev, dict) and prev.get("central_skipped"))
        already = bool(d.get("central_queued")) or central_has(prev)
        seat_off = _never_sent(ctx, st, meta.get("player_id"))
        held_back = kept_here(st.round_dir) or not photos_leave_now(ctx)
        # A dart central already has still gets its void without pictures when the round is marked.
        # A dart that never left stays off central, including after the switch goes on.
        send = (not seat_off) and (already or (pictures_may_leave(ctx, st.round_dir) and not skipped_original))
        save_frames = frames if pictures_may_leave(ctx, st.round_dir) else None
        if held_back:
            # Label first, on this thread: a follow-up record must not wait for the save thread.
            _save(td, None, meta, elog)
        elif getattr(ctx, "async_save", False):
            from trainer.perf import lower_thread_priority

            def _bg():
                lower_thread_priority()          # the webp/JPEG write must never cost a tick (score.py's save)
                pics = save_frames if pictures_may_leave(ctx, st.round_dir) else None
                _save(td, pics, meta, elog)
                # The job may already be queued: drop only pictures this save wrote,
                # and leave a folder a queued job still names.
                if pics and kept_here(st.round_dir):
                    release_pictures(td, held_folders(board_outbox(ctx)))
            threading.Thread(target=_bg, daemon=True, name="save-removed").start()
        else:
            _save(td, save_frames, meta, elog)
        _keep_local(ctx, meta)
        queued = False
        if send:
            ctx.submitter.submit_throw(meta, str(td))
            queued = True
        if voided and (queued or not already or seat_off):
            (getattr(st, "revert_open", None) or {}).pop(voided, None)
        elog("removed_dart_recorded", capture_id=meta["capture_id"], reason=meta["reason"],
             trigger=meta["trigger"], dart_origin=meta["dart_origin"], has_frames=meta["has_frames"])
        return meta
    except Exception as e:  # noqa: BLE001
        elog("error", where="record_removed_dart", err="%s: %s" % (type(e).__name__, e))
        return None


def discard_card(ctx, why: str) -> int:
    """The player throws the card away (Clear, a new game, an abandon): every held dart becomes a
    `cleared` record (frames + stamps; one a revert stamped voids its own throw), then whatever the
    revert still owes is voided as `superseded` — each such throw is a duplicate of a card dart
    that now has its own record (0.11.43). Before the round moves: the records name it. Returns the
    darts recorded. Never raises."""
    st = ctx.st
    n = 0
    try:
        held = list(st.held or [])
        if held:
            ctx.elog("held_discarded", n=len(held), reason=why)
        for i, d in enumerate(held):
            if record_removed(ctx, d, i, "cleared") is not None:
                n += 1
            d.pop("flushed_capture_id", None)       # its own record voided that throw
        void_revert_leftovers(ctx, "superseded")
    except Exception as e:  # noqa: BLE001
        ctx.elog("error", where="discard_card", err="%s: %s" % (type(e).__name__, e))
    return n


def void_revert_leftovers(ctx, reason: str = "superseded") -> int:
    """Void every card throw a ↩ Revert pull brought back that is still on central and that no
    commit, removal or undo has accounted for (st.revert_open, 0.11.43) — at the next pull, or when
    the card is thrown away (discard_card). Each is a duplicate: the card dart it was made from was
    re-committed under a fresh id (an unpaired revert) or has its own `cleared` record. st.revert_open
    is only ever filled when that is provable (routes/game.py visit_resume). Frameless records, one
    per throw, each naming the throw it voids. Never raises."""
    st = ctx.st
    try:
        todo = dict(getattr(st, "revert_open", None) or {})
        n = 0
        for cid, e in todo.items():
            td = e.get("td") or _td_of(st, cid)
            if td is None:
                ctx.elog("removed_dart_unrecorded", why="no_round", reason=reason, voided=cid)
                continue
            if record_undone(ctx, e.get("meta"), td, reason=reason) is not None:
                n += 1
        st.revert_open = {}
        if n:
            ctx.elog("revert_leftovers_voided", n=n, reason=reason)
        return n
    except Exception as e:  # noqa: BLE001
        ctx.elog("error", where="void_revert_leftovers", err="%s: %s" % (type(e).__name__, e))
        return 0


def _td_of(st, cid: str) -> str | None:
    """The throw folder a capture id <session>-rRRRR-tNN names, in this session."""
    try:
        sess, rest = cid.rsplit("-r", 1)
        rnd, rec = rest.split("-t")
        if st.session_dir is None or sess != st.session_dir.name:
            return None
        return str(st.session_dir / ("round-%04d" % int(rnd)) / ("throw-%02d" % int(rec)))
    except (ValueError, AttributeError):
        return None
