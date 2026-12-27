/** The setup screen as DATA — one entry per game mode, one renderer (panes/setup).
 *
 * every game mode changes together, as one framework. Before this the pane was one block of
 * markup per mode in index.html, toggled by `SETUP_MODE===…` in four places, and the start
 * handler rebuilt each mode's config by hand.
 *
 * A mode says: how many players, which per-player answers, which options (from four control
 * kinds), and how its answers become the /game/new config. Two renderers draw it — the
 * Trainer's setup pane (panes/setup) and Play's options sheet (panes/play) — and neither
 * names a mode. To add a mode's option: add it here. A mode with no entry gets players only.
 *
 * Pure — no DOM, no fetch, no storage: each screen keeps its own memory and hands the answers
 * in through Ctx. `build()` is pinned by setup_schema.test.ts against the configs the
 * hand-written handlers sent, mode by mode.
*/

export type Values = Record<string, string | number | boolean>
/** Per-player answers, by seat option id: one entry per seat, in seat order. A seat without an
 *  entry (or with one the option does not offer) takes the option's default — see seatAnswers.*/
export type SeatValues = Record<string, (string | number | undefined)[]>
/** Play's memory of them: what each player last chose in this mode, under their name.*/
export type SeatMemory = { by: Record<string, Record<string, string | number>> }
/** What `when`, `note`, `enabled` and `build` may look at.*/
export type Ctx = {
  n: number
  values: Values
  /** every player is named and has a Player ID on this board*/
  signedIn?: boolean
  /** Play's 2v2 Teams format is on: one shared score per team (no handicap, no Cut-throat).*/
  teams?: boolean
  /** Play: the first player whose Stats are off — Ranked says who.*/
  statsOff?: string
  /** Play: the first player with no Player ID on this board — Ranked says who.*/
  missingId?: string
  /** The first player who said no to sending or to Global: Ranked says who.*/
  offGlobal?: string
  /** The per-player answers (ModeSetup.seat).*/
  seats?: SeatValues
}

type Base = {
  id: string
  label: string
  /** Shown only while this holds (default: always). A hidden option keeps its value.*/
  when?: (c: Ctx) => boolean
  /** A line under the control; '' = none.*/
  note?: (c: Ctx) => string
  /** False = shown but not answerable right now (a switch then reads off); default: always.*/
  enabled?: (c: Ctx) => boolean
  /** Words after the control ("legs", "trebles").*/
  unit?: string
  /** localStorage key: the last answer on this tablet is the next default.*/
  persist?: string
  /** Shared-state field that follows this answer (the leaderboard opens on the same variant).*/
  mirror?: 'SETUP_START' | 'SETUP_CRICKET_VARIANT' | 'SETUP_CLOCK_VARIANT'
}
/** `when`: the choice is offered only while this holds; an answer it no longer offers falls back
 *  to the option's default (settle).*/
export type Choice = { v: string | number; label: string; when?: (c: Ctx) => boolean }
/** `wrap`: the labels are too long for one row — two rows of two.*/
export type SegOpt = Base & { kind: 'seg'; choices: Choice[]; def: string | number; wrap?: boolean }
export type StepOpt = Base & { kind: 'step'; min: number; max: number; def: number }
export type ToggleOpt = Base & { kind: 'toggle'; def: boolean }
export type TextOpt = Base & { kind: 'text'; def: string; placeholder: string }
export type Opt = SegOpt | StepOpt | ToggleOpt | TextOpt

/** A per-player answer: one per seat (a handicap's own start, a Killer number).
 *  `seg` = a row of buttons; `pick` = a list (twenty numbers do not fit a row); `toggle` = one
 *  switch, its choices ON_OFF.*/
export type SeatOpt = {
  id: string
  label: string
  kind: 'seg' | 'pick' | 'toggle'
  choices: Choice[]
  /** What a seat without an answer takes; it may follow a shared answer (the Starting score).*/
  def: (c: Ctx) => string | number
  /** Shown only while this holds (default: always). A hidden answer is kept.*/
  when?: (c: Ctx) => boolean
  /** No two seats hold the same answer: a value another seat holds is not offered, and a
   *  seat without one takes the first free choice.*/
  unique?: boolean
}

/** Profile rows a player card carries that are not answers of this game: Checkout tips are saved
 *  to the player (POST /roster/checkout), so only the Trainer's setup draws them.*/
export type PlayerRow = 'checkout'

export type Built = { mode: string; cfg: Record<string, unknown> } | { error: string }

