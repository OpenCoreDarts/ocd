/**
 * Server contracts — the shapes the trainer backend actually sends.
 *
 * The /poll response + `rev` semantics come FIRST on the list of
 * things TypeScript exists here for: the lean-response bug and the `rev` bug
 * were both untyped-contract bugs. This module is the client-side half of that
 * contract; the server-side truth is `trainer/pipeline/` (`_game_view`,
 * `_visit_plan`, `_preview`, `_commit`) and `trainer/routes/detect.py` (`/poll`).
 *
 * Rule for this file: a type here must be derivable from the server code, not
 * guessed. Where the server deliberately keeps a payload open-ended (a game's
 * own `state()` dict), it is modelled as open-ended rather than pinned to a
 * union that a new game would silently invalidate.
*/

/** A board-mm contact point. The board's coordinate system throughout.*/
export type ContactMm = { x: number; y: number }

/** GET /board-geometry — labeling/board_geometry.geometry_dict().*/
export type BoardGeometry = {
  inner_bull_mm: number
  outer_bull_mm: number
  triple_inner_mm: number
  triple_outer_mm: number
  double_inner_mm: number
  double_outer_mm: number
  sector_order: number[]
  /** Beyond this radius (the model's input extent) a tap is kept for stats but recorded as a label
   *  only — the board says so. Absent on servers before 0.9.137.*/
  label_only_beyond_mm?: number
}

/**
 * trainer/games/base.GameEvent, dataclasses.asdict()'d.
 * type in: score_update | target_change | round_complete | bust | game_over.
 * `payload` is per-event-type (announce() reads .hit, .msg, … defensively) and
 * the server documents it as a free dict, so it stays open here too.
 * `success: true` rides beside them on a committed event the game counts as a success
 * (pipeline/hold.is_success — the success moment).
*/
export type GameEvent = { type: string; payload: Record<string, any>; success?: boolean }

/**
 * The scorer's chalkboard (trainer/stats/chalk.py): one column per player, each pulled visit
 * of the running leg as [scored, left, bust]. `n` counts every visit of the leg, `rows` holds
 * the newest ones — when they are equal the leg's first row is in view and `start` leads it.
*/
export type ChalkCol = {
  name: string; start: number; n: number
  /** x01: [scored, left, bust, darts]; Cricket: [darts, marks, points] (kind 'cricket').*/
  rows: any[]
  darts?: number; avg?: number | null; first9?: number | null; dbl?: [number, number]
  mpr?: number | null; closed?: unknown[]; points?: number | null
}
/** `kind` 'cricket': the rows are rounds, never the two-column whiteboard's.*/
export type Chalk = {
  leg: number | null; cols: ChalkCol[]; kind?: 'x01' | 'cricket'
  /** x01: the game's out rule — which numbers have a checkout. Absent = double.*/
  out?: 'double' | 'straight'
}

/**
 * The score field as THIS game wants it shown — games/base.scoreboard().
 * `value` is "—" when the game has no score (Around the Clock), a number
 * otherwise, and the UI renders it blindly.
*/
export type Scoreboard = {
  value: string | number; label: string; info?: string
  /** Painted into the visit's EMPTY slots (no dart, no plan) — Checkout's "no out".*/
  empty_note?: string
  /** Checkout / Finishing 50 live remainder ink. */
  tone?: 'ok' | 'danger' | null
}

/**
 * A game's own state() dict.
 *
 * Deliberately open. Every game defines its own keys (match501 has legs/winner,
 * cricket has targets/variant/marks, MultiPlayer adds multiplayer/per_player/
 * standings, Group Builder scores in mm) and the UI reads them defensively —
 * that is the documented contract in games/base.py: "adding a game never means
 * touching the frontend". A closed union here would have to be edited for every
 * new game, which is the exact coupling the server contract promises does not
 * exist.
*/
export type GameState = Record<string, any>

/** One held (proposed, not yet confirmed) dart — _game_view()'s `held` entries.*/
/** online.open_visit: the hub journal's standing visit (computer / opponent throws).*/
export type OpenVisit = {
  seat?: number | null
  darts?: Array<{
    score?: string
    ring?: string
    sector?: number | null
    x?: number | null
    y?: number | null
    /** A bounce-out (hub journal, bridge >= 0.2.50): score MISS, shown as BO.*/
    bounce?: boolean
  }>
}

/** A dart that counted the moment it was saved (GameView.saved).*/
export type SavedDart = {
  score: string
  sector: number | null
  ring: string
  confirmed_mm: ContactMm | null
  bounce: boolean
  source?: string | null
}

export type HeldDart = {
  confirmed_mm: ContactMm | null
  proposed_mm: ContactMm | null
  source: string
  confidence: number
  bounce: boolean
  /** score_parts() of confirmed_mm, or ("MISS", null, "miss") when it is null.*/
  score: string
  sector: number | null
  ring: string
}

