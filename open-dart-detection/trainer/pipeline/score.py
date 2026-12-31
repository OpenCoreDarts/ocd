"""Scoring + the training record: commit one dart (advance the game, publish it, write its
frames/label/stats row/central metadata), highscores, and the correction definition.

`commit` takes the Pipeline itself (CommitHost below names the slice it uses); the record
helpers it calls (throw_meta, persist_throw_frames, buffer_throw) are plain functions of
their inputs and are looked up on this module at call time.
"""
from __future__ import annotations

import copy
import dataclasses
import os
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from trainer.pipeline.errors import GAME_REFUSED, PipelineConflict

from trainer import throw_store
from calibration.board_geometry import score_parts
from trainer import boards, params, perf
from trainer.events import FORWARDED_GAME_EVENTS, derive_outcome
from trainer.games.base import Throw, player_config
from trainer.online_match_port import live_match_port, notify_match_port
from trainer.pipeline.dart import Dart
from trainer.pipeline.decide import remember_ui
from trainer.pipeline.events import highscore_payload, public_throw_facts, throw_run_id
from trainer.pipeline.hold import is_success
from trainer.visit_band import attach_visit_band, committed_scores, event_flags, is_checkout
from trainer.pipeline.game_shapes import (
    decided_places, has_player_metric, is_per_player_composite, is_ranked, is_seated_cricket,
    is_x01_finish, winner_facts, won_x01,
)
from trainer.pipeline.visit import announce_places
from trainer.session import SessionState, context_outcome

if TYPE_CHECKING:
    from trainer.context import TrainerContext


def counted_dart_refused(game) -> bool:
    """True when the running game, or the seat / side on turn, will not count another dart.

    Pass-the-board keeps the match open after one seat has finished its rounds; that seat's
    game then ignores the dart. Opening phases are excluded: a surplus dart there is not
    scored, but its frames are still kept.
    """
    if game is None:
        return False
    if getattr(game, "is_opening_phase", False) or getattr(game, "name", None) == "bulloff":
        return False
    if bool(getattr(game, "is_over", False)):
        return True
    games = getattr(game, "games", None)
    if not isinstance(games, list) or not games:
        return False
    idx = getattr(game, "current_team", None)
    if type(idx) is not int:
        idx = getattr(game, "cur", None)
    if type(idx) is int and 0 <= idx < len(games):
        return bool(getattr(games[idx], "is_over", False))
    return False


def record_index(st, restored: int | None, tiv: int) -> tuple[int, int]:
    """(the tNN of this dart's capture id — also its dart_index / throw-NN folder —, the round's
    last record before it). The index is the visit's dart count — except in a round brought back by
    ↩ Revert pull: a restored dart keeps the index central already holds it under, and any other
    dart takes the next index no dart of the round has used. A removal after a
    revert used to shift every later dart one id down, so central wrote dart 2's label over dart 1's frames.

    The second value is the record this dart's prev_frame names (0 = the round's reference): the
    previous record actually PRESENT, never `n - 1` — an undone or skipped index has no folder.
    An id taken here and then not kept goes back with release_record."""
    key = str(st.round_dir)
    if st.record_round != key:
        st.record_round, st.record_used, st.record_last = key, set(), 0
    prev = int(st.record_last or 0)
    if restored:
        n = int(restored)
    else:
        n = int(tiv)
        while n in st.record_used:
            n += 1
    st.record_used.add(n)
    st.record_last = n
    return n, prev


def release_record(st, rec: int, prev: int, *, give_back: bool) -> None:
    """Undo record_index for a dart that is no longer a dart (/undo, a failed journal write).
    `record_last` goes back to the record before it in any case: that is the board the next dart is
    diffed against (/undo pops visit_frames too). The id itself is freed only when `give_back` —
    the dart never left the rig. An id central already holds (flushed, or restored by a revert) is
    never handed out again: a later dart under it would relabel frames that are not its own."""
    if st.record_round != str(st.round_dir):
        return
    if give_back:
        st.record_used.discard(int(rec))
    st.record_last = int(prev or 0)


def _hist_rec(h: dict) -> int:
    """A history entry's record index (entries carry it since 0.11.41; the folder name says it too)."""
    if h.get("rec"):
        return int(h["rec"])
    try:
        return int(Path(h["td"]).name.split("-")[1])
    except (KeyError, IndexError, ValueError):
        return 0


def restore_record_ids(st, snap: dict) -> bool:
    """↩ Revert pull: give the restored round its record ids back. Returns True when the card was
    paired with the flush (or nothing was flushed); False = the caller logs it as unpaired.

    The flush (`st.last_flushed`, keyed by folder) holds the snapshot's own committed darts — their
    folders are in snap["visit_buf"] and they are restored as they were — plus one throw per card
    dart, committed in card order. So the flushed throws of the snapshot's round that the snapshot
    did NOT already hold are the card's, in flush (= commit) order. Before 0.11.41 the pairing was by
    count over the whole flush, so a visit with a typed-in or ✓ Confirm-ed dart before the card
    never paired.

    Unpaired, nothing is stamped here and every id the flush used stays spent: a dart without a
    stamp takes a fresh id (one an earlier revert stamped keeps that stamp — it travels with the
    dart). Relabelling by position instead would put one dart's label on another's frames as
    soon as a card dart is removed — central keeps the frames it has and takes only the label."""
    rd = str(snap["round_dir"])
    used = set(st.record_used) if st.record_round == rd else set()
    hist = [h for h in snap["history"] if str(Path(h.get("td", "")).parent) == rd]
    # what the snapshot already holds as COMMITTED: visit_buf, and history for a visit a game-ending
    # dart flushed inline before the pull
    kept = {str(t["td"]) for t in snap["visit_buf"]} | {str(h.get("td")) for h in hist}
    flushed = [(td, m) for td, m in (st.last_flushed or {}).items() if str(Path(td).parent) == rd]
    used |= {int(m["dart_index"]) for _, m in flushed if m.get("dart_index")}
    used |= {_hist_rec(h) for h in hist} - {0}
    flushed_tds = {td for td, _ in flushed}
    for h in hist:
        if str(h.get("td")) in flushed_tds:
            # back in visit_buf, but central has it: /undo must never give this id back
            h["flushed"] = True
    st.record_round, st.record_used = rd, used
    st.record_last = _hist_rec(hist[-1]) if hist else 0
    held = snap["held"]
    if not snap["n_flushed"]:
        return True
    # FLUSH order, which is the commit order = the card's order. NOT dart_index order: after an
    # earlier revert a dart added in front of a restored one commits first but holds a higher id
    # (0.11.41 sorted here, and a second revert gave every dart another dart's id).
    card = [m for td, m in flushed if td not in kept and m.get("dart_index")]
    if len(card) != len(held) or len(card) != snap["n_flushed"]:
        return False
    if any(h.get("record_index") and int(h["record_index"]) != int(m["dart_index"])
           for h, m in zip(held, card)):
        return False                 # a dart already stamped otherwise: the pairing is wrong
    for h, m in zip(held, card):
        h["record_index"] = int(m["dart_index"])
        h["flushed_capture_id"] = m.get("capture_id")
        if m.get("central_queued"):
            h["central_queued"] = True
        if m.get("central_skipped"):
            h["central_skipped"] = True
    return True


