/**
 * Play in teams of two — pairing helpers + scorecard HTML. Two teams (2v2) in the games that know
 * teams, up to five pairs in Party 501.
 * Pure: unit-tested under node --test; panes/play + app/render consume these.
*/

import { visitText } from '../matchview/visit_text.ts'
import { cardPaint } from './turn_ring.ts'
import { pairHtml } from './pair_cards.ts'
import { wonLegs } from './labels.ts'

export type TeamPair = [string, string]
export type Teams = TeamPair[]

/** The most players that can be sorted into pairs (trainer/games/party501_pairs.py MOST_PAIRS).*/
const PAIRS_CAP = 10

/** Modes that accept config.teams. Two teams, but Party 501 takes three to five pairs too.*/
export function modesSupportTeams(mode: string, players = 4): boolean {
  return mode === 'party501' || (players === 4 && (mode === 'x01' || mode === 'cricket' || mode === 'match501'
    || mode === 'tictactoe' || mode === 'scram'))
}

/** This many checked players can be sorted into teams of two.*/
export function canPairUp(players: number): boolean {
  return players >= 4 && players <= PAIRS_CAP && players % 2 === 0
}

/** The two answers above the shelf: everybody alone, or in teams.*/
export function formatNames(players: number): { alone: string; teams: string } {
  return { alone: players + ' Players', teams: players === 4 ? '2v2 Teams' : players / 2 + ' Pairs' }
}

/**
 * Cricket Cut-throat is coerced to Score when teams are set.
 * Never offer a choice the board ignores — hide it in 2v2 opts.
*/
export function cricketVariantAllowedUnderTeams(variant: unknown, teamsOn: boolean): boolean {
  if (!teamsOn) return true
  return String(variant) !== 'cutthroat'
}

/** Stored / selected variant → what 2v2 Cricket actually plays.*/
export function coerceCricketVariantForTeams(variant: unknown, teamsOn: boolean): string {
  const v = String(variant ?? 'score') || 'score'
  if (teamsOn && v === 'cutthroat') return 'score'
  return v
}

/** Filter cricket Scoring seg choices when Teams mode is on.*/
export function filterCricketVariantChoices<T extends { v: unknown }>(
  choices: readonly T[],
  teamsOn: boolean,
): T[] {
  if (!teamsOn) return [...choices]
  return choices.filter(ch => cricketVariantAllowedUnderTeams(ch.v, true))
}

/**
 * Default pairing from throw-order lineup [A1, B1, A2, B2]
 * → teams [[A1, A2], [B1, B2]], and the same for more pairs.
*/
export function teamsFromLineup(lineup: string[]): Teams | null {
  if (!Array.isArray(lineup) || !canPairUp(lineup.length)) return null
  const names = lineup.map(n => String(n ?? '').trim())
  if (names.some(n => !n) || new Set(names.map(n => n.toLowerCase())).size !== names.length) return null
  const half = names.length / 2
  return names.slice(0, half).map((first, i) => [first, names[half + i]!])
}

/** Canonical throw order: every team's first player (A1 → B1 → …), then the partners.*/
export function throwOrderFromTeams(teams: Teams): string[] {
  return [...teams.map(t => t[0]), ...teams.map(t => t[1])]
}

/**
 * The next pairing. A1 stays the first team's opener and everybody else moves one place round the
 * table (a round robin), so nobody gets the same partner twice before everybody has had each other:
 * three pairings with four players, five with six.
*/
export function swapPartners(teams: Teams): Teams {
  const last = 2 * teams.length - 2
  const ring: string[] = new Array(last + 1)
  teams.forEach(([a, b], i) => { if (i) ring[i] = a; ring[i ? last + 1 - i : 0] = b })
  const next = [...ring.slice(1), ring[0]!]
  return teams.map(([a], i) => i ? [next[i]!, next[last + 1 - i]!] : [a, next[0]!])
}

/** Shuffle lineup then form the default alternating pairing.*/
export function randomTeams(
  lineup: string[],
  rng: () => number = Math.random,
): Teams | null {
  if (!Array.isArray(lineup) || !canPairUp(lineup.length)) return null
  const a = lineup.map(n => String(n ?? '').trim()).filter(Boolean)
  if (a.length !== lineup.length) return null
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(rng() * (i + 1))
    const t = a[i]; a[i] = a[j]; a[j] = t
  }
  return teamsFromLineup(a)
}

