"""The pipeline-side event publishers (`publish`, `pub_turn`) and the `/status` envelope
(`game_view`, which takes the Pipeline itself — GameViewHost names the slice it reads).

Do not import this from a route that only needs the SSE bus — that is
`trainer.events.EventBus`. This module is the pipeline-side publishers and the
`/status` envelope.
"""
from __future__ import annotations

import shutil
import time
from typing import TYPE_CHECKING, Any, Callable, Protocol

from trainer import camera_fit as _camera_fit, params, perf
from trainer.clock import clock_synced
from trainer.colors import resolve as resolve_color
from trainer.model_sync import model_pin_enabled
from trainer.pipeline.pause import view as pause_view
from trainer.session import SessionState
from trainer.visit_band import band_for_scores, held_scores

if TYPE_CHECKING:
    from trainer.context import TrainerContext

NOTICE_TTL_S = 120.0     # how long /status keeps a board notice (the tablet shows it once by id)

# Pre-apply facts copied onto dart_landed and throw. Routes, intent and opponent
# pressure stay off the wire: this is the scalar subset every consumer can use.
# Keys absent from a game's throw_context are omitted (count-up has none of these).
_PUBLIC_THROW_FACTS = ("remaining_before", "at_double", "double_target",
                       "visit_busted", "darts_left")


def public_throw_facts(raw) -> dict:
    """JSON scalars from a throw_context() dict. Anything else is dropped."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key in _PUBLIC_THROW_FACTS:
        if key not in raw:
            continue
        val = raw[key]
        if val is None or type(val) in (bool, int, float, str):
            if type(val) is float and (val != val or val in (float("inf"), float("-inf"))):
                continue
            out[key] = val
    return out


def bus_throw_facts(game) -> dict:
    """What this dart faces, before it is applied. Empty when the game has no context."""
    if game is None:
        return {}
    fn = getattr(game, "throw_context", None)
    if not callable(fn):
        return {}
    try:
        raw = fn() or {}
    except Exception:
        return {}
    return public_throw_facts(raw)


def landing_target(game) -> dict:
    """The target a dart faces before it is applied, as a direct commit's dart_landed sends it.
    Empty when there is no game."""
    if game is None:
        return {}
    return {"target": getattr(game, "current_target", None),
            "target_ring": getattr(game, "target_ring", None)}


def last_bus_throw_facts(host) -> dict:
    """Facts preview() stashed for the dart it just walked. Never part of /status.

    A preview that raises keeps whatever the previous walk stored. Those facts
    belong to a different dart, so publish nothing unless this walk covered
    every dart now held.
    """
    seq = getattr(host, "_bus_throw_facts", None)
    held = getattr(getattr(host, "st", None), "held", None)
    if not isinstance(seq, list) or not isinstance(held, list):
        return {}
    if len(seq) != len(held) or not seq or not isinstance(seq[-1], dict):
        return {}
    return seq[-1]


def _held_outcome(entry: dict, i: int, pv: dict, hit) -> str:
    """The same per-dart outcome a batch dart_landed carries, for a dart already on the card."""
    if entry.get("bounce"):
        return "bounce"
    if entry.get("ring") == "miss":
        return "miss"
    if pv.get("preview_busted") and pv.get("preview_bust_idx") == i:
        return "bust"
    if hit is True:
        return "hit_target"
    return "scored"


def visit_edit_payload(pv: dict, facts, action: str, idx, *, mode: str | None = None) -> dict:
    """visit_edited's data: the whole card after a review edit, one whitelisted row per held
    dart, so a listener replaces its visit instead of patching it. Never the preview itself:
    that dict is the /status envelope and carries frames-sized and private fields."""
    held = pv.get("held") if isinstance(pv, dict) else None
    held = held if isinstance(held, list) else []
    hits = pv.get("held_hits") or []
    aligned = isinstance(facts, list) and len(facts) == len(held)
    rows = []
    for i, h in enumerate(held):
        if not isinstance(h, dict):
            continue
        hit = hits[i] if i < len(hits) else None
        pos = h.get("confirmed_mm") if isinstance(h.get("confirmed_mm"), dict) else None
        row = {"score": h.get("score"), "sector": h.get("sector"), "ring": h.get("ring"),
               "bounce": bool(h.get("bounce")), "hit": hit,
               "outcome": _held_outcome(h, i, pv, hit),
               "x_mm": pos.get("x") if pos else None, "y_mm": pos.get("y") if pos else None}
        if aligned and isinstance(facts[i], dict):
            row.update(facts[i])
        rows.append(row)
    payload = {"action": action, "idx": idx, "held": rows,
               "preview_busted": bool(pv.get("preview_busted")),
               "preview_visit_closed": bool(pv.get("preview_visit_closed")),
               "preview_success": bool(pv.get("preview_success")),
               "preview_over": bool(pv.get("preview_over"))}
    payload["visit_band"] = band_for_scores(
        held_scores(pv),
        busted=bool(pv.get("preview_busted")),
        checkout=bool(pv.get("preview_success")),
        mode=mode)
    return payload


def remote_colors(ctx):
    """Online: each seat's picked colour from the hub — an OPTIONAL attribute of the
    live match port, so a port without it, or no live match, colours the game as before."""
    from trainer.online_match_port import live_match_port
    try:
        mp = live_match_port(ctx)
    except Exception:  # noqa: BLE001 — a colour never breaks an event
        return None
    return getattr(mp, "player_colors", None) if mp is not None else None


def dispute_unanswered(st) -> bool:
    """A live dispute the timeout probe already re-read with no settle answering it."""
    return bool(st.disputed and getattr(st, "dispute_unanswered", False))


def throw_run_id(st) -> str | None:
    """Run id shared by `dart_landed` and `throw` so downstream dedup (ocd-wled keys
    on `(run_id, throw_in_visit)`) matches in casual multiplayer (`-p0`/`-p1`) and bull-off
    (`-bull`). Without this, every takeout's confirming `throw` re-flashed for 1.5 s and
    held the next player's LED flip past the 1.0 s post-pull suppress window."""
    run_id = getattr(st, "run_id", None)
    if not run_id:
        return run_id
    if getattr(st.game, "name", None) == "bulloff":
        return "%s-bull" % run_id
    if getattr(st.game, "per_player_stats", False):
        return "%s-p%d" % (run_id, st.game.cur)
    return run_id