export type ModeSetup = {
  players: { min: number; max: number; def: number }
  /** Per-player answers, in the order a player card shows them.*/
  seat: SeatOpt[]
  /** Per-player profile rows, each with its own condition.*/
  playerRows: { row: PlayerRow; when?: (c: Ctx) => boolean }[]
  /** The "Game" card.*/
  game: Opt[]
  /** The "Match" card.*/
  match: Opt[]
  /** True when this start must be ranked (both players signed in).*/
  ranked: (c: Ctx) => boolean
  /** The screen's heading when it depends on the answers (default: the mode's own label).*/
  title?: (c: Ctx, finish?: boolean[]) => string
  /** players + answers -> what POST /game/new gets. `finish`, when given, is each seat's out
   *  (false = straight-out) in place of the answers' — the configs the old handlers sent.*/
  build: (mode: string, players: string[], c: Ctx, finish?: boolean[]) => Built
  /** A stored config's answers this mode cannot read off its options one by one (x01: a list of
   *  starts or outs is a handicap game). Merged into presetValues / presetSeats.*/
  preset?: (cfg: Record<string, unknown>) => { values?: Values; seats?: SeatValues }
}

// ── shared options ───────────────────────────────────────────────────────────────────────
// Handicap (Play first, now every x01 setup): each player plays their own
// start and finish. Two or more players and never 2v2 — a team shares one score. A solo game has
// nothing to handicap against, and the board refuses a one-player list of starts (X01.init).
const handicapOn = (c: Ctx) => c.values.handicap === true && c.n >= 2 && !c.teams

// Ranked only exists between two signed-in players, with Stats on, without handicap, never in 2v2. `values.ranked` is the
// WISH; while something blocks it the switch is off and locked with one line saying why,
// and the game that starts is a plain one — never a ranked attempt that
// gets refused.
const rankedWhy = (c: Ctx): string => {
  if (c.statsOff) return `Ranked needs Stats on for both players: ${c.statsOff} has Stats off.`
  if (c.signedIn !== true) {
    return c.missingId ? `Ranked needs a Player ID for both players: ${c.missingId} has none.`
      : 'Ranked needs a Player ID for both players — tap “Add ID” next to each name.'
  }
  if (c.offGlobal) return `Ranked results are on a list everyone can see: ${c.offGlobal} stays off Global.`
  if (handicapOn(c)) return 'Ranked is played without handicap.'
  return ''
}
const rankedPossible = (c: Ctx) => c.n === 2 && !c.teams && rankedWhy(c) === ''
const rankedOn = (c: Ctx) => rankedPossible(c) && c.values.ranked === true

const LEGS: SegOpt = { kind: 'seg', id: 'legs', label: 'First to', unit: 'legs', def: 3,
  choices: [{ v: 2, label: '2' }, { v: 3, label: '3' }, { v: 5, label: '5' }] }

export const STARTER_MODES = ['off', 'random', 'bulloff_nearest', 'bulloff_official'] as const
// No "Player 1" here: this row only exists for a ranked match, and a ranked match never lets
// the first seat simply start (routes/game.py replaces "off" with random). Offering it was a
// choice the board ignored; a Settings default of "off" opens on Bull-off · nearest dart.
const STARTER: SegOpt = { kind: 'seg', id: 'starter', label: 'Who throws first', def: 'bulloff_nearest', wrap: true,
  choices: [{ v: 'random', label: 'Random' },
    // the words the bull-off panel itself uses during the game
    { v: 'bulloff_nearest', label: 'Bull-off · nearest dart' }, { v: 'bulloff_official', label: 'Bull-off · official' }] }

// An unranked x01 for 2–4 players can be played in legs: the
// leg ends on the winning dart, as online. "1 game" is today's race, with its catch-up round a
// choice. Own ids, so the ranked rows above keep their defaults. A handicap
// game is one game: its own starts and finishes do not carry into legs of 501 double-out.
const unranked = (c: Ctx) => c.n >= 2 && !rankedOn(c)
const MATCH_LEGS: SegOpt = { kind: 'seg', id: 'match_legs', label: 'First to', unit: 'legs', def: 1,
  when: (c) => unranked(c) && !handicapOn(c),
  choices: [{ v: 1, label: '1' }, { v: 2, label: '2' }, { v: 3, label: '3' }, { v: 5, label: '5' }] }
const legged = (c: Ctx) => unranked(c) && !handicapOn(c) && Number(c.values.match_legs) >= 2
const CATCH_UP: ToggleOpt = { kind: 'toggle', id: 'catch_up', label: 'Catch-up round', def: false,
  when: (c) => unranked(c) && !legged(c),
  note: (c) => c.values.catch_up === true
    ? 'Everyone gets the same number of visits after the first finish'
    : 'The game ends on the first finish' }
// Who throws first in an UNRANKED game — a match in legs, and one game too
// (an unranked match offers who throws first, including a bull-off), with or
// without handicap. One option, added to every mode below by withStarter() except
// OWN_TURN_ORDER — the server's side is games/registry.py honours_start_seat. Player 1 is the
// default, so nothing changes unless it is chosen. 2v2 keeps it for legs only: one game's start
// seat is not offered for a team score.
const UNRANKED_STARTER: SegOpt = { ...STARTER, id: 'match_starter', def: 'off',
  when: (c) => unranked(c) && (legged(c) || !c.teams),
  choices: [{ v: 'off', label: 'Player 1' }, ...STARTER.choices] }