/** _drift_check()'s reading (pipeline.py) — null until the first check runs.*/
export type Drift =
  | { ok: false; reason: string }
  | {
      ok: true
      checked_ts: number
      calibration_id: string | null
      per_cam_deg: Record<string, number>
      max_deg: number
      reproj_mm: Record<string, number>
      warn_deg: number
      needs_recalibration: boolean
    }

/** One camera in the moved-camera check (trainer/camera_fit.py status()).*/
export type CameraFitCam = {
  label: string                 // "Camera 2 (lower left)": the position survives a USB swap
  position: string | null
  azimuth: number | null
  score: number | null          // the last reference's ring score (null = not judged)
  judged: boolean | null
  why: string | null            // why not judged: dark | out_of_frame | no_frame | no_scorer
  fail: boolean | null
  moved: boolean                // latched until the next calibration
  last_judged_ts: number | null
  shift_mm: number | null       // how far off the rings sit, at the double ring (when it moved)
  keeps_moving: boolean         // 3+ single-camera moves in 14 days: tighten the mount
  // `base` is absent on an older board
  base?: number | null          // the calibration's own ring score (its baseline)
  unused_darts?: number         // darts in a row Step 3 served without this camera
  unused_since?: number | null  // the first of them (epoch seconds)
  severe?: 'unused' | 'far_off' | null   // scoring runs without it / its rings sit far off
}

/** _game_view().calibration.camera_fit — null on a board from before 0.11.45.*/
export type CameraFit = {
  enabled: boolean
  calibration_id: string | null
  moved: number[]
  keeps_moving: number[]
  severe?: number[]             // the cameras scoring runs without (or far off); absent on an older board
  cams: Record<string, CameraFitCam>
}

/** _game_view().calibration — provenance + the two "your rig is lying to you" guards.*/
export type CalibrationInfo = {
  id: string | null
  drift: Drift | null
  camera_fit?: CameraFit | null
  orientation_confirmed: boolean
  orientation_unconfirmed_cams: number[]
}

