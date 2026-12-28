"""Per-session mutable state (SessionState) + the post-apply outcome fact extractor.
ALL mutation in the trainer flows through SessionState — pipeline/route modules hold
only read-only wiring (see trainer/context.py)."""
import dataclasses
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, NotRequired, Optional, TypedDict

if TYPE_CHECKING:                  # annotation-only: session must stay importable by everything
    from trainer.games.base import Game
    from trainer.throw_source import ThrowSource


# The shapes of SessionState's structured dict fields. Annotation-only (the writers still
# build plain dicts): one checked place for keys that a writer in one module and a reader in
# another must agree on.

class PendingTakeout(TypedDict):
    """A TAKEOUT verdict held behind a dirty crosshair edit (SessionState.pending_takeout)."""
    ev: dict                 # the verdict's frames — popped from the monitor, so only here now
    reason: str
    numbers: dict            # the gate's numbers, splatted into the takeout's log rows
    landed_at: NotRequired[float | None]   # the pull's own settle: the emit whose throw cooldown the
    # pull hands back when it executes (DT_PULL_RELEASES_COOLDOWN); None = nothing to hand back


class TakeoutConfirm(PendingTakeout, total=False):
    """A TAKEOUT verdict waiting for its confirming look (SessionState.takeout_confirm)."""
    t: float                 # time.time() of the verdict
    last_try: float          # last re-photograph (rate limit)
    quiet_since: float | None   # motion-quiet since (takeout_confirm_tick)
    quiet_frames: dict          # the last quiet re-read that still needed the wait: the board after
    # the pull, before anything thrown into the wait (decide._dart_into_confirm_wait)
    dart_seen: bool             # a re-read showed a dart over quiet_frames (logged once)


class TakeoutRecheck(TypedDict):
    """The post-takeout reference recheck armed by do_takeout (SessionState.takeout_recheck).
    `t` and `residual` are written by every arming site; only the v14 re-arm adds `rearmed`."""
    t: float                 # time.time() it becomes due (re-arms push it forward)
    residual: int | None     # the takeout's empty_change at the verdict
    rearmed: NotRequired[bool]   # the one v14 re-arm has been spent


class BoardNotice(TypedDict):
    """A once-per-event message for the tablet (SessionState.board_notice)."""
    id: int                  # milliseconds since the epoch — ALSO the TTL clock game_view reads
    kind: str                # "board_relearned" | "anchor_suspect" (the warning before the heal)
    residual: int
    text: str


class OutOfTurnLast(TypedDict):
    """What happened to the last out-of-turn dart (SessionState.out_of_turn_last)."""
    outcome: str             # parked|overflow|no_tip|played|discarded|leg_over
    n: int
    at: float