/** The starter a ONE-game config carries: only a shown, non-default answer (a hidden row
 *  sends nothing; Player 1 sends what was always sent).*/
function oneGameStarter(c: Ctx): Record<string, unknown> {
  const v = c.values.match_starter
  return UNRANKED_STARTER.when!(c) && typeof v === 'string' && v !== 'off' ? { starter_mode: v } : {}
}
/** A stored config's starter back onto the row.*/
const starterPreset = (cfg: Record<string, unknown>): Values =>
  typeof cfg.starter_mode === 'string' ? { match_starter: cfg.starter_mode } : {}
/** The party modes with their own turn code (games SHARED_STATE_PARTY_MODES): they start on
 * seat 0 and are not offered the row. The server test reads this list. */
export const OWN_TURN_ORDER = ['party501', 'gotcha', 'killer', 'tictactoe', 'pin_sniper', 'beat_score', 'scram'] as const
/** A mode with the shared row: shown under Match (x01 places it itself), sent and reopened
 *  the same way for every mode — one code path, no per-mode copies.*/
function withStarter(s: ModeSetup): ModeSetup {
  return {
    ...s,
    match: s.match.includes(UNRANKED_STARTER) ? s.match : [...s.match, UNRANKED_STARTER],
    build: (mode, players, c, finish) => {
      const b = s.build(mode, players, c, finish)
      return 'cfg' in b ? { ...b, cfg: { ...b.cfg, ...oneGameStarter(c) } } : b
    },
    preset: (cfg) => {
      const p = s.preset ? s.preset(cfg) : {}
      return { ...p, values: { ...(p.values || {}), ...starterPreset(cfg) } }
    },
  }
}

// ── x01's start and finish ───────────────────────────────────────────────────────────────
// One Starting score and one Finish for everybody (the Trainer follows Play —
// one Finish, per player only under Handicap). A solo game asks its finish on the player card.
// A ranked or a legged match is 501 double-out for everyone: start and finish have no say.
const OUTS: Choice[] = [{ v: 'double', label: 'Double out' }, { v: 'straight', label: 'Straight out' }]
const STARTS: Choice[] = [170, 301, 501, 701].map((v) => ({ v, label: String(v) }))
const plainX01 = (c: Ctx) => !rankedOn(c) && !legged(c)
const X01_SEAT: SeatOpt[] = [
  { kind: 'seg', id: 'start', label: 'Start', choices: STARTS, when: handicapOn,
    def: (c) => Number(c.values.start) || 501 },
  { kind: 'seg', id: 'finish', label: 'Finish', choices: OUTS,
    when: (c) => plainX01(c) && (c.n === 1 || handicapOn(c)),
    def: (c) => c.values.finish === 'straight' ? 'straight' : 'double' },
]
/** Each seat's out (false = straight-out), as the answers say.*/
function x01Finish(c: Ctx): boolean[] {
  const per = c.n === 1 || handicapOn(c)
  const seat = seatAnswersOf(X01_SEAT, c).finish
  return Array.from({ length: c.n }, (_x, i) =>
    (per ? seat[i] : c.values.finish) !== 'straight')
}

// ── Party 501's rules, for everybody or per player ───────────────────────────────────────
// The same Handicap as x01's, on from the start: a party is rarely all of one strength. Off, one
// Starting score, Double in and Double out hold for everybody.
const ON_OFF: Choice[] = [{ v: 'on', label: 'On' }, { v: 'off', label: 'Off' }]
const PARTY_STARTS: Choice[] = STARTS.filter((s) => s.v === 301 || s.v === 501)
const PARTY_SEAT: SeatOpt[] = [
  { kind: 'seg', id: 'start', label: 'Start', choices: PARTY_STARTS, when: handicapOn,
    def: (c) => Number(c.values.start) || 501 },
  { kind: 'toggle', id: 'double_in', label: 'Double in', choices: ON_OFF, when: handicapOn,
    def: (c) => c.values.double_in === true ? 'on' : 'off' },
  { kind: 'toggle', id: 'double_out', label: 'Double out', choices: ON_OFF, when: handicapOn,
    def: (c) => c.values.double_out === false ? 'off' : 'on' },
]
/** One value when every player has the same, else the list.*/
const oneOrEach = <T>(row: T[]): T | T[] => new Set(row).size === 1 ? row[0] : row

// ── Killer: Pick by hand — one number per player, never twice ───────
const KILLER_NUMBERS: Choice[] = Array.from({ length: 20 }, (_x, i) => ({ v: 20 - i, label: 'D' + (20 - i) }))
const KILLER_SEAT: SeatOpt[] = [
  { kind: 'pick', id: 'number', label: 'Number', choices: KILLER_NUMBERS, unique: true, def: () => 20,
    when: (c) => c.values.assign === 'pick' },
]

