/**
 * Play 2v2 Teams — pairing helpers + scorecard HTML.
 * Pure: unit-tested under node --test; panes/play + app/render consume these.
*/

import { visitText } from '../matchview/visit_text.ts'

export type TeamPair = [string, string]
export type Teams = [TeamPair, TeamPair]

export const TEAM_LABELS = ['Team A', 'Team B'] as const

/** Modes that accept config.teams.*/
export function modesSupportTeams(mode: string): boolean {
  return mode === 'x01' || mode === 'cricket' || mode === 'match501' || mode === 'tictactoe'
    || mode === 'scram'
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
 * → teams [[A1, A2], [B1, B2]].
*/
export function teamsFromLineup(lineup: string[]): Teams | null {
  if (!Array.isArray(lineup) || lineup.length !== 4) return null
  const [a1, b1, a2, b2] = lineup.map(n => String(n ?? '').trim())
  if (!a1 || !b1 || !a2 || !b2) return null
  const keys = [a1, b1, a2, b2].map(n => n.toLowerCase())
  if (new Set(keys).size !== 4) return null
  return [[a1, a2], [b1, b2]]
}

/** Canonical throw order A1 → B1 → A2 → B2.*/
export function throwOrderFromTeams(teams: Teams): string[] {
  const [[a1, a2], [b1, b2]] = teams
  return [a1, b1, a2, b2]
}

/**
 * Cycle the three pairings of four players, keeping A1 fixed as Team A opener.
 * Rotates the other three so each becomes A1's partner once before repeating.
*/
export function swapPartners(teams: Teams): Teams {
  const [[a1, a2], [b1, b2]] = teams
  const others = [a2, b1, b2]
  const rotated = [others[1], others[2], others[0]] as [string, string, string]
  return [[a1, rotated[0]], [rotated[1], rotated[2]]]
}

/** Shuffle lineup then form the default alternating pairing.*/
export function randomTeams(
  lineup: string[],
  rng: () => number = Math.random,
): Teams | null {
  if (!Array.isArray(lineup) || lineup.length !== 4) return null
  const a = lineup.map(n => String(n ?? '').trim()).filter(Boolean)
  if (a.length !== 4) return null
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(rng() * (i + 1))
    const t = a[i]; a[i] = a[j]; a[j] = t
  }
  return teamsFromLineup(a)
}

export function teamSideLabel(side: number): string {
  return TEAM_LABELS[side === 1 ? 1 : 0]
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
  next.teams = [list(teams[0]), list(teams[1])]
  next.players = throwOrderFromTeams(teams)
  // Ranked + teams is refused by the server — never send both.
  if (next.ranked === true) next.ranked = false
  return next
}

function list(pair: TeamPair): string[] {
  return [pair[0], pair[1]]
}

/** Escape for HTML text / attributes (same shape as lib/dom esc).*/
export function escTeam(s: unknown): string {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

/**
 * One team scorecard — 1v1 typography via .pcards[data-n="2"].
 * Active thrower · Team X on the name row; partner quietly underneath.
*/
export function teamScorecardHtml(args: {
  side: number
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
  const partner = args.players.find(p => p !== args.thrower) || args.players[1] || ''
  const team = teamSideLabel(args.side)
  const nameBlock = args.active && args.thrower
    ? ('<div class="pcard-name sc-name truncate">'
      + escTeam(args.thrower) + ' · ' + escTeam(team) + '</div>'
      + (partner
        ? '<div class="pcard-partner sc-meta">+ ' + escTeam(partner) + '</div>'
        : ''))
    : ('<div class="pcard-name sc-name truncate">' + escTeam(team) + '</div>'
      + '<div class="pcard-partner sc-meta">' + escTeam(args.players.join(' + ')) + '</div>')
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
    + '" style="background:' + args.accent + ';color:' + args.ink + '"' + tap + '>'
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
      side,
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
      + (L ? (' ' + L.map(x => escTeam(x)).join('–')) : '') + '!')
    // the format once, before the first dart; whose turn is the card's (it names the thrower) and
    // the status cell's 
    : args.fresh ? (rk + (args.legsToWin != null ? 'first to ' + escTeam(args.legsToWin) : '')) : ''
  return '<div class="pcards" data-n="2" data-teams="1">' + cards + '</div>'
    + (foot ? '<div class="mb-line mb-note text-center text-accent-text">' + foot + '</div>' : '')
}

/** Cricket 2v2 — two mark rows (per_team), active thrower named in the seat cell.*/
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
    const thrower = active && args.displayPlayer
      ? ('<b>' + escTeam(args.displayPlayer) + ' · ' + escTeam(teamSideLabel(side)) + '</b>'
        + '<div class="cr-partner">+ '
        + escTeam(teams[side].find(p => p !== args.displayPlayer) || '') + '</div>')
      : escTeam(teams[side].join(' + '))
    const marks = ps.marks || []
    const closed = ps.closed || []
    return '<tr' + (active ? ' class="cr-on"' : '') + '>'
      + '<td class="cr-name" style="' + base + '">' + thrower + '</td>'
      + args.targets.map((t, j) => {
        const hid = t === '?'
        const cellBase = base + (hid ? 'opacity:0.4;' : '') + 'border-right:1px solid ' + hl + ';'
        return '<td class="cr-m" style="' + cellBase + '">'
          + (hid ? '' : args.markCell(marks[j] || 0, !!closed[j])) + '</td>'
      }).join('')
      + '<td class="cr-pts" style="' + base + '">' + escTeam(pts) + '</td></tr>'
  }).join('')
  const table = '<div class="cr-wrap"><table class="cr">' + head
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