def highscore_payload(st, rig_id) -> dict:
    g = st.game
    return {
        "player": st.player, "rig_id": rig_id, "run_id": st.run_id,
        "game_mode": getattr(g, "board_key", None) or g.name,
        "metric": getattr(g, "board_metric", g.metric), "metric_kind": g.metric_kind,
        "game_config": st.config, "details": g.state(),
    }


class TurnHost(Protocol):
    """What pub_turn needs — trainer.pipeline.core.Pipeline in production."""
    st: SessionState
    last_turn: dict                  # {"player"}: last thrower announced, so `turn` fires once per change

    def pub(self, ev_type: str, **data) -> None: ...


def pub_turn(p: TurnHost, player=None, force: bool = False, announce: bool = True):
    """Announce whose turn it is — the ONE thing the bus never said.

    Every other event describes a dart that already landed, so a consumer could
    only ever learn the thrower one dart late; and in batch review the live game
    does not advance until commit, so `dart_landed` for dart 2 carried dart 1's
    thrower. On the strip that showed the wrong player's colour for the whole
    visit — worst in a bull-off, where the oche changes hands every dart
    ("it does not set the correct player color before throw").

    Fires only on a CHANGE (or `force`, at a game boundary): consumers treat it as
    a phase signal, and a repeat would repaint mid-flash for no reason.
    """
    st, last_turn = p.st, p.last_turn
    if player is None and st.game is not None:
        # display_current_player, not current_player: match501 rotates `cur` on the
        # THIRD dart while the darts still stand, and the UI deliberately holds the
        # highlight on the thrower until the pull. The strip
        # must not disagree with the screen. Games without the distinction (a
        # bull-off, where the oche changes every dart) fall through to current_player.
        _dc = getattr(st.game, "display_current", None)
        _pl = getattr(st.game, "players", None) or []
        if _dc is not None and 0 <= _dc < len(_pl) and not st.game.is_over:
            player = _pl[_dc]
        else:
            player = getattr(st.game, "current_player", None)
    player = player or st.player
    if not force and player == last_turn["player"]:
        return
    last_turn["player"] = player
    if not announce:                  # announce=False just re-baselines (game_start
        return                        # already carried the thrower + colour)
    # v14: a turn change published at the pull
    # flips the player-zone LED while the new visit's reference still shows the OLD
    # lighting — the AE/reflection drift then reads as a phantom THROW at ~2.1s. Defer
    # the publication into the post-pull suppress window; the decide loop delivers it
    # (before any settled event it processes). Mid-visit turns (bull-off oche changes)
    # have no recent takeout and stay immediate.
    import time as _time
    from trainer import params as _params
    _lt = st.pull_started_ts
    now = _time.time()
    if _lt is not None and (now - _lt) < _params._BOUNCE_TAKEOUT_LOCKOUT_S:
        # Due from NOW, not from the pull stamp. The flush that gets us here is not free
        # (capture_fn per auto-bounce dart), so `stamp + delay` can already be in the PAST
        # by the time we stash — delivering the flip at or past the 1.0s suppress edge,
        # i.e. re-creating v14 with extra steps. The suppress window is armed by
        # begin_visit right after this flush, so `now + delay` lands inside it regardless
        # of how long the flush took.
        st.turn_pub_due = (now + _params._TURN_FLIP_DELAY_S, player,
                           st.run_id or "")
        return
    p.pub("turn", player=player)