/** Where a stored game reopens: an unranked legged 501 was set up on the x01 tile.*/
export function openAs(mode: string, cfg: Record<string, unknown> | null | undefined): { mode: string; preset: Record<string, unknown> } {
  const c = { ...(cfg || {}) }
  if (mode === 'match501' && c.ranked === false) {
    // ranked: false too — the x01 tile's Ranked wish defaults to on, and two signed-in players
    // would otherwise reopen a friendly as a ranked match.
    const preset: Record<string, unknown> = { ranked: false }
    if (c.legs != null) preset.match_legs = c.legs
    if (c.starter_mode != null) preset.match_starter = c.starter_mode
    if (c.double_in === true) preset.double_in = true
    return { mode: 'x01', preset }
  }
  delete c.players
  if (mode === 'x01') c.ranked = false            // a stored x01 is never a ranked match
  return { mode, preset: c }
}

const plain = (players: string[]): Record<string, unknown> => ({ players })

// Pressure: a stake on the throw, for one player only — the board
// refuses it with more (never offered where it would be ignored). Off unless switched on;
// the config carries `pressure: true` only then, so a plain game's config is what it was.
const pressureOpt = (stake: string): ToggleOpt => ({
  kind: 'toggle', id: 'pressure', label: 'Pressure', def: false,
  when: (c) => c.n === 1, note: () => stake,
})
const pressed = (cfg: Record<string, unknown>, c: Ctx): Record<string, unknown> =>
  (c.n === 1 && c.values.pressure === true) ? { ...cfg, pressure: true } : cfg

const BASE: ModeSetup = {
  players: { min: 1, max: 4, def: 1 },
  seat: [], playerRows: [], game: [], match: [],
  ranked: () => false,
  build: (mode, players) => ({ mode, cfg: plain(players) }),
}

/** "D16,D8,D4; D20,D10,D5" -> [[16,8,4],[20,10,5]]; null = not that grammar.*/
export function parseRoutes(txt: string): number[][] | null {
  const out: number[][] = []
  for (const part of txt.split(';')) {
    const toks = part.split(/[,\s]+/).map((t) => t.trim()).filter(Boolean)
    if (!toks.length) continue
    const r: number[] = []
    for (const t of toks) {
      const m = /^[dD]?(\d{1,2})$/.exec(t)
      const n = m ? +m[1] : NaN
      if (!(n >= 1 && n <= 20)) return null
      r.push(n)
    }
    if (r.length < 1 || r.length > 3) return null
    out.push(r)
  }
  return out.length ? out : null
}