def is_corrected(confirmed, proposed, shown_miss: bool = False) -> bool:
    """THE definition of a correction — one helper for BOTH write paths (_throw_meta and
    /correct) so they can never drift again.
    A correction is a tap that moved the point > _ACCEPT_TOLERANCE_MM OR changed the
    scored segment (score-STRING equality: a sub-6mm cross-wire fix is a correction;
    a MISS-wedge move is not). Sub-6mm cross-wire fixes were stored corrected=false for
    months — 109 recovered retroactively.

    `shown_miss`: the board showed this dart as a no-position MISS ("the model cannot tell") while
    it kept the model's vague point as `proposed`. The player saw M, so what they are measured
    against is M: giving that dart a place that scores is a correction wherever the tap lands,
    also exactly on the hidden point (two such darts were stored accepted).
    It is read BEFORE `proposed`: live Step 3's no-evidence MISS keeps no point at all
    (`proposed` None), and returning on that first stored the player's MISS -> S18 as accepted
    (the first return left that dart marked accepted). A dart with no point that was NOT shown as a miss (a manual
    dart) still has nothing to be measured against: not a correction."""
    if confirmed is None:
        return False
    if shown_miss and score_parts(confirmed["x"], confirmed["y"])[0] != "MISS":
        return True
    if proposed is None:
        return False
    if ((confirmed["x"] - proposed["x"]) ** 2 +
            (confirmed["y"] - proposed["y"]) ** 2) > params._ACCEPT_TOLERANCE_MM ** 2:
        return True
    return (score_parts(confirmed["x"], confirmed["y"])[0]
            != score_parts(proposed["x"], proposed["y"])[0])


def x01_leg_averages(stats, run_id: str | None, start: int, darts: int, leg: int | None = None,
                     thrower: str | None = None) -> dict:
    """The averages an X01 board row carries, from the board's own stats rows for
    that leg (`leg` and `thrower` pick it out of a match run, which holds both players' darts
    of every leg). Fails closed: no stats, a read error, or a dart count that differs from the
    game's own gives {} — the row keeps its old shape and the board shows a dash, never a
    number worked out from the wrong darts."""
    if stats is None:
        return {}
    try:
        from trainer.stats import x01_metrics
        rows = stats.throws(run_id)
        if leg is not None:
            rows = [t for t in rows if _row_leg(t) == int(leg)]
        if thrower is not None:
            rows = [t for t in rows if (t.get("context") or {}).get("thrower") == thrower]
        if len(x01_metrics.live(rows)) != int(darts):
            return {}
        return x01_metrics.leg_averages(rows, int(start))
    except Exception:  # noqa: BLE001 — a stats read must never cost the board row
        return {}


def _row_leg(t: dict) -> int | None:
    """The leg a stats row was thrown in (its context's `leg`), or None when it carries none."""
    leg = (t.get("context") or {}).get("leg")
    return None if leg is None else int(leg)


def stats_off_list(config) -> list[bool]:
    """Per-seat Stats OFF flags from a game config (empty → everyone ON)."""
    off = (config or {}).get("stats_off")
    return list(off) if isinstance(off, list) else []


def is_teams_game(config) -> bool:
    """True when ``config.teams`` is set — 2v2 never posts solo boards or Elo."""
    return bool((config or {}).get("teams"))


def is_party_mode(mode: str | None) -> bool:
    """Shared-state party games (Gotcha / Killer / Tic-Tac-Toe) — own finish path."""
    from trainer.games.registry import SHARED_STATE_PARTY_MODES
    return mode in SHARED_STATE_PARTY_MODES


def is_no_board_mode(mode: str | None) -> bool:
    """Party games and Golf — stats.db yes, competitive boards never. Party 501 is no part of
    this: its players each play an x01."""
    from trainer.games.registry import NO_BOARD_MODES
    return mode in NO_BOARD_MODES


def pressure_changes_rules(g) -> bool:
    """Pressure on Checkout 121 (a miss resets) or Around the Clock (a blank visit steps back) plays
    by other rules than the leaderboard's: such a run is never posted (stats.db only). Bob's 27 keeps
    its rules under Pressure and posts as usual."""
    return bool(getattr(g, "pressure", False)) and getattr(g, "name", None) in ("checkout", "around_the_clock")


def seat_stats_off(config, players, name) -> bool:
    """True when `name` sits in a stats_off seat (case-insensitive name match).

    Fail closed: if any seat is Stats OFF and `name` is missing or unmatched,
    treat as OFF so central/board exits never leak an unresolved OFF seat.
    """
    off = stats_off_list(config)
    if not off or not any(off):
        return False
    if name is None:
        return True
    needle = str(name).strip().lower()
    for i, p in enumerate(players or []):
        if str(p).strip().lower() == needle:
            return bool(i < len(off) and off[i])
    return True  # unmatched while any OFF — never invent a central upload


def row_tracked(config, n_players: int | None = None) -> bool:
    """Single-row modes: tracked unless every seat is OFF."""
    off = stats_off_list(config)
    if not off:
        return True
    if n_players is not None:
        off = off[: max(0, int(n_players))]
    return not (off and all(off))


def seat_tracked_flags(players, config) -> list[bool]:
    """Per-seat tracked flags for multipass rows (False = Stats OFF)."""
    off = stats_off_list(config)
    return [not (i < len(off) and off[i]) for i in range(len(players or []))]


def post_x01_finish(st, rig_id, post_board, player: str, darts: int, finish, out: str, run_id: str,
                    averages: dict | None = None, start: int | None = None, seat: int | None = None):
    """A completed X01 leg/run: darts-to-finish onto its combo board; the checkout onto the
    global Highest Finish board when double-out (every leg is a real leg).
    `averages` (x01_leg_averages) rides in the darts-to-finish row's details.
    `start` is the seat's X01 start (handicaps); falls back to scalar config start.
    `seat`: where the player sits in a game with rules per player. The row then says that player's
    own rules, so whoever replays the darts plays the right game."""
    config = st.config if seat is None else player_config(st.config, seat)
    # Party 501's skipped turns: without them a player's visits look as if some never arrived.
    if skips := getattr(getattr(st, "game", None), "skip_log", None):
        config = {**config, "skips": list(skips)}
    if start is None:
        raw = (st.config or {}).get("start", 501)
        start = int(raw) if isinstance(raw, (int, float)) else 501
    else:
        start = int(start)
    details = {"finish": finish, "out": out}
    for k in ("avg", "first9", "avg_to_170"):
        if averages and averages.get(k) is not None:
            details[k] = averages[k]
    double_in = (config or {}).get("double_in") is True
    post_board({"player": player, "rig_id": rig_id, "run_id": run_id,
                "game_mode": boards.board_key(start, out, double_in),
                "metric": float(darts),
                "metric_kind": "lower_better", "game_config": config,
                "details": details})
    # Highest Finish is the straight-in double-out board. Double-In checkouts stay off it.
    if out == "double" and finish and not double_in:
        post_board({"player": player, "rig_id": rig_id, "run_id": run_id + "-fin",
                    "game_mode": "x01_finish", "metric": float(finish),
                    "metric_kind": "higher_better", "game_config": config,
                    "details": {"darts": darts}})


def post_shanghai(st, rig_id, post_board, player: str, sub, run_id: str) -> bool:
    """A Shanghai (S+D+T of the number in one round) WINS instantly, which truncates the
    game: a round-1 Shanghai banks 6 points where a played-out 7-round game reaches 252,
    so the points board can never rank the win. The achievement gets its own board, ranked
    by DARTS — best possible 3. Exactly the split x01 already uses (darts-to-finish on the
    combo board, the checkout on `x01_finish`). Returns True when it took the row, so the
    caller skips the points board for that run."""
    if not getattr(sub, "won", False):
        return False
    post_board({"player": player, "rig_id": rig_id, "run_id": run_id,
                "game_mode": "shanghai_hit", "metric": float(sub.darts_thrown),
                "metric_kind": "lower_better", "game_config": st.config,
                "details": {"round": sub.state().get("round"), "score": sub.score}})
    return True