def publish(ctx, st, ev_type, **data):
    """One event onto the trainer event bus (SSE /events, docs/EVENTS_API.md).
    Best-effort like _elog: events must never cost a dart. Identity defaults
    are filled here; callers override player/run_id when the
    pre-apply value is the truthful one (the thrower, not whose turn it is now).
    """
    if ev_type in ("dart_landed", "throw"):
        # A VERDICT event: an LED consumer starts a full-bright white/red flash HERE
        # (ocd_wled Config.flash_s, DT_LED_FLASH_S). Stamp it before anything can fail — the
        # anchor-write guard must never be weaker than the flash it protects against,
        # and this is the one choke point every verdict goes through. Deliberately
        # outside the bus check: a missing bus is not proof no consumer is lit.
        st.verdict_flash_at = time.time()
    if ev_type in ("leg_complete", "game_over"):
        # Whole-strip rainbow for ocd_wled config.celebrate_s (DT_LED_CELEBRATE_S),
        # then a hard revert. That revert is a huge empty-board "impact" (+5.17s, peak 1215).
        st.celebrate_until = time.time() + float(
            getattr(params, "_CELEBRATE_GUARD_S", 6.0))
    try:
        bus = getattr(ctx, "events", None)
        if bus is None:
            return
        data.setdefault("run_id", st.run_id)
        data.setdefault("mode", st.mode)
        player = None
        if st.game is not None:
            player = getattr(st.game, "current_player", None)
        data.setdefault("player", player or st.player)
        if ev_type in ("turn", "game_start") and "remote" not in data:
            # Online: is the coming throw on the OTHER board? A local 2-player game turns the
            # strip green with the next thrower's colour, which is right — they stand at this
            # oche. Online the next thrower is elsewhere and this board must WAIT; the LED
            # sidecar paints that yellow ("not yellow when I have to wait
            # for the opponent"). Absent for local games, so old consumers see no change.
            from trainer.online_match_port import live_match_port
            mp = live_match_port(ctx)
            if mp is not None:
                try:
                    data["remote"] = not bool(mp.allows_scoring())
                except Exception:
                    pass
        if "player_color" not in data:
            _pl = list(getattr(st.game, "players", None) or []) if st.game is not None else []
            data["player_color"] = resolve_color(getattr(ctx, "roster", None),
                                                 data["player"],
                                                 _pl or [data["player"] or ""],
                                                 remote_colors(ctx) if _pl else None)
        bus.publish(ev_type, data)
        # Both the immediate pub_turn and the deferred turn_pub_due flush land here,
        # after `remote` is filled. announce=False never publishes, so it is not a turn.
        if ev_type == "turn":
            caller = getattr(ctx, "caller", None)
            if caller is not None:
                try:
                    caller.on_turn(data.get("player"), bool(data.get("remote")))
                except Exception:
                    pass
    except Exception as e:
        # Still never costs the dart — but a dropped event is logged, not silent.
        try:
            ctx.elog("error", where="event_publish", event=ev_type, err=str(e)[:200])
        except Exception:
            pass