export function teamSideLabel(side: number): string {
  return 'Team ' + 'ABCDE'.charAt(side)
}

/** "Ann + Cat" for a winning side; empty when unknown.*/
export function teamWinLabel(
  teams: unknown,
  winnerTeam: unknown,
  fallbackWinner?: string | null,
): string {
  if (Array.isArray(teams) && teams.length === 2
      && winnerTeam != null && winnerTeam !== ''
      && Number.isInteger(Number(winnerTeam))) {
    const side = teams[Number(winnerTeam)]
    if (Array.isArray(side) && side.length >= 2) {
      return String(side[0]) + ' + ' + String(side[1])
    }
  }
  return fallbackWinner ? String(fallbackWinner) : ''
}

/** Attach teams + canonical players onto a launch config (mutates a copy).*/
export function withTeamsConfig(
  cfg: Record<string, unknown>,
  teams: Teams,
): Record<string, unknown> {
  const next = { ...cfg }
  next.teams = teams.map(pair => [...pair])
  next.players = throwOrderFromTeams(teams)
  // Ranked + teams is refused by the server — never send both.
  if (next.ranked === true) next.ranked = false
  return next
}

/** Escape for HTML text / attributes (same shape as lib/dom esc).*/
export function escTeam(s: unknown): string {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

/** One team's score card: the same card a pair has in Party 501, both names on it.*/
export function teamScorecardHtml(args: {
  players: string[]
  score: string | number
  active: boolean
  thrower: string | null
  accent: string
  ink: string
  visitPts?: number
  legs?: number | null
  meta?: string
  tapSeat?: number | null
}): string {
  const nameBlock = '<div class="pcard-name sc-name truncate">'
    + pairHtml(args.players, args.active ? args.thrower : null) + '</div>'
  const legs = (args.legs != null && args.legs !== undefined)
    ? '<div class="sc-legs">(' + escTeam(args.legs) + ')</div>' : ''
  const visit = (args.active && args.visitPts && args.visitPts > 0)
    ? '<div class="sc-visit">' + visitText(args.visitPts) + '</div>' : ''
  const meta = args.meta ? '<div class="mp-avg sc-meta">' + args.meta + '</div>' : ''
  const tap = (args.tapSeat != null && args.tapSeat >= 0)
    ? ' data-vs-seat="' + args.tapSeat + '" role="button" tabindex="0"'
      + ' aria-label="' + escTeam(args.players.join(' + ')) + ': show the visits of this leg"'
    : ''
  return '<div class="pcard sc-card' + (args.active ? ' is-turn' : ' is-waiting')
    + '" style="' + cardPaint(args.accent, args.ink) + '"' + tap + '>'
    + nameBlock + legs
    + '<div class="pcard-score sc-score">' + escTeam(args.score) + '</div>'
    + visit + meta + '</div>'
}

/** Live 2v2 X01 / match501 board — two team cards.*/
export function paintTeamsX01Html(args: {
  teams: string[][]
  remaining: Array<string | number>
  legs?: number[] | null
  legsToWin?: number | null
  displayTeam: number | null
  displayPlayer: string | null
  isOver: boolean
  winnerTeam?: number | null
  winner?: string | null
  visitPts?: number
  accents: [string, string]
  inks: [string, string]
  chalkSeats?: [number | null, number | null]
  ranked?: boolean
  /** No dart thrown yet: the one time the format line shows.*/
  fresh?: boolean
}): string {
  const teams = args.teams as Teams
  const rem = args.remaining || [0, 0]
  const L = args.legs || null
  const anyLeg = !!(L && L.some(x => Number(x) > 0))
  const cards = [0, 1].map(side => {
    const on = !args.isOver && args.displayTeam === side
    return teamScorecardHtml({
      players: teams[side],
      score: rem[side] ?? '',
      active: on,
      thrower: on ? args.displayPlayer : null,
      accent: args.accents[side],
      ink: args.inks[side],
      visitPts: on ? (args.visitPts || 0) : 0,
      legs: anyLeg && L ? L[side] : null,
      tapSeat: args.chalkSeats ? args.chalkSeats[side] : side,
    })
  }).join('')
  const win = teamWinLabel(teams, args.winnerTeam, args.winner)
  const rk = args.ranked
    ? '<span class="px-1.5 rounded-theme bg-ok-soft text-ok-text text-xs">RANKED</span> '
    : '<span class="px-1.5 rounded-theme bg-accent-soft text-accent-text text-xs">FRIENDLY</span> '
  const foot = args.isOver
    ? (rk + '🏆 ' + escTeam(win) + ' wins'
      + (L ? (' ' + wonLegs(L)) : '') + '!')
    // the format once, before the first dart; whose turn is the card's (it names the thrower) and
    // the status cell's 
    : args.fresh ? (rk + (args.legsToWin != null ? 'first to ' + escTeam(args.legsToWin) : '')) : ''
  return '<div class="pcards" data-n="2" data-pairs="1">' + cards + '</div>'
    + (foot ? '<div class="mb-line mb-note text-center text-accent-text">' + foot + '</div>' : '')
}

/** Cricket 2v2 — two mark rows (per_team), the pair in the first cell, the thrower in full ink.*/
export function paintTeamsCricketHtml(args: {
  teams: string[][]
  targets: string[]
  perTeam: Array<{
    marks?: number[]
    closed?: boolean[]
    points?: number
    closed_count?: number
  }>
  variant: string
  displayTeam: number | null
  displayPlayer: string | null
  isOver: boolean
  winnerTeam?: number | null
  winner?: string | null
  accents: [string, string]
  inks: [string, string]
  hairlines: [string, string]
  markCell: (marks: number, closed: boolean) => string
  /** No dart thrown yet: the one time the format line shows.*/
  fresh?: boolean
}): string {
  const teams = args.teams as Teams
  const vlab = args.variant === 'noscore' ? 'no-score'
    : args.variant === 'cutthroat' ? 'cut-throat' : 'score'
  const head = '<thead><tr><th class="cr-name"></th>'
    + args.targets.map(t => '<th>' + escTeam(t) + '</th>').join('')
    + '<th class="cr-pts"></th></tr></thead>'
  const rows = [0, 1].map(side => {
    const ps = args.perTeam[side] || {}
    const active = !args.isOver && args.displayTeam === side
    const pts = (args.variant === 'noscore')
      ? ((ps.closed_count || 0) + '/7')
      : (ps.points != null ? ps.points : 0)
    const ac = args.accents[side]
    const ink = args.inks[side]
    const hl = args.hairlines[side]
    const base = 'background:' + ac + ';color:' + ink + ';'
    const marks = ps.marks || []
    const closed = ps.closed || []
    return '<tr' + (active ? ' class="cr-on"' : '') + '>'
      + '<td class="cr-name" style="' + base + '">' + pairHtml(teams[side], active ? args.displayPlayer : null) + '</td>'
      + args.targets.map((t, j) => {
        const hid = t === '?'
        const cellBase = base + (hid ? 'opacity:0.4;' : '') + 'border-right:1px solid ' + hl + ';'
        return '<td class="cr-m" style="' + cellBase + '">'
          + (hid ? '' : args.markCell(marks[j] || 0, !!closed[j])) + '</td>'
      }).join('')
      + '<td class="cr-pts" style="' + base + '">' + escTeam(pts) + '</td></tr>'
  }).join('')
  const table = '<div class="cr-wrap"><table class="cr" data-pairs="1">' + head
    + '<tbody>' + rows + '</tbody></table></div>'
  const win = teamWinLabel(teams, args.winnerTeam, args.winner)
  const foot = args.isOver
    ? ('<div class="mb-line text-center text-accent-text">🏆 ' + escTeam(win)
      + ' wins · ' + escTeam(vlab) + '</div>')
    // the format once, before the first dart; the thrower is named in their row, the marks are
    // in the ? rules
    : args.fresh ? '<div class="mb-line mb-note text-center text-ink-muted">' + escTeam(vlab) + ' cricket</div>' : ''
  return table + foot
}
