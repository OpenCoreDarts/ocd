"""Bull-off / decider: hand a decided bull-off over to its match, re-decide the starter at
a level match point, and flush a finished visit's SET to central. Pipeline binds these to
its session (Pipeline.handover_from_bulloff / handle_decider / flush_visit).

Handover itself lives in `pipeline.opening` (generic OpeningPhase); this module re-exports
`handover_from_bulloff` as an alias so every existing import stays green.
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from trainer.pipeline.game_shapes import has_seats
from trainer.pipeline.opening import handover_from_opening as handover_from_bulloff  # noqa: F401
from trainer.session import SessionState

if TYPE_CHECKING:
    from trainer.context import TrainerContext


class DeciderHost(Protocol):
    """What handle_decider needs — trainer.pipeline.core.Pipeline in production."""
    st: SessionState
    ctx: "TrainerContext"


class HandoverHost(DeciderHost, Protocol):
    """What handover_from_bulloff / handover_from_opening needs."""
    last_turn: dict                  # publish_game_start re-baselines the `turn` dedup through it

    def build_game(self, mode, config): ...
    def compute_visit_cap(self) -> int: ...
    def pub(self, ev_type: str, **data) -> None: ...
    def pub_turn(self, player=None, force: bool = False, announce: bool = True) -> None: ...
    def flush_visit(self) -> None: ...


def journal_starter_resolved(ctx, elog, pick, *, reason, mode):
    """Tournament resume needs the re-decision on the journal (policy A). No-op outside
    a live tournament match."""
    tr = getattr(ctx, "tournaments", None)
    if tr is None or tr.live() is None:
        return
    try:
        tr.on_starter_resolved(int(pick), reason=reason, mode=str(mode or "off"))
    except OSError as e:
        elog("error", where="tournament_starter_resolved", err=str(e))


def merge_flushed(prev: dict | None, buf: list) -> dict:
    """The round's flush record after flushing `buf`: td -> the meta central was sent.

    Per ROUND and cumulative (0.11.43). A pull whose commit ended the game mid-batch flushes twice
    into the same round — inside commit (the darts up to the checkout), then in begin_visit (the
    dart committed after it) — and the second flush used to REPLACE the first, so ↩ Revert pull
    could not pair the card and a removed phantom could not name the throw it voids. Entries of
    another round are dropped; a folder flushed again moves to the END, so the dict stays in latest
    flush (= commit) order, which restore_record_ids pairs by."""
    rd = str(Path(buf[0]["td"]).parent)
    out = {td: m for td, m in (prev or {}).items() if str(Path(td).parent) == rd}
    for t in buf:
        out.pop(t["td"], None)
        out[t["td"]] = dict(t["meta"])
    return out


def _stamp_skipped(st, buf) -> None:
    for t in buf:
        meta = t.setdefault("meta", {})
        meta["central_skipped"] = True
        lf = (st.last_flushed or {}).get(str(t["td"]))
        if isinstance(lf, dict):
            lf["central_skipped"] = True
        cid = meta.get("capture_id")
        if cid:
            (getattr(st, "revert_open", None) or {}).pop(cid, None)


def _stamp_queued(st, t) -> None:
    t.setdefault("meta", {})["central_queued"] = True
    lf = (st.last_flushed or {}).get(str(t["td"]))
    if isinstance(lf, dict):
        lf["central_queued"] = True


def flush_visit(st, rig_id, submitter, ctx=None):
    """On visit-end push the whole SET (reference + 3 throws) to central.

    Stats OFF seats, and players whose games stay on this board (trainer.send_consent), still
    flush the local visit buffer (resume/recap) but skip `submit_throw`.
    """
    buf = st.visit_buf
    st.visit_buf = []
    from trainer.photo_pref import (board_outbox, central_has, kept_here, label_changed,
                                    mark_round, photos_leave)
    rd = Path(buf[0]["td"]).parent if buf else getattr(st, "round_dir", None)
    marked = rd is not None and (kept_here(rd) or (ctx is not None and not photos_leave(ctx)))
    if not buf:
        if marked and rd is not None and st.sent_round != str(rd):
            mark_round(rd, board_outbox(ctx) if ctx is not None else None)
        return
    # The moved-camera check's verdict on this round's reference rides the reference AND every dart
    # (0.11.45): central stores `context` as sent, and only a dart's context reaches a training label.
    from trainer import camera_fit
    from trainer import send_consent
    fit = camera_fit.stamp_for(Path(buf[0]["td"]).parent)
    if fit is not None:
        for t in buf:
            prev = t["meta"].get("context")
            t["meta"]["context"] = {**(prev if isinstance(prev, dict) else {}), "camera_fit": fit}
    for t in buf if ctx is not None else ():
        t["meta"] = send_consent.mark_dart(ctx, st, t["meta"])     # a no to Global since it was thrown
    st.last_flushed = merge_flushed(st.last_flushed, buf)
    thrower = (buf[0].get("meta") or {}).get("player_id")
    if send_consent.seat_never_sent(ctx, st, thrower):
        _stamp_skipped(st, buf)
        if rd is not None and (marked or (ctx is not None and send_consent.stays_here(ctx, st, thrower))):
            mark_round(rd, board_outbox(ctx) if ctx is not None else None)
        return
    if marked:
        mark_round(rd, board_outbox(ctx) if ctx is not None else None)
        for t in buf:
            meta = t.setdefault("meta", {})
            owed = (getattr(st, "revert_open", None) or {}).get(meta.get("capture_id")) or {}
            prev = owed.get("meta") if isinstance(owed, dict) else None
            already = central_has(meta) or central_has(prev)
            if already:
                if label_changed(meta, prev or meta) and ctx is not None:
                    update = dict(meta)
                    update["update"] = True
                    ctx.submitter.submit_throw(update, t["td"])
                (getattr(st, "revert_open", None) or {}).pop(meta.get("capture_id"), None)
                lf = (st.last_flushed or {}).get(str(t["td"]))
                if isinstance(lf, dict):
                    lf["central_queued"] = True
                    meta["central_queued"] = True
                continue
            meta["central_skipped"] = True
            lf = (st.last_flushed or {}).get(str(t["td"]))
            if isinstance(lf, dict):
                lf["central_skipped"] = True
            cid = meta.get("capture_id")
            if cid:
                (getattr(st, "revert_open", None) or {}).pop(cid, None)
        return
    buf = [t for t in buf if not t["meta"].get("central_skipped")]      # darts without a picture
    if not buf:
        return
    ref_dir = Path(buf[0]["td"]).parent / "reference"
    rid = int(Path(buf[0]["td"]).parent.name.split("-")[1])
    ref_meta = {
        "capture_id": "%s-r%04d-ref" % (st.session_dir.name, rid),
        "session_id": st.session_dir.name, "rig_id": rig_id,
        # the player who throws, whose ID it carries too: not the one the game was started for
        "player_id": thrower or (None if ctx is not None and send_consent.stays_here(ctx, st, st.player)
                                 else st.player),
        "game_mode": st.mode or "", "round": rid, "dart_index": 0,
        "ring": "reference", "source": "reference",
        "calibration_id": st.calibration_id,
        "tags": ["trainer", st.mode or "", "reference"],
    }
    # the visit's thrower as recorded at play time (its first dart's), never a lookup at send time
    first = (buf[0].get("meta") or {}) if isinstance(buf[0], dict) else {}
    if "player_npub" in first:
        ref_meta["player_npub"] = first["player_npub"]
    if fit is not None:
        ref_meta["context"] = {"camera_fit": fit}
    submitter.submit_throw(ref_meta, str(ref_dir))
    for t in buf:
        submitter.submit_throw(t["meta"], t["td"])
        _stamp_queued(st, t)
    st.sent_round = str(rd)


def handle_decider(p: DeciderHost):
    """Level match point: re-decide who throws first in the deciding leg."""
    st, ctx = p.st, p.ctx
    elog = ctx.elog
    mode = (st.config or {}).get("starter_mode", "off")
    if mode == "random":
        import random as _random
        pick = _random.randrange(max(2, len(getattr(st.game, "players", None) or [])))  # any seat (3a)
        if has_seats(st.game):              # a decider only comes from a legged composite
            st.game.leg_starter = pick
            st.game.cur = pick
        if isinstance(st.config, dict):
            st.config["decider_starter"] = int(pick)
        stats = getattr(ctx, "stats", None)
        run_id = getattr(st, "run_id", None)
        if stats is not None and run_id:
            stats_safe = getattr(ctx, "stats_safe", None)
            if callable(stats_safe):
                stats_safe(lambda: stats.patch_config(run_id, {"decider_starter": int(pick)}))
            else:
                stats.patch_config(run_id, {"decider_starter": int(pick)})
        elog("decider_restart", mode=mode, starter=pick,
             legs=list(getattr(st.game, "legs", []) or []))
        journal_starter_resolved(ctx, elog, pick, reason="decider_random", mode="random")
    elif mode in ("bulloff_nearest", "bulloff_official"):
        # No second bull-off before the decider: one
        # bull-off at the start, then plain alternation — like the tour does it. The
        # kind="decider" handover below stays so a board updated mid-re-bull still resolves.
        elog("decider_restart", mode=mode, starter=getattr(st.game, "leg_starter", None),
             legs=list(getattr(st.game, "legs", []) or []), rebull=False)