class GameStartHost(TurnHost, Protocol):
    """What the game_start / game_abandon builders need — Pipeline in production."""
    ctx: "TrainerContext"

    def pub_turn(self, player=None, force: bool = False, announce: bool = True) -> None: ...


def publish_game_start(p: GameStartHost, mode, config, fallback_players, **extra) -> None:
    """THE game_start announcement (a new game, its bull-off, the bull-off handover, a
    service resume): who is at the oche, everyone's colour, the config — then the `turn`
    re-baseline. Built here once; it was hand-built at four sites, and each one's bare
    `except: pass` also skipped pub_turn on any payload error (the dedup then announced a
    stale thrower). A payload error is now logged and pub_turn always runs."""
    st, ctx = p.st, p.ctx
    thrower = st.player
    try:
        if ctx.events is not None:
            players = list(getattr(st.game, "players", None) or fallback_players)
            thrower = getattr(st.game, "current_player", None) or st.player
            roster = ctx.roster
            p.pub("game_start", run_id=st.run_id, mode=mode, player=thrower, players=players,
                  player_color=resolve_color(roster, thrower, players, remote_colors(ctx)),
                  player_colors=[resolve_color(roster, q, players, remote_colors(ctx)) for q in players],
                  config=dict(config or {}), **extra)
        else:
            thrower = getattr(st.game, "current_player", None) or st.player
    except Exception as e:
        ctx.elog("error", where="game_start_publish", err=str(e)[:200])
    # Opening thrower rides on game_start. announce=False below only re-baselines.
    caller = getattr(ctx, "caller", None)
    if caller is not None:
        try:
            caller.on_game_start(mode, extra, thrower)
        except Exception:
            pass
    p.pub_turn(thrower, force=True, announce=False)


def publish_game_abandon(p: GameStartHost, reason: str) -> None:
    """game_abandon, published BEFORE the session identity is cleared."""
    st, ctx = p.st, p.ctx
    try:
        if ctx.events is not None:
            p.pub("game_abandon", reason=reason, run_id=st.run_id, mode=st.mode,
                  player=st.player,
                  player_color=resolve_color(ctx.roster, st.player,
                                             list(getattr(st.game, "players", None) or []),
                                             remote_colors(ctx)))
    except Exception as e:
        ctx.elog("error", where="game_abandon_publish", err=str(e)[:200])