export const SETUPS: Record<string, ModeSetup> = {
  x01: {
    ...BASE,
    seat: X01_SEAT,
    playerRows: [{ row: 'checkout' }],
    game: [
      { kind: 'seg', id: 'start', label: 'Starting score', def: 501, mirror: 'SETUP_START', choices: STARTS,
        when: (c) => plainX01(c) && !handicapOn(c) },
      { kind: 'seg', id: 'finish', label: 'Finish', def: 'double', choices: OUTS,
        when: (c) => plainX01(c) && c.n >= 2 && !handicapOn(c) },
      { kind: 'toggle', id: 'handicap', label: 'Handicap', def: false,
        when: (c) => c.n >= 2 && !c.teams && !rankedOn(c),
        note: (c) => c.values.handicap === true ? 'Each player sets their own start and finish' : '' },
      { kind: 'toggle', id: 'double_in', label: 'Double-In', def: false,
        when: (c) => !rankedOn(c),
        note: () => 'Scoring starts on a double or the inner bull' },
    ],
    match: [
      { kind: 'toggle', id: 'ranked', label: 'Ranked match', def: true, when: (c) => c.n === 2 && !c.teams,
        enabled: rankedPossible, note: rankedWhy },
      { ...LEGS, when: rankedOn }, { ...STARTER, when: rankedOn },
      MATCH_LEGS, CATCH_UP, UNRANKED_STARTER,
    ],
    ranked: rankedOn,
    // the heading says what will be played, not what the tile was called
    title: (c, finish) => {
      if (rankedOn(c)) return '501 · double-out · ranked match'
      if (legged(c)) return `501 · double-out · first to ${c.values.match_legs} legs`
      const outs = finish ? Array.from({ length: c.n }, (_x, i) => finish[i] !== false) : x01Finish(c)
      const out = outs.every(Boolean) ? 'double-out' : outs.some(Boolean) ? 'mixed finish' : 'straight-out'
      return `${handicapOn(c) ? 'handicap' : c.values.start} · ${out}`
    },
    build: (_mode, players, c, finish) => {
      if (rankedOn(c)) {
        return { mode: 'match501', cfg: { players, legs: c.values.legs, ranked: true, starter_mode: c.values.starter } }
      }
      if (legged(c)) {
        const cfg: Record<string, unknown> = { players, legs: Number(c.values.match_legs), ranked: false, starter_mode: c.values.match_starter }
        if (c.values.double_in === true) cfg.double_in = true
        return { mode: 'match501', cfg }
      }
      const cfg: Record<string, unknown> = {
        players, start: handicapOn(c) ? seatAnswersOf(X01_SEAT, c).start.map(Number) : c.values.start,
      }
      const dos = finish ? players.map((_p, i) => finish[i] !== false) : x01Finish(c)
      if (dos.some((d) => !d)) cfg.double_out = players.length === 1 ? false : dos
      if (unranked(c)) cfg.catch_up = c.values.catch_up === true
      if (c.values.double_in === true) cfg.double_in = true
      return { mode: 'x01', cfg }
    },
    // A list of starts, or outs that differ, was a handicap game: it reopens as one, each seat as
    // it played. One out for everyone reopens as the shared Finish.
    preset: (cfg) => {
      const start = cfg.start, dout = cfg.double_out
      const values: Values = {}
      const seats: SeatValues = {}
      const outs = Array.isArray(dout) ? dout.map((d) => d === false ? 'straight' : 'double') : null
      if (Array.isArray(start) || (outs && new Set(outs).size > 1)) {
        const n = Array.isArray(start) ? start.length : outs!.length
        values.handicap = true
        seats.start = Array.isArray(start) ? start.map(Number) : Array.from({ length: n }, () => Number(start) || 501)
        seats.finish = outs || Array.from({ length: n }, () => dout === false ? 'straight' : 'double')
      } else if (dout === false || (outs && outs[0] === 'straight')) {
        values.finish = 'straight'
        seats.finish = ['straight']
      }
      if (cfg.double_in === true) values.double_in = true
      return { values, seats }
    },
  },
  match501: {
    ...BASE,
    players: { min: 2, max: 2, def: 2 },
    playerRows: [{ row: 'checkout' }],
    match: [LEGS, STARTER],
    ranked: () => true,
    build: (mode, players, c) => ({ mode, cfg: { players, legs: c.values.legs, ranked: true, starter_mode: c.values.starter } }),
  },
  cricket: {
    ...BASE,
    players: { min: 1, max: 4, def: 2 },
    game: [
      // 2v2 shares one score per team: Cut-throat (points onto the others) has no meaning there,
      // and the engine plays it as Score — so it is not offered.
      { kind: 'seg', id: 'variant', label: 'Scoring', def: 'score', mirror: 'SETUP_CRICKET_VARIANT',
        choices: [{ v: 'score', label: 'Score' }, { v: 'noscore', label: 'No score' },
          { v: 'cutthroat', label: 'Cut-throat', when: (c) => !c.teams }] },
      { kind: 'seg', id: 'targets_mode', label: 'Numbers', def: 'standard',
        choices: [
          { v: 'standard', label: 'Standard (20–15)' },
          { v: 'random', label: 'Random' },
          { v: 'hidden', label: 'Hidden' },
        ] },
    ],
    build: (mode, players, c) => {
      const cfg: Record<string, unknown> = { players, variant: c.values.variant || 'score' }
      const tm = c.values.targets_mode || 'standard'
      if (tm !== 'standard') cfg.targets_mode = tm
      return { mode, cfg }
    },
  },
  around_the_clock: {
    ...BASE,
    game: [{ kind: 'seg', id: 'variant', label: 'Counts', def: 'any', mirror: 'SETUP_CLOCK_VARIANT',
      choices: [{ v: 'any', label: 'Any ring' }, { v: 'doubles', label: 'Doubles only' }] },
    pressureOpt('A visit with no hit steps back one number')],
    build: (mode, players, c) => ({ mode, cfg: pressed({ players, variant: c.values.variant || 'any' }, c) }),
  },
  treble20: {
    ...BASE,
    game: [{ kind: 'step', id: 'target', label: 'Target treble', min: 1, max: 20, def: 20,
      note: (c) => c.values.target === 20 ? '' : 'scores go to a separate leaderboard for T' + c.values.target }],
    build: (mode, players, c) => {
      const cfg: Record<string, unknown> = { players }
      if (c.values.target != null && Number(c.values.target) !== 20) cfg.target = Number(c.values.target)
      return { mode, cfg }
    },
  },
  treble20_until: {
    ...BASE,
    game: [
      { kind: 'seg', id: 'hits', label: 'Stop after', unit: 'trebles', def: 3,
        choices: [1, 3, 5, 10].map((v) => ({ v, label: String(v) })) },
      { kind: 'step', id: 'target', label: 'Target treble', min: 1, max: 20, def: 20,
        note: (c) => c.values.target === 20 ? '' : 'scores go to a separate leaderboard for T' + c.values.target },
    ],
    build: (mode, players, c) => {
      const cfg: Record<string, unknown> = { players, hits: c.values.hits }
      if (c.values.target != null && Number(c.values.target) !== 20) cfg.target = Number(c.values.target)
      return { mode, cfg }
    },
  },
  group_builder: {
    ...BASE,
    game: [{ kind: 'step', id: 'target', label: 'Target number', min: 1, max: 20, def: 20,
      note: (c) => c.values.target === 20 ? '' : 'scores go to a separate leaderboard for ' + c.values.target }],
    build: (mode, players, c) => {
      const cfg: Record<string, unknown> = { players }
      if (c.values.target != null && Number(c.values.target) !== 20) cfg.target = Number(c.values.target)
      return { mode, cfg }
    },
  },
  checkout_routes: {
    ...BASE,
    game: [
      { kind: 'step', id: 'rounds', label: 'Rounds', min: 1, max: 20, def: 3, persist: 'dt_route_rounds',
        note: (c) => c.values.rounds === 3 ? '' : 'the leaderboard is played at 3 rounds — this one is not ranked there' },
      { kind: 'text', id: 'routes', label: 'Own routes (optional)', def: '', persist: 'dt_routes',
        placeholder: 'D16,D8,D4; D20,D10,D5 (empty = the fixed ones)' },
    ],
    build: (mode, players, c) => {
      const cfg: Record<string, unknown> = { players, rounds: c.values.rounds }
      const txt = String(c.values.routes || '').trim()
      if (txt) {
        const routes = parseRoutes(txt)
        if (!routes) return { error: 'routes: 1–3 doubles each, D1–D20, separated by ; — e.g. D16,D8,D4; D20,D10,D5' }
        cfg.routes = routes
      }
      return { mode, cfg }
    },
  },
  checkout: {
    ...BASE,
    playerRows: [{ row: 'checkout' }],
    game: [pressureOpt('A missed checkout sends you back to the start')],
    build: (mode, players, c) => ({ mode, cfg: pressed(plain(players), c) }),
  },
  bobs_27: {
    ...BASE,
    game: [pressureOpt('Beat your best Bob’s 27, or take a forfeit at your weakest double')],
    build: (mode, players, c) => ({ mode, cfg: pressed(plain(players), c) }),
  },
  finishing50: { ...BASE, playerRows: [{ row: 'checkout' }] },
  party501: {
    ...BASE,
    players: { min: 2, max: Number.POSITIVE_INFINITY, def: 2 },
    seat: PARTY_SEAT,
    game: [
      // First on the sheet and always there: it decides how the game ends.
      { kind: 'toggle', id: 'catch_up', label: CATCH_UP.label, def: true,
        note: (c) => c.values.catch_up === false
          ? 'The game ends on the first finish'
          : 'After the first finish, everyone who has not thrown this round still gets their turn. The fewest darts win.' },
      // with two players the other one is second as soon as somebody wins
      { kind: 'toggle', id: 'places', label: 'Play for 2nd and 3rd place', def: false, when: (c) => c.n >= 3,
        note: (c) => c.values.places === true
          ? 'After the win the others play on, at most 3 rounds for each place. A place nobody takes goes by the points left.'
          : 'The game ends when the winner is known' },
      { kind: 'seg', id: 'start', label: 'Starting score', def: 501, choices: PARTY_STARTS,
        when: (c) => !handicapOn(c) },
      { kind: 'toggle', id: 'double_in', label: 'Double in', def: false, when: (c) => !handicapOn(c),
        note: () => 'Scoring starts on a double or the inner bull' },
      { kind: 'toggle', id: 'double_out', label: 'Double out', def: true, when: (c) => !handicapOn(c),
        note: (c) => c.values.double_out === false ? 'Any dart may finish' : 'The last dart is a double or the inner bull' },
      { kind: 'toggle', id: 'handicap', label: 'Handicap', def: true,
        note: (c) => c.values.handicap === false ? '' : 'Each player sets their own start, double in and double out' },
      { kind: 'toggle', id: 'skip', label: 'Skip player', def: true,
        note: (c) => c.values.skip === false
          ? 'No Skip player button during the game'
          : 'Shows a Skip player button — pass a turn before the first dart' },
    ],
    build: (mode, players, c) => {
      // the shared answers are every seat's default, so without Handicap no seat has one of its own
      const own = seatAnswersOf(PARTY_SEAT, handicapOn(c) ? c : { ...c, seats: {} })
      const ins = own.double_in.map((v) => v === 'on'), outs = own.double_out.map((v) => v === 'on')
      const cfg: Record<string, unknown> = { players, start: oneOrEach(own.start.map(Number)) }
      if (ins.some(Boolean)) cfg.double_in = oneOrEach(ins)
      if (!outs.every(Boolean)) cfg.double_out = oneOrEach(outs)
      if (players.length >= 3) cfg.places = c.values.places === true
      return { mode, cfg: { ...cfg, catch_up: c.values.catch_up !== false, skip: c.values.skip !== false } }
    },
  },
  gotcha: {
    ...BASE,
    players: { min: 2, max: 4, def: 2 },
    game: [{ kind: 'seg', id: 'target', label: 'Target', def: 301,
      choices: [{ v: 301, label: '301' }, { v: 501, label: '501' }] }],
    build: (mode, players, c) => ({
      mode, cfg: { players, target: Number(c.values.target) || 301 },
    }),
  },
  killer: {
    ...BASE,
    players: { min: 3, max: 4, def: 3 },
    // Numbers: Random | Weak-hand throw | Pick by hand. Claim
    // routes through the killer_claim opening phase; Pick asks each player's number (a seat option).
    seat: KILLER_SEAT,
    game: [
      { kind: 'seg', id: 'lives', label: 'Lives', def: 3,
        choices: [{ v: 3, label: '3' }, { v: 5, label: '5' }] },
      { kind: 'seg', id: 'assign', label: 'Numbers', def: 'random',
        choices: [
          { v: 'random', label: 'Random' },
          { v: 'claim', label: 'Weak-hand throw' },
          { v: 'pick', label: 'Pick by hand' },
        ] },
    ],
    build: (mode, players, c) => {
      const cfg: Record<string, unknown> = {
        players,
        lives: Number(c.values.lives) || 3,
        assign: c.values.assign || 'random',
      }
      if (c.values.assign === 'pick') cfg.numbers = seatAnswersOf(KILLER_SEAT, c).number.map(Number)
      return { mode, cfg }
    },
  },
  tictactoe: {
    ...BASE,
    players: { min: 2, max: 4, def: 2 },
    game: [{ kind: 'toggle', id: 'randomize', label: 'Random grid', def: false }],
    build: (mode, players, c) => {
      const cfg: Record<string, unknown> = { players }
      if (c.values.randomize === true) cfg.randomize = true
      return { mode, cfg }
    },
  },
  golf: {
    ...BASE,
    players: { min: 1, max: 4, def: 2 },
    game: [{ kind: 'seg', id: 'holes', label: 'Holes', def: 9,
      choices: [{ v: 9, label: '9' }, { v: 18, label: '18' }] }],
    build: (mode, players, c) => ({
      mode, cfg: { players, holes: Number(c.values.holes) || 9 },
    }),
  },
  beat_score: {
    ...BASE,
    players: { min: 2, max: 4, def: 2 },
    game: [{ kind: 'seg', id: 'lives', label: 'Lives', def: 3,
      choices: [{ v: 3, label: '3' }, { v: 5, label: '5' }] }],
    build: (mode, players, c) => ({
      mode, cfg: { players, lives: Number(c.values.lives) || 3 },
    }),
  },
  scram: {
    ...BASE,
    players: { min: 2, max: 4, def: 2 },
    game: [{ kind: 'seg', id: 'targets', label: 'Numbers', def: 'cricket',
      choices: [{ v: 'cricket', label: '15–20 + Bull' }, { v: 'all20', label: '1–20' }] }],
    build: (mode, players, c) => ({
      mode, cfg: { players, targets: c.values.targets === 'all20' ? 'all20' : 'cricket' },
    }),
  },
  pin_sniper: {
    ...BASE,
    players: { min: 2, max: 4, def: 2 },
    game: [{ kind: 'seg', id: 'rounds', label: 'Rounds', def: 5,
      choices: [{ v: 5, label: '5' }, { v: 9, label: '9' }] }],
    build: (mode, players, c) => ({
      mode, cfg: { players, rounds: Number(c.values.rounds) || 5 },
    }),
  },
}

