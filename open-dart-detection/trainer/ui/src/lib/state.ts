/**
 * Shared mutable app state.
 *
 * ES modules cannot re-export assignable `let` bindings for free use as `VIEW = x`,
 * so the monolith's free globals become properties of this bag. Board-owned
 * gesture/crosshair fields are not here: they live on `bd` (lib/board/owned.ts).
 *
 * Exactly one writer of /poll-driven fields: the poller + renderView path.
 *
 * Types come from lib/types.ts, which is derived from the trainer pipeline — the
 * server is the source of truth for every /poll-driven field here. AppState
 * is the third of the three contracts TypeScript exists for.
*/
import type { BoardGeometry, CalibResult, ContactMm, GameView } from './types'

export const st: {
  /** GET /board-geometry. null until boot() has fetched it — every board draw
   *  is guarded on it, and the recap board falls back to standard radii.*/
  G: BoardGeometry | null
  /** The dart the user is about to Save: set by a board tap (manual) or by
   *  Detect (model). null = nothing to save.*/
  contact: ContactMm | null
  /** Game mode id ('x01', 'cricket', …). null = no game running.*/
  MODE: string | null
  /** True while startGame is awaiting /game/new. An in-flight /poll in that
   *  abandon→new gap sees no state; must not be treated as a server restart
   *  (worker kept scoring, tablet froze).*/
  STARTING: boolean
  /** performance.now() until which an empty /status is the 🔁 gap, not a restart.*/
  START_UNTIL: number
  HAS_MODEL: boolean
  /** What the MODEL proposed, kept alongside `contact` so a corrected dart is
   *  submitted with both — that difference is the training signal.*/
  PROPOSED: ContactMm | null
  AUTO: boolean
  GAMEOVER_MSG: string
  /** Mode ids from GET /games.*/
  GAMES_LIST: string[]
  CURRENT_PLAYERS: Set<string>
  /** normalized name → picked "#rrggbb" from GET /roster; slot defaults are computed,
   *  not stored here (lib/colors.ts accent()).*/
  PLAYER_COLORS: Record<string, string>
  /** normalized name → checkout style (d20 | d16 | aggressive). Missing = d20.*/
  PLAYER_CHECKOUT: Record<string, string>
  /** normalized name → the player's own correction style from GET /roster. Missing =
   *  the tablet's (CORR_TABLET).*/
  PLAYER_CORRECTION: Record<string, { style: string; confirm: string }>
  /** The final view, pinned when is_over so the summary modal can read it after
   *  the live view has moved on.*/
  LAST_VIEW: GameView | null
  /** The live view — the held snapshot that cancel/slots/msg render from.*/
  VIEW: GameView | null
  BATCH: boolean
  SEL: number | null
  /** _visit_plan() labels: what to throw with the darts left ("T20", "BULL").*/
  PLAN: string[]
  /** 'checkout' | 'setup' (leave for next visit) | null — paints setup slots in warn yellow.*/
  PLAN_KIND: 'checkout' | 'setup' | null
  /** Scoreboard.empty_note: what an empty, unplanned slot says instead of a bare dash.*/
  EMPTY_NOTE: string
  HELD_N: number
  STATUS_LINE: string
  REV: number
  /** Last /status events_rev already announced — the stash replays on every rev-gap resync
   * (that is its job for lagging tablets), so announce each stash generation exactly ONCE.
   * Leg 2's leg_complete toast replayed on every dart of leg 3.*/
  EVENTS_REV_SEEN: number
  /** Last board notice id already shown (GameView.notice) — each notice toasts exactly once.*/
  NOTICE_SEEN: number
  /** Per held dart: hit the target? null in games that have no target.*/
  HELD_HITS: (boolean | null)[]
  BUST_IDX: number | null
  /** How many held darts, always the first ones, came before the opening double: worth nothing.*/
  UNOPENED: number
  /** Board-mm pins for the visit in progress (the previous-dart marks).*/
  VISIT_DARTS: ContactMm[]
  BOUNCE_TS: number
  /** Until when a just-written confirmation ("dart added → T20") owns #msg: the review hint a
   *  poll re-render writes must not wipe it within milliseconds.*/
  SAID_UNTIL: number
  /** A line that stays until the visit's first dart or a pull (a resumed match's instruction).*/
  HOLD_MSG: string
  /** 💥 on an empty slot opened the Hit / Missed choice for this slot.*/
  BOUNCE_CHOICE: number | null
  /** ✓ Confirm with this many darts asks whether to pass the turn; 0 = nothing asked. And since when.*/
  SHORT_ASK: number
  SHORT_AT: number
  /** POST /review/missed was refused as unknown (an older board or bridge): offer the bounce-out only.*/
  MISSED_REFUSED: boolean
  LOWCONF: number
  CORR_DIRTY_MM: number
  /** The correction style in force: the thrower's own, else CORR_TABLET (an accessor, lib/prefs).*/
  CORR: { style: string; confirm: string }
  /** This tablet's own correction style (localStorage): the fallback.*/
  CORR_TABLET: { style: string; confirm: string }
  /** Board renderer — independent of CORR.style. Written by panes/settings.*/
  RENDER: 'svg' | 'raster'
  /** ➕ Dart is armed: the NEXT board tap INSERTS at st.SEL instead of moving that slot's dart.*/
  ADD_ARMED: boolean
  BACKEND_VER: string | null
  RESUMABLE: boolean
  DISPUTED: boolean   // a takeout dispute is live — the save slot is 🖐 Pulled — re-sync
  /** /review/clear is running its clean-board check: "checking the board…" owns #msg.*/
  CLEARING: boolean
  BULL_PULL: boolean  // that slot is the bull-off's pull (its confirm), not a dispute
  BULL_WAIT_SINCE: number | null   // when the bull-off began waiting for this board's pull
  /** The setup pane's last choices. The leaderboard picks its default filter
   *  from them (501 vs 301, cricket variant, clock variant), so they outlive
   *  the setup pane itself.*/
  SETUP_START: number
  SETUP_CRICKET_VARIANT: string
  SETUP_CLOCK_VARIANT: string
  /** Last /calibrate result, snapshotted into a feedback report when the calib
   *  pane is open. Written by the calibrate pane, read by panes/feedback.*/
  LAST_CALIB: CalibResult | null
  /** Per-camera orientation k (0..19 sector steps) while the orient pane is
   *  open — same deal. Keyed by camera id as a string, because it arrives as
   *  the JSON object key of /orientation's `cams`.*/
  orientK: Record<string, number>
  /** Joined group hash — written by the settings pane (join/leave) AND by the
   *  leaderboard (a /leaderboard response carries the group it resolved to).*/
  LB_GROUP_ID: string
  /** Local display label for that group — never the player name.*/
  LB_GROUP_NAME: string
  /** performance.now() of the last successful response from the rig. The contact
   *  watchdog reads it; every server round-trip writes it. Seeded on watchdog start.*/
  LAST_CONTACT_TS: number
  BANNER_ON: boolean
} = {
  G: null,
  contact: null,
  MODE: null,
  STARTING: false,
  START_UNTIL: 0,
  HAS_MODEL: false,
  PROPOSED: null,
  AUTO: false,
  GAMEOVER_MSG: '',
  GAMES_LIST: [],
  CURRENT_PLAYERS: new Set(),
  PLAYER_COLORS: {},
  PLAYER_CHECKOUT: {},
  PLAYER_CORRECTION: {},
  LAST_VIEW: null,
  VIEW: null,
  BATCH: false,
  SEL: null,
  PLAN: [],
  PLAN_KIND: null,
  EMPTY_NOTE: '',
  HELD_N: 0,
  STATUS_LINE: '',
  REV: -1,
  EVENTS_REV_SEEN: -1,
  NOTICE_SEEN: -1,
  HELD_HITS: [],
  BUST_IDX: null,
  UNOPENED: 0,
  VISIT_DARTS: [],
  BOUNCE_TS: 0,
  SAID_UNTIL: 0,
  HOLD_MSG: '',
  BOUNCE_CHOICE: null,
  SHORT_ASK: 0,
  SHORT_AT: 0,
  MISSED_REFUSED: false,
  LOWCONF: 0.25,
  CORR_DIRTY_MM: 1.0,
  CORR: { style: 'tap', confirm: 'timeout' },
  CORR_TABLET: { style: 'tap', confirm: 'timeout' },
  RENDER: 'svg',
  ADD_ARMED: false,
  BACKEND_VER: null,
  RESUMABLE: false,
  DISPUTED: false,
  CLEARING: false,
  BULL_PULL: false,
  BULL_WAIT_SINCE: null,
  SETUP_START: 501,
  SETUP_CRICKET_VARIANT: 'score',   // score | noscore | cutthroat
  SETUP_CLOCK_VARIANT: 'any',       // any | doubles (Around the Clock)
  LAST_CALIB: null,
  orientK: {},
  LB_GROUP_ID: '',
  LB_GROUP_NAME: '',
  LAST_CONTACT_TS: 0,
  BANNER_ON: false,
}

/**
 * Drop the selected slot AND the ➕ Dart arm together — the one writer of that pair. The arm
 * must never outlive its slot: a later unrelated tap would call reviewAdd() with idx=null, and
 * the server APPENDS instead of inserting — a phantom dart. Every out-of-band deselect goes
 * here, in app/ and lib/board alike. (selectDart keeps the arm across a slot CHANGE on
 * purpose, and a tap that consumes the arm disarms alone because it still needs SEL.)
*/
export function clearSelection(): void { st.SEL = null; st.ADD_ARMED = false; st.BOUNCE_CHOICE = null }