class GameViewHost(Protocol):
    """What game_view() reads — trainer.pipeline.Pipeline in production."""
    st: SessionState
    ctx: "TrainerContext"
    speculation_stats: dict
    takeout_stats: dict
    # DT_GEOM_SHADOW / DT_GEOM_ARBITRATE counters live on
    # these workers' `.stats` — in memory because elog rows ship and clear. The DT_BOARD_JUDGE
    # counters are on st.board_judge.stats.
    geom_shadow: Any
    geom_arbiter: Any
    wire_refine: Any                 # the wire refiner's status (None when it is off)
    step3: Any                       # Step 3's status, shadow or live (None when it is off)
    chalk_cache: Any

    def visit_plan(self, g, darts_left: int) -> list: ...
    def visit_plan_kind(self, g, darts_left: int) -> str | None: ...
    def frozen_visit_cap(self) -> int: ...
    def orientation_unconfirmed(self) -> list: ...
    def camera_status(self) -> dict: ...


def chalk_view(p: GameViewHost) -> dict | None:
    """The x01 chalkboard for the tablet — the visits the board has stored locally for this
    game. None for every other game. A stats error must not cost the poll its answer."""
    st, ctx = p.st, p.ctx
    try:
        mp = getattr(ctx, "match_port", None)
        if mp is not None:
            # A match that arrives through a plugin (an online match) is not in the local
            # store: it holds this board's darts only, so the other player's column would
            # stand empty beside a scoreboard that knows their score. The port answers for
            # its own run — a board ({"leg", "cols"}), or {} for "mine, nothing to show" —
            # and None for a run that is not its own, which is read locally as ever.
            src = getattr(mp, "chalk", None)
            if src is not None:
                own = src(st.run_id)
                if own is not None:
                    return own or None
            elif mp.live() or (getattr(st.game, "is_over", False)
                               and (mp.public_status() or {}).get("last_match")):
                return None     # a port from before `chalk`: no board is better than half
        return p.chalk_cache.get(st.game, ctx.stats, st.run_id, st.round_idx)
    except Exception as e:  # noqa: BLE001 — the board is a display, the poll is the game
        ctx.elog("error", where="chalk", err=str(e)[:200])
        return None


def saved_darts(st) -> list[dict]:
    """The darts already saved in the running visit, oldest first.

    `history` holds one entry for each of them until the next visit starts. What the dart was lives
    in the pending visit, or in the record of what was sent when this dart ended the game."""
    pending = {b["td"]: b["meta"] for b in st.visit_buf}
    out = []
    for h in st.history:
        meta = pending.get(h["td"]) or (st.last_flushed or {}).get(h["td"])
        if meta is None:
            continue
        out.append({"score": meta["score"], "sector": meta["sector"], "ring": meta["ring"],
                    "confirmed_mm": meta.get("confirmed_mm"), "bounce": bool(meta.get("bounce")),
                    "source": meta.get("source")})
    return out


