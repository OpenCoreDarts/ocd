"""Rebuild a free-play game from stats.db after a trainer restart (0.9.25).

Tournaments already resume from their journal. Free-play only lived in process
memory; after a service restart the UI said "game was lost" even though every
committed throw was still on disk. This module:

  1. finds the active run family in stats.db
  2. replays non-voided throws into a fresh game object (same pure apply_throw path)
  3. returns enough for Pipeline to reinstall the ORIGINAL run_id on the board

Limitations (documented in the UI): unconfirmed held darts are not in the DB;
mid bull-off is not resumed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional, TypeGuard, get_args

from trainer.games.base import Ring, Throw, catch_up_display, display_held
from trainer.games.registry import make_game

_WARNED: set = set()       # run families already reported as un-resumable (find_resumable is polled)


def _warn_once(key: str, what: str, e: BaseException) -> None:
    if key in _WARNED:
        return
    _WARNED.add(key)
    print("[resume] %s %s (%s: %s) — not offered for resume" % (what, key, type(e).__name__, e),
          flush=True)


def _rebuild_game(mode: str, config: dict):
    """Same wrapping live /game/new uses (pipeline.build_game).

    make_game('x01', {players:[a,b]}) is a solo X01 — the second player is
    dropped. Live play wraps that in MultiPlayer. Resume must too.
    config.teams → TeamGame (2v2), mirroring pipeline.build_game.
    """
    from trainer.games.multiplayer import MultiPlayer
    from trainer.games.teams import TeamGame
    cfg = dict(config or {})
    players = list(cfg.get("players") or [])
    if mode == "match501":
        return make_game(mode, cfg)
    from trainer.games.registry import GAMES, SHARED_STATE_PARTY_MODES
    if (mode in ("cricket", "cricket_noscore") or mode in SHARED_STATE_PARTY_MODES
            or getattr(GAMES.get(mode), "is_opening_phase", False)):
        return make_game(mode, cfg)
    if cfg.get("teams"):
        return TeamGame.init_from(mode, cfg)
    if len(players) > 1:
        # the seat a coin flip or a bull-off chose to start; 0 = seat 0
        return MultiPlayer.init_from(mode, players, cfg, leg_starter=int(cfg.get("leg_starter") or 0))
    return make_game(mode, cfg)

# run_id-p0 / run_id-p1 siblings from MultiPlayer.per_player_stats
_P_SUFFIX = re.compile(r"-p(\d+)$")


class ResumeError(ValueError):
    """Resumable candidate missing, corrupt, or already finished."""


@dataclass
class Resumable:
    """One free-play game the player can resume after a restart."""
    run_id: str                 # base id (no -pN); what st.run_id should become
    run_ids: list[str]          # all stats rows in the family (for throw load / abandon)
    mode: str
    config: dict
    player: str
    players: list[str]
    throws_n: int
    label: str
    started_ts: float | None = None   # the game row's start (a guest's grace covers this game only)


def base_run_id(run_id: str) -> str:
    m = _P_SUFFIX.search(run_id or "")
    return run_id[: m.start()] if m else (run_id or "")


def family_run_ids(active: list[dict], base: str) -> list[str]:
    """All active rows that belong to `base` (exact match or -pN siblings)."""
    out = []
    for g in active:
        rid = g.get("run_id") or ""
        if rid == base or base_run_id(rid) == base:
            out.append(rid)
    return out or ([base] if base else [])


def _players_from(cfg: dict, player: str) -> list[str]:
    ps = list(cfg.get("players") or [])
    if ps:
        return [str(p) for p in ps]
    return [player] if player else ["player"]


def _label_from_state(mode: str, players: list[str], state: dict | None) -> str:
    """Short human line for the resume card."""
    st = state or {}
    # partners stand together: in throw order they would read as opponents
    sides = [" + ".join(pair) for pair in st.get("teams") or []] or players
    names = " vs ".join(sides) if sides else mode
    rem = st.get("remaining")
    if isinstance(rem, list) and rem:
        score_bit = "–".join(str(int(x)) if x is not None else "?" for x in rem)
    elif st.get("score") is not None:
        score_bit = str(st.get("score"))
    else:
        score_bit = None
    who = st.get("current_player") or st.get("display_current_player")
    legs = st.get("legs")
    bits = [names]
    if score_bit:
        bits.append(score_bit)
    if isinstance(legs, list) and any(legs):
        bits.append("legs " + "–".join(str(x) for x in legs))
    if who:
        bits.append("%s to throw" % who)
    bits.append(mode)
    return " · ".join(bits)


_RINGS = frozenset(get_args(Ring))


def _is_ring(r: str) -> TypeGuard[Ring]:
    return r in _RINGS


def _ring(raw) -> Ring:
    """A stored row's ring. Every game only ever compares a ring against these names, so a value
    outside them (never written by the board) already played exactly like a miss."""
    r = str(raw or "miss")
    return r if _is_ring(r) else "miss"


def replay_game(mode: str, config: dict, throws: list[dict]):
    """Build a fresh game and apply every committed throw in order.

    Pulls: each row says how many came after it (`pulls`), and the last visit of a rebuilt game was
    pulled only when its row says so: the turn passes there. A row that does not know (None) is taken
    as pulled once where the next one is of another round.
    """
    cfg = dict(config or {})
    raw_skips = cfg.pop("skips", None)
    game = _rebuild_game(mode, cfg)
    skip_log = ([e for e in raw_skips if isinstance(e, dict)]
                if isinstance(raw_skips, list) else [])
    skip_i = 0
    applied = 0

    def _skip_after(entry: dict) -> int | None:
        raw = entry.get("after")
        if type(raw) is int:
            return raw
        return None

    def apply_skips(at: int) -> None:
        nonlocal skip_i
        restore = getattr(game, "restore_skip", None)
        if not callable(restore):
            skip_i = len(skip_log)
            return
        while skip_i < len(skip_log):
            entry = skip_log[skip_i]
            after = _skip_after(entry)
            if after is None:
                raise ValueError("bad skip log entry")
            if after != at:
                break
            # Skips only happen between visits. After N darts the live game pulled
            # before the skip; replay must do the same or `from` still names the thrower.
            if at > 0 and int(getattr(game, "_visit_darts", 0) or 0) > 0:
                pull = getattr(game, "new_visit", None)
                if callable(pull):
                    pull()
            restore(entry)
            skip_i += 1

    apply_skips(0)
    decider_starter = cfg.get("decider_starter")
    prev_round = None
    pulls: int | None = None

    def pull(times: int) -> None:
        if hasattr(game, "new_visit"):
            for _ in range(times):
                game.new_visit()

    for t in throws:
        if t.get("voided"):
            continue
        ri = t.get("round_idx")
        if pulls is not None:
            pull(pulls)
        elif prev_round is not None and ri is not None and ri != prev_round:
            pull(1)
        if ri is not None:
            prev_round = ri
        pulls = t.get("pulls")
        apply_skips(applied)
        evs = game.apply_throw(Throw(
            score=str(t.get("score") or "MISS"),
            sector=t.get("sector"),
            ring=_ring(t.get("ring")),
            x=t.get("x_mm"),
            y=t.get("y_mm"),
        ))
        applied += 1
        if (decider_starter is not None
                and any(getattr(e, "type", None) == "decider" for e in (evs or ()))
                and hasattr(game, "leg_starter")):
            n_seats = max(len(getattr(game, "players", None) or [1]), 1)
            pick = int(decider_starter) % n_seats
            game.leg_starter = pick
            game.cur = pick
    if pulls and not getattr(game, "is_over", False):
        pull(pulls)
    apply_skips(applied)
    restore = getattr(game, "restore_skip", None)
    if callable(restore) and skip_i < len(skip_log):
        raise ValueError("skip log does not match committed throws")
    if getattr(game, "waiting", None):
        raise ValueError("the log does not say when a player joined")
    if hasattr(game, "skip_log"):
        game.skip_log = list(skip_log)
    # The loop pulls between rounds, so every visit gets its new_visit() EXCEPT the last one.
    # Modes that hold the highlight / round until the pull therefore resume a number behind.
    # Catch-up must not call MultiPlayer.new_visit: casual rotation would steal the turn.
    if display_held(game):
        catch_up_display(game)
    return game


def darts_since_pull(throws: list[dict]) -> int | None:
    """How many of the last darts still wait for their pull. None: the rows do not say."""
    n = 0
    for t in reversed([t for t in throws if not t.get("voided")]):
        pulls = t.get("pulls")
        if pulls is None:
            return n or None
        if pulls:
            break
        n += 1
    return n


def find_resumable(stats) -> Optional[Resumable]:
    """Pick the newest active free-play family that still replays as not-over.

    Returns None when nothing is worth offering (no active rows, bull-off only,
    or the game is already finished after replay — in which case we mark it finished).
    """
    active = stats.active_games()
    if not active:
        return None
    # Newest first (the last interrupted game).
    active_sorted = sorted(active, key=lambda g: (g.get("started_ts") or 0, g.get("run_id") or ""),
                           reverse=True)
    seen_bases: set[str] = set()
    for g in active_sorted:
        base = base_run_id(g["run_id"])
        if not base or base in seen_bases:
            continue
        seen_bases.add(base)
        mode = g.get("mode") or ""
        from trainer.games.registry import GAMES
        if mode == "bulloff" or getattr(GAMES.get(mode), "is_opening_phase", False):
            continue
        cfg = dict(g.get("config") or {})
        # Strip one-shot restore injection if present in old hot-patches.
        cfg.pop("restore", None)
        rids = family_run_ids(active, base)
        throws = stats.throws_for_runs(rids)
        if not throws and not cfg.get("skips"):
            # Opened but no dart yet — still resumable (empty board, same setup).
            players = _players_from(cfg, g.get("player") or "")
            return Resumable(
                run_id=base, run_ids=rids, mode=mode, config=cfg,
                player=g.get("player") or (players[0] if players else ""),
                players=players, throws_n=0,
                label=_label_from_state(mode, players, {"teams": cfg.get("teams")}) + " · no darts yet",
                started_ts=g.get("started_ts"),
            )
        try:
            game = replay_game(mode, cfg, throws)
        except Exception as e:  # noqa: BLE001 — one bad family must not hide the others
            _warn_once(base, "could not replay", e)
            continue
        if not throws:
            # Skips with no dart yet: replay so a corrupt skip log is not offered.
            players = _players_from(cfg, g.get("player") or "")
            state = game.state() if hasattr(game, "state") else {}
            return Resumable(
                run_id=base, run_ids=rids, mode=mode, config=cfg,
                player=g.get("player") or (players[0] if players else ""),
                players=players, throws_n=0,
                label=_label_from_state(mode, players, state) + " · no darts yet",
                started_ts=g.get("started_ts"),
            )
        if getattr(game, "is_over", False):
            # Process died after the winning dart was committed — close the row.
            try:
                summary = game.state() if hasattr(game, "state") else {}
                metric = float(getattr(game, "metric", 0) or 0)
                kind = getattr(game, "metric_kind", None) or "higher_better"
                import time as _t
                for rid in rids:
                    stats.finish_game(rid, _t.time(), metric, kind, summary if rid == rids[0] else {})
            except Exception as e:  # noqa: BLE001 — still over; still not offered
                _warn_once(base, "could not close finished game", e)
            continue
        players = _players_from(cfg, g.get("player") or "")
        state = game.state() if hasattr(game, "state") else {}
        return Resumable(
            run_id=base, run_ids=rids, mode=mode, config=cfg,
            player=g.get("player") or (players[0] if players else ""),
            players=players, throws_n=len(throws),
            label=_label_from_state(mode, players, state),
            started_ts=g.get("started_ts"),
        )
    return None


def resumable_public(r: Optional[Resumable]) -> Optional[dict[str, Any]]:
    if r is None:
        return None
    return {
        "run_id": r.run_id,
        "mode": r.mode,
        "players": list(r.players),
        "label": r.label,
        "throws_n": r.throws_n,
    }
