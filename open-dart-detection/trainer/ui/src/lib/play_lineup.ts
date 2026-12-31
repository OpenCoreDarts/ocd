/**
 * Play lineup + shelf constants (pure). Used by panes/play.ts and unit tests.
 * Ordinary Play games cap at 4 players (2v2 pairing lives in play_teams.ts).
 * Party 501 has no player limit, so the lineup itself stores every checked name; each
 * shelf tile enforces its own max through shelfTileUnavailable().
 */
import type { Values } from './setup_schema.ts'

export const PLAY_CAP = 4
export const PLAY_LINEUP_KEY = 'dt_play_lineup'
export const PLAY_LAST_KEY = 'dt_play_last'

/** startGame opts for every Play launch — never hijack Trainer defaults.*/
export const PLAY_START_OPTS = { keepDefault: true, keepLastGame: true } as const
/** Every game the Play tab starts carries `origin: 'play'`: the board keeps it
 *  in the game's config, and Trainer's home leaves it out of its quick cards. Stats unchanged.*/
export function withPlayOrigin(cfg: Record<string, unknown>): Record<string, unknown> {
  return { ...cfg, origin: 'play' }
}
/** Every other start is Trainer's: a config without a tab gets `origin: 'trainer'`, so the board
 *  never has to guess a 3-4-player Trainer drill from its player count.*/
export function withOrigin(cfg: Record<string, unknown> | null | undefined): Record<string, unknown> {
  const c = cfg || {}
  return c.origin === 'play' || c.origin === 'trainer' ? { ...c } : { ...c, origin: 'trainer' }
}

export function playOptsKey(mode: string): string {
  return 'dt_play_opts_' + mode
}

/** Play's per-player answers for a mode (setup_schema seat options) — Play's memory only.*/
export function playSeatsKey(mode: string): string {
  return 'dt_play_seats_' + mode
}

/** Every start stores the whole sheet, untouched rows included. X01 answers stored while its sheet
 *  opened on 301 therefore say 301 where nobody chose it: answers without this mark are ignored.*/
const X01_OPTS_MARK = 'opens_on_501'

/** The answers Play remembers for a mode, as `stored` has them.*/
export function playOptsRemembered(mode: string, stored: Values | null): Values {
  return mode === 'x01' && !(stored && stored[X01_OPTS_MARK]) ? {} : { ...stored }
}
/** What Play stores for a mode.*/
export function playOptsStored(mode: string, values: Values): Values {
  return mode === 'x01' ? { ...values, [X01_OPTS_MARK]: true } : values
}

export function parseLineup(raw: string | null): string[] {
  if (!raw) return []
  try {
    const v = JSON.parse(raw)
    if (!Array.isArray(v)) return []
    const out: string[] = []
    const seen = new Set<string>()
    for (const x of v) {
      const n = String(x ?? '').trim()
      if (!n) continue
      const k = n.toLowerCase()
      if (seen.has(k)) continue
      seen.add(k)
      out.push(n)
    }
    return out
  } catch {
    return []
  }
}

export function serializeLineup(names: string[]): string {
  return JSON.stringify(parseLineup(JSON.stringify(names)))
}

/** Check / uncheck a name (order is throw order). The lineup itself has no cap; each shelf
 *  tile says why it is unavailable when the checked count is outside its own range. */
export function toggleLineup(
  lineup: string[],
  name: string,
): { lineup: string[]; toast: string | null } {
  const n = String(name ?? '').trim()
  if (!n) return { lineup: [...lineup], toast: null }
  const key = n.toLowerCase()
  const idx = lineup.findIndex(p => p.toLowerCase() === key)
  if (idx >= 0) {
    const next = lineup.slice(0, idx).concat(lineup.slice(idx + 1))
    return { lineup: next, toast: null }
  }
  return { lineup: [...lineup, n], toast: null }
}

/** Rotate throw order one step: [A,B,C] → [B,C,A].*/
export function rotateLineup(lineup: string[]): string[] {
  if (lineup.length < 2) return [...lineup]
  return [...lineup.slice(1), lineup[0]]
}

/** Fisher–Yates shuffle; inject rng for tests.*/
export function shuffleLineup(
  lineup: string[],
  rng: () => number = Math.random,
): string[] {
  const a = [...lineup]
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(rng() * (i + 1))
    const t = a[i]; a[i] = a[j]; a[j] = t
  }
  return a
}

export function clearLineup(): string[] {
  return []
}

import { canPairUp, formatNames, modesSupportTeams } from './play_teams.ts'

/** `opens`: the tile starts no game of its own, it takes the checked players there. */
export type ShelfTile = {
  mode: string; label: string; instant: boolean; minPlayers?: number; maxPlayers?: number; opens?: 'tournament'
}

/** Primary shelf — 7 MultiPlayer-capable modes.*/
export const PRIMARY_SHELF: ShelfTile[] = [
  { mode: 'x01', label: 'X01', instant: false },
  { mode: 'cricket', label: 'Cricket', instant: false },
  { mode: 'around_the_clock', label: 'Around the Clock', instant: false },
  { mode: 'shanghai', label: 'Shanghai', instant: true },
  { mode: 'count_up', label: 'Count-Up', instant: true },
  { mode: 'bermuda', label: 'Bermuda', instant: true },
  { mode: 'hs3', label: 'High Score 3', instant: true },
]