class HighscoreHost(Protocol):
    """What record_highscore reads — trainer.pipeline.core.Pipeline in production."""
    st: SessionState
    ctx: "TrainerContext"


def record_highscore(p: HighscoreHost):
    """A finished game's rows: stats.db finish, the board(s), the ranked Elo result."""
    st, ctx = p.st, p.ctx
    rig_id, identity, post_board, stats_safe, stats, submitter = (
        ctx.rig_id, ctx.identity, ctx.post_board, ctx.stats_safe, ctx.stats, ctx.submitter)
    off = stats_off_list(st.config)
    # Collaborative 2v2 never pollutes solo highscores / Ranked Elo.
    # Party modes write stats.db only — never competitive boards/central.
    teams = is_teams_game(st.config)
    party = is_party_mode(getattr(st.game, "name", None))
    no_board = is_no_board_mode(getattr(st.game, "name", None)) or is_no_board_mode(
        getattr(st.game, "base", None))

    def post_x01_fn(player, darts, finish, out, run_id, start=None, seat=None):
        if start is None:
            raw = (st.config or {}).get("start", 501)
            start = int(raw) if isinstance(raw, (int, float)) else 501
        else:
            start = int(start)
        post_x01_finish(st, rig_id, post_board, player, darts, finish, out, run_id,
                        averages=x01_leg_averages(stats, run_id, start, darts),
                        start=start, seat=seat)

    def post_shanghai_fn(player, sub, run_id):
        return post_shanghai(st, rig_id, post_board, player, sub, run_id)

    g = st.game
    # An opening phase is not a scored game — never board/Elo.
    if getattr(g, "is_opening_phase", False) or getattr(g, "name", None) == "bulloff":
        return
    if g is None:   # unreachable: every caller checks st.game.is_over first
        return
    if is_per_player_composite(g):
        now = time.time()
        for i, sub in enumerate(g.games):
            run = "%s-p%d" % (st.run_id, i)
            name = identity.normalize_player(g.players[i]) if identity else g.players[i].strip().lower()
            stats_safe(lambda run=run, sub=sub: stats.finish_game(
                run_id=run, ended_ts=now, metric=sub.metric, metric_kind=sub.metric_kind,
                summary=sub.state()))
            if teams or no_board or (i < len(off) and off[i]):
                continue  # 2v2 / party-no-board / Stats OFF: local finish only
            if getattr(g, "base", g.name) == "x01":
                if won_x01(sub):
                    post_x01_fn(name, sub.darts, sub.finish, sub.out, run,
                                start=getattr(sub, "start", None), seat=i)
                continue
            if not sub.is_over:
                continue
            if getattr(g, "base", g.name) == "shanghai" and post_shanghai_fn(name, sub, run):
                continue
            row = {"player": name, "rig_id": rig_id, "run_id": run,
                   "game_mode": getattr(sub, "board_key", None) or g.name,
                   "metric": getattr(sub, "board_metric", sub.metric), "metric_kind": sub.metric_kind,
                   "game_config": st.config, "details": sub.state()}
            if row["metric"] is None:
                continue
            sv = getattr(sub, "variant", None)
            post_board(row, extra_tags=(["variant:%s" % sv] if sv else None))
        return
    stats_safe(lambda: stats.finish_game(run_id=st.run_id, ended_ts=time.time(),
                                         metric=g.metric, metric_kind=g.metric_kind,
                                         summary=g.state()))
    if teams and getattr(g, "per_player_stats", False):
        # A game of pairs has a row per player and none of its own. No metric: the darts
        # of the leg are the pair's, not one player's result.
        now, summary = time.time(), g.state()
        for i in range(len(getattr(g, "players", None) or [])):
            run = "%s-p%d" % (st.run_id, i)
            stats_safe(lambda run=run: stats.finish_game(
                run_id=run, ended_ts=now, metric=None, metric_kind=g.metric_kind, summary=summary))
        return
    if party and g is not None:
        # Per-seat local finish for stats.db; never boards / central.
        players = getattr(g, "players", None)
        if players:
            now = time.time()
            kind = g.metric_kind
            for i, pname in enumerate(players):
                run = "%s-p%d" % (st.run_id, i)
                name = identity.normalize_player(pname) if identity else pname.strip().lower()
                pm = getattr(g, "player_metric", None)
                metric = float(pm(i)) if callable(pm) else float(g.metric or 0.0)
                pv = getattr(g, "player_view", None)
                summary = pv(i) if callable(pv) else g.state()
                stats_safe(lambda run=run, metric=metric, kind=kind, summary=summary: stats.finish_game(
                    run_id=run, ended_ts=now, metric=metric, metric_kind=kind, summary=summary))
                _ = name  # reserved for a future local-only board; party never posts
            return
    if is_seated_cricket(g):
        now = time.time()
        vtag = getattr(g, "variant_tag", None) or ("variant:%s" % getattr(g, "variant", "score"))
        kind = g.metric_kind
        # Random/Hidden Cricket must never pollute standard Cricket boards /
        # central — still finishes stats.db (personal recap & averages).
        skip_board = getattr(g, "targets_mode", "standard") != "standard"
        for i, pname in enumerate(g.players):
            run = "%s-p%d" % (st.run_id, i)
            name = identity.normalize_player(pname) if identity else pname.strip().lower()
            metric = float(g.player_metric(i)) if has_player_metric(g) else float(
                g.points[i] if g.scoring else g.darts[i])
            stats_safe(lambda run=run, metric=metric, kind=kind, i=i: stats.finish_game(
                run_id=run, ended_ts=now, metric=metric, metric_kind=kind,
                summary=g.player_view(i)))
            if teams or skip_board or (i < len(off) and off[i]):
                continue
            if g.variant == "noscore" and not g.all_closed(i):
                continue
            # Cut-throat ranks the FEWEST points taken: a loser who took none, or a solo game (nobody can
            # score on you), would rank first. Only a winner of a game against someone is boarded.
            # (all_closed alone is not enough: a player can close out with MORE points and still lose)
            if g.variant == "cutthroat" and (len(g.players) < 2 or getattr(g, "_winner", None) != i):
                continue
            post_board({"player": name, "rig_id": rig_id, "run_id": run,
                        "game_mode": "cricket", "metric": metric, "metric_kind": kind,
                        "game_config": {**(st.config or {}), "variant": getattr(g, "variant", "score")},
                        "details": g.player_view(i)},
                       extra_tags=[vtag])
        return
    result = getattr(g, "result", None)
    if result is not None:
        if teams:
            return  # 2v2: local finish only — never Elo / solo boards
        if is_ranked(g) and submitter is not None:
            winner, loser = result
            # A missing `configured` stays the attached path (test doubles that predate the flag).
            detached = getattr(submitter, "configured", True) is False
            from trainer.m13_send import M1_RANKED, elo_gate
            # A play-only guest or household member stays on this board.
            # A seat that consented to this K is posted when the clock is reliable and central
            # advertises delegation. `tu` (this board holds K and the clock is not reliable)
            # keeps every seat, residents included, local. No K keeps today's marks.
            gate = elo_gate(ctx, [winner, loser], any(off), detached)
            if gate == "local":
                stats_safe(lambda: stats.patch_summary(st.run_id, {"elo_status": "local"}))
                ctx.elog("elo_local", run_id=st.run_id)
                return
            # the npubs the two played with, recorded at the start, never a
            # name lookup at send time; each side's name as only that player sets it, and its time
            elo = {"winner": winner, "loser": loser, "rig_id": rig_id,
                   "legs_to_win": g.legs_to_win, "legs": list(g.legs),
                   "start": getattr(g.games[0], "start", 501) if g.games else 501,
                   "run_id": st.run_id}
            for side, who in (("winner", winner), ("loser", loser)):
                up = ctx.upload_identity(who)
                elo["%s_npub" % side] = up["player_npub"]
                if up.get("player_npub") and up.get("name_ts") is not None:
                    elo["%s_name" % side], elo["%s_name_ts" % side] = up["player"], up["name_ts"]
            if gate == "consent":
                elo[M1_RANKED] = True
            submitter.post_elo(elo)
        return
    if teams:
        return  # belt-and-braces: no solo board path for 2v2
    if no_board:
        return  # Golf (and later Pin Sniper): stats.db only, never competitive boards
    if is_x01_finish(g):
        if getattr(g, "won", False) and not (off and off[0]):
            post_x01_fn(st.player, g.darts, g.finish, g.out, st.run_id,
                        start=getattr(g, "start", None))
        return
    if off and off[0]:
        return
    if g.name == "shanghai" and post_shanghai_fn(st.player, g, st.run_id):
        return
    if pressure_changes_rules(g):
        return  # other rules than the board's: stats.db only
    payload = highscore_payload(st, rig_id)
    if payload.get("metric") is None:
        return
    v = getattr(g, "variant", None)
    post_board(payload, extra_tags=(["variant:%s" % v] if v else None))