def game_view(p: GameViewHost, *, score_parts: Callable) -> dict:
    """`score_parts` is passed in so trainer.pipeline's module-level name stays the seam."""
    st, ctx = p.st, p.ctx
    g = st.game
    batch_review, monitor, submitter = ctx.batch_review, ctx.monitor, ctx.submitter
    mp = ctx.match_port
    extra = {}
    if mp is not None and hasattr(mp, "status_extra"):
        try:
            extra = mp.status_extra() or {}
        except Exception:
            extra = {}
    plugins = dict(getattr(ctx, "plugins", None) or {})     # set by create_app, after __init__
    return {
        "rev": st.rev,          # bumped on every visit/game change -> stale clients re-sync
        "session": st.session_dir.name,
        # the recap pane resolves GET /stats/run/{run_id} from this — it was never exposed
        # here, so showSummary hit "no run id" on every finished game
        "run_id": st.run_id,
        "mode": st.mode,
        "player": st.player,
        "state": g.state() if g else None,
        # display_target holds the highlight on the number a visit is on until the darts are
        # pulled (around_the_world); every other game returns current_target here.
        "target": (getattr(g, "display_target", g.current_target) if g else None),
        "target_ring": getattr(g, "target_ring", None) if g else None,
        # what the score field shows, decided by the GAME (trainer/games/base.scoreboard):
        # "the score" is not one thing — 27 counting down by 2N, 501 counting down, mm of spread,
        # or no score at all (Around the Clock). The UI just renders this, so a new game never
        # needs a frontend change, and a game cannot silently lose its score off the screen.
        "scoreboard": g.scoreboard() if g else None,
        # x01 only: each visit of the running leg as scored | left, from the local stats store
        "chalk": chalk_view(p),
        # what to throw with the darts still in your hand (batch: after the ones already held)
        "plan": p.visit_plan(g, p.frozen_visit_cap() - (len(st.held) if batch_review
                                                        else st.throw_in_visit)),
        # 'checkout' | 'setup' (leave for next visit — bogey or missed dart) | None
        "plan_kind": (p.visit_plan_kind(g, p.frozen_visit_cap() - (len(st.held) if batch_review
                                                                   else st.throw_in_visit))
                      if hasattr(p, "visit_plan_kind") else None),
        # the visit is not always three darts — a bull-off round is two
        "visit_cap": p.frozen_visit_cap(),
        "model_version": st.model_version,
        "is_over": g.is_over if g else False,
        "throw_in_visit": st.throw_in_visit,
        "throws_in_session": st.throws_in_session,
        # a suppressed takeout is waiting on the Pull prompt — surfaced so /status and
        # every poll response can render "pulled your darts? tap Pull darts" without a race.
        "disputed": st.disputed,
        # the dispute probe fired and no settle answered: the tablet offers the way out in plain
        # words (twelve probes in a row, nobody found the re-sync key)
        "dispute_unanswered": dispute_unanswered(st),
        # the board re-learned its empty picture by itself (offset_heal) — shown once on the tablet
        "notice": (st.board_notice if st.board_notice
                   and time.time() * 1000 - st.board_notice["id"] < NOTICE_TTL_S * 1000 else None),
        "anchor_suspect": st.anchor_suspect,   # the dispute looks WEDGED (stale anchor) —
                                               # UI escalates to 🖐 Pulled — re-sync
                                               # ↩ Revert pull is offered only when the tap will work: offline a
                                               # pull snapshot is enough; in a live match the hub must say the rewind is open here.
        "resumable": _resumable(p),
        # A reverted visit confirmed on a board that does not read empty: the tablet offers
        # 🖐 Pulled.
        "pull_owed": bool(getattr(st, "pull_owed", False)),
        # 💥 on an empty slot offers "Missed the board" only where POST /review/missed takes it
        # batch review, and not the bull-off (a dart there that misses is thrown
        # again). An older board sends no key, and its tablet keeps the one-tap bounce-out.
        "review_missed": bool(batch_review and g is not None
                              and not getattr(g, "bounce_rethrows", False)),
        "outbox_pending": submitter.pending(),
        # lets the tablet decide whether to observe at all: PerformanceObserver and the
        # drag POSTs stay completely dormant unless DT_PERF=1 is set here (see perf.py)
        "perf": perf.ON,
        # Depth alone cannot distinguish a burst from a stall — age can. A queue whose
        # head is minutes old is not draining (37 jobs, 17 minutes, silent).
        "outbox_oldest_s": getattr(submitter, "oldest_age_s", lambda: None)(),
        "has_model": getattr(st.throw_source, "source", "manual") == "model",
        # Local freeze of installed weights (DT_MODEL_PIN=1) — OTA will not overwrite.
        "model_pinned": model_pin_enabled(),
        # ...and where this board gets its model from when it is NOT locked: "stable"
        # (follow the promoted head) or "manual" (a version pinned from the registry).
        "model_mode": (ctx.model_pref.mode if ctx.model_pref else "stable"),
        # Central hard-rejecting this rig (401/403) means NOTHING it uploads is being stored.
        # The rig keeps playing and scoring perfectly, so without this the player has no way to
        # know their session is going nowhere. Silent data loss must be loud.
        "central_rejected": submitter.rejected or "",
        # An address is set but the board could not sign up at start: local-only this run.
        "central_unconnected": getattr(submitter, "unconnected", "") or "",
        # False while NTP has not synced: the status line says games stay local. Only a
        # board that uploads says it: a board with no stats server keeps every game local anyway
        # and, never online, would never sync — None keeps the line hidden there.
        "clock_synced": (bool(clock_synced()) if getattr(submitter, "configured", False) is True
                         else None),
        # The board's OWN stats.db refusing writes: same silent-loss shape, local.
        "stats_unsaved": (getattr(getattr(ctx, "stats", None), "write_error", None) or ""),
        "auto": ctx.has_auto,
        "batch": batch_review,
        # without the review a dart counts at once and `held` stays empty: the page's three
        # dart fields are filled from here instead
        "saved": [] if batch_review else saved_darts(st),
        "held": [{"confirmed_mm": h["confirmed"], "proposed_mm": h["proposed"], "source": h["source"],
                  "confidence": h.get("confidence", 1.0), "bounce": bool(h.get("bounce")),
                  # the model could not place this dart: scored like a bounce (sector-less
                  # MISS) but NOT a claim that it bounced. The player can tap to place it.
                  "no_position": bool(h.get("no_position")),
                  # shadow: the model's own gate says don't trust this one. Nothing acts on
                  # it yet — exposed so the UI can light it up when we decide to.
                  "uncertain": bool(h.get("uncertain")),
                  **dict(zip(("score", "sector", "ring"),
                             ("MISS", None, "miss") if h["confirmed"] is None
                             else score_parts(h["confirmed"]["x"], h["confirmed"]["y"])))} for h in st.held],
        # Two darts may have landed in one detection of THIS visit (trainer/multi_dart.py):
        # true while a flagged dart is held and the player has not added one by hand.
        # Derived from the held darts, so a commit, an added dart or removing the dart ends it.
        "multi_dart_hint": multi_dart_hint(st.held),
        "free_gb": round(shutil.disk_usage(ctx.out_dir).free / 1e9, 1),
        # every camera this board has, also one that is not calibrated or gives no picture
        "camera_ids": list(ctx.cams),
        "fps": (monitor.fps() if monitor is not None else {}),
        # Per-camera half-rate watchdog (observe-only): a "half_rate" status means one camera
        # has latched at ~half its peers' rate and a restart would clear it — the latch used
        # to be invisible behind a still-negotiated 30fps (docs/PERFORMANCE_PI.md).
        "cameras": (monitor.camera_health() if monitor is not None else {}),
        # Camera standby: on | asleep | waking | failed, and the timer. `cameras`
        # above stays the per-camera dict (telemetry's cam_health and the low-fps banner read it).
        **p.camera_status(),
        # Pause detection (trainer/pipeline/pause.py): None while detection runs, else the state, what
        # Resume asked for, and how long it has been paused. `pause_detection` says this board has the
        # key at all — a hosted page newer than the board's trainer must not offer one that 404s.
        "pause_detection": True,
        # This board publishes `board_wake` before it photographs itself: only then may a light go
        # dark by itself between games.
        "board_wake": True,
        "detection_pause": pause_view(st, g is None or bool(getattr(g, "is_over", False))),
        # Settle-path health (0.9.5 ship-gate): p50 timings + stuck-FSM counter,
        # so a settle regression or the v1 stuck-episode class is visible
        # remotely — not only in a journal nobody reads (docs/PERFORMANCE_PI.md).
        "settle": (monitor.settle_stats() if monitor is not None else {}),
        # Speculation promote/kill evidence, in memory — elog rows ship+clear.
        "speculate": dict(p.speculation_stats),
        # Geometry shadow promote/kill evidence + the Pi cost gate (ms_p50 / ms_max), in memory.
        "geom_shadow": dict(p.geom_shadow.stats),
        "geom_arb": (p.geom_arbiter.status() if hasattr(p.geom_arbiter, "status")
                     else dict(p.geom_arbiter.stats)),
        # the wire refiner: mode, model, flips, and what it costs per dart (pictures / model apart)
        "wire_refiner": (p.wire_refine.status() if getattr(p, "wire_refine", None) is not None else None),
        # TipNet v2 step 3 in shadow: how often the path without the old model would score another field
        "step3": (p.step3.status() if getattr(p, "step3", None) is not None else None),
        "board_judge": {k: (dict(v) if isinstance(v, dict) else v)
                        for k, v in st.board_judge.stats.items()},
        # Takeout-recheck forensics for the pull-confirmation gate.
        "takeouts": dict(p.takeout_stats),
        # which camera convention the loaded model was trained on — a rig running a model whose
        # channel order it does not honour loses 18.6 points of exact score in SILENCE, so it has
        # to be visible from outside (docs/RIG_FRAME.md).
        "channel_order": getattr(st.throw_source, "channel_order", None),
        # provenance + "do I need to recalibrate?" (drift is null until the first check) +
        # the orientation guard (unconfirmed = the board scores a whole sector off)
        "calibration": {"id": st.calibration_id, "drift": st.drift,
                        # the moved-camera check (0.11.45): per camera fit, moved, last judged time
                        "camera_fit": _camera_fit.safe_status(getattr(p, "camera_fit", None)),
                        "orientation_confirmed": not p.orientation_unconfirmed(),
                        "orientation_unconfirmed_cams": p.orientation_unconfirmed(),
                        "agreement": (st.drift_monitor.snapshot()
                                      if st.drift_monitor is not None else None)},
        # How this match's first thrower was decided — so a coin flip can say it
        # was a coin flip instead of reading as "somebody won the bull".
        # darts are standing from the phase that just ended — pull before throwing
        "awaiting_pull": bool(st.awaiting_pull),
        "starter_reason": st.starter_reason,
        "starter_by": st.starter_by,
        # Who threw first in THIS leg (the break), for the mark on the player card — who starts the leg has to be visible. Read off the live game
        # here, not added to the game's state(): the rules stay as central vendors them.
        "leg_starter": (leg_starter if getattr(st.game, "legged", False)
                        and isinstance(leg_starter := getattr(st.game, "leg_starter", None), int)
                        else None),
        "bull_result": getattr(st, "bull_result", None),
        # Live tournament match (if any) — UI polls this free on every full game_view.
        "tournament": (ctx.tournaments and ctx.tournaments.live()) or None,
        # External match plugin — public fields only, never the slot token.
        # board_pair / board_channel come from the plugin's optional status_extra().
        "online": (mp.public_status() if mp is not None else None) or {"bound": False},
        "plugins": plugins,
        # Single UI contract for optional plugin integration (no GET /integrations)
        "integrations": {"dart_room": bool(plugins.get("dart_room"))},
        # Board ownership public fields only — never pair_token
        "board_pair": extra.get("board_pair") or {"paired": False, "status": None},
        # Takeover control channel — never pair_token
        "board_channel": extra.get("board_channel") or {"enabled": False, "connected": False},
    }


def _resumable(p) -> bool:
    if p.st.takeout_snapshot is None:
        return False
    from trainer.pipeline.takeout import resume_overfills_card
    if resume_overfills_card(p.st, p.st.takeout_snapshot):
        return False                     # /visit/resume would refuse it: no key that cannot work
    from trainer.online_match_port import live_match_port
    mp = live_match_port(p.ctx)
    if mp is None:
        return True
    return (mp.public_status() or {}).get("rewind_open") is True


def multi_dart_hint(held) -> bool:
    """Show "Two darts may have landed together"? A flagged dart is held, and no dart of the
    visit was added by the player (➕ Dart, or a bounce-out they recorded)."""
    if not any(h.get("multi_dart_suspect") for h in held):
        return False
    return not any(h.get("late_add") and h.get("source") != "auto-bounce" for h in held)