/** Secondary expander — remaining MultiPlayer modes.*/
export const SECONDARY_SHELF: ShelfTile[] = [
  { mode: 'bobs_27', label: "Bob's 27", instant: true },
  { mode: 'jdc', label: 'JDC', instant: true },
  { mode: 'treble20', label: 'Treble 20', instant: false },
  { mode: 'treble20_until', label: 'Treble 20 Until', instant: false },
  { mode: 'around_the_world', label: 'Around the World', instant: true },
  { mode: 'checkout', label: 'Checkout', instant: true },
  { mode: 'finishing50', label: 'Finishing 50', instant: true },
  { mode: 'checkout_routes', label: 'Checkout Routes', instant: false },
  { mode: 'group_builder', label: 'Group Builder', instant: false },
]

/** Party shelf — Play-native only; HIDDEN from Trainer home.*/
export const PARTY_SHELF: ShelfTile[] = [
  { mode: 'party501', label: 'Party 501', instant: false, minPlayers: 2, maxPlayers: Infinity },
  // 16 is what one open pool takes
  { mode: 'party_tournament', label: 'Party Tournament', instant: false, minPlayers: 4, maxPlayers: 16, opens: 'tournament' },
  { mode: 'gotcha', label: 'Gotcha', instant: false, minPlayers: 2 },
  { mode: 'killer', label: 'Killer', instant: false, minPlayers: 3 },
  { mode: 'tictactoe', label: 'Tic-Tac-Toe', instant: false, minPlayers: 2 },
  { mode: 'golf', label: 'Golf', instant: false, minPlayers: 1 },
  { mode: 'pin_sniper', label: 'Closest to the Pin', instant: false, minPlayers: 2 },
  { mode: 'beat_score', label: 'Beat the Score', instant: false, minPlayers: 2 },
  { mode: 'scram', label: 'Scram', instant: false, minPlayers: 2 },
]

/** Head-to-head modes: two sides, so 2 players or 2v2 Teams (never 3, never a 4-player free-for-all).*/
const TWO_SIDES = new Set(['tictactoe', 'scram'])

/**
 * Why a shelf tile cannot start for the current `(playerCount, teamsMode)`, or
 * `null` when playable. Single source of truth for grey-out state AND tap guard.
*/
export function shelfTileUnavailable(
  t: ShelfTile,
  playerCount: number,
  teamsMode: boolean,
): string | null {
  if (playerCount < 1) return 'Check at least 1 player above'
  const teamsActive = teamsMode && canPairUp(playerCount)
  if (teamsActive && t.opens !== 'tournament') {          // a tournament has its own doubles
    return modesSupportTeams(t.mode, playerCount)
      ? null
      : (t.label + ' is free-for-all — switch to ' + formatNames(playerCount).alone)
  }
  if (TWO_SIDES.has(t.mode) && playerCount !== 2) {
    return t.label + ' needs 2 players or 2v2 Teams'
  }
  const need = t.minPlayers || 1
  const max = t.maxPlayers ?? PLAY_CAP
  if (playerCount > max) {
    return t.label + ' needs ' + need + '–' + max + ' players — uncheck some in Play'
  }
  if (playerCount < need) {
    return t.label + ' needs ' + need + (max === Infinity ? '+ players' : '–' + max + ' players')
  }
  return null
}

/** Short requirement label for the under-list summary line.*/
function requirementTag(t: ShelfTile): string {
  if (TWO_SIDES.has(t.mode)) return '2p or 2v2 Teams'
  const need = t.minPlayers || 1
  const max = t.maxPlayers ?? PLAY_CAP
  return max === Infinity ? need + '+p' : need + '–' + max + 'p'
}

/**
 * Explanation line rendered under a Play shelf when one or more of its tiles are
 * greyed out for the current `(playerCount, teamsMode)`; `''` when all are playable.
*/
export function shelfWhyText(
  tiles: ShelfTile[],
  playerCount: number,
  teamsMode: boolean,
): string {
  const blocked = tiles.filter(t => shelfTileUnavailable(t, playerCount, teamsMode) !== null)
  if (!blocked.length) return ''
  if (playerCount < 1) return 'Check at least 1 player above to start a game.'
  if (teamsMode && canPairUp(playerCount)) {
    const { alone, teams } = formatNames(playerCount)
    const games = (playerCount === 4 ? 'X01, Cricket, Tic-Tac-Toe, Scram, ' : '') + 'Party 501 and Party Tournament'
    return teams + ' play ' + games + ' — switch to ' + alone + ' for free-for-all games.'
  }
  const who = playerCount === 1 ? '1 player' : (playerCount + ' players')
  const items = blocked.map(t => `${t.label} (${requirementTag(t)})`).join(' · ')
  return `Unavailable for ${who}: ${items}.`
}

/** Persist dt_last_game only when not a Play launch.*/
export function shouldWriteDtLastGame(opts: { keepLastGame?: boolean }): boolean {
  return opts.keepLastGame !== true
}

/** Players who need a Save-ID nudge after a Play game (Stats ON, no ID).*/
export function saveIdNudgeNames(
  players: string[],
  statsOff: boolean[] | null | undefined,
  claimed: Record<string, boolean>,
): string[] {
  const out: string[] = []
  for (let i = 0; i < players.length; i++) {
    const p = players[i]
    if (!p) continue
    if (statsOff && statsOff[i]) continue
    if (claimed[p.toLowerCase()]) continue
    out.push(p)
  }
  return out
}

/** Per-seat "not saved to stats" when that seat (or whole game) was untracked.*/
export function seatNotSaved(
  index: number,
  tracked: boolean | null | undefined,
  statsOff: boolean[] | null | undefined,
): boolean {
  if (tracked === false) return true
  if (statsOff && statsOff[index]) return true
  return false
}