def withdraw_result(ctx, st, was, was_finished: bool) -> None:
    """`was` is the game with a dart that has just been taken back. Where that dart had ended the game
    or a leg, and now it goes on: the game's rows run again, and the scores that dart brought leave
    the lists. A score already sent is replaced when the game or the leg ends again."""
    base, legs = st.run_id, [sum(getattr(g, "legs", None) or []) for g in (was, st.game)]
    reopened = was_finished and not st.finished
    runs = ["%s-l%d" % (base, legs[1] + 1)] if legs[0] > legs[1] else []
    if not base or not (runs or reopened):
        return
    if reopened:
        stats = ctx.stats
        if stats is not None:
            ctx.stats_safe(lambda: stats.reopen_game(base))
        runs += [base] + ["%s-p%d" % (base, i) for i in range(len(getattr(st.game, "players", None) or []))]
    runs += [run + "-fin" for run in runs]
    ctx.local_lb.withdraw(runs)
    waiting = getattr(ctx.submitter, "withdraw_scores", None)
    ctx.elog("result_withdrawn", run_id=base, reopened=reopened,
             unsent=waiting(runs) if callable(waiting) else 0)


@dataclasses.dataclass(frozen=True)
class DartFacts:
    """One committed dart's facts, built ONCE in commit() and handed to every record it writes
    (central meta, label.json, the stats.db row). Before this, the same dozen facts were re-passed
    as loose — and sometimes renamed — keyword arguments to each writer.

    The names here are the PIPELINE's names. Each persistence boundary keeps its own field names
    and does the mapping itself (throw_meta: `tiv` -> "dart_index", `confirmed` -> "confirmed_mm";
    persist_throw_frames: `proposed` -> "model_contact_mm"; StatsStore.add_throw: `tiv` ->
    dart_in_visit, `confirmed` -> x_mm/y_mm) — those keys are a schema other code reads.

    `target`/`context`/`captured_ts` are captured by commit BEFORE apply_throw — reading
    g.current_target post-apply recorded the NEXT dart's target for every hit in a target mode
    (the off-by-one; see test_stats_collection.test_target_is_stamped_pre_apply)."""
    tiv: int                            # throw_in_visit, 1-based
    label: dict                         # {"score", "sector", "ring"}
    confirmed: dict | None              # the final point (None: bounce / no position)
    proposed: dict | None               # what the model said
    source: str
    player_id: str | None = None
    late_add: bool = False
    target: Any = None
    context: dict | None = None
    captured_ts: float | None = None
    run_id: str | None = None
    bounce: bool = False
    model_version: str | None = None
    confidence: Any = None
    visit_uncertain: bool = False
    miss_mass: Any = None
    no_position: bool = False
    shown_miss: bool = False
    arb: dict | None = None
    # who threw it, for the board's OWN stats only: stats.add_dart merges it into
    # the stored context; throw_meta never reads it, so it never reaches central
    thrower_npub: str | None = None
    label_only: bool = False
    proposal_frames: str | None = None


def is_label_only(pt: dict | None, extent_mm: float) -> bool:
    """A tap beyond the model's input extent (178 mm on every model so far) is kept for stats and
    the review page, but it is not a position label: the model never sees that part of the picture,
    so training may learn its segment (MISS) and nothing about where (656 of
    973 corrected MISS taps lie out there). Exactly at the extent is still a position."""
    if not pt or pt.get("x") is None or pt.get("y") is None:
        return False
    return (float(pt["x"]) ** 2 + float(pt["y"]) ** 2) ** 0.5 > float(extent_mm)


def label_only_extent(st) -> float:
    """The running model's input extent, from the model file (ModelThrowSource.extent); 178.0 for a
    source that has none, which is what earlier models were built at."""
    try:
        return float(getattr(st.throw_source, "extent", 0.0) or 178.0)
    except (TypeError, ValueError):
        return 178.0


def board_geometry_view(st) -> dict:
    """What GET /board-geometry and the bridge's board.geometry RPC both return: the static board
    constants plus the radius beyond which a tap is a label only. One function, so the hosted board
    and the local one draw, and warn, from the same numbers."""
    from calibration.board_geometry import geometry_dict
    return {**geometry_dict(), "label_only_beyond_mm": label_only_extent(st)}


def throw_meta(st, ctx, rig_id, facts: DartFacts) -> dict:
    """Central metadata for one throw (see DartFacts for why target/context/captured_ts are
    pre-apply facts)."""
    g = st.game
    confirmed, proposed, tiv, label = facts.confirmed, facts.proposed, facts.tiv, facts.label
    confidence, miss_mass = facts.confidence, facts.miss_mass
    corrected = is_corrected(confirmed, proposed, facts.shown_miss)
    from trainer.stats.model_version import resolve_throw_model_version
    mv = resolve_throw_model_version(facts.model_version, st.model_version)
    meta = {
        "capture_id": "%s-r%04d-t%02d" % (st.session_dir.name, st.round_idx, tiv),
        "session_id": st.session_dir.name,
        "rig_id": rig_id, "player_id": facts.player_id or st.player,
        "game_mode": g.name, "target": facts.target,
        "round": st.round_idx, "dart_index": tiv,
        "score": label["score"], "sector": label["sector"], "ring": label["ring"],
        "confirmed_mm": confirmed, "proposed_mm": proposed,
        "source": facts.source, "corrected": corrected, "model_version": mv,
        "confidence": (round(float(confidence), 4) if confidence is not None else None),
        "miss_mass": (round(float(miss_mass), 4) if miss_mass is not None else None),
        "trainer_version": ctx.app_version or "",
        "session_origin": st.origin,
        "calibration_id": st.calibration_id,
        "context": facts.context or {},
        "captured_ts": facts.captured_ts,
        "run_id": facts.run_id,
        # when this LABEL was written: a correction carries a later one, so central can refuse a
        # stale copy that arrives after it
        "label_ts": time.time(),
        "tags": ["trainer", g.name],
    }
    if facts.shown_miss:
        # the board showed this dart as M; in the context too, so central keeps the fact
        meta["shown_miss"] = True
        meta["context"] = {**meta["context"], "shown_miss": True}
    _origin = (facts.context or {}).get("dart_origin")
    if _origin:
        meta["dart_origin"] = _origin      # central's game_throw.dart_origin; the context keeps the review facts
    if facts.late_add:
        meta["late_add"] = True
        meta["tags"].append("late-add")
    if facts.visit_uncertain:
        meta["visit_uncertain"] = True
        meta["tags"].append("visit-uncertain")
    if facts.bounce:
        meta["bounce"] = True
        meta["tags"].append("bounce")
    if confirmed is None:
        meta.pop("confirmed_mm")
    # Whose dart, as it was thrown: the npub recorded at play time, "" for a
    # name-only player — never looked up by name when the upload leaves. An ID'd dart also names the
    # player as only they set it (a pass's signed name, not the host-typed board name; `player_id`
    # stays the board's name, which the board's own checks use) and when that name took effect.
    meta["player_npub"] = facts.thrower_npub or ""
    if facts.thrower_npub:
        who = ctx.upload_identity(facts.player_id or st.player)
        if who.get("player_npub") == facts.thrower_npub:
            meta["player_name"] = who.get("player")
            if who.get("name_ts") is not None:
                meta["name_ts"] = who["name_ts"]
    from trainer.m13_send import consent_fields
    # Both fields, or neither. A play-only seat and a seat with no pass omit them.
    # `run_id` above is every throw's, consenting or not.
    meta.update(consent_fields(
        ctx, facts.player_id or st.player, getattr(st, "game_started_ts", None)))
    return meta