/**
 * The _game_view() envelope: what GET /status, POST /game/*, POST /throw,
 * /correct, /review/* and an EVENTFUL /poll all carry.
 *
 * Every field below is a key `_game_view()` always sets, so they are not
 * optional — but see PollResponse for the lean shapes that omit the lot.
*/
export type GameView = {
  /** The cameras this board scores with, by number. Absent on an older board: 0, 1 and 2.*/
  camera_ids?: number[]
  /** Camera standby: on | asleep | waking | failed; absent on a board that predates the key.*/
  camera_state?: 'on' | 'asleep' | 'waking' | 'failed'
  /** Pause detection: the board has the key; absent on a board that predates the key.*/
  pause_detection?: boolean
  /** Pause detection: null while detection runs (trainer/pipeline/pause.py).*/
  detection_pause?: import('./detection_pause').DetectionPause | null
  /** Board webcam: on only while the Pi says it is publishing. A lean /poll omits it.*/
  board_camera?: 'on' | 'off'
  /** The cameras that did not start (camera_state failed), by number.*/
  camera_failed?: string[]
  camera_idle_s?: number
  /** Seconds until the idle timer turns the cameras off; null while the timer is off.*/
  camera_sleep_in_s?: number | null
  /** Bumped on every visit/game change. A client whose REV differs is STALE and
   *  must re-sync — /poll is a destructive read, so this is the only way a
   *  second browser's darts are not silently eaten (fixed in 0.3.60).*/
  rev: number
  session: string
  run_id: string | null
  mode: string | null
  player: string | null
  state: GameState | null
  target: string | number | null
  target_ring: string | null
  scoreboard: Scoreboard | null
  /** x01 only: the scorer's chalkboard, read from the board's own stats store.*/
  chalk?: Chalk | null
  /** What to throw with the darts still in hand — _visit_plan()'s labels
   *  ("T20", "D5", "BULL", …), one per remaining dart.*/
  plan: string[]
  /** 'checkout' when `plan` finishes this visit; 'setup' when it leaves for the next visit
   *  (bogey >3 darts, or after a missed dart); null otherwise.*/
  plan_kind?: 'checkout' | 'setup' | null
  model_version: string | null
  is_over: boolean
  throw_in_visit: number
  /** Darts THIS visit holds — 3 for a scoring game, 2 for a bull-off round.*/
  visit_cap?: number
  /** The game changed while darts were still standing (bull-off handover / decider): the
   *  new game's visit legitimately starts at dart 1, but the board is NOT empty.*/
  awaiting_pull?: boolean
  /** How the match's first thrower was decided — "thrown" when a bull-off won it.*/
  starter_reason?: string | null
  starter_by?: string | null
  /** Seat that threw first in the current leg of a legged match (the break); null otherwise.*/
  leg_starter?: number | null
  /** Online bull-off reveal (hub bull_result): both darts of the deciding round, labels per seat.*/
  bull_result?: { round?: number; darts?: Record<string, string | null>; starter?: number; by?: string | null } | null
  throws_in_session: number
  disputed: boolean
  anchor_suspect?: boolean   // dispute wedged (stale anchor) — escalate the prompt
  /** The board's dispute re-read fired with no settle answering: say the way out.*/
  dispute_unanswered?: boolean
  /** The board re-learned its empty picture by itself (offset_heal) — shown once, by id.*/
  notice?: { id: number, kind: string, text: string } | null
  resumable: boolean
  /** A reverted visit confirmed on a board that does not read empty: 🖐 Pulled is offered.*/
  pull_owed?: boolean
  /** POST /review/missed would take a dart here (batch review, not the bull-off). Absent on a
   *  board older than 0.11.43: 💥 then stays the one-tap bounce-out.*/
  review_missed?: boolean
  outbox_pending: number
  outbox_oldest_s: number | null
  has_model: boolean
  central_rejected: string
  central_unconnected?: string
  /** False while the board clock is not synced: games stay local. Absent on an older board.*/
  clock_synced?: boolean
  /** One detection of this visit very likely held two new darts. Absent on older boards.*/
  multi_dart_hint?: boolean
  /** Why the board's own stats.db refuses writes; '' when it is fine. Absent on <0.9.162.*/
  stats_unsaved?: string
  auto: boolean
  batch: boolean
  held: HeldDart[]
  /** Darts already saved in this visit on a board without the visit review. Absent on older boards.*/
  saved?: SavedDart[]
  free_gb: number
  fps: Record<string, number>
  /** Per-camera watchdog. `_global.status === "low_global"` is observe-only.*/
  cameras?: Record<string, { status?: string; fps?: number; [k: string]: unknown }>
  channel_order: string | null
  calibration: CalibrationInfo

  // --- batch review only: _preview() adds these on top of the envelope ---
  preview_state?: GameState | null
  preview_target?: string | number | null
  preview_over?: boolean
  preview_busted?: boolean
  /** A held dart ended the visit (leg won, game over; checkout family: a finish or a bust) — hold.preview.*/
  preview_visit_closed?: boolean
  preview_bust_idx?: number | null
  /** Double-In: how many held darts, always the first ones, came before the opening double.*/
  preview_unopened?: number
  /** A held dart checked out / won the leg or game — the game's own verdict. Absent on <0.11.97.*/
  preview_success?: boolean
  preview_scoreboard?: Scoreboard | null
  /** Per held dart: did it hit the target? null for games without one.*/
  held_hits?: (boolean | null)[]

  // --- added by specific routes on top of the envelope ---
  /** GET /status only: the backend version. A change under a stale tab means a
   *  deploy happened; the UI reloads itself (but only on the start screen).*/
  version?: string
  /** POST /game/new's soft "board not empty?" warning.*/
  warning?: string
  events?: GameEvent[]
  /** /status only: generation counter of the stashed announceables (st.ui_events_rev).
   *  The stash REPLAYS on every rev-gap resync by design — gate announces on this.*/
  events_rev?: number
  /** POST /throw, /review/commit: the score just committed.*/
  score?: string
  visit_full?: boolean
  overflow?: boolean
  corrected?: boolean
  /** Live tournament match from TournamentRunner.live(), or null.*/
  tournament?: {
    tid: string
    match_id: string
    slot_id: string
    run_id?: string
    players: string[]
    entrants: string[]
    ranked: boolean
    legs_to_win: number
  } | null
  /**
   * dart-room hub online 501 binding (public fields only — never the seat token).
   * When bound, this tablet detects; remaining/legs paint via @ocd/matchview.
*/
  online?: {
    bound: boolean
    match_id?: string
    hub_url?: string
    play_url?: string
    name?: string | null
    slot?: number | null
    hub_status?: string | null
    is_my_turn?: boolean | null
    /** Each seat's picked colour from the hub ("#rrggbb" or null), seat order.*/
    player_colors?: (string | null)[] | null
    /** Seats this board holds. The bridge sends this only when that is two or more. */
    local_slots?: number[] | null
    /** The local player just handed to, until their first dart. Omitted when unset. */
    local_handover?: string | null
    /** Darts thrown during the opponent's pull window, held until the turn comes back. */
    pending_early?: number | null
    last_error?: string
    /** Our replay of the hub journal and the hub disagree about the MATCH.*/
    divergence?: string
    /** The hub REFUSED one of this visit's writes — the board shows a dart ocdarts.com
     *  does not have. Set by the bridge, cleared at the next visit boundary.*/
    disputed?: {
      what?: string
      dart?: number | null
      reason?: string | null
      at?: number
    } | null
    /** The seat token was rejected (401): the outbox is frozen, no dart is dropped, and
     *  the board has to be re-seated from ocdarts.com.*/
    seat_lost?: boolean
    /** Darts of this board's open visit that the hub holds and the local hold buffer
     *  cannot (the board restarted mid-visit —). Display-only.*/
    resumed_darts?: number
    outbox?: number
    /** Server hint (online_match.public_status): suppress the free-play lobby chrome
     *  while bound, keep detect + visit review. Read by lib/online/online.syncOnlineChrome.*/
    headless_game_ui?: boolean
    /** Standing visit from the hub journal (computer / opponent). Empty after pull.*/
    open_visit?: OpenVisit
    /** While another seat throws: the route THIS board's player would throw at that seat's
     *  score with the darts it has left, in this player's own style.*/
    your_way?: { seat: number, route: string[], kind?: string | null } | null
  } | null
}

