"""The throw/visit core: hold/commit/flush, anchors, reconcile, drift — every helper the
route modules share. One instance per app (create_app); routes, the DecisionWorker, the
tournament runner and plugins all hold the same Pipeline.

Most methods bind this app's session state (ctx.st) and wiring (ctx) to a function in one
of the trainer/pipeline/*.py domain modules, where the logic lives and is unit-tested:
  decide      the decision loop (one tick of /poll / the DecisionWorker)
  score       commit a dart, highscores, the training record
  hold        batch review: hold / preview / commit the held visit
  takeout     takeouts, the pull-confirmation wait, the dispute timeout probe
  visit       visit lifecycle (begin / reset in place)
  anchor      the empty-board judge and the visit reference
  bulloff     bull-off handover, decider, the visit flush to central
  events      the event bus publishers and the /status envelope
decide_once_body / commit / game_view take the Pipeline itself (each module declares the
slice it uses as a typing.Protocol), so there is no per-call bag of callbacks.

Tunables are read as params.<NAME> at call time — tests monkeypatch trainer.params.
`score_parts` is looked up on THIS module at call time too (test_telemetry patches it)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from trainer.pipeline.decide import PollResult

import functools
import os
import secrets
import time

from trainer.clock import clock_synced
from trainer.pipeline.errors import PipelineConflict
from trainer.pipeline.game_shapes import decided_places

from trainer import stage_retention
from trainer import throw_store
from calibration.board_geometry import score_parts
from trainer import params
from trainer.camera_standby import CameraStandby
import contextlib
from trainer.games.registry import make_game
from trainer.games.base import DARTS_PER_VISIT
from trainer.games.multiplayer import MultiPlayer
from trainer.online_match_port import live_match_port, port_label
from trainer.stats import chalk
import trainer.pipeline.anchor as anchor
import trainer.pipeline.bulloff as bulloff
import trainer.pipeline.calib as calib
import trainer.pipeline.decide as decide
import trainer.pipeline.events as events
import trainer.pipeline.geom_arbiter as geom_arbiter
import trainer.pipeline.geom_shadow as geom_shadow
import trainer.pipeline.opening as opening
import trainer.pipeline.pause as pause
import trainer.pipeline.hold as hold
import trainer.pipeline.round_ref as round_ref
import trainer.pipeline.score as score
import trainer.pipeline.speculate as speculate
import trainer.pipeline.takeout as takeout
import trainer.pipeline.visit as visit


def _shadow_geometry(st):
    # Resolved per job against the LIVE source: maybe_swap_model replaces st.throw_source on
    # every OTA publish, and a manual-mode start has no geometry until the model arrives.
    # Bound with functools.partial over `st`, never as a Pipeline method: the GeomShadow worker
    # thread must not keep the Pipeline alive through its geometry_fn (the CI fd-limit lesson —
    # a daemon thread holding its owner strongly pinned the pipeline).
    g = getattr(st.throw_source, "geometry_for_shadow", None)
    return g() if g is not None else None


_WIRE_REFINER_DEFAULT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                                     "data", "wire_refiner.onnx")


_STEP3_DEFAULT = os.path.join(os.path.dirname(_WIRE_REFINER_DEFAULT), "percam_tipnet.onnx")


def _refiner_geometry(st):
    # resolved per dart against the LIVE source, like _shadow_geometry (an OTA model swap replaces it)
    g = getattr(st.throw_source, "geometry_for_refiner", None)
    return g() if g is not None else None


def shared_config(cfg) -> dict:
    """A stored game config as the live game uses it — and uploads it (game_config on every
    highscore). The board's own games row also keeps `player_npubs` (ctx.local_stats_config) and
    `clock_synced_at_start` (the start's clock sample). Both stay on the board, so a resume never
    takes them back into the live config."""
    return {k: v for k, v in dict(cfg or {}).items()
            if k not in ("player_npubs", "player_ids", "clock_synced_at_start")}


def stored_clock_start(config) -> bool:
    """The start sample in a games row. Missing, or anything other than true, is not synced."""
    if type(config) is not dict:
        return False
    return config.get("clock_synced_at_start") is True


def with_clock_stamp(st, cfg: dict) -> dict:
    """The config a new games row stores: `cfg` plus this start's clock sample.

    The sample is the one already on the session. A later resume reads it back; a row
    from before this key existed has none, and that reads as not synced.
    """
    out = dict(cfg or {})
    out["clock_synced_at_start"] = getattr(st, "clock_synced_at_start", False) is True
    return out


def _clock_covers(stamped: str, run_id: str) -> bool:
    """True when `stamped` is this run, or this run and its `-bull` sibling are one start.

    An online bull-off is installed as `<id>-bull` and the match that follows as `<id>`
    (online_match). Both are the same game start for the tu rule.
    """
    if stamped == "" or run_id == "":
        return False
    if stamped == run_id:
        return True
    if stamped.endswith("-bull") and stamped[:-len("-bull")] == run_id:
        return True
    if run_id.endswith("-bull") and run_id[:-len("-bull")] == stamped:
        return True
    return False


def _stamp_clock(st, run_id: str, *, fresh: bool, stored: bool = False) -> None:
    """Record whether the clock was synced at this run's start.

    A stamp that already covers `run_id` is kept, even when `fresh` is true: the bull-off
    and the match it hands to must not re-sample, or a mid-game NTP step would hide the
    stale `played_ts` the tu rule exists to catch. A resume in a new process reads the
    sample stored in games.config (`stored`). A missing or damaged value is not synced.
    """
    if _clock_covers(st.clock_synced_run, run_id):
        st.clock_synced_run = run_id
        return
    if fresh:
        st.clock_synced_at_start = clock_synced()
    else:
        st.clock_synced_at_start = stored is True
    st.clock_synced_run = run_id


class Pipeline:
    def __init__(self, ctx):
        self.ctx = ctx
        self.st = st = ctx.st

        from trainer.drift_monitor import maybe_build as _maybe_drift_monitor
        st.drift_monitor = _maybe_drift_monitor(params.DRIFT_MONITOR)

        # A batch commit replays a whole visit through commit(). Anything that would SWAP
        # st.game out from under that loop (the bull-off handover) has to wait for the
        # batch to drain — see pipeline.score.commit. `depth` is a counter, not a flag: the
        # scoring lock is reentrant and do_takeout -> commit_held nests.
        self.commit_batch = {"depth": 0, "handover": False}
        # preview() replaces this with one fact dict per held dart. Empty until then.
        self._bus_throw_facts: list[dict] = []
        # Last thrower announced on the event bus, so `turn` fires once per change.
        self.last_turn = {"player": None}
        # The scorer's chalkboard, read from the local stats store and remembered until the
        # store is written again (trainer.stats.chalk).
        self.chalk_cache = chalk.Cache()

        # Scoring lock and decision path (extracted from GET /poll).
        # Reentrant: do_takeout -> commit_held -> commit nest under the same lock.

        # --- speculative inference (DT_SPECULATE) -----------------------
        # 1 = SHADOW: speculate during the settle, still run the real propose, log
        #     agreement — zero behavioral change, produces the promote/kill evidence.
        # 2 = ARMED: use the speculative proposal when the event frames match, skipping
        #     ~0.15s of inference. Promote only after shadow numbers say so.
        # The monitor kicks the worker when the low window OPENS; the quiet tick lands
        # in maybe_speculate below and the emit bundle's landed_at is the exact key.
        self.speculate_level = params.env_num("DT_SPECULATE", 0, int)
        self.speculation = {"key": None, "frames": None, "proposal": None, "ts": 0.0}
        # In-memory promote/kill evidence, surfaced via /status.speculate — the elog
        # rows ship to central and CLEAR, so a session's agreement numbers must
        # survive on the rig itself (a whole shadow round's rows
        # were gone before they could be read).
        self.speculation_stats: dict[str, Any] = {"level": self.speculate_level, "runs": 0, "shadow_n": 0,
                           "agree_worst_mm": None, "one_none": 0, "used": 0,
                           "frame_mismatch": 0}
        # Takeout-recheck forensics for the pull-confirmation gate: the
        # cascade re-baselined on the player's arm (vs-anchor 710). After
        # every executed takeout we re-read the board ~0.7s later and measure drift
        # vs the reference it just captured — drift ≥ empty-thresh = the poisoned-ref
        # signature. Observe-only; sizes the problem and later proves the fix.
        self.takeout_stats: dict[str, Any] = {"n": 0, "dirty_at_verdict": 0, "rechecks": 0,
                              "drift_worst": 0, "poisoned_refs": 0,
                              "offset_suspects": 0, "offset_heals": 0,
                              # latest per-cam CHROMA residual from the recheck
                              # (observe-only; the gray count is chroma-blind)
                              "chroma_last": None}

        # --- camera standby -------------------------
        # The rule is pure (trainer.camera_standby); this Pipeline feeds it the facts, sleeps the
        # monitor when it says so, and wakes it before anything captures.
        self.standby = CameraStandby(params.CAMERA_STANDBY_MIN, params.CAMERA_LEASE_S)
        self._cal_busy = 0
        self._board_wake_at: float | None = None     # the last `board_wake`, on the standby's clock
        if ctx.monitor is not None:
            try:
                ctx.monitor.on_wake_done = self._on_wake_done
            except AttributeError:
                pass

        # --- geometry shadow (DT_GEOM_SHADOW) ---------------------
        # Off by default: no thread, no rows. On: a low-priority daemon worker runs the classical
        # huber tip estimator beside every live proposal and logs the pair; counters on /status.
        geometry_fn = functools.partial(_shadow_geometry, st)
        self.geom_shadow = geom_shadow.GeomShadow(   # test reach-through + /status
            level=params.GEOM_SHADOW, elog=ctx.elog, geometry_fn=geometry_fn, blob=params.GEOM_BLOB)
        # --- geometry arbitration (DT_GEOM_ARBITRATE, the field A/B) -----------
        # Off by default: never draws an arm, never runs geometry on the decide path. State (seed, game
        # count) persists in out_dir so a months-long window survives restarts and debs.
        from trainer.board_judge import BoardJudge
        st.board_judge = BoardJudge(level=params.BOARD_JUDGE, geometry_fn=geometry_fn)
        self.geom_arbiter = geom_arbiter.GeomArbiter(   # game_new draws the arm; /status counters
            ctx.out_dir, enabled=params.GEOM_ARBITRATE, geometry_fn=geometry_fn, elog=ctx.elog,
            holdback=params.GEOM_ARB_HOLDBACK, deadline_ms=params.GEOM_ARB_DEADLINE_MS,
            guard_n=params.GEOM_ARB_GUARD_N, guard_share=params.GEOM_ARB_GUARD_SHARE,
            bias_min_n=params.GEOM_ARB_BIAS_MIN_N, head_share=params.GEOM_ARB_HEAD_SHARE,
            head_miss_min_mass=params.GEOM_ARB_HEAD_MISS_MIN_MASS,
            tip_share=params.GEOM_ARB_TIP_SHARE,
            tip_agree_mm=params.GEOM_ARB_TIP_AGREE_MM or None,
            blob=params.GEOM_BLOB, vision_share=params.GEOM_VISION_SHARE, tolerant=params.GEOM_TOLERANT,
            # A FRESH state seeds the per-game draw with the rig id. Without it the seed is the
            # data dir's basename, the same on every rig, so game N draws the same arm on every board and
            # a light arm on one board repeats on the next. A persisted seed is kept: a window that is
            # already running stays as drawn.
            seed=ctx.rig_id)
        # --- the wire refiner (DT_WIRE_REFINER): a second look at the field, shadow unless set to serve ---
        from trainer.pipeline import wire_refine
        self.wire_refine = wire_refine.WireRefine(
            wire_refine.parse_mode(params.WIRE_REFINER), params.WIRE_REFINER_MODEL or _WIRE_REFINER_DEFAULT,
            geometry_fn=functools.partial(_refiner_geometry, st), elog=ctx.elog,
            deadline_ms=params.WIRE_REFINER_DEADLINE_MS, threads=params.WIRE_REFINER_THREADS,
            wait_shadow=not ctx.batch_review, margin_mm=params.WIRE_REFINER_MARGIN_MM,
            min_p=params.WIRE_REFINER_MIN_P,
            min_p_onto_board=params.WIRE_REFINER_MIN_P_ONTO_BOARD)
        # --- TipNet v2 step 3 (DT_STEP3): off | shadow | live (default) ---
        from trainer.pipeline import step3_shadow
        self.step3 = step3_shadow.Step3Shadow(
            step3_shadow.parse_mode(params.STEP3), params.STEP3_MODEL or _STEP3_DEFAULT,
            params.WIRE_REFINER_MODEL or _WIRE_REFINER_DEFAULT,
            geometry_fn=functools.partial(_refiner_geometry, st), elog=ctx.elog,
            margin_mm=params.WIRE_REFINER_MARGIN_MM, threads=params.WIRE_REFINER_THREADS)
        # --- the moved-camera check (DT_CAMFIT, 0.11.45): each round's reference vs its calibration ---
        from trainer import camera_fit
        self.camera_fit = camera_fit.CameraFitChecker(
            os.path.join(ctx.out_dir, "camera_fit") if ctx.out_dir else None,
            camera_fit.cal_fn_for(ctx, ctx.cams), elog=ctx.elog, live_id_fn=lambda: ctx.st.calibration_id,
            cams=ctx.cams)
        camera_fit.install(self.camera_fit)
        self.step3.withheld_fn = self.camera_fit.moved_cams   # step 3 leaves a moved camera out
        self.step3.scored_fn = self.camera_fit.note_scored    # ... and says so per served dart
        # --- state-based acceptance in shadow (DT_ACCEPT_MODE=state_shadow) ---
        # Off ("motion", the default): nothing is built and the monitor never ticks the watcher.
        self.state_shadow = None
        if params.ACCEPT_MODE == "state_shadow" and hasattr(ctx.monitor, "enable_watch"):
            from trainer.pipeline import state_shadow
            self.state_shadow = state_shadow.StateShadow()
            ctx.monitor.enable_watch(self.state_shadow.cfg,
                                     functools.partial(state_shadow.lights_quiet, st))

    # ---- the visit cap: two different questions, two names -----------------------------------

    def compute_visit_cap(self) -> int:
        """How many darts a visit opening NOW holds. Three for every scoring game; a bull-off
        round is two ("both darts stay on the board ... then one pull").

        Only for FREEZING st.visit_cap when a visit opens (begin_visit, start_game, the
        bull-off handover) rather than re-read per dart: BullOff.darts_per_visit counts the
        darts already standing in the round, which in the direct-commit path grows dart by
        dart. Every per-dart "is the visit full?" check reads frozen_visit_cap instead."""
        st = self.st
        cap = getattr(st.game, "darts_per_visit", None) if st.game is not None else None
        if cap is None:
            return DARTS_PER_VISIT
        try:
            return max(1, min(DARTS_PER_VISIT, int(cap)))
        except (TypeError, ValueError):
            return DARTS_PER_VISIT

    def frozen_visit_cap(self) -> int:
        """The cap of the visit in progress, as frozen when it opened (falls back for older
        sessions)."""
        return self.st.visit_cap or DARTS_PER_VISIT

    # ---- events + the /status envelope -------------------------------------------------------

    def pub(self, ev_type, **data):
        return events.publish(self.ctx, self.st, ev_type, **data)

    def pub_turn(self, player=None, force: bool = False, announce: bool = True):
        return events.pub_turn(self, player=player, force=force, announce=announce)

    def visit_plan(self, g, darts_left: int) -> list:
        """What you're SUPPOSED to throw with the darts you have left — shown shaded in the UI's
        dart slots, then overwritten by what you actually threw.

        A game that knows better says so (X01/501: the checkout route). Everything else is a target
        game, and its answer is simply "hit the target" for each remaining dart — derived from
        current_target so a new game gets this for free instead of having to opt in."""
        if g is None or g.is_over or darts_left <= 0:
            return []
        roster = self.ctx.roster
        if roster is not None:
            thrower = getattr(g, "current_player", None) or self.st.player
            roster.stamp_game(g, thrower)
        if hasattr(g, "plan"):
            return list(g.plan(darts_left))[:darts_left]
        t = g.current_target
        if t is None:
            return []                                   # no target, no plan (Count-Up, High Score...)
        ring = getattr(g, "target_ring", None)
        # "segment" = ANY ring of the number counts (Shanghai, Group Builder, …) — an S prefix
        # would claim only the single scores (from Around the Clock: "S1, S1, S1").
        lab = "BULL" if t == "Bull" else ("D%s" % t if ring == "double"
                                          else "T%s" % t if ring == "triple"
                                          else "%s" % t if ring == "segment" else "S%s" % t)
        return [lab] * darts_left

    def visit_plan_kind(self, g, darts_left: int) -> str | None:
        """What kind of plan visit_plan() returned: 'checkout', 'setup' (cannot finish this visit
        — bogey >3 darts or missed dart, setting up for the next visit), or None."""
        if g is None or g.is_over or darts_left <= 0:
            return None
        roster = self.ctx.roster
        if roster is not None:
            thrower = getattr(g, "current_player", None) or self.st.player
            roster.stamp_game(g, thrower)
        pk = getattr(g, "plan_kind", None)
        return pk(darts_left) if pk else None

    def game_view(self) -> dict:
        return events.game_view(self, score_parts=score_parts)

    # ---- scoring + the training record -------------------------------------------------------

    def record_highscore(self):
        return score.record_highscore(self)

    def commit(self, frames: dict, dart: score.Dart, *, flight=None,
               landed_published: bool = False) -> dict[str, Any]:
        return score.commit(self, frames, dart, flight=flight, landed_published=landed_published)

    # ---- bull-off / decider / the visit flush ------------------------------------------------

    def handover_from_opening(self):
        return opening.handover_from_opening(self)

    def handover_from_bulloff(self):
        """Compat alias — same as handover_from_opening (OpeningPhase handover)."""
        return self.handover_from_opening()

    def handle_decider(self):
        return bulloff.handle_decider(self)

    def flush_visit(self):
        from trainer.photo_pref import QUEUE_LOCK
        with QUEUE_LOCK:
            return bulloff.flush_visit(self.st, self.ctx.rig_id, self.ctx.submitter, self.ctx)

    # --- batch review: throw 3, then review/correct the whole visit before committing ---

    def preview(self) -> dict:
        return hold.preview(self, score_parts)

    def hold(self, frames, proposed, source: str, confidence: float = 1.0, flight=None,
             uncertain: bool = False, miss_mass=None, no_position: bool = False, arb=None,
             proposal_frames=None) -> PollResult:
        ctx = self.ctx
        out = hold.hold(
            self, frames, proposed, source, score_parts_fn=score_parts,
            confidence=confidence, flight=flight, uncertain=uncertain,
            miss_mass=miss_mass, no_position=no_position, arb=arb, proposal_frames=proposal_frames)
        mp = live_match_port(ctx) if out.get("event") else None
        if mp is not None:
            placed = None if (no_position or not proposed) else proposed
            label = port_label(placed, score_parts)
            try:
                mp.on_hold_dart(label, placed)
                mp.on_turn_signal("in_turn")
            except Exception as e:
                ctx.elog("error", where="match_port_hold", err=str(e))
        return out

    def shadow_reconcile(self):
        return hold.shadow_reconcile(self)

    def commit_held(self, frames_at_pull=None) -> list:
        return hold.commit_held(self, frames_at_pull)

    # ---- calibration -------------------------------------------------------------------------

    def orientation_unconfirmed(self) -> list:
        return calib.orientation_unconfirmed(self.ctx.cal_root, self.ctx.cams)

    def drift_check(self) -> dict:
        """"Do I need to recalibrate?" — WITHOUT recalibrating. See pipeline.calib."""
        ctx = self.ctx
        if ctx.monitor is not None:
            ctx.monitor.suppress(2.0)                # the hand must not fire a throw
        return calib.drift_from_frames(
            ctx.cal_root, ctx.calibrate_capture(), ctx.cams, self.st.calibration_id)

    def drift_check_and_store(self) -> dict:
        self.st.drift = self.drift_check()
        return self.st.drift

    def build_game(self, mode, config):
        """Solo unwrapped; match501's registry entry already builds its legged MultiPlayer; 2–4
        others -> MultiPlayer (or TeamGame when config.teams is set).
        Rejects >4 and duplicate normalized names."""
        identity = self.ctx.identity
        players = (config or {}).get("players") or []
        norm = [identity.normalize_player(p) for p in players] if identity else \
               [p.strip().lower() for p in players]
        from trainer.games.registry import UNLIMITED_PLAYER_MODES
        if mode not in UNLIMITED_PLAYER_MODES and len(players) > 4:
            raise PipelineConflict(422, "up to 4 players per board — for more, run a knockout")
        if len(norm) != len(set(norm)) and len(norm) > 1:
            raise PipelineConflict(422, "each player needs a distinct name")
        if mode == "match501":
            return make_game(mode, config)          # Match501Mode.init builds MultiPlayer/TeamGame
        # Cricket + party modes own shared state across players — do NOT wrap in MultiPlayer.
        if mode in ("cricket", "cricket_noscore"):  # cricket_noscore = legacy alias → variant=noscore
            return make_game(mode, config or {})
        from trainer.games.registry import GAMES, SHARED_STATE_PARTY_MODES
        if mode in SHARED_STATE_PARTY_MODES:
            return make_game(mode, config or {})
        # Opening phases (bulloff, killer_claim, …) are already multi-seat — never wrap.
        if getattr(GAMES.get(mode), "is_opening_phase", False):
            return make_game(mode, config or {})
        if (config or {}).get("teams"):
            from trainer.games.teams import TeamGame
            return TeamGame.init_from(mode, config or {})
        if len(players) > 1:
            # who throws first (a coin flip or a bull-off); 0 = seat 0
            return MultiPlayer.init_from(mode, players, config,
                                         leg_starter=int((config or {}).get("leg_starter") or 0))
        return make_game(mode, config)              # solo, unwrapped

    # ---- the empty-board judge + the visit reference -----------------------------------------

    def flash_lit(self, at=None) -> bool:
        return anchor.flash_lit(self.st, at)

    def celebrate_lit(self, at=None) -> bool:
        return anchor.celebrate_lit(self.st, at)

    def write_anchor(self, frames, who: str, captured_at=None):
        return anchor.write_anchor(self.st, frames, who, captured_at, elog=self.ctx.elog)

    def request_transition_anchor(self, frames, who: str, captured_at=None):
        # game_new / confirmed_refresh through the celebration guard:
        # defers into st.seat_anchor_pending; decide_once's
        # maybe_commit_seat_anchor lands it after quiet.
        return anchor.request_transition_anchor(
            self.st, frames, who, elog=self.ctx.elog, captured_at=captured_at)

    def capture_clean_board(self, frames=None, *, tries=None, wait_s=None, who="clean_board"):
        return anchor.capture_clean_board(
            self.st, frames, tries=tries, wait_s=wait_s, who=who,
            capture_fn=self.ctx.capture_fn, monitor=self.ctx.monitor, elog=self.ctx.elog)

    def prev_frames(self):
        return anchor.prev_frames(self.st)

    def rebaseline(self):
        return anchor.rebaseline(self.st, self.ctx.monitor)

    def reconcile(self):
        return anchor.reconcile(self)

    # ---- visit lifecycle ---------------------------------------------------------------------

    def darts_down_now(self):
        return visit.darts_down_now(self.st)

    def game_ended(self) -> bool:
        """The game is over — committed (`game.is_over`), or ended by a dart still held on the card
        (the preview's `preview_over`: the pull will commit it). Every mode answers through this one
        place: solo, pass-the-board, party and team games alike. Nothing thrown after it is a dart
        of the game, and nothing the board sees then is a dispute — the next thing is the pull."""
        g = self.st.game
        if g is None:
            return False
        if getattr(g, "is_over", False):
            return True
        if not self.st.held:
            return False
        try:
            return bool(self.preview().get("preview_over"))
        except Exception:  # noqa: BLE001 — a preview fault must never block the pull or a dart
            return False

    def _settle(self) -> bool:
        """Somebody has won and the others are playing for places: that result counts, so the game
        ends here with it and is not abandoned. False, and nothing happens, in any other game."""
        settle = getattr(self.st.game, "settle", None)
        if self.st.finished or not callable(settle) or not settle():
            return False
        visit.end_without_a_dart(self)
        return True

    def settle_game(self) -> bool:
        """End the game with the win somebody has, and keep it on the board as a finished one. Darts
        nobody confirmed are not part of it, as in a game that is ended for a new one."""
        from trainer import sign_run
        st = self.st
        with st.scoring_lock:
            sign_run.clear_quiet(st)
            self._seal_ending_card()
            self.flush_visit()
            if not (self._settle() or st.finished):     # the held dart was the last one
                return False
            if st.held or getattr(st, "revert_open", None):
                from trainer.pipeline.removed import discard_card
                discard_card(self.ctx, "settle")
                st.held = []
            self.ctx.elog("game_settled", run_id=st.run_id)
            self.ctx.touch()
            return True

    def _seal_ending_card(self) -> None:
        """Commit a held checkout before End game / New game signs the run.

        A dart that already ended the game, or won it while the others may play on for places,
        and is still on the card is part of the result. An ordinary held dart stays held: the
        pull is what commits that.
        """
        st = self.st
        if st.game is None or getattr(st.game, "is_over", False):
            return
        if not st.held or not (self.game_ended() or self._won_on_the_card()):
            return
        self.commit_held()

    def _won_on_the_card(self) -> bool:
        """A held dart decided the win of a game that goes on for places."""
        if not callable(getattr(self.st.game, "settle", None)) or decided_places(self.st.game):
            return False
        try:
            return bool((self.preview().get("preview_state") or {}).get("playing_for"))
        except Exception:  # noqa: BLE001 — a preview fault must never block ending a game
            return False

    def visit_closed(self) -> bool:
        """A held dart already ended the visit (leg won, game over): the next change at
        the board is the pull, not a dart (hold.preview's `preview_visit_closed`)."""
        if not self.st.held or self.st.game is None:
            return False
        try:
            return bool(self.preview().get("preview_visit_closed"))
        except Exception:  # noqa: BLE001 — a preview fault must never block the pull or a dart
            return False

    def reset_visit_in_place(self, frames=None, suppress_s=3.0):
        return visit.reset_visit_in_place(self, frames, suppress_s)

    def begin_visit(self, frames, suppress_s, ref_check=None, pull_emit=None):
        return visit.begin_visit(self, frames, suppress_s, ref_check, pull_emit=pull_emit)

    # ---- takeouts, disputes, speculation -----------------------------------------------------

    def do_takeout(self, ev, reason, numbers, suppress_s: float | None = None,
                   pull_emit=None) -> PollResult:
        return takeout.do_takeout(self, ev, reason, numbers, suppress_s=suppress_s,
                                  pull_emit=pull_emit)

    def takeout_confirm_tick(self) -> PollResult | None:
        return takeout.takeout_confirm_tick(self)

    def manual_pull(self, frames) -> list:
        """The manual pull door ("Darts pulled"): caller holds st.scoring_lock."""
        return takeout.manual_pull(self, frames)

    # ---- pause detection (trainer/pipeline/pause.py) -----------------------------------------

    def pause_detection(self) -> str | None:
        with self.st.scoring_lock:
            return pause.pause(self)

    def resume_detection(self) -> str | None:
        with self.st.scoring_lock:
            return pause.request_resume(self)

    def dispute_timeout_frames(self):
        return takeout.dispute_timeout_frames(self)

    def maybe_speculate(self):
        return speculate.maybe_speculate(self)

    # ---- the decision loop -------------------------------------------------------------------

    def decide_once(self, dirty: bool = False):
        st, ctx = self.st, self.ctx
        self.standby_tick()
        with st.scoring_lock:
            pause.end_stale(self)
            if not pause.is_paused(st):         # a seat anchor would photograph the hand at the board
                anchor.maybe_commit_seat_anchor(
                    st, capture_fn=ctx.capture_fn, monitor=ctx.monitor, elog=ctx.elog)
            out = decide.decide_once_body(self, dirty)
            if isinstance(out, dict) and "disputed" in out:
                out["dispute_unanswered"] = events.dispute_unanswered(st)
            decide.remember_ui(st, out)
            from trainer import sign_run
            sign_run.quiet_tick(self)
            return out

    def settle_out_of_turn(self) -> int:
        """Play parked early darts in / expire them at the turn boundary. The match
        port's hub poll calls this: the motion loop is not the only clock a board has."""
        st = self.st
        with st.scoring_lock:
            if st.round_dir is None and st.game is not None:
                return 0
            return decide.settle_out_of_turn(self)

    def park_out_of_turn(self, frames) -> tuple[int, int]:
        """Park a dart the player says IS in the board while it is not our throw ("Detect now"
        on the waiting board) into the same buffer the motion path parks into, under
        the scoring lock. Returns (darts waiting before, darts waiting after)."""
        st = self.st
        with st.scoring_lock:
            n_before = len(st.pending_out_of_turn)
            n_early = decide.buffer_out_of_turn(self, frames)
        return n_before, n_early

    # ---- camera standby -----------------------------------------------------------------------

    def camera_state(self) -> str:
        m = self.ctx.monitor
        return "on" if m is None else str(getattr(m, "camera_state", "on"))

    def camera_busy(self) -> str | None:
        """What keeps the cameras awake right now (trainer.camera_standby.BUSY_REASONS), or None."""
        st = self.st
        if st.game is not None and not getattr(st.game, "is_over", False):
            return "game"
        if st.held:
            return "held"
        if self._cal_busy:
            return "calibrating"
        if live_match_port(self.ctx) is not None:
            return "online"
        return None

    @contextlib.contextmanager
    def cameras_busy(self, what: str = "calibrating"):
        """Hold the cameras awake for a calibration / drift check (the timer cannot fire, the
        button is refused) — woken first, so its capture never reads a sleeping monitor."""
        self._cal_busy += 1
        try:
            self.ensure_cameras(what)
            yield
        finally:
            self._cal_busy -= 1
            self.standby.touch(what)

    def standby_tick(self) -> None:
        """From the decision loop: let the timer put idle cameras to sleep."""
        if self.ctx.monitor is None or self.camera_state() != "on":
            return
        if self.standby.tick(self.camera_busy()):
            self._sleep_cameras("timer")

    def _sleep_cameras(self, reason: str) -> bool:
        m, st = self.ctx.monitor, self.st
        if m is None or not m.sleep(reason):
            return False
        # Never score against a picture from before the sleep: a woken board starts like a booted
        # one — no emptiness judge (the next game's capture bootstraps it), no reference.
        st.empty_anchor = None
        st.ref_frames = None
        st.idle_ref = None
        st.light_jump = None
        st.pending = None
        self.ctx.elog("camera_sleep", reason=reason, idle_min=round(self.standby.idle_s() / 60.0, 1))
        self.ctx.touch()
        return True

    def request_sleep(self) -> str | None:
        """The cameras button: sleep now. Returns why it is refused, or None. A passive lease
        (a picture viewed a moment ago) never refuses it — the sleep drops them."""
        why = self.standby.refuse_sleep(self.camera_busy())
        if why is not None:
            return why
        self.standby.drop_leases()
        self._sleep_cameras("button")
        return None

    def ensure_cameras(self, trigger: str, wait: bool = True) -> str:
        """Wake sleeping (or failed) cameras before a capture; returns the camera state. Never call
        it under scoring_lock with wait=True — a wake takes seconds."""
        self.standby.touch(trigger)
        self._announce_wake(trigger)
        m = self.ctx.monitor
        if m is None:
            return "on"
        if self.camera_state() in ("asleep", "failed") and m.wake(trigger):
            self.ctx.elog("camera_wake_start", trigger=trigger)
            self.ctx.touch()
        if wait and self.camera_state() == "waking":
            m.wait_ready()
        return self.camera_state()

    def _announce_wake(self, trigger: str) -> None:
        """Say that the board is about to photograph itself (docs/EVENTS_API.md, `board_wake`), so
        that lights which went dark are back on in that picture."""
        now, last = self.standby.clock(), self._board_wake_at
        if last is not None and 0 <= now - last < params.BOARD_WAKE_REPEAT_S:
            return
        self._board_wake_at = now
        bus = getattr(self.ctx, "events", None)
        if bus is not None:
            bus.publish("board_wake", {"for": trigger})

    def view_lease(self, name: str) -> None:
        """A view of live frames was asked for: keep awake cameras awake. Never wakes them — a
        picture request may come through the relay, and an idle board's cameras are not opened
        from outside the room."""
        self.standby.lease(name)

    def _on_wake_done(self, info: dict) -> None:
        """The monitor's waker finished: log it (ms to ready, re-opens, per-camera fps)."""
        ok = info.get("result") == "ready"
        self.ctx.elog("camera_wake" if ok else "camera_wake_failed",
                      **{k: v for k, v in info.items() if k != "t0"})
        self.ctx.touch()

    def camera_status(self) -> dict:
        """The /status fields: camera_state, camera_idle_s, camera_sleep_in_s (None = timer off)."""
        state = self.camera_state()
        out = {"camera_state": state,
               "camera_idle_s": round(self.standby.idle_s(), 1),
               "camera_sleep_in_s": self.standby.sleep_in_s()}
        if state == "failed" and self.ctx.monitor is not None:
            # which camera did not start, so the screen can name it (wake timeout)
            out["camera_failed"] = list(self.ctx.monitor.wake_info().get("cameras") or [])
        return out

    def start_game(self, mode: str, player: str, config: dict,
                   elog_extra: dict | None = None) -> dict:
        """Start a new game (everything /game/new does after HTTP validation).

        Used by the game_new route and by the tournament runner so match starts do not
        go through the ranked/x01 400 gates incorrectly. Validation stays in the route;
        cricket cfg defaults are applied by the route before calling this.

        Deliberate order change vs the pre-extract route: flush/fieldab/swap run AFTER
        validation (invalid starts no longer flush the previous visit).
        """
        self.ensure_cameras("game_new")         # woken + ready before the reference capture
        st, ctx = self.st, self.ctx
        cfg = config or {}
        try:
            phase = opening.opening_phase_for(mode, cfg)
        except ValueError as e:
            raise ValueError(str(e)) from e
        from trainer import sign_run
        with st.scoring_lock:
            sign_run.clear_quiet(st)
            if st.game is not None:
                self._seal_ending_card()
            self.flush_visit()                       # a previous game's last visit, including a sealed checkout
            if st.game is not None:
                if getattr(st.game, "is_over", False) and not st.finished:
                    try:
                        self.record_highscore()
                    except Exception as e:
                        ctx.elog("error", where="new_game_force_finish", err=type(e).__name__)
                    st.finished = True
                    # No sign_finished here: the "new" trigger just below signs this finished
                    # run. Two submissions a second apart would mint a needless 1706.
        if st.game is not None:
            sign_run.sign_run(ctx, st, trigger="new")
        else:
            sign_run.sign_restart(ctx, abandoning=True)
        if st.held or getattr(st, "revert_open", None):
            # the card is thrown away: keep each dart as a record while the round still names it
            from trainer.pipeline.removed import discard_card
            discard_card(ctx, "new_game")
            st.held = []
        ctx.maybe_apply_fieldab(pre_game=True)
        ctx.maybe_swap_model()                       # pick up a downloaded OTA model before the new game
        # v15: a MANUAL pin only swaps when the board is idle, so pinning a model and starting
        # a game immediately played the OLD model for the WHOLE game while the swap landed
        # after the last dart — 130 darts attributed to the wrong model, and the player
        # believed they were testing the new one. Idle is exactly HERE, so
        # wait for the pin to actually be serving before the game opens. Bounded and best
        # effort: never blocks a board with no central (offline-first), never waits twice for
        # the same version, and reports what happened so the answer is on screen.
        pin_gate = ctx.await_pinned_model()
        try:
            if phase is not None:
                phase_name, phase_cfg = phase
                game = self.build_game(phase_name, phase_cfg)
            else:
                game = self.build_game(mode, cfg)
        except (ValueError, KeyError) as e:
            raise ValueError(str(e)) from e
        # Wait for a hand/body to leave when we have an emptiness judge (prior empty_anchor).
        # A poisoned game_new anchor is the "phantom dart 1 every round" class
        # on a rematch: rewriting empty_anchor from standing checkout darts made residual
        # pulls classify as THROW. clean is True / False only when a judge exists; None = first
        # game of process, no judge — stillness is not emptiness, so we never claim empty then.
        frames, clean, residual, resid_hist = self.capture_clean_board(who="game_new_clean")
        # Open the round FIRST: if the reference cannot be written, round_idx must not move on
        # while round_dir stays on the previous round (see throw_store.open_round).
        st.round_dir = throw_store.new_round(st.session_dir, st.round_idx + 1, frames)
        st.round_idx += 1
        from trainer.photo_pref import mark_if_off
        mark_if_off(st, ctx)
        # The game in play starts at this round: on a board with no central the frames of the
        # rounds before it may go when the stage tree is over its budget (trainer.stage_retention).
        st.stage_game_start = (st.session_dir.name, st.round_idx)
        stage_retention.prune_offline_stage(ctx)
        st.throw_in_visit = 0
        st.ref_frames = frames
        # Before _anchor_game_start: a first game writes these very frames as the anchor.
        round_ref.on_open(st, frames, "game_new", verified=clean is True, judge=st.empty_anchor,
                          elog=ctx.elog)
        # Emptiness warning is independent of the helper's "clean" marketing: only fire when
        # a prior empty_anchor exists and residual stayed dirty after retries (soft — never block).
        # Dirty rematch keeps the prior empty judge; only a clean
        # (or bootstrap) capture rewrites empty_anchor. Awaiting_pull asks the UI for a pull.
        warning = self._report_pin_gate(pin_gate)
        warning = self._anchor_game_start(frames, clean, residual, resid_hist) or warning
        self._clear_visit_for_new_board("new_game")
        st.player = (player or ctx.default_player).strip() or ctx.default_player
        st.history = []
        st.finished = False
        st.starter_reason, st.starter_by = None, None
        # awaiting_pull already set above for dirty rematch; clean/bootstrap cleared it.
        # ALWAYS the match's run id (even during bull-off). Never remint on handover.
        # Opaque. The old "<rig>-<session>-<round>" form leaked the rig id into every
        # event; rows already stored keep that form (nothing rewrites them).
        st.run_id = "r-" + secrets.token_hex(12)
        _stamp_clock(st, st.run_id, fresh=True)
        # Every player gets a Player ID — a tournament entrant too — before
        # the game's stats row records who played (ctx.local_stats_config). Placeholders get none.
        from trainer import board_ids, send_consent
        # Only here, once the start has got this far: a refused start leaves no key behind.
        board_ids.ensure(ctx, [p for p in (cfg.get("players") or [st.player]) if isinstance(p, str)], "game")
        # Whose games may leave this board is fixed here for the whole game.
        cfg = send_consent.stamp(ctx, cfg, cfg.get("players") or [st.player])
        seated = [p for p in (cfg.get("players") or []) if isinstance(p, str)]
        signed_in = all(ctx.player_signed_in(p) for p in seated)
        on_list = all(send_consent.may_rank(ctx, p) for p in seated)
        if cfg.get("ranked") and (not signed_in or cfg.get(send_consent.SEATS_KEY) or not on_list):
            # ranked was decided counting an ID this start was to make, and it was not made (a race,
            # no crypto libraries), or a player's games stay here or off Global: fail closed to a
            # friendly match
            cfg = {**cfg, "ranked": False}
            if getattr(game, "ranked", False):
                game.ranked = False                  # built before: no Elo from this match either
            ctx.elog("ranked_degraded", reason="no_id" if not signed_in else
                     "stays_here" if cfg.get(send_consent.SEATS_KEY) else "off_global")
        if phase is not None:
            self._open_phase(game, phase[0], mode, cfg, warning, elog_extra)
        else:
            self._open_match(game, mode, cfg, warning, elog_extra)
        self._draw_game_start_arms()
        return {"warning": warning, **self.game_view()}

    def _report_pin_gate(self, pin_gate) -> str | None:
        """v15: say it out loud when the game is NOT starting on the pinned model. Silence here
        is what cost a 130-dart session: the pane's `pending` string was the only signal and
        it reads as "downloading", not as "you are playing the old one". Returns the warning."""
        if pin_gate is None:
            return None
        self.ctx.elog("model_pin_gate", **pin_gate)
        if pin_gate["outcome"] == "swapped":
            print("[trainer] pinned model %s is serving (waited %.2fs)"
                  % (pin_gate["pinned"], pin_gate["waited_s"]), flush=True)
            return None
        print("[trainer] ⚠ game starting on %s, NOT the pinned %s (%s)"
              % (pin_gate["serving"], pin_gate["pinned"], pin_gate["outcome"]), flush=True)
        return "still on %s — pinned model not applied" % (
            pin_gate["serving"] or "the previous model")

    def _anchor_game_start(self, frames, clean, residual, resid_hist) -> str | None:
        """Who may rewrite the empty-board judge at game_new. Returns
        "board not empty?" when the board did not read empty, else None."""
        st, elog = self.st, self.ctx.elog
        dirty_rematch = st.empty_anchor is not None and clean is False
        # The retries must have seen ONE steady scene. If the first dart lands during them, the escape
        # below would keep that photograph, dart included, as the picture of the empty board.
        rh = [int(r) for r in (resid_hist or []) if r is not None]
        steady = (len(rh) < 2 or (max(rh) - min(rh))
                  <= max(float(params._OFFSET_SMALL_TOL), 0.15 * (sum(rh) / len(rh))))
        if dirty_rematch and st.dirty_new_streak >= 1 and not steady:
            st.awaiting_pull = True
            anchor.reset_wedge_state(st)
            elog("game_new_anchor_kept", residual=residual, reason="unsteady_during_retries",
                 residuals=rh, streak=st.dirty_new_streak)
            print("[trainer] game_new: board changed during the clean-board retries (%s) — kept the prior "
                  "empty_anchor" % rh, flush=True)
            return "board not empty?"
        if dirty_rematch and st.dirty_new_streak >= 1:
            # Stale-judge escape: the SECOND consecutive dirty game_new with the judge never
            # once confirming in between (no cleared takeout, no verified-empty residual clear
            # — see session.dirty_new_streak). Standing darts cannot survive a whole game
            # without a single confirmed pull, so the judge itself is suspect (bumped camera,
            # lighting shift) and game_new regains its rewrite authority — without this, a
            # nudged camera wedged every future game behind "board not empty?" + awaiting_pull
            # with nothing to pull.
            # Resets wedge state + the streak like a write; defers under the
            # celebration rainbow (a rematch tapped mid-rainbow re-anchored on
            # lit frames) and lands from decide_once after quiet.
            self.request_transition_anchor(frames, "game_new")
            st.awaiting_pull = False
            elog("game_new_anchor_rewrite", residual=residual, reason="judge_never_confirmed")
            print("[trainer] game_new: dirty again with the judge never confirming — "
                  "anchor rewritten (stale-judge escape)", flush=True)
            return "board not empty?"
        if dirty_rematch:
            st.awaiting_pull = True
            st.dirty_new_streak += 1
            # No anchor write on this path, so do explicitly what a write would have done:
            # the old game's dispute/wedge escalation must not leak into the new game.
            anchor.reset_wedge_state(st)
            elog("game_new_anchor_kept", residual=residual, reason="dirty_vs_prior_empty",
                 streak=st.dirty_new_streak)
            print("[trainer] game_new: board not empty — kept prior empty_anchor, awaiting pull",
                  flush=True)
            return "board not empty?"
        self.request_transition_anchor(frames, "game_new")
        st.awaiting_pull = False
        return None

    def _clear_visit_for_new_board(self, reason: str) -> None:
        """Forget everything the previous game left on the visit (start_game, resume_board),
        bump rev, and give the hand leaving the board 3s before motion may fire."""
        st, ctx = self.st, self.ctx
        monitor = ctx.monitor
        if monitor is not None:
            monitor.reset_peak()
        st.pending = None
        st.visit_frames = []
        if monitor is not None:
            monitor.reset_states()
        # Darts still under review belong to the game you just abandoned. Without this they survived
        # into the new game and were committed to IT on the next Confirm — scoring the new game with
        # the old game's darts. They are DISCARDED rather than committed: a held dart is one the
        # human hasn't accepted yet, and quietly filing the model's own guess as "accepted" ground
        # truth would feed training a label nobody ever agreed to.
        if getattr(st, "revert_open", None):
            # start_game / abandon already recorded the card; a resume path that did not
            from trainer.pipeline.removed import void_revert_leftovers
            void_revert_leftovers(ctx, "superseded")
        if st.held:
            ctx.elog("held_discarded", n=len(st.held), reason=reason)
            if reason == "new_game":
                print("[trainer] new game — discarded %d unreviewed dart(s)" % len(st.held),
                      flush=True)
        st.held = []
        st.pending_out_of_turn = []
        # A resumable snapshot belongs to the game it was taken FROM. Without this, a resume
        # called after this new game started would restore the ABANDONED game's Game object
        # into st.game while st.run_id/mode/player/session_dir stayed THIS game's — corrupting
        # both live gameplay and the stats/training record.
        st.takeout_snapshot = None
        st.confirm_snapshot = None
        st.pull_owed = False
        # Same reasoning for a takeout still deferred behind a dirty crosshair edit (
        # takeout-commit gate 1) when this new game starts — executing it later against a game
        # that has already moved on would double-run _begin_visit() for the WRONG game.
        st.pending_takeout = None
        st.takeout_confirm = None
        st.carried_settle = None
        st.save_first_defers = 0
        # ...and for a resumed visit's un-redone takeout: this game_new re-references and re-anchors
        # from its own frames, so there is nothing left owing (and the visit it was owed to is gone).
        st.resumed_takeout = False
        ctx.touch()
        if monitor is not None:
            monitor.suppress(3.0)               # ignore the hand leaving after a pull / setup

    def _open_phase(self, game, phase_mode, match_mode, cfg, warning, elog_extra) -> None:
        """Opening ritual (bull-off / killer_claim / …); the real match opens on handover."""
        st, ctx = self.st, self.ctx
        st.pending_match = {"mode": match_mode, "player": st.player, "config": dict(cfg)}
        st.paused_for_decider = None
        st.game = game
        st.mode = phase_mode
        st.visit_cap = self.compute_visit_cap()       # opening ROUND/batch is the visit
        st.config = dict(cfg)                 # keep the match config for handover
        st.game_started_ts = time.time()      # the match starts with its opening
        # No stats.new_game for the opening itself — match stats open on handover.
        for p in cfg.get("players") or [st.player]:
            ctx.roster.remember(p)
        extra = dict(elog_extra or {})
        if phase_mode == "bulloff":
            extra.setdefault("starter_mode", (cfg or {}).get("starter_mode"))
        ctx.elog("game_new", mode=phase_mode, player=st.player, warning=warning,
                 pending_mode=match_mode, run_id=st.run_id, **extra)
        # The thrower announced is who the phase put at the oche (bull-off randomises `first`).
        events.publish_game_start(self, phase_mode, cfg, [st.player], pending_mode=match_mode)

    def _open_match(self, game, mode, cfg, warning, elog_extra) -> None:
        """The game itself, with its stats.db row(s)."""
        st, ctx = self.st, self.ctx
        stats, identity, rig_id = ctx.stats, ctx.identity, ctx.rig_id
        st.pending_match = None
        st.paused_for_decider = None
        st.game = game
        st.mode = mode
        st.visit_cap = self.compute_visit_cap()
        cfg = opening.pin_dealt_board(game, cfg)
        st.config = cfg
        st.game_started_ts = time.time()
        if getattr(st.game, "per_player_stats", False):
            from trainer.pipeline.score import seat_tracked_flags
            tracked = seat_tracked_flags(st.game.players, st.config)
            runs = [("%s-p%d" % (st.run_id, i),
                     identity.normalize_player(p) if identity else p.strip().lower(),
                     tracked[i])
                    for i, p in enumerate(st.game.players)]
            local_cfg = with_clock_stamp(st, ctx.local_stats_config(st.config, st.game.players))
            ctx.stats_safe(lambda: stats.start_multi(runs, mode, local_cfg, rig_id, time.time()))
        else:
            from trainer.pipeline.score import row_tracked
            players = cfg.get("players") or [st.player]
            local_cfg = with_clock_stamp(st, ctx.local_stats_config(st.config, players))
            tracked = row_tracked(st.config, len(players))
            ctx.stats_safe(lambda: stats.new_game(run_id=st.run_id, mode=mode, config=local_cfg,
                                                  player=st.player, rig_id=rig_id,
                                                  started_ts=time.time(), tracked=tracked))
        for p in cfg.get("players") or [st.player]:
            ctx.roster.remember(p)
        ctx.elog("game_new", mode=mode, player=st.player, warning=warning, **(elog_extra or {}))
        # leg_starter may be player 1 (random / bull-off / decider), so the opening colour is
        # the thrower's, never the session player's.
        events.publish_game_start(self, mode, cfg, [st.player])

    def _draw_game_start_arms(self) -> None:
        """The field A/Bs drawn at a game boundary."""
        elog = self.ctx.elog
        # Blind sampling-cadence A/B, swapped HERE because a game boundary is the only place the
        # transitional motion sample (diffed against a frame from the old interval) lands on an
        # idle board instead of possibly on a dart. Off unless DT_SAMPLING_AB=1.
        sab = self.ctx.sampling_ab
        if sab is not None:
            applied = sab.on_game_start()
            if applied:
                elog("sampling_ab_arm", **applied)
        # Geometry field A/B: the arbitration arm is drawn at the same boundary, independently (factorial).
        ga = self.geom_arbiter
        if ga is not None:
            ga_applied = ga.on_game_start()
            if ga_applied:
                elog("geom_arb_arm", **ga_applied)

    def abandon_game(self, reason: str = "abandon", run_ids: list | None = None) -> dict:
        """Discard the live game and/or mark active stats rows abandoned.

        Mid-game "New game" confirm and the post-restart Discard button both land here.
        `run_ids` abandons a DB family even when memory is already empty (tablet restart
        after service restart). Live memory clear always runs when st.game is set.

        When the live game is already over (or stats finished), this is a soft
        release — force-finish if needed, clear memory, do NOT publish game_abandon and do
        NOT flip finished rows to abandoned.
        """
        st, ctx = self.st, self.ctx
        stats, elog = ctx.stats, ctx.elog
        # Explicit run_ids (Discard on the post-restart resume card) always hard-abandon
        # THAT family — never soft-release based on whatever happens to be live in memory
        # (is_done from the live game skipped abandon_runs for a different family).
        explicit_ids = list(run_ids or [])
        ids = list(explicit_ids)
        # A live tournament match is PAUSED, not abandoned: the runner lets
        # go of it and its stats row stays active, so Tournaments → Resume match replays it — the
        # state a restart leaves. Void and Delete in the tournament are the ways to end it.
        tr = getattr(ctx, "tournaments", None)
        paused = None
        if (tr is not None and tr.live() is not None
                and reason not in ("tournament_void", "tournament_cancel")):
            paused = tr.pause_live()          # None if the match ended since the check
            if paused is not None:
                elog("tournament_match_paused", reason=reason, match_id=paused.get("match_id"))
        # The abandoned game's committed darts of its open visit go to central NOW (0.11.43). They
        # used to wait in visit_buf for the next game_new's flush — and a restart before it lost them.
        # A held checkout is committed first, so the signed result includes that dart.
        from trainer import sign_run
        with st.scoring_lock:
            sign_run.clear_quiet(st)
            self._seal_ending_card()
            self.flush_visit()
            if not explicit_ids:
                self._settle()
        if not ids and st.run_id:
            base = st.run_id
            if st.game is not None and getattr(st.game, "per_player_stats", False):
                ids = ["%s-p%d" % (base, i) for i in range(len(getattr(st.game, "players", []) or []))]
            else:
                ids = [base]
        live_done = bool(st.finished or (st.game is not None and getattr(st.game, "is_over", False)))
        # Soft release: live game is finished AND the caller did not name a foreign family.
        is_soft = live_done and not explicit_ids
        # Online void / leave of a locally finished replay is not a result-card clear.
        # `_install_game` sets st.finished from the hub journal without finishing the
        # stats row, so the soft path would leave that row `active` and /game/resumable
        # would offer the dead match. Hard-abandon the still-active row instead.
        if is_soft and reason == "online_leave":
            is_soft = False
        if is_soft and st.game is not None and not st.finished:
            # Defense: finish never ran (stats error / edge path) — save before clear.
            try:
                self.record_highscore()
            except Exception as e:
                elog("error", where="abandon_force_finish", err=str(e)[:200])
            st.finished = True              # the "end" trigger below signs it (no second submission)
        # A finished replay (online / tournament) can leave the stats row `active` because
        # record_highscore never ran. Soft-clearing memory must close that row, or
        # /game/resumable offers a match that is already over. Fail closed: if the finish
        # write fails, abandon the still-active ids rather than leave them resumable.
        if is_soft and stats is not None and ids and st.game is not None:
            try:
                active = {g.get("run_id") for g in stats.active_games()}
            except Exception as e:
                elog("error", where="abandon_active_lookup", err=str(e)[:200])
                active = set()
            still = [i for i in ids if i in active]
            if still:
                rid = st.run_id or still[0]
                if not self.close_external_run(rid):
                    try:
                        stats.abandon_runs(still, time.time())
                    except Exception as e:
                        elog("error", where="abandon_close_active", err=str(e)[:200])
        # Sign before the row is flipped and before memory is cleared. A paused tournament
        # that is not over stays the runner's match: it is not an abandon.
        if st.game is not None and not (paused is not None and not live_done):
            sign_run.sign_run(ctx, st, trigger="end")
        elif explicit_ids and st.game is None:
            sign_run.sign_ids(ctx, explicit_ids)
        n_ab = 0
        if is_soft:
            # Soft release of a completed game — no abandon event, no abandon_runs.
            if st.held:
                elog("held_discarded", n=len(st.held), reason=reason)
            elog("game_clear", reason=reason, run_ids=ids, finished=True)
        else:
            # Publish BEFORE clearing identity so consumers still see run_id/mode/player.
            if st.game is not None:
                events.publish_game_abandon(self, reason)
            if st.held:
                elog("held_discarded", n=len(st.held), reason=reason)
            if paused is not None:
                from trainer.game_resume import base_run_id
                ids = [i for i in ids if base_run_id(i) != paused.get("run_id")]
            if ids and stats is not None:
                n_ab = ctx.stats_safe(lambda: stats.abandon_runs(ids, time.time())) or 0
            elog("game_abandon", reason=reason, run_ids=ids, n_abandoned=n_ab)
        if st.held or getattr(st, "revert_open", None):
            from trainer.pipeline.removed import discard_card
            discard_card(ctx, reason)
        st.held = []
        st.pending_out_of_turn = []
        st.game = None
        st.mode = None
        st.finished = False
        st.history = []
        st.takeout_snapshot = None
        st.confirm_snapshot = None
        st.pull_owed = False
        st.pending_takeout = None
        st.takeout_confirm = None
        st.carried_settle = None
        st.pending_match = None
        st.paused_for_decider = None
        st.save_first_defers = 0
        st.resumed_takeout = False
        st.throw_in_visit = 0
        st.starter_reason, st.starter_by = None, None
        st.awaiting_pull = False
        st.run_id = ""
        ctx.touch()
        out = {"ok": True, "abandoned": ([] if is_soft else ids), "n": n_ab}
        if is_soft:
            out["cleared_finished"] = True
        return out

    def resume_from_stats(self, run_id: str | None = None) -> dict:
        """Reinstall a free-play game from stats.db after a service restart (0.9.25).

        Replays committed throws into a fresh game object under the ORIGINAL run_id so
        ranked Elo and the throw history stay continuous. Unconfirmed held darts are
        not in the DB and are not restored.
        """
        self.ensure_cameras("game_resume")      # woken + ready before the reference capture
        from trainer.game_resume import base_run_id, darts_since_pull, find_resumable, replay_game
        st, ctx = self.st, self.ctx
        stats, capture_fn, monitor = ctx.stats, ctx.capture_fn, ctx.monitor
        tr = ctx.tournaments
        if tr is not None and (tr.live() is not None or tr.starting()):
            raise PipelineConflict(409,
                                "a tournament match is in flight — finish or void it first")
        if st.game is not None:
            raise PipelineConflict(409,
                                "a game is already live — finish or abandon it first")
        from trainer import sign_run
        with st.scoring_lock:
            sign_run.clear_quiet(st)
        sign_run.sign_restart(ctx, abandoning=False)
        if stats is None:
            raise PipelineConflict(503, "no stats store on this rig")
        from trainer.tournament.runner import free_play_stats
        cand = find_resumable(free_play_stats(ctx))    # a tournament match resumes in its tournament
        if cand is None:
            raise PipelineConflict(404, "nothing to resume")
        if run_id and base_run_id(run_id) != cand.run_id and run_id not in cand.run_ids:
            raise PipelineConflict(404, "that run is not the active resumable game")
        throws = stats.throws_for_runs(cand.run_ids)
        try:
            game = replay_game(cand.mode, cand.config, throws)
        except Exception as e:
            raise PipelineConflict(409, "could not rebuild game: %s" % e)
        if getattr(game, "is_over", False):
            raise PipelineConflict(409, "that game is already over")
        ended = [p for p in cand.players if ctx.guest_pass_ended_long_ago(p)]
        if ended:     # the grace covers the game that was running, not one left open for days
            raise PipelineConflict(409, "%s: the guest pass ended more than six hours ago" % ", ".join(ended))
        st.game_started_ts = cand.started_ts
        st.play_ids = ctx.play_ids_from_config(cand.config)    # who played, as recorded at its start
        # The arbitration arm, like resume_board draws it: after a restart the arbiter's arm is
        # None, and without a draw every remaining dart is served "arm a, off" — a
        # clock-doubles game drawn as arm b ran its last 141 darts
        # with geometry off because only game_new and resume_board ever drew.
        ga = self.geom_arbiter
        if ga is not None and (ga.arm is None or cand.run_id != st.run_id):
            ga_applied = ga.on_game_start()
            if ga_applied:
                ctx.elog("geom_arb_arm", **ga_applied)
        # Board reinstall — same shape as tournament resume_board, different anchor reason.
        frames = capture_fn()
        # Open the round FIRST: if the reference cannot be written, round_idx must not move on
        # while round_dir stays on the previous round (see throw_store.open_round).
        st.round_dir = throw_store.new_round(st.session_dir, st.round_idx + 1, frames)
        st.round_idx += 1
        from trainer.photo_pref import mark_if_off
        mark_if_off(st, ctx)
        # throw_in_visit: prefer the replayed sub-game's dart_in_visit when mid-visit.
        # TeamGame has 4 seats / 2 side games — never index games[cur] raw (seats 2–3 IndexError).
        tiv = 0
        games = getattr(game, "games", None)
        cur = getattr(game, "cur", None)
        if isinstance(games, (list, tuple)) and games and isinstance(cur, int):
            sub = games[cur % len(games)]
            tiv = int(getattr(sub, "dart_in_visit", 0) or 0)
        else:
            tiv = int(getattr(game, "dart_in_visit", 0) or 0)
        # A confirmed visit that was not pulled yet: the game counts it as done, the board still
        # waits for the pull.
        waiting = darts_since_pull(throws)
        if waiting is not None:
            tiv = waiting
        st.throw_in_visit = tiv
        st.ref_frames = frames
        round_ref.on_open(st, frames, "resume", verified=False, judge=st.empty_anchor, elog=ctx.elog,
                          tiv=tiv)
        anchor.request_seat_anchor(st, frames, "service_resume", elog=ctx.elog)
        if monitor is not None:
            monitor.reset_peak()
        st.pending = None
        st.visit_frames = []
        st.visit_buf = []
        if monitor is not None:
            monitor.reset_states()
        st.held = []
        st.pending_out_of_turn = []
        st.takeout_snapshot = None
        st.confirm_snapshot = None
        st.pull_owed = False
        st.pending_takeout = None
        st.takeout_confirm = None
        st.carried_settle = None
        st.pending_match = None
        st.paused_for_decider = None
        st.save_first_defers = 0
        st.resumed_takeout = False
        st.finished = False
        st.history = []
        st.starter_reason, st.starter_by = None, None
        st.awaiting_pull = False
        st.game = game
        st.mode = cand.mode
        st.config = shared_config(cand.config)
        st.run_id = cand.run_id
        # A new process has no stamp in memory. The sample taken at the start is on the
        # games row; a row from before that key existed reads as not synced.
        _stamp_clock(st, cand.run_id, fresh=False, stored=stored_clock_start(cand.config))
        st.player = cand.player
        st.visit_cap = self.compute_visit_cap()
        st.throws_in_session = int(cand.throws_n)
        ctx.touch()
        if monitor is not None:
            monitor.suppress(3.0)
        ctx.elog("service_resume", run_id=cand.run_id, mode=cand.mode,
                 throws_n=cand.throws_n, label=cand.label)
        events.publish_game_start(self, cand.mode, st.config, cand.players, resumed=True)
        return {"warning": None, "resumed": True, "label": cand.label, **self.game_view()}

    def open_external_run(self, run_id: str, mode: str, config: dict | None,
                          player: str | None) -> bool:
        """Give a match installed by replay (resume_board) its stats.db `games` row.

        an online match never had one — resume_board mints no run — so
        the result screen's GET /stats/run/<run_id> was a 404 "run not found" after every
        online match, while the board's own darts sat in stats.db under that run id with
        nothing pointing at them. Idempotent: a board that re-installs the same match (a
        reboot, a re-seat, a re-join) keeps its row and its started_ts — never a second
        row, never an `active` reset of a finished one. Returns True iff it wrote a row."""
        stats = self.ctx.stats
        # Whose games stay here was fixed when the match first came to this board; the caller's config
        # does not know it. Again here: a match can be put on the board without resume_board.
        st = self.ctx.st
        from trainer.send_consent import stamp_again
        config = stamp_again(self.ctx, run_id, config) if run_id else config
        if run_id and st.run_id == run_id and config:
            st.config = shared_config(config)
        if stats is None or not run_id:
            return False
        try:
            # include_untracked: a warm-up row is tracked=0; a re-install must still see it.
            if any(g.get("run_id") == run_id for g in stats.games(include_untracked=True)):
                return False
        except Exception:
            return False
        cfg = dict(config or {})
        warmup = cfg.get("warmup") is True
        if warmup:
            n = len(cfg.get("players") or [])
            if n:
                cfg["stats_off"] = [True] * n
        try:
            from trainer.pipeline.score import row_tracked
            players = cfg.get("players") or []
            tracked = (not warmup) and row_tracked(cfg, len(players) if players else None)
            stats.new_game(run_id=run_id, mode=mode, config=cfg,
                           player=player or st.player, rig_id=self.ctx.rig_id,
                           started_ts=time.time(), tracked=tracked)
        except Exception as e:                       # stats must never cost the match
            self.ctx.elog("error", where="stats_open_external", err=str(e)[:200])
            return False
        return True

    def close_external_run(self, run_id: str, summary_extra: dict | None = None) -> bool:
        """Mark a replayed match's run FINISHED with the final state as its summary.

        The loser's board never commits the deciding dart, so record_highscore (which is
        what finishes a local match's row) never runs there; the winner's does run it, and
        this then only adds `summary_extra`. Deliberately posts NOTHING to any board:
        a local match501 posts no board row at match end either (only the per-leg
        x01_finish, which the winner's own commit already did — auto-memory "Game changes
        touch HIGHSCORES"). A void / leave of a locally finished replay still needs the
        row closed or abandoned: the replay install sets st.finished without recording,
        so abandon_game's soft path would otherwise leave the row `active`."""
        stats = self.ctx.stats
        g = self.ctx.st.game
        if stats is None or not run_id or g is None:
            return False
        summary = dict(g.state() or {}) if hasattr(g, "state") else {}
        summary.update(summary_extra or {})
        metric = getattr(g, "metric", 0) or 0
        kind = getattr(g, "metric_kind", None) or "higher_better"
        try:
            stats.finish_game(run_id=run_id, ended_ts=time.time(), metric=metric,
                              metric_kind=kind, summary=summary)
        except Exception as e:
            self.ctx.elog("error", where="stats_close_external", err=str(e)[:200])
            return False
        return True

    RESTORE_MAX_DARTS = 3              # one visit: a restart loses at most the darts held at it

    def restore_hub_darts(self, run_id: str, stream: list) -> int:
        """Write this board's darts that the HUB has and stats.db lost into stats.db (0.11.43).

        Held darts are memory-only: the hub has each from the moment it is held, stats.db only at
        commit, so a restart between the two loses them here (a held MISS, then D7, then MISS). The
        online bridge calls this on install with `stream` = this seat's rows from the hub journal
        (trainer.tournament.replay.journal_streams: score, ring, sector, visit, dart, pre-apply
        context). Fail closed — restore nothing and log why — unless the run's live rows are
        exactly the stream's first scores and the missing tail is one visit of at most three
        darts. Idempotent: a second call finds nothing missing. Returns the rows written.

        A restored row is LOCAL only: source "restored", no proposal (never a model row in any
        acceptance), backfilled, context dart_origin "restored". No outbox job, no frames — never
        uploaded as a throw, never trained on."""
        st, ctx = self.st, self.ctx
        stats = ctx.stats
        if stats is None or not run_id or not stream:
            return 0
        if st.held:
            ctx.elog("restore_hub_darts_skipped", run_id=run_id, why="darts_held")
            return 0
        try:
            local = stats.throws_for_runs([run_id])
        except Exception as e:  # noqa: BLE001 — stats must never cost the match
            ctx.elog("error", where="restore_hub_darts", err=str(e)[:200])
            return 0
        n_local, n_hub = len(local), len(stream)
        if n_hub <= n_local:
            return 0

        def _why():
            if [str(t.get("score")) for t in local] != [str(r.get("score")) for r in stream[:n_local]]:
                return "local_differs"
            tail = stream[n_local:]
            if len(tail) > self.RESTORE_MAX_DARTS:
                return "too_many"
            if len({r.get("round_idx") for r in tail}) != 1:
                return "more_than_one_visit"
            return None
        why = _why()
        if why:
            ctx.elog("restore_hub_darts_skipped", run_id=run_id, why=why, local=n_local, hub=n_hub)
            return 0
        n = 0
        for r in stream[n_local:]:
            c = dict(r.get("context") or {})
            c.pop("remote", None)
            c.update({"dart_origin": "restored", "restored": True})
            try:
                ts = float(r.get("captured_ts"))
            except (TypeError, ValueError):
                ts = time.time()
            try:
                stats.add_throw(run_id=run_id, round_idx=st.round_idx,
                                dart_in_visit=int(r.get("dart_in_visit") or 1), captured_ts=ts,
                                score=str(r.get("score")), sector=r.get("sector"),
                                ring=str(r.get("ring") or "miss"), x_mm=r.get("x_mm"),
                                y_mm=r.get("y_mm"), proposed_mm=None, source="restored",
                                corrected=False, late_add=False, context=c, backfilled=True,
                                bounce=bool(r.get("bounce")))
            except Exception as e:  # noqa: BLE001
                ctx.elog("error", where="restore_hub_darts", err=str(e)[:200])
                break
            n += 1
        ctx.elog("restore_hub_darts", run_id=run_id, n=n, local=n_local, hub=n_hub,
                 scores=[str(r.get("score")) for r in stream[n_local:n_local + n]])
        return n

    def announce_game_start(self, mode: str, config: dict | None, players: list, **extra) -> None:
        """Publish `game_start` for a game a plugin installed itself (the online bull-off's
        handover to the 501): the LED sidecar zones the strip, the caller speaks."""
        events.publish_game_start(self, mode, config, list(players or []), **extra)

    def resume_board(self, game, run_id: str, mode: str = "match501",
                     player: str | None = None, config: dict | None = None, *,
                     fresh: bool = False, remote: bool | None = None,
                     announce: bool = True) -> None:
        """Board-side reinstall of a REPLAYED game after restart (tournament resume).

        Unlike start_game this does NOT build/reset a game or mint a new run_id — the runner
        already rebuilt the MultiPlayer via journal replay. Captures frames, opens a storage
        round, and writes a tournament_resume anchor so the next Pull re-syncs emptiness.
        """
        self.ensure_cameras("online_seat")      # the wake overlaps the hub's start countdown
        st, ctx = self.st, self.ctx
        # Leaving a different local game: sign it before this install replaces it.
        # Re-seating the same run does not end it.
        from trainer import sign_run
        from trainer.ocd_verify import RulesError, base_run
        leaving = False
        if st.game is not None and st.run_id and st.run_id != run_id:
            try:
                leaving = base_run(st.run_id) != base_run(run_id)
            except RulesError:
                leaving = True
        if leaving:
            with st.scoring_lock:
                sign_run.clear_quiet(st)
                self._seal_ending_card()
                self.flush_visit()
                if getattr(st.game, "is_over", False) and not st.finished:
                    try:
                        self.record_highscore()
                    except Exception as e:
                        ctx.elog("error", where="resume_force_finish", err=type(e).__name__)
                    st.finished = True      # the "end" trigger below signs it (no second submission)
            sign_run.sign_run(ctx, st, trigger="end")
        else:
            sign_run.clear_quiet(st)
        # This start path never drew an arbitration arm, so a match after a restart ran with geometry
        # off ("arm a, off": all 289 darts of two online matches) and one without a
        # restart inherited the last local game's arm. A re-seat of the same run keeps its arm.
        ga = self.geom_arbiter
        if ga is not None and (ga.arm is None or run_id != st.run_id):
            ga_applied = ga.on_game_start()
            if ga_applied:
                ctx.elog("geom_arb_arm", **ga_applied)
        frames = ctx.capture_fn()
        # Open the round FIRST: if the reference cannot be written, round_idx must not move on
        # while round_dir stays on the previous round (see throw_store.open_round).
        st.round_dir = throw_store.new_round(st.session_dir, st.round_idx + 1, frames)
        st.round_idx += 1
        from trainer.photo_pref import mark_if_off
        mark_if_off(st, ctx)
        st.throw_in_visit = 0
        st.ref_frames = frames
        round_ref.on_open(st, frames, "resume", verified=False, judge=st.empty_anchor, elog=ctx.elog)
        anchor.request_seat_anchor(st, frames, "tournament_resume", elog=ctx.elog)
        self._clear_visit_for_new_board("tournament_resume")
        if config is not None:
            # Before the match replaces the one on the board: a match put back again keeps its marks.
            from trainer.send_consent import stamp_again
            config = stamp_again(ctx, run_id, shared_config(config))
        st.game = game
        st.mode = mode
        st.run_id = run_id
        # Before the early return below: a finished match that announces nothing still
        # started, and signing reads the stamp off the session, not off the event.
        _stamp_clock(st, run_id, fresh=fresh)
        st.history = []
        st.finished = False
        st.game_started_ts = None    # no start on record here: no grace, never a stale one
        st.play_ids = None           # ...and no ids recorded: uploads read who the players are now
        # The visit this game opens is ITS size. start_game and the bull-off handover freeze
        # it; this path did not, so a 501 resumed after an online bull-off (cap 1) closed its
        # first visit on one dart on both boards.
        st.visit_cap = self.compute_visit_cap()
        if player is not None:
            st.player = player
        elif getattr(game, "players", None):
            st.player = game.players[0]
        if config is not None:
            st.config = config
        ctx.elog("tournament_resume", mode=mode, run_id=run_id)
        # An online match, its bull-off and a tournament resume all enter play HERE, and this
        # path announced nothing: the LED strip stayed in whole-ring idle until the board's
        # first dart, then snapped to zones UNDER the empty picture taken a moment earlier
        # (a lit corner in camera 0, a disputed bull-off pull), and the
        # caller said nothing. Announce it like every other start — the strip is zoned before
        # dart 1 — and photograph the empty board again once the lights have settled, the way
        # start_game does (anchor.request_transition_anchor, "game_start_lighting").
        # `fresh`: nothing thrown yet, so the caller says "game on"; a re-install of a match
        # under way (a restart, a re-join, a tournament resume) is `resumed` and stays quiet.
        # `remote` comes from the caller (the online bridge): this runs BEFORE the bridge has
        # bound the match, so the port cannot answer it yet. A game that
        # is already over (joining a finished match to show its result) starts nothing.
        if not announce or getattr(game, "is_over", False):
            return
        extra = {"resumed": not fresh}
        if remote is not None:
            extra["remote"] = bool(remote)
        events.publish_game_start(self, mode, st.config, list(getattr(game, "players", None) or []),
                                  **extra)
        # The visit is empty here (it was cleared above): any darts this board still has
        # standing on the hub are counted later (_sync_visit_counter), and seat_anchor_ready
        # then holds the recapture back until they are pulled.
        st.seat_anchor_pending = {
            "who": "tournament_resume", "requested_at": time.time(),
            "reason": "game_start_lighting", "policy": "recapture_quiet",
            "provisional": st.empty_anchor,
        }
        ctx.elog("anchor_recapture_scheduled", who="tournament_resume",
                 reason="game_start_lighting", policy="recapture_quiet")