def correction_facts(old, new) -> dict:
    """What a correction MEANT: the move as a vector + the bed transition + one category.
    score is a lossy projection (inner->outer single 20 changes NOTHING in score/sector/ring),
    so 'did the bed change' is the honest 'was the model wrong' bit. old=None (a bounced dart
    being given a position) -> no facts."""
    if not old:
        return {}
    from calibration.board_model import bed_identity, score_at

    def _bed(p):
        bed, sec = bed_identity(p["x"], p["y"])
        return bed if sec is None else "%s-%d" % (bed, sec)
    f_s, t_s = score_at(old["x"], old["y"]), score_at(new["x"], new["y"])
    f_b, t_b = _bed(old), _bed(new)
    return {"dx_mm": round(new["x"] - old["x"], 2), "dy_mm": round(new["y"] - old["y"], 2),
            "from_bed": f_b, "to_bed": t_b,
            "bed_changed": f_b != t_b, "score_changed": f_s != t_s,
            "category": ("score_changed" if f_s != t_s
                         else "bed_changed" if f_b != t_b else "nudge")}


def persist_throw_frames(st, rd, facts: DartFacts, frames, prev, overflow, flight=None,
                         ts_fn=None, async_save=False, elog=None, outbox=None):
    """Write the throw's frames + label to disk. The webp encode + SD write are the slow part, so
    with async_save they run on a low-priority background thread and the detection path stays fast.

    A failed save is a lost training throw, so it goes to the decision log (`elog`), which
    telemetry ships — on another board a journal line is invisible."""
    tiv, confirmed, proposed, bounce = facts.tiv, facts.confirmed, facts.proposed, facts.bounce
    if not frames:                            # no camera answered: the dart counts, no picture to keep
        if elog is not None:
            elog("error", where="save_throw", err="no_frames", round_dir=str(rd), dart=tiv)
        return
    confidence, miss_mass, arb = facts.confidence, facts.miss_mass, facts.arb
    extra = {}
    if facts.late_add:
        extra["late_add"] = True
    if facts.visit_uncertain:
        extra["visit_uncertain"] = True
    if bounce:
        extra["bounce"] = True
    if facts.no_position:
        extra["no_position"] = True
    if facts.shown_miss:
        extra["shown_miss"] = True       # a later /correct reads it back (routes/throws.py)
    if facts.label_only:
        extra["label_only"] = True
    if facts.proposal_frames:
        extra["proposal_frames"] = str(facts.proposal_frames)
    if proposed is not None:
        extra["model_contact_mm"] = dict(proposed)
        if confidence is not None:
            extra["confidence"] = round(float(confidence), 4)
            _thr = float(getattr(st.throw_source,
                                 "conf_threshold", 0.0) or 0.0)
            if _thr:
                extra["conf_threshold"] = round(_thr, 4)
        if miss_mass is not None:
            extra["miss_mass"] = round(float(miss_mass), 4)
            _mthr = float(getattr(st.throw_source,
                                  "miss_threshold", 0.0) or 0.0)
            if _mthr:
                extra["miss_mass_threshold"] = round(_mthr, 4)
    if confirmed is not None or bounce:
        extra["corrected"] = is_corrected(confirmed, proposed, facts.shown_miss)
    if arb:
        extra["arb"] = dict(arb)          # model_contact_mm is the SERVED point; TipNet's is arb.tipnet_mm

    def _save():
        try:
            with perf.stage("persist"):
                from trainer.photo_pref import held_folders, kept_here, release_pictures
                td = rd / ("throw-%02d" % tiv)
                pics = not kept_here(rd)
                throw_store.save_throw(rd, tiv, frames, contact_mm=confirmed, dart_index=tiv,
                                   prev_frame=prev, ts=(ts_fn or (lambda: ""))(),
                                   overflow=overflow, extra=extra or None, pictures=pics)
                if flight and pics:
                    throw_store.save_flight(td, flight)
                # Drop only pictures this save wrote. A queued job keeps its own.
                if pics and kept_here(rd):
                    release_pictures(td, held_folders(outbox))
        except Exception as e:
            print("[trainer] save failed: %s" % e, flush=True)
            if elog is not None:
                elog("error", where="save_throw", err="%s: %s" % (type(e).__name__, e),
                     round_dir=str(rd), dart=tiv)
    if async_save:
        threading.Thread(target=lambda: (perf.lower_thread_priority(), _save()),
                         daemon=True, name="save-throw").start()
    else:
        _save()


def buffer_throw(st, snap, tiv, td, meta, frames, record: dict | None = None):
    """Buffer the just-applied throw three ways: history (the pre-apply game snapshot, for /undo),
    visit_buf (pushed as a SET to central on visit-end), visit_frames (incremental-diff baseline).
    `record` (record_index's rec / prev_rec / restored) lets /undo give the record id back."""
    st.history.append({"snap": snap, "tiv": tiv, "td": str(td), **(record or {})})
    st.visit_buf.append({"meta": meta, "td": str(td), "corrected": meta["corrected"]})
    st.visit_frames.append(frames)


_DRIFT_BUSY = threading.Lock()


def drift_observe_async(p: "CommitHost", st, frames: dict, prev_frames: dict) -> bool:
    """Run drift_observe on its own thread, never on the commit path.

    It costs ~18 ms per throw on a desktop, so ~75–110 ms on a Pi 5: inline, that is the
    detection thread in auto mode, and three of them back to back inside a batch /visit/commit.
    One observation at a time: a throw that arrives while the last is still being measured is
    SKIPPED (a `drift_observe_skipped` line), never queued, so a slow rig cannot build a backlog.
    The monitor is a rolling window; a skipped throw costs it nothing. Returns whether it started."""
    if not _DRIFT_BUSY.acquire(blocking=False):
        p.ctx.elog("drift_observe_skipped", reason="busy")
        return False

    def _run():
        try:
            drift_observe(p, st, frames, prev_frames)
        finally:
            _DRIFT_BUSY.release()

    threading.Thread(target=_run, name="drift-observe", daemon=True).start()
    return True


