"""Shared opening-phase routing & handover (Bull-Off, Killer weak-hand claim, …).

`opening_phase_for` decides whether a /game/new opens an opening ritual first.
`handover_from_opening` swaps the pending match in under the same run_id once the
phase finishes. `pipeline.bulloff` re-exports the legacy names for zero broken imports.
"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Protocol

from trainer.pipeline.events import publish_game_start
from trainer.session import SessionState

if TYPE_CHECKING:
    from trainer.context import TrainerContext


class HandoverHost(Protocol):
    """What handover_from_opening needs — trainer.pipeline.core.Pipeline in production."""
    st: SessionState
    ctx: "TrainerContext"
    last_turn: dict

    def build_game(self, mode, config): ...
    def compute_visit_cap(self) -> int: ...
    def pub(self, ev_type: str, **data) -> None: ...
    def pub_turn(self, player=None, force: bool = False, announce: bool = True) -> None: ...
    def flush_visit(self) -> None: ...


def pin_dealt_board(game, cfg: dict | None) -> dict:
    """The config with what the game dealt itself pinned on, so a resume deals the same.

    Cricket's random/hidden seven numbers, Closest to the Pin's pins, Killer's random numbers,
    and Tic-Tac-Toe's randomized grid are drawn at init. Both starts go through here —
    _open_match and the handover after an opening phase (who throws first)
    — so a resumed or replayed game deals the exact same board."""
    cfg = dict(cfg or {})
    if (getattr(game, "name", None) == "cricket"
            and getattr(game, "targets_mode", "standard") in ("random", "hidden")):
        cfg["targets_mode"] = game.targets_mode
        cfg["targets"] = list(game.targets)
    if getattr(game, "name", None) == "pin_sniper":
        cfg["targets"] = list(game.targets)
        cfg["rounds"] = game.n_rounds
    if getattr(game, "name", None) == "killer":
        cfg["numbers"] = list(game.numbers)
    if getattr(game, "name", None) == "tictactoe" and cfg.get("randomize"):
        cfg["grid"] = list(game.grid)
    return cfg


def _bulloff_routing(mode: str, cfg: dict) -> tuple[bool, str]:
    """Does this start open a bull-off first, and which kind?

    Only when leg_starter is still unresolved:
      - route put leg_starter=None → bull-off decides it
      - explicit bulloff starter_mode AND leg_starter absent (no key) → same
    A resolved int (leg_starter=0|1) starts the match even if starter_mode is still
    "bulloff_*" (handover / tournament path). Missing key alone is NOT a bull-off unless
    starter_mode says so. Decided BEFORE build_game — Match501Mode coerces None→0 via
    int(None or 0). The MATCH run_id is minted up front; bull-off throws use <run_id>-bull.
    """
    starter = cfg.get("starter_mode")
    # Any mode: only /game/new puts leg_starter=None, and only for a mode that honours the seat
    # (match501, and one unranked game of a mode games.registry.honours_start_seat).
    needs = ("leg_starter" in cfg and cfg["leg_starter"] is None) or (
        mode == "match501"
        and starter in ("bulloff_nearest", "bulloff_official") and "leg_starter" not in cfg)
    bull_mode = (starter if starter in ("bulloff_nearest", "bulloff_official")
                 else "bulloff_official")
    return needs, bull_mode


def opening_phase_for(mode: str, cfg: dict) -> tuple[str, dict] | None:
    """Return `(phase_name, phase_cfg)` when this start opens an opening ritual, else None."""
    cfg = cfg or {}
    # Killer weak-hand claim: assign=claim and numbers not yet known.
    if mode == "killer" and cfg.get("assign") == "claim" and not cfg.get("numbers"):
        return ("killer_claim", {"players": list(cfg.get("players") or [])})

    needs, bull_mode = _bulloff_routing(mode, cfg)
    if needs:
        import random as _random
        players = list(cfg.get("players") or [])
        if len(players) < 2:
            raise ValueError("bull-off needs two players")
        return ("bulloff", {
            "players": players,
            "mode": bull_mode,
            "first": _random.randrange(len(players)),
        })
    return None


def handover_from_opening(p: HandoverHost):
    """Opening-phase verdict → start/restore the pending match under the existing st.run_id.

    `compute_visit_cap` FREEZES the match's first visit cap (Pipeline.compute_visit_cap).
    Keeps `assign: "claim"` on the live Killer config for rematch; only `numbers` (from
    `handover_patch`) is stamped onto the game that stats.db / resume see.
    """
    from trainer.pipeline.bulloff import journal_starter_resolved

    st, ctx = p.st, p.ctx
    build_game, compute_visit_cap = p.build_game, p.compute_visit_cap
    rig_id, identity, stats, stats_safe, elog = (
        ctx.rig_id, ctx.identity, ctx.stats, ctx.stats_safe, ctx.elog)

    phase = st.game
    hp = getattr(phase, "handover_patch", None)
    hm = getattr(phase, "handover_meta", None)
    patch = dict(hp() if callable(hp) else {})
    meta = dict(hm() if callable(hm) else {})
    phase_name = getattr(phase, "name", None) or st.mode or "opening"

    pend = st.pending_match
    assert pend is not None, "handover_from_opening needs st.pending_match"
    st.pending_match = None
    st.starter_reason = meta.get("starter_reason")
    st.starter_by = meta.get("starter_by")
    match_mode = pend["mode"]
    match_player = pend.get("player") or st.player
    p.flush_visit()
    # The match goes on in the opening's round folder: its next dart may land here.
    from trainer.photo_pref import round_reopened
    round_reopened(st, ctx)

    if pend.get("kind") == "decider":
        # Bull-Off decider compatibility (level match point).
        pick = int(patch.get("leg_starter", 0))
        g = pend.get("paused_game") or st.paused_for_decider
        st.paused_for_decider = None
        if g is None:
            cfg2 = dict(pend.get("config") or {})
            cfg2.update(patch)
            g = build_game(match_mode, cfg2)
        else:
            n_seats = max(len(getattr(g, "players", None) or [0]), 1)
            setattr(g, "leg_starter", pick % n_seats)
            setattr(g, "cur", getattr(g, "leg_starter"))
        st.game = g
        st.mode = match_mode
        st.player = match_player
        st.config = dict(pend.get("config") or st.config or {})
        st.config["decider_starter"] = pick
        if stats is not None and st.run_id:
            stats_safe(lambda: stats.patch_config(st.run_id, {"decider_starter": pick}))
        st.finished = False
        st.history = []
        st.held = []
        st.throw_in_visit = 0
        st.visit_cap = compute_visit_cap()
        st.awaiting_pull = True
        elog(meta.get("elog_type") or ("%s_result" % phase_name),
             winner_idx=getattr(phase, "winner_idx", None),
             winner=st.starter_by, reason=st.starter_reason,
             run_id=st.run_id, mode=match_mode, kind="decider",
             legs=list(getattr(g, "legs", []) or []),
             **{k: v for k, v in patch.items() if k not in ("leg_starter",)})
        journal_starter_resolved(
            ctx, elog, pick, reason="decider_bulloff",
            mode=(st.config or {}).get("starter_mode") or "bulloff")
    else:
        # Keep assign (and the rest of the pre-opening cfg) for rematch; merge patch
        # (leg_starter / numbers) onto the live game config that stats.db stores.
        cfg2 = {**(pend.get("config") or {}), **patch}
        st.game = build_game(match_mode, cfg2)
        st.mode = match_mode
        st.player = match_player
        st.config = pin_dealt_board(st.game, cfg2)
        st.finished = False
        st.history = []
        st.held = []
        st.throw_in_visit = 0
        st.visit_cap = compute_visit_cap()
        st.awaiting_pull = True
        if getattr(st.game, "per_player_stats", False):
            from trainer.pipeline.score import seat_tracked_flags
            tracked = seat_tracked_flags(st.game.players, st.config)
            runs = [("%s-p%d" % (st.run_id, i),
                     identity.normalize_player(n) if identity else n.strip().lower(),
                     tracked[i])
                    for i, n in enumerate(st.game.players)]
            from trainer.pipeline.core import with_clock_stamp
            local_cfg = with_clock_stamp(st, ctx.local_stats_config(st.config, st.game.players))
            stats_safe(lambda: stats.start_multi(runs, match_mode, local_cfg, rig_id,
                                                 time.time()))
        else:
            from trainer.pipeline.score import row_tracked
            from trainer.pipeline.core import with_clock_stamp
            players = getattr(st.game, "players", None) or [st.player]
            local_cfg = with_clock_stamp(st, ctx.local_stats_config(st.config, players))
            tracked = row_tracked(st.config, len(players))
            stats_safe(lambda: stats.new_game(run_id=st.run_id, mode=match_mode,
                                              config=local_cfg, player=st.player,
                                              rig_id=rig_id, started_ts=time.time(),
                                              tracked=tracked))
        elog_kwargs = {
            "run_id": st.run_id, "mode": match_mode,
            **{k: v for k, v in patch.items()},
        }
        if "starter_reason" in meta or phase_name == "bulloff":
            elog_kwargs["winner_idx"] = getattr(phase, "winner_idx", None)
            elog_kwargs["winner"] = st.starter_by
            elog_kwargs["reason"] = st.starter_reason
        elog(meta.get("elog_type") or ("%s_result" % phase_name), **elog_kwargs)
        if phase_name == "bulloff" or meta.get("journal"):
            journal_starter_resolved(
                ctx, elog, int(patch.get("leg_starter", 0)),
                reason="bulloff",
                mode=(st.config or {}).get("starter_mode") or "bulloff")

    extra = {}
    if phase_name == "bulloff":
        extra["after_bulloff"] = True
        if pend.get("kind") == "decider":
            extra["after_decider"] = True
    publish_game_start(p, match_mode, st.config, [st.player], **extra)