/**
 * GET /poll.
 *
 * THE lean-response trap (routes/detect.py): the quiet ticks and the DISPUTED
 * verdict return a handful of keys and NO `state` — every consumer must key off
 * the field it needs, never assume the envelope is there. Hence: the envelope
 * half is Partial, and `event` + `rev` are the only things always present.
 *
 * `disputed` is the ONE exception to the lean-response rule: since 0.7.50 every
 * /poll response carries it — true while a dispute is live, false otherwise —
 * because the prompt is just a string in #msg that any of ~49 other writers can
 * erase, so the client has to be able to re-assert it off any tick, not only the
 * one that raised it. It stays Partial-optional in the TYPE because /status and
 * the POST envelopes share this shape and older rigs may omit it; treat an
 * ABSENT key as "no information", never as false — that conflation is what
 * cleared the prompt ~400ms after it appeared.
*/
export type PollResponse = Partial<GameView> & {
  event: boolean
  rev: number
  /** Non-event polls report the motion level for the debug view.*/
  motion?: number
  /** The gate deferred: something moved but it is not yet a settled verdict.*/
  deferred?: boolean
  /** A takeout the gate WOULD execute this tick was deferred instead, because we sent dirty=1 —
   *  a pending crosshair edit gets one beat to save via /correct before the visit flushes/uploads
   *  out from under it (the takeout-commit gate; routes/detect.py's pending_takeout). Always
   *  paired with `deferred: true`; never with `takeout`.*/
  save_first?: boolean
  /** An executed takeout: the board cleared, a new visit started.*/
  takeout?: boolean
  /** Big impact, no board change — probably a bounce-out (which is the OPPOSITE
   *  of a phantom: a real dart that must be recorded as a MISS).*/
  bounce_candidate?: boolean
  /** the server already RECORDED the bounce (0.7.17); the prompt must not ask for a button press*/
  auto_bounce?: boolean
  /** Which held slot the bounce advisory refers to (0.7.66). The THROW-path advisory only HINTS,
   *  so the UI pre-selects this slot and one 💥 tap confirms — without it the last held dart is
   *  assumed, which is wrong whenever the bounce was not the most recent throw.*/
  held_idx?: number | null
  contact_mm?: ContactMm
}

/** POST /calibrate's result, snapshotted for a feedback report.*/
export type CalibResult = {
  status: number
  /** The per-camera fit report. The UI never reads inside it — it only
   *  serializes it into a support report — so it is not pinned here.*/
  cams: unknown
  error: string | null
}

/** One GET /roster player (routes/identity.py roster_get → roster.recent).*/
export type RosterEntry = {
  name: string
  color?: string | null
  checkout?: string | null
  /** The player's own correction style. Absent = the tablet's.*/
  correction?: { style: string; confirm: string }
  /** True when the player switched "show my scores on Global" off. Absent = shown.*/
  no_global?: boolean
  /** True when the player switched Stats off. Absent = Stats ON.*/
  no_stats?: boolean
  /** The player's answer: may this board send their games? "ask" = not answered yet. Absent = this
   *  board has no stats server, or the name is closed.*/
  sharing?: 'yes' | 'no' | 'ask'
  /** The player's answer: may their scores be on the Global board? "pass" = their phone pass can not
   *  reach it. Absent = no server, no Player ID, or a board that knows only the switch.*/
  global?: 'yes' | 'no' | 'ask' | 'pass'
  /** Guest-pass row; `locked` is computed by /roster.*/
  guest?: boolean
  locked?: boolean
  /** A name bound to a Player ID with no live proof here (a removed key, an ended guest or household
   *  pass, an old name): the one closed state. Always `locked` too.*/
  closed?: boolean
  exp?: number | null
  [k: string]: unknown
}