def drift_idle(timeout: float = 5.0) -> bool:
    """Wait until no observation is running (tests; nothing in the product waits on it)."""
    if _DRIFT_BUSY.acquire(timeout=timeout):
        _DRIFT_BUSY.release()
        return True
    return False


def drift_observe(p: "CommitHost", st, frames: dict, prev_frames: dict):
    """Feed the cross-camera agreement monitor (on by default, DT_DRIFT_MONITOR=0 off) with the
    just-committed throw's per-camera board-mm tips — the reclassify blob+line core,
    on the frames already held in memory (never a disk re-read).

    Runs POST-commit only, and must never cost a tick: any failure elogs a warning
    and the commit result is untouched (same discipline as maybe_speculate). The
    coarse `ms` in the elog record is the field-measurable Pi cost."""
    try:
        t0 = time.time()
        from trainer.drift_monitor import tips_from_frames
        cal_root = str(p.ctx.calibrate_out_root
                       or os.path.join(p.ctx.out_dir, "calibration"))
        tips = tips_from_frames(frames, prev_frames, cal_root)
        obs = st.drift_monitor.observe(tips)
        p.ctx.elog("drift_observe", ms=round((time.time() - t0) * 1000.0, 1),
               n_cams=len(tips), per_cam_mm=obs.get("per_cam_mm"),
               odd_camera=obs.get("odd_camera"), flagged=obs.get("flagged"))
    except Exception as e:
        p.ctx.elog("warn", where="drift_observe", err=str(e))


class CommitHost(Protocol):
    """What commit() needs from its caller — trainer.pipeline.Pipeline in production."""
    st: SessionState
    ctx: "TrainerContext"
    # {"depth", "handover"}: a batch flush in progress defers the bull-off handover (Pipeline).
    commit_batch: dict
    geom_arbiter: Any                # DT_GEOM_ARBITRATE: learns the per-calibration radial bias from corrections

    def pub(self, ev_type: str, **data) -> None: ...
    def pub_turn(self, player=None, force: bool = False, announce: bool = True) -> None: ...
    def handover_from_bulloff(self) -> None: ...
    def handover_from_opening(self) -> None: ...
    def record_highscore(self) -> None: ...
    def flush_visit(self) -> None: ...
    def handle_decider(self) -> None: ...
    def frozen_visit_cap(self) -> int: ...
    def game_view(self) -> dict: ...