for (const m of Object.keys(SETUPS)) {
  if (m !== 'match501' && !(OWN_TURN_ORDER as readonly string[]).includes(m)) SETUPS[m] = withStarter(SETUPS[m])
}
const PLAIN = withStarter(BASE)
export function setupFor(mode: string): ModeSetup { return SETUPS[mode] || PLAIN }

/** Every option of a mode, both cards.*/
export function allOpts(s: ModeSetup): Opt[] { return [...s.game, ...s.match] }

/** Clamp/validate one answer against its option; anything else falls back to the default.*/
export function coerce(o: Opt, v: unknown): string | number | boolean {
  if (o.kind === 'seg') {
    const hit = o.choices.find((c) => String(c.v) === String(v))
    return hit ? hit.v : o.def
  }
  if (o.kind === 'step') {
    const n = Number(v)
    return Number.isFinite(n) ? Math.max(o.min, Math.min(o.max, Math.round(n))) : o.def
  }
  if (o.kind === 'toggle') return typeof v === 'boolean' ? v : o.def
  return typeof v === 'string' ? v : o.def
}

/** The opening answers: defaults, then what this tablet remembers, then `given` (settings).*/
/** A played game's stored config as starting values: only options this mode has, and only values
 *  those options offer (a seg value outside its choices is dropped, not coerced to the default) —
 *  so a recent game's card opens setup as that game was played.*/