@dataclasses.dataclass
class SessionState:
    """All per-session server state in one typed place (was an untyped 17-key dict).

    A *visit* = 3 darts then a pull; the *game* runs across visits. Fields without obvious meaning:
    `pending` = /detect frames awaiting a /throw commit; `ref_frames` = the visit's empty-board
    reference for the model diff; `visit_buf` = this visit's throws pushed as a SET on visit-end;
    `pending_source`/`pending_version` = a downloaded OTA model awaiting an idle hot-swap.
    """
    session_dir: Path
    throw_source: "ThrowSource"          # swapped on OTA hot-swap
    model_version: str
    player: str
    calibration_id: str | None = None    # current (recomputed on cal write + startup); stamped per-throw
    game: "Game | None" = None           # the active Game (None when idle)
    mode: Optional[str] = None
    config: dict = dataclasses.field(default_factory=dict)
    round_idx: int = 0
    round_dir: Optional[Path] = None
    throw_in_visit: int = 0
    visit_cap: int = 3                   # darts THIS visit holds, frozen when it opens.
    # 3 for every scoring game; a bull-off ROUND is 2 and the visit is
    # the round. Shipping the constant 3 let a 2-dart round straddle the pull, which is how
    # the deciding bull-off dart landed mid-batch and two of its darts scored into the 501.
    # Read via Pipeline.frozen_visit_cap(); frozen from
    # Pipeline.compute_visit_cap() by begin_visit / start_game / the bull-off handover.
    throws_in_session: int = 0
    history: list = dataclasses.field(default_factory=list)   # per-visit undo stack: {snap, tiv, td}
    empty_anchor: dict | None = None    # the ONLY judge for cleared/pull; write ACL:
                                        # game_new / manual Pull / confirmed-empty refresh /
                                        # offset_heal
    board_judge: Any = None             # trainer.board_judge.BoardJudge (DT_BOARD_JUDGE); fed by every anchor write
    pending_out_of_turn: list = dataclasses.field(default_factory=list)
    # Darts that landed on THIS board while the hub said it was not our throw —
    # in practice the opponent's dart-3 -> pull window, which belongs to them to correct in
    # (match-page parity), so we may not score into it. Before 0.9.97 such
    # a dart was simply dropped: `decide_once_body` returned event=False and nothing recorded
    # it. That loses the dart AND corrupts what follows, because the dart is physically in the
    # board and every later proposal diffs against a reference that does not contain it.
    # Entries are {frames, contact_mm, source, confidence, flight, bounce, ts} and are flushed
    # through the normal hold path, in throw order, the moment the turn comes back. Never
    # written while offline (gated on match_port.live()), and cleared with the visit.
    out_of_turn_last: OutOfTurnLast | None = None
    # What happened to the LAST dart that landed out of turn, so the tablet can say it
    # (MINOR 32: "refused correctly but says nothing"). Shape: OutOfTurnLast.
    # Display-only; None until the first out-of-turn dart of the process.
    disputed: bool = False              # a suppressed takeout is waiting on the Pull prompt
    dispute_reads: int = 0              # consecutive DISPUTED verdicts (settle + timeout probe) on
                                        # the LIVE dispute; reset whenever the dispute resolves or
                                        # the anchor is rewritten. Feeds anchor_suspect.
    dispute_unanswered: bool = False    # the dispute-timeout probe fired and no settle has answered
                                        # the dispute since: the tablet offers its way out in plain
                                        # words. Read only while `disputed`.
    anchor_suspect: bool = False        # the dispute looks WEDGED (anchor stale — e.g. a camera
                                        # nudged below the drift gate): _ANCHOR_STALE_READS answers
                                        # of DISPUTED in a row, board never near-empty. ALSO set by
                                        # the accepted-dirty streak detector. Advisory —
                                        # rides every poll tick so the UI can escalate its prompt to
                                        # the 🖐 Pulled — re-sync action. Cleared with dispute_reads.
    dirty_takeout_residuals: list = dataclasses.field(default_factory=list)
    # last ACCEPTED takeouts' empty_change when residual stayed ≥ _EMPTY_THRESH (execution-time).
    # Feeds offset-heal; cleared on a clean takeout or successful offset_heal.
    # The last time the board re-learned its empty picture by itself (offset_heal): /status carries it for
    # NOTICE_TTL_S so the tablet can tell the player once ("auto-correct and/or inform").
    board_notice: BoardNotice | None = None
    offset_heal_pending: bool = False   # streak detected — quiet post-takeout recheck may rewrite
                                        # empty_anchor via who=offset_heal (never verdict frames).
    seat_anchor_pending: dict | None = None
    # Seat-time empty_anchor (tournament_resume / service_resume) waiting for lighting-stable
    # + motion-quiet. Same shape as offset_heal_pending: set on the HTTP join/resume, committed
    # later by maybe_commit_seat_anchor on a decide_once tick. Never sleep on the request.
    # See
    dirty_new_streak: int = 0           # consecutive game_new starts that ran dirty vs the prior
    # empty_anchor with the judge never once CONFIRMING in between (no cleared takeout, no
    # verified-empty residual clear, no anchor write). 1 = keep the anchor and wait for the pull
    # (standing checkout darts). 2 = the standing-darts theory failed across a whole
    # game — the judge itself is suspect (bumped camera / lighting shift), so game_new regains
    # its anchor-rewrite authority and self-heals. Reset by any anchor write and by any settle
    # where the board demonstrably matched the anchor (empty_change < _EMPTY_THRESH).
    celebrate_until: float = 0.0        # time.time() until which auto-bounce is refused: the
    # whole-strip rainbow on leg_complete / game_over is 5s, then the strip snaps back to the
    # zoned player colour. That revert is a 1000+ peak on an empty board
    # (start-of-leg phantom bounce). Set in _pub; compared with time.time().
    nonmotion_hold_at: float = 0.0      # time.time() of the last hold the motion path did NOT
    # make (the out-of-turn flush). Its dart_landed flash has no FSM cooldown in front of it, so
    # for _RELEASE_LIGHT_GUARD_S a settle under the rig's light floor is light, not a dart
    # (decide._release_light_change).
    nonmotion_hold_via: str = ""        # which door made it ("out_of_turn"), for the decision log
    pull_light_until: float = 0.0       # time.time() where the throw cooldown a pull handed back
    # would have ended (DT_PULL_RELEASES_COOLDOWN). A settle whose motion started before it, under
    # the rig's light floor, is the pull verdict's light or the turn flip, not a dart
    # (decide._release_light_change via=pull_release). 0.0 = no pull handed one back.
    verdict_flash_at: float = 0.0       # time.time() of the last VERDICT event published on the
    # bus (dart_landed / throw) — the instant an LED consumer starts its verdict flash, which since
    # 0.9.22 is full-bright WHITE for ~1.5s (the LED controller's verdict flash). The board is lit
    # differently for that window, so any frame captured inside it is unusable as an empty_anchor:
    # writing one back is the phase-colour poisoning (~575px constant offset) with a new
    # costume. Read by pipeline.anchor.flash_lit / write_anchor's guard; wall clock, not monotonic,
    # because it is compared against capture timestamps taken with time.time().
    disputed_at: float = 0.0            # time.monotonic() when `disputed` was last RAISED — the
    # deadline for the decide loop's bounded escape (params._DISPUTE_MAX_S). Monotonic, not wall clock:
    # an NTP step must not be able to expire or postpone a dispute. Stamped at the one site that
    # sets `disputed` True; never cleared, because every read is guarded by `disputed` itself.
    origin: str = "restart"             # how THIS session was minted: "restart" (fresh process —
    # boot, deb upgrade's try-restart, crash) or "bounce" (in-process ctx.bounce_session at a
    # fieldab arm boundary). Uploaded per throw and aggregated onto the session's field A/B block.
    # It is a confound that stayed hidden: arm assignment was ~perfectly correlated with
    # origin (candidate 5-of-6 restart-born, incumbent 3-of-4 bounce-born) because deb upgrades
    # restart the service and restarts end sessions, and NOTHING in the data said so — it took
    # matching session-id epochs against /var/log/dpkg.log to find. A restart reloads
    # camera handles, anchor and caches that a bounce keeps, so if the two differ at all, any A/B
    # whose arms split along this line is measuring the swap path instead of the model.
    takeout_snapshot: dict | None = None # resume-visit
    # The same snapshot, taken by ✓ Confirm BEFORE it commits the held darts and promoted to
    # takeout_snapshot at the pull: a revert after Confirm -> pull then
    # brings the confirmed darts back. Its own field so ↩ Revert pull never shows before
    # the pull.
    confirm_snapshot: dict | None = None
    # Which record indexes (the tNN of a capture id, = dart_index) this round has used. Normally
    # the same as throw_in_visit; after ↩ Revert pull + an edit they are not — a restored dart keeps
    # the id central already has, and a new dart may not take one.
    record_round: str = ""
    record_used: set = dataclasses.field(default_factory=set)
    record_last: int = 0
    # A reverted visit was confirmed on a board that does not read empty: nothing told the
    # game (or the hub) that the darts are out. The tablet offers 🖐 Pulled; any pull clears it.
    pull_owed: bool = False
    resumed_takeout: bool = False       # the visit standing in state was restored by /visit/resume
    # from an EXECUTED takeout, so the board half of that takeout (baseline re-point + confirmed-
    # empty anchor refresh) has been rolled back and not yet re-done. The commit that ends this
    # visit re-measures the board and finishes the job; every path that begins a visit
    # (Pipeline.begin_visit) discharges it. See routes/review.py's _end_resumed_visit.
    finished: bool = False
    ref_frames: Optional[dict] = None
    drift: Optional[dict] = None         # last /calibrate/drift result (surfaced in /status)
    pending: Optional[dict] = None
    visit_buf: list = dataclasses.field(default_factory=list)
    visit_frames: list = dataclasses.field(default_factory=list)
    # capture_id -> {"meta", "td"}: card throws a ↩ Revert pull brought back that central already
    # holds and nothing has re-committed, removed or undone yet (0.11.43). A Clear / new game voids
    # them ("cleared"); the next pull voids what is left ("superseded" — an unpaired revert
    # re-commits under fresh ids, so the originals would be duplicates).
    revert_open: dict = dataclasses.field(default_factory=dict)
    # The round whose pictures were last queued, until a new round, an undo or a revert reopens play in
    # it: turning dart photos off then concerns the next round, not the visit that has just left.
    sent_round: str | None = None
    # (session folder name, first round) of the game in play, stamped by Pipeline.start_game: on a
    # board with no central the frames of the rounds before it may be pruned (trainer.stage_retention).
    # None = unknown (a game resumed after a restart): nothing of this session is pruned.
    stage_game_start: tuple | None = None
    last_flushed: dict = dataclasses.field(default_factory=dict)   # td (str) -> meta of the most
    # recently FLUSHED visit's throws (see pipeline.bulloff.flush_visit). visit_buf only holds an UN-flushed
    # visit's throws; once it flushes (game-over on that exact throw, inline inside _commit — a
    # takeout never races an open correction: /poll defers it behind pending_takeout below until
    # the correction lands, so `history` is never cleared out from under one), a later /correct on
    # that same throw has nowhere else to find the original central payload (proposed_mm, context,
    # run_id, ...) to rebuild an UPDATE job from.
    pending_takeout: PendingTakeout | None = None   # from the /poll tick that
    # DECIDED this was a takeout, held here while a dirty crosshair edit gets its save_first shot
    # at /correct (routes/detect.py). monitor.poll_event() is a one-shot consume, so once popped
    # these frames are gone for good if not stashed — a deferred takeout has nowhere else to get
    # them from once the moment has passed. Cleared the moment the takeout finally executes.
    save_first_defers: int = 0   # consecutive polls this pending_takeout has been deferred for a
    # still-dirty client; capped (params._MAX_SAVE_FIRST_DEFERS) so a client that never
    # clears dirty cannot wedge detection forever. Always 0 while pending_takeout is None.
    takeout_confirm: TakeoutConfirm | None = None   # a TAKEOUT
    # verdict whose residual was NOT confirmed-empty (>= _EMPTY_THRESH), waiting for one confirming
    # look before re-anchoring, after a pull re-baselined on the player's arm. Resolved by the next real
    # settle (supersedes it) or a motion-quiet re-photograph (pipeline.takeout.takeout_confirm_tick).
    carried_settle: Any = None          # a settle that completed a confirm wait (a dart thrown into
    # it, decide._dart_into_confirm_wait): the pull ran on that tick, this settle is read on the
    # next one as dart 1 of the new visit. A decide._Tick; cleared wherever takeout_confirm is.
    takeout_recheck: TakeoutRecheck | None = None
    # Armed by every executed takeout: ~0.7s later, on a motion- AND LED-quiet tick, the decide
    # loop re-reads the board against the reference the takeout just captured. Drift
    # there is the poisoned-reference signature; a small drift is adopted as the turn's new
    # lighting (v14); a quiet board after a dirty streak heals the offset anchor. Observe /
    # adopt / heal only — never scores. Given up after 8s without a quiet window.
    round_ref: dict | None = None
    # trainer/pipeline/round_ref.py: the round's stored reference — {"round_dir", "opener", "state":
    # clean | pending | retaken | dirty, ...}. A pending one is taken again once the board reads empty;
    # a dirty one stamps dart 1's context `ref_dirty=<opener>` (training leaves that dart out).
    idle_ref: dict | None = None
    # trainer/pipeline/idle_ref.py: quiet 0-dart idle baseline tracker — {"ref", "ref_at",
    # "quiet_since"}. Rolls the empty-board reference forward during long idle waits (cold-wake
    # thermal warm-up, slow daylight drift) so dart 1 never diffs against a stale cold baseline.
    detection_pause: dict | None = None
    # trainer/pipeline/pause.py: the player paused detection (straightening the number ring, wiping
    # the board) — {"since", "run_id", "state": paused | checking, "ask", "cleared", ...}. While set,
    # decide makes no verdict and writes no anchor. None = detection runs.
    pause_ref: dict | None = None
    # {"frames", "key"}: the board as Resume read it with darts of the visit standing — the next dart
    # is detected against it (anchor.prev_frames while `key`, the darts down, still matches), and that
    # dart's context says `after_pause` (its stored picture-before predates the pause: out of training).
    recheck_dart: dict | None = None
    # {"drift", "t"}: the after-pull check saw a dart-sized change on a quiet board with no dart
    # of the visit recorded (trainer/multi_dart.py). The next detection is compared with it: about
    # the same = that dart, detected late; clearly more = two darts in one detection. Cleared by
    # the detection that consumed it, a forced detection, a dart added by hand, the pull, a new game.
    pull_window_shadow: dict | None = None
    # {"drift", "t", "field", "score"}: the after-pull shadow scored a quiet dart and is waiting
    # for the next detection (or the pull) so the pair can be logged. Never a held dart.
    pull_window_second: dict | None = None
    # {"base", "noted"}, then {"frames", "scored"}: that detection held two darts, and the next quiet
    # tick reads the other one against the check's picture. Dropped at the pull. Never a held dart.
    dart_sizes: Any = None
    # multi_dart.SizeTrack: the rig's own median dart, for the dart-sized floor and poll_throw's
    # size_ratio. Built on first use; lives as long as the process.
    occlusion_at: float | None = None
    # time.time() an obstruction was discarded (decide._on_occlusion) whose
    # leaving has not been read yet: the next settle within _OCCLUSION_LEAVE_S is the obstruction
    # LEAVING — its motion is the arm, not an impact, so it records no bounce-out. Consumed by that
    # settle; cleared by a pull, Clear visit or a new visit; ignored once older than the window.
    light_jump: dict | None = None
    # trainer/pipeline/light_ref.py: an empty-board light change the judge still reads empty —
    # {"t", "inc", "ref", ...}. The dark (or bright) picture is adopted once the board is still.
    # Cleared with occlusion_at on a visit or a new game, and where idle_ref is reset.
    last_takeout_ts: float | None = None
    # time.time() of the last executed takeout, stamped AFTER its batch flush. Starts v11's
    # bounce lockout (_BOUNCE_TAKEOUT_LOCKOUT_S): the pull-hand's tail reads like an impact.
    pull_started_ts: float | None = None
    # time.time() a takeout STARTED, stamped BEFORE its batch flush — the v14 turn-flip gate's
    # clock (pub_turn defers `turn` inside the post-pull suppress window). Deliberately a second
    # clock: stamping last_takeout_ts this early would shorten v11's lockout by the flush time.
    turn_pub_due: tuple | None = None
    # (due time.time(), player, run_id): a `turn` publication pub_turn deferred past the pull
    # window; the decide loop delivers it once due. Bound to
    # run_id so a stash from the winning pull can never repaint the next game.
    drift_monitor: Any = None
    # trainer.drift_monitor cross-camera agreement monitor (on by default, DT_DRIFT_MONITOR=0 off), built by the
    # Pipeline; None when off.
    pending_match: dict | None = None   # match config a running bull-off will hand over to
    # ({mode, player, config}); None when no bull-off is in flight. The match's run_id is minted
    # up front on start_game and kept on st.run_id for the whole phase (throws use <run_id>-bull).
    # Decider re-bull: kind="decider" plus paused_game (the live MultiPlayer) so
    # handover restores legs instead of rebuilding a fresh match at [0,0].
    awaiting_pull: bool = False         # the game changed under standing darts — the board is
    # NOT ready to throw even though throw_in_visit is 0. Set when a bull-off hands over to the
    # match (and when a decider bull-off starts mid-match): the deciding darts are still in the
    # board, but the new game legitimately opens its visit at dart 1, so every count says "ready"
    # and the UI invited the next throw over a full board. Cleared by
    # _begin_visit — i.e. by the pull, the only thing that actually empties it.
    starter_reason: str | None = None   # how the match's first thrower was decided —
    # "thrown" is the only value a bull-off can produce since the round cap was removed.
    # Surfaced in /status because the bull-off panel disappears the instant
    # the match opens, so nothing on screen otherwise said how the first throw was won.
    starter_by: str | None = None       # the player that reason names
    # The online bull-off's reveal (hub `bull_result`): both darts of the deciding
    # round as score labels per seat, so the board can say "ann 25 · bob BULL" next to who
    # won the bull. None for a local bull-off (one board: both darts were seen as thrown).
    bull_result: dict | None = None
    paused_for_decider: "Game | None" = None   # live MultiPlayer stashed while a decider bull-off runs
    pending_source: "ThrowSource | None" = None
    pending_version: Optional[str] = None
    held: list = dataclasses.field(default_factory=list)   # batch-review: darts detected this visit,
    # awaiting review+commit. each: {frames|None, proposed, confirmed, source}. committed as a SET on
    # /visit/commit (preserves the per-dart incremental-diff order); empty in per-dart mode.
    # when the running game started: a guest whose pass ends mid-game stays
    # themselves until it ends. None = no game started on this process yet (fails closed: no grace).
    game_started_ts: float | None = None
    # Who each player of the running game WAS when it started (TrainerContext.record_play_ids):
    # {normalised name: {"npub", "name", "name_ts", "grant_id"}}; None = not recorded (no game).
    # Uploads read it, never a name -> npub lookup at send time (proof is fixed
    # at play time).
    play_ids: dict | None = None
    run_id: str = ""             # unique per game RUN. Correcting the last dart after game-over
                                 # rewinds the game and re-finishes it, which posted a SECOND
                                 # highscore (3 rows 25ms apart on the live board). The correction
                                 # legitimately CHANGES the final score, so the answer is not "post
                                 # once" but "update this run" — central upserts on run_id.
                                 # Unified tu rule. True only when clock_synced() was true at
                                 # this run's start. Not stored: after a restart it is not recoverable, so resume
                                 # fail-closes to False. clock_synced_run is the run the bool belongs to ("" = none);
                                 # an online `<id>-bull` and `<id>` are one start.
    clock_synced_at_start: bool = False
    clock_synced_run: str = ""
    # 60 s after the game ends with no takeout, sign the run.
    # In memory only: a new game, a resume or a restart clears it. sign_after_run is
    # the run the deadline belongs to, so a later game is not signed on the old clock.
    sign_after: float | None = None
    sign_after_run: str = ""
    reconciled_at: float = 0.0   # last time the missed-dart reconcile ran (rate limit)
    rev: int = 0
    # Bumped on EVERY change to the visit/game. /poll's throw event is a DESTRUCTIVE read — the
    # monitor pops it — so with two clients open (tablet + laptop) whichever polls first consumes the
    # dart and the other never learns it exists: no dart appears, you press "Detect now", and now
    # there's a phantom. Every poll response carries `rev`, so a client that lost the race sees its
    # own view is stale and re-syncs from /status. The event is a hint; `rev` is the truth.
    client_contact_ts: float | None = None   # last request from a game-loop client (any endpoint
                                             # the UI uses). None = nobody has ever talked to this
                                             # rig this session. Feeds /status so a board that
                                             # scored with no listener is visible in feedback packs.
    scoring_lock: "threading.RLock" = dataclasses.field(default_factory=threading.RLock)
    # Serialises every mutation of visit/game state. REENTRANT because the decision path
    # nests: do_takeout -> commit_held -> commit. Held across ONNX inference.
    crosshair_dirty_ts: float | None = None   # last /poll?dirty=1 (wall clock). Wall-clock
                                              # takeout deferral; cleared by a clean poll of the same page.
    crosshair_dirty_by: str | None = None     # the page that sent it (None: it gave no id)
    ui_events: list = dataclasses.field(default_factory=list)
    # Last announce()-able GameEvent dicts from a scoring decision. The DecisionWorker discards
    # the decide_once return envelope; /status re-serves these so the client can still toast
    # leg_complete / game_over / bust / target_change after a rev-gap catch-up.
    ui_events_rev: int = 0                    # st.rev when ui_events were last written
    ui_hints: dict = dataclasses.field(default_factory=dict)
    # Soft poll-envelope fields that are not game events: bounce_candidate, auto_bounce, …



def context_outcome(events) -> dict:
    """POST-apply outcome facts merged into the throw's pre-apply context.

    Derived from the GameEvents apply_throw returned — the games already say everything needed:
    `bust`, dead-visit darts (`score_update` with busted=True -> counted=False), `won` (x01
    checkout), `leg_won` (match501), `checkout_made` (checkout mode), `halved` (bermuda).
    remaining_after comes from the first score_update/bust payload; it is only meaningful for
    modes whose context carries remaining_before."""
    types = [e.type for e in events]
    out = {"bust": "bust" in types,
           "counted": not any(e.type == "score_update" and e.payload.get("busted")
                              for e in events),
           "game_over": "game_over" in types,
           "won": any(e.type == "game_over" and e.payload.get("won") for e in events),
           "leg_won": ("leg_complete" in types
                       or any(e.type == "game_over" and "winner" in e.payload for e in events)),
           "checkout_made": any(e.type == "round_complete" and e.payload.get("made")
                                for e in events),
           "halved": "halved" in types}
    for e in events:
        if e.type in ("score_update", "bust"):
            r = e.payload.get("remaining", e.payload.get("score"))
            if r is not None:
                out["remaining_after"] = r
            break
    return out