def commit(p: CommitHost, frames: dict, dart: Dart, *, flight=None,
           landed_published: bool = False) -> dict[str, Any]:
    """Save a throw (frames + label), advance the game, record for central submit.
    `landed_published`: the hold already published this dart's dart_landed / visit_full."""
    st, ctx = p.st, p.ctx
    confirmed, proposed, source = dart.confirmed, dart.proposed, dart.source
    late_add, confidence, bounce = dart.late_add, dart.confidence, dart.bounce
    miss_mass, no_position, arb = dart.miss_mass, dart.no_position, dart.arb
    # decide_once and the routes only commit into a running game with a round open; these
    # raise where the first dereference below used to fail
    if st.game is None:
        raise RuntimeError("commit() needs a running game")
    if st.round_dir is None:
        raise RuntimeError("commit() needs an open round")
    # The game's verdict is the commit: a dart it will not count is not a counted dart.
    # The cameras still saw it, so its frames and position stay as a removed record.
    if counted_dart_refused(st.game):
        ctx.elog("commit_refused", reason="game_refused", source=source, bounce=bool(bounce))
        from trainer.pipeline.removed import record_removed
        record_removed(ctx, {
            "frames": frames, "proposed": proposed, "confirmed": confirmed, "source": source,
            "confidence": confidence, "bounce": bounce, "miss_mass": miss_mass,
            "no_position": no_position, "model_version": dart.model_version, "arb": arb,
            "proposal_frames": dart.proposal_frames,
            "multi_dart_suspect": dart.multi_dart or None,
        }, int(st.throw_in_visit or 0), "refused")
        raise PipelineConflict(409, GAME_REFUSED)
    st.disputed = False
    st.dispute_reads, st.anchor_suspect = 0, False
    st.takeout_snapshot = None
    st.throw_in_visit += 1
    tiv = st.throw_in_visit
    rec, prev_rec = record_index(st, dart.record_index, tiv)   # = tiv unless a revert/undo moved it
    overflow = tiv > 3
    prev = "reference" if not prev_rec else "throw-%02d" % prev_rec
    # Drift monitor: grab the throw's prev frames NOW, before buffer_throw appends the
    # current frames to visit_frames — same semantics as the `prev` pointer persisted above.
    # A bounce has no resting dart and a late-add's frames conflate darts: neither can feed
    # a per-camera tip agreement, so neither arms the observation.
    _drift_prev = None
    if (getattr(params, "DRIFT_MONITOR", False)
            and st.drift_monitor is not None
            and confirmed is not None and not bounce and not late_add):
        _drift_prev = (st.ref_frames if tiv == 1
                       else (st.visit_frames[-1] if st.visit_frames else None))
    if bounce or confirmed is None:
        score, sector, ring = "MISS", None, "miss"
    else:
        score, sector, ring = score_parts(confirmed["x"], confirmed["y"])
    label = {"score": score, "sector": sector, "ring": ring}
    if bounce:
        # A bounce-out IS a miss (0 points, correction policy), but the other board should
        # say BO, not MISS: the flag rides to the hub and both scoreboards.
        label["bounce"] = True
    # decide_once and the routes only commit into a running game with a round open; these
    # raise where the first dereference below used to fail
    if st.game is None:
        raise RuntimeError("commit() needs a running game")
    if st.round_dir is None:
        raise RuntimeError("commit() needs an open round")
    td = st.round_dir / ("throw-%02d" % rec)
    rd = st.round_dir
    snap = copy.deepcopy(st.game)
    mp = getattr(st.game, "current_player", None)
    throw_run = throw_run_id(st)
    pre_target = st.game.current_target
    pre_target_ring = getattr(st.game, "target_ring", None)
    try:
        roster = ctx.roster
        g = st.game
        if roster is not None and g is not None:
            thrower = getattr(g, "current_player", None) or st.player
            roster.stamp_game(g, thrower)
        tctx = getattr(st.game, "throw_context", lambda: {})() or {}
        if not isinstance(tctx, dict):
            tctx = {}
    except Exception as e:
        ctx.elog("error", where="throw_context", err=str(e))
        tctx = {}
    # Slice before apply_throw, and before the stats-only keys land in tctx.
    faced = public_throw_facts(tctx)
    captured_ts = time.time()
    events = st.game.apply_throw(Throw(score, sector, ring,
                                       confirmed["x"] if confirmed else None,
                                       confirmed["y"] if confirmed else None))
    tr = ctx.tournaments
    if tr is not None and tr.live() is not None:
        try:
            tr.on_throw(label, confirmed, events)
        except OSError as e:
            st.game = snap
            st.throw_in_visit -= 1
            # nothing was written or queued: the id goes back, unless a revert restored it
            release_record(st, rec, prev_rec, give_back=not dart.record_index)
            ctx.elog("error", where="tournament_journal", err=str(e))
            raise PipelineConflict(
                503,
                "tournament journal write failed — dart NOT recorded; "
                       "fix storage and re-throw/hand-enter")
    # After the journal accepts the dart: a rolled-back throw never reaches the bus.
    # The band is this visit's, from the bust or checkout this dart just produced.
    # outcome stays pre-apply, so a direct commit still never previews bust.
    _band: dict = {}
    _busted, _checkout = event_flags(events, already_busted=bool(faced.get("visit_busted")))
    attach_visit_band(
        _band, committed_scores(st.visit_buf, label["score"], tctx),
        cap=p.frozen_visit_cap(), busted=_busted, checkout=_checkout,
        mode=getattr(st, "mode", None))
    if not landed_published and not late_add:
        hit = None
        on_track = None
        for e in events:
            if e.type == "score_update" and "hit" in e.payload:
                hit = bool(e.payload["hit"])
            if "on_track" in e.payload:
                on_track = bool(e.payload["on_track"])
        outcome = derive_outcome(ring=ring, sector=sector, bounce=bool(bounce),
                                 game_events=None, pre_target=pre_target,
                                 target_ring=pre_target_ring)
        landed = dict(score=score, sector=sector, ring=ring,
                      confidence=float(confidence if confidence is not None else 1.0),
                      held_idx=None, throw_in_visit=tiv, target=pre_target, hit=hit,
                      outcome=outcome,
                      run_id=throw_run, **faced, **_band)
        if on_track is not None:
            landed["on_track"] = on_track
        p.pub("dart_landed", **landed)
    notify_match_port(ctx, "match_port_throw", "on_throw", label, confirmed, events)
    st.throws_in_session += 1
    tctx.update(context_outcome(events))
    if arb:
        # Which estimator served this dart. In the throw CONTEXT because central
        # stores context as JSON and drops unknown top-level meta fields — no central deploy needed.
        tctx["arb"] = arb
        # Every committed dart geometry answered is one radial-bias sample for THIS calibration (geom_arbiter): its
        # raw point and its final point. The bias is fitted on SEGMENTS (0/1), so accepts count as much as taps.
        if p.geom_arbiter is not None and confirmed is not None:
            try:
                p.geom_arbiter.learn_bias(arb, confirmed, st.calibration_id)
            except Exception as e:  # noqa: BLE001 — learning must never cost a commit
                ctx.elog("error", where="geom_arb_bias", err=str(e))
    if dart.proposal_frames:
        # In the throw CONTEXT too: the rig's label.json is deleted once central ACKs, so a flag
        # only there would never reach an export.
        tctx["proposal_frames"] = dart.proposal_frames
    # Who made this dart: in the CONTEXT like arb, so it reaches an old
    # central too and a correction repost carries it. An unknown source stays "unknown" — never guessed.
    from trainer.pipeline.origin import PLAYER_SOURCES, origin_facts
    _of = origin_facts(source, bounce, confirmed is not None)
    _unseen = ctx.monitor is None and not frames and source in PLAYER_SOURCES
    if _unseen:
        # Tapped on a board without cameras: not a dart the detection missed, so not one of its figures.
        _of["dart_origin"] = "unknown"
    tctx.update(_of)
    if _of["dart_origin"] == "unknown" and not _unseen:
        ctx.elog("dart_origin_unknown", source=source, bounce=bool(bounce))
    # Who threw it, as they were when the game started (proof is fixed at
    # play time): a key or pass removed mid-game does not change whose dart it is.
    # A shared board names the dart's seat. "" is a local guest: no npub, and no name lookup
    # that could file the dart under the board owner. None keeps today's play_npub path.
    _port = live_match_port(ctx)
    _forced = _port.commit_thrower_npub() if _port is not None and hasattr(_port, "commit_thrower_npub") else None
    if _forced is None:
        _thrower_npub = ctx.play_npub(mp or st.player) or None
    else:
        _thrower_npub = _forced or None   # "" → None, stored as absent
    _seat = mp or st.player
    _on_pass = False
    _ask_pass = getattr(ctx, "played_on_a_pass", None)
    if callable(_ask_pass):
        try:
            _on_pass = _ask_pass(_seat) is True
        except Exception:  # noqa: BLE001 — a pass lookup that fails stays off Global
            _on_pass = True
    from trainer import send_consent
    from trainer.m13_send import off_global
    _npub = _thrower_npub if type(_thrower_npub) is str else ""
    # The same mark as the seat's score row. Central counts 180s from the darts.
    if off_global(ctx, _seat, npub=_npub,
                  roster_off=send_consent.off_global_here(ctx, st, _seat),
                  on_pass=_on_pass):
        tctx["noglobal"] = True
    # Central counts a group's 180s and 140+ visits from the darts (every 180 and
    # every 140+ counts): each dart names the groups its seat counts for — the same set as that seat's
    # score row — win or lose. Always stamped, [] included: central tells "no group" from an older board.
    try:
        tctx["groups"] = list(ctx.dart_groups(mp or st.player, _thrower_npub))
    except Exception as e:  # noqa: BLE001 — a group lookup must never cost a commit
        ctx.elog("error", where="dart_groups", err=str(e))
    # The wire refiner names a field, not a position: where it changed the field and the player
    # left the dart as drawn, the stored point is a guess inside that field. The field is the
    # label, the position is not (nothing invented enters training as a position). A tap on the dart is a position again.
    _ref_guess = (bool(((arb or {}).get("refiner") or {}).get("served")) and confirmed is not None
                  and proposed is not None
                  and (confirmed["x"], confirmed["y"]) == (proposed["x"], proposed["y"]))
    if _ref_guess and not dart.label_only:
        dart = dataclasses.replace(dart, label_only=True)
    if dart.multi_dart:
        # Two darts very likely under this one label (trainer/multi_dart.py). In the CONTEXT like
        # arb, so it reaches central and an export: training leaves the throw out
        # (model/data._skip_label). The player moving the dart does not make its pictures show one.
        tctx["multi_dart_suspect"] = True
        tctx["multi_dart"] = dict(dart.multi_dart)
    if dart.after_pause:
        # The first dart after a resume that re-read the board around standing darts
        # (trainer/pipeline/pause.py): its stored picture-before predates the pause.
        tctx["after_pause"] = True
    if prev == "reference":
        # The round's stored reference is this dart's picture-before: one that never read empty
        # before it (trainer/pipeline/round_ref.py) stamps `ref_dirty` — training leaves the dart out.
        from trainer.pipeline import round_ref
        tctx.update(round_ref.commit_stamp(st, ctx.elog))
    if dart.label_only:
        # In the throw CONTEXT, like arb: central stores context as JSON and drops unknown top-level
        # meta fields, and a correction repost updates context (_relabel), so the flag travels both ways.
        tctx["label_only"] = True
    from trainer.stats.model_version import resolve_throw_model_version
    mv = resolve_throw_model_version(dart.model_version, st.model_version)
    facts = DartFacts(tiv=rec, label=label, confirmed=confirmed, proposed=proposed, source=source,
                      player_id=mp, late_add=late_add, target=pre_target, context=tctx,
                      captured_ts=captured_ts, run_id=throw_run, bounce=bounce, model_version=mv,
                      confidence=confidence, visit_uncertain=dart.visit_uncertain,
                      miss_mass=miss_mass, no_position=no_position, shown_miss=bool(dart.shown_miss or no_position),
                      arb=arb, label_only=bool(dart.label_only), proposal_frames=dart.proposal_frames,
                      thrower_npub=_thrower_npub)
    meta = throw_meta(st, ctx, ctx.rig_id, facts)
    from trainer.photo_pref import board_outbox, central_has, kept_here, mark_round, photos_leave
    if not photos_leave(ctx):
        mark_round(rd, board_outbox(ctx))
    owed = (getattr(st, "revert_open", None) or {}).get(meta.get("capture_id"))
    owed_meta = (owed or {}).get("meta") if isinstance(owed, dict) else None
    if central_has(owed_meta):
        meta["central_queued"] = True
    elif isinstance(owed_meta, dict) and owed_meta.get("central_skipped"):
        meta["central_skipped"] = True
    # The dataset takes no new throw without a picture, and this board has no camera to give one.
    no_picture = ctx.monitor is None and not frames
    if no_picture and not dart.record_index:       # a dart with its old id may be there already
        meta["central_skipped"] = True
    # A recommit while pictures may leave relabels the same throw. A marked
    # round keeps the debt until the follow-up record is queued.
    marked = kept_here(rd) or not photos_leave(ctx)
    if owed and (not marked or meta.get("central_skipped")):
        (getattr(st, "revert_open", None) or {}).pop(meta["capture_id"], None)
    buffer_throw(st, snap, tiv, td, meta, frames,
                 record={"rec": rec, "prev_rec": prev_rec, "restored": bool(dart.record_index),
                         # the stats run the row went to: a pass-the-board seat's own (-pN), which
                         # /undo and /correct must address — st.run_id is the game's base id
                         "run": throw_run})
    ctx.stats_safe(lambda: ctx.stats.add_dart(facts, round_idx=st.round_idx,
                                              corrected=meta["corrected"],
                                              capture_id=meta["capture_id"],
                                              calibration_id=meta.get("calibration_id")))
    # A won leg goes on its board AFTER the dart is in stats.db: the row's averages are read
    # from there, and the winning dart is one of them.
    for _e in events:
        if _e.type == "leg_complete" or (
                _e.type == "game_over" and "winner" in _e.payload
                and getattr(st.game, "legged", False)):
            _winner = _e.payload["winner"]
            _players = list(getattr(st.game, "players", None) or [])
            # Stats OFF or 2v2 teams: never post a mid-match solo board row
            if is_teams_game(st.config) or seat_stats_off(st.config, _players, _winner):
                continue
            _darts = _e.payload.get("darts") or _e.payload.get("leg_darts") or 0
            _leg = _e.payload.get("leg", 0)
            _start = None
            try:
                _wi = next(i for i, p in enumerate(_players)
                           if str(p).strip().lower() == str(_winner).strip().lower())
                _games = getattr(st.game, "games", None)
                if isinstance(_games, list) and _wi < len(_games):
                    _start = getattr(_games[_wi], "start", None)
            except StopIteration:
                _wi = -1
            if _start is None:
                _raw = (st.config or {}).get("start", 501)
                _start = int(_raw) if isinstance(_raw, (int, float)) else 501
            post_x01_finish(st, ctx.rig_id, ctx.post_board, _winner, _darts,
                            _e.payload.get("finish"), _e.payload.get("out", "double"),
                            "%s-l%d" % (st.run_id, _leg),
                            averages=x01_leg_averages(
                                ctx.stats, throw_run, int(_start),
                                _darts, leg=_leg or None, thrower=_winner),
                            start=int(_start))
    if not no_picture:
        persist_throw_frames(st, rd, facts, frames, prev, overflow, flight=flight,
                             ts_fn=ctx.ts_fn, async_save=ctx.async_save, elog=ctx.elog,
                             outbox=board_outbox(ctx))
    ended = False
    if st.game.is_over and not st.finished:
        if ((getattr(st.game, "is_opening_phase", False)
                or getattr(st.game, "name", None) == "bulloff")
                and st.pending_match):
            if p.commit_batch["depth"]:
                p.commit_batch["handover"] = True
            else:
                handover = getattr(p, "handover_from_opening", None) or p.handover_from_bulloff
                handover()
        else:
            st.finished = ended = True
            p.record_highscore()
            from trainer.sign_run import sign_finished
            sign_finished(ctx, st)
            p.flush_visit()
    ctx.elog("commit", score=label["score"], tiv=tiv, source=source, corrected=bool(meta.get("corrected")),
           capture_source=("manual" if late_add else "live"), bounce=bounce,
           no_position=bool(no_position),
           miss_mass=(round(float(miss_mass), 4) if miss_mass is not None else None),
           **({"arb": arb} if arb else {}))
    for _e in events:
        if _e.type == "decider":
            p.handle_decider()
            break
    for _e in events:
        if _e.type != "leg_complete":
            continue
        # Leg boundaries were invisible to the decision log — `leg_complete` lived
        # only as a UI GameEvent, so 3 of 5 leg boundaries in one field
        # session could not be located and the "worst misses right after new leg"
        # hypothesis could not be sliced. Two small records at the one choke point
        # every committed game event passes through.
        ctx.elog("leg_complete", winner=_e.payload.get("winner"),
               legs=list(_e.payload.get("legs") or []),
               leg=_e.payload.get("leg"))
        # _win_leg already reset the sub-games and swapped leg_starter, and a
        # decider (if any) re-decided just above — the next leg's play state
        # exists NOW. A decider bull-off resolves its starter later and marks it
        # with `bulloff_result`; starter is None until then.
        _pl = list(getattr(st.game, "players", None) or [])
        _ls = getattr(st.game, "leg_starter", None)
        ctx.elog("leg_start",
               leg=int(_e.payload.get("leg") or 0) + 1,
               legs=list(_e.payload.get("legs") or []),
               starter=(_pl[_ls] if isinstance(_ls, int) and 0 <= _ls < len(_pl)
                        else None))
        break
    _throw = dict(score=label["score"], sector=label["sector"], ring=label["ring"],
                  x_mm=confirmed["x"] if confirmed else None,
                  y_mm=confirmed["y"] if confirmed else None,
                  target=pre_target, target_ring=pre_target_ring,
                  outcome=derive_outcome(ring=label["ring"], sector=label["sector"],
                                         bounce=bool(bounce), game_events=events,
                                         pre_target=pre_target, target_ring=pre_target_ring),
                  bounce=bool(bounce), throw_in_visit=tiv, source=source,
                  player=(mp or st.player), run_id=throw_run, **faced, **_band)
    for e in events:
        if "on_track" in e.payload:
            _throw["on_track"] = bool(e.payload["on_track"])
            break
    p.pub("throw", **_throw)
    announce_places(p, decided_places(snap), by_dart=True)
    ui_events = [e for e in events if not (e.type == "game_over" and not st.game.is_over)]
    for _e in ui_events:
        if _e.type in FORWARDED_GAME_EVENTS:
            payload = dict(_e.payload)
            if _e.type == "bust" or is_checkout(_e.type, payload):
                payload.update(_band)
            if _e.type == "game_over":
                # a player's own game knows its checkout, not who won: the whole game says that
                payload.update(winner_facts(st.game))
            p.pub(_e.type, **payload)
    if ended and not any(e.type == "game_over" for e in ui_events):
        # the last player of a catch-up round missed: the game is over, and no event said so
        p.pub("game_over", **winner_facts(st.game))
    if not landed_published and tiv == p.frozen_visit_cap():
        p.pub("visit_full", n=tiv)
    if not st.game.is_over:
        p.pub_turn()
    if ctx.monitor is not None:
        ctx.monitor.reset_peak()
    # the success moment's verdict, stamped beside type/payload — the payload is
    # published as it is — so an auto-commit pulses from the same one derivation as the preview
    out = {"events": [{**dataclasses.asdict(e), **({"success": True} if is_success(e) else {})}
                      for e in ui_events], "score": label["score"],
           "visit_full": tiv >= p.frozen_visit_cap(), "overflow": overflow, **p.game_view()}
    remember_ui(st, out)
    if _drift_prev is not None and frames:
        drift_observe_async(p, st, frames, _drift_prev)
    return out