export function presetValues(s: ModeSetup, cfg: Record<string, unknown> | null | undefined): Values {
  const out: Values = {}
  if (!cfg) return out
  const extra = s.preset ? s.preset(cfg).values || {} : {}
  for (const o of allOpts(s)) {
    if (!(o.id in cfg) && !(o.id in extra)) continue
    const v = o.id in extra ? extra[o.id] : cfg[o.id]
    if (o.kind === 'seg' && !o.choices.some((c) => String(c.v) === String(v))) continue
    out[o.id] = coerce(o, v)
  }
  return out
}

/** A played game's per-player answers (a handicap's starts and outs), for presetValues' screen.*/
export function presetSeats(s: ModeSetup, cfg: Record<string, unknown> | null | undefined): SeatValues {
  if (!cfg || !s.preset) return {}
  return s.preset(cfg).seats || {}
}

export function initialValues(s: ModeSetup, stored: (key: string) => string | null, given: Values = {}): Values {
  const out: Values = {}
  for (const o of allOpts(s)) {
    let v: unknown = o.def
    if (o.persist) { const raw = stored(o.persist); if (raw !== null && raw !== '') v = raw }
    if (o.id in given) v = given[o.id]
    out[o.id] = coerce(o, v)
  }
  return out
}

export function shown(opts: Opt[], c: Ctx): Opt[] { return opts.filter((o) => !o.when || o.when(c)) }
/** What a player card shows: the per-player answers, then the profile rows.*/
export function playerRows(s: ModeSetup, c: Ctx): string[] {
  return [...seatOpts(s, c).map((o) => o.id), ...s.playerRows.filter((r) => !r.when || r.when(c)).map((r) => r.row)]
}

/** The choices of a control that hold now (a choice with `when` may give way: 2v2 Cut-throat).*/
export function shownChoices(o: { choices: Choice[] }, c: Ctx): Choice[] {
  return o.choices.filter((ch) => !ch.when || ch.when(c))
}

/** The answers with every choice the screen no longer offers put back to the option's default
 *  (2v2 turns Cut-throat into Score) — what both screens draw and what Start sends.*/
export function settle(s: ModeSetup, c: Ctx): Values {
  const out: Values = { ...c.values }
  for (const o of allOpts(s)) {
    if (o.kind !== 'seg') continue
    if (!shownChoices(o, c).some((ch) => String(ch.v) === String(out[o.id]))) out[o.id] = o.def
  }
  return out
}

/** The per-player options shown now, in card order.*/
export function seatOpts(s: ModeSetup, c: Ctx): SeatOpt[] {
  return s.seat.filter((o) => !o.when || o.when(c))
}

function seatAnswersOf(opts: SeatOpt[], c: Ctx): Record<string, (string | number)[]> {
  const out: Record<string, (string | number)[]> = {}
  for (const o of opts) {
    const given = (c.seats && c.seats[o.id]) || []
    const pick = (v: unknown) => o.choices.find((ch) => String(ch.v) === String(v))
    const row: (string | number | null)[] = []
    for (let i = 0; i < c.n; i++) {
      const hit = pick(given[i])
      row.push(hit && !(o.unique && row.includes(hit.v)) ? hit.v : null)
    }
    for (let i = 0; i < c.n; i++) {
      if (row[i] !== null) continue
      if (o.unique) row[i] = o.choices.find((ch) => !row.includes(ch.v))?.v ?? o.choices[0].v
      else row[i] = pick(o.def(c))?.v ?? o.choices[0].v
    }
    out[o.id] = row as (string | number)[]
  }
  return out
}

/** Every seat's answer for every per-player option of the mode, one per player: what was chosen
 *  when the option offers it, else the default — and for a `unique` option, a value an earlier
 *  seat holds is dropped and the gaps take the first free choices (Killer: D20, D19, …).*/
export function seatAnswers(s: ModeSetup, c: Ctx): Record<string, (string | number)[]> {
  return seatAnswersOf(s.seat, c)
}

const seatName = (name: string): string => name.trim().toLowerCase()

/** The answers of these players as `kept` has them: each under their name, so a new order or
 *  another player at the board never hands one player's rules to the next. A tablet's older memory
 *  is one list per option, by seat.*/
export function recallSeats(kept: SeatMemory | SeatValues | null | undefined, s: ModeSetup, players: string[]): SeatValues {
  if (!kept) return {}
  const by = (kept as SeatMemory).by
  if (!by || Array.isArray(by)) return { ...(kept as SeatValues) }
  return Object.fromEntries(s.seat.map((o) => [o.id, players.map((p) => by[seatName(p)]?.[o.id])]))
}

/** `kept` with what these players start on now; players not at the board keep theirs.*/
export function rememberSeats(kept: SeatMemory | SeatValues | null | undefined, s: ModeSetup, c: Ctx, players: string[]): SeatMemory {
  const answers = seatAnswers(s, c)
  const now = players.map((p, i) => [seatName(p), Object.fromEntries(s.seat.map((o) => [o.id, answers[o.id][i]]))])
  const old = (kept as SeatMemory | null | undefined)?.by
  return { by: { ...(old && !Array.isArray(old) ? old : {}), ...Object.fromEntries(now) } }
}

/** The choices seat `i` may take: its own and every one no other seat holds (a number
 *  another player has is not offered — it is never an error at Start).*/
export function seatChoices(o: SeatOpt, answers: (string | number)[], i: number): Choice[] {
  if (!o.unique) return o.choices
  const taken = new Set(answers.filter((_v, j) => j !== i).map(String))
  return o.choices.filter((ch) => !taken.has(String(ch.v)))
}
