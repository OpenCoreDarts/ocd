/**
 * Who plays whom, drawn: the board's plan of a tournament (groups, bracket, pairs) as one picture,
 * the same before the start and while it is played. The board knows the formats; this file knows
 * none of them. Pure: strings in, markup out.
 */
import { esc } from './dom.ts'
import { legsLabel } from './tournament_setup.ts'
import { matchesText, span, waitText, whole, type Estimate } from './tournament_time.ts'

/** A seat nobody is in yet is null and says where its player comes from ("Winner of 3").
 *  A row with a note instead of a number is no match: a bye, or a place nobody has to play for. */
export interface Fixture {
  id?: string; n?: number; a: string | null; b?: string | null; a_from?: string; b_from?: string
  legs?: number; label?: string; note?: string
  /** Doubles: who plays with a and with b. */
  a2?: string | null; b2?: string | null
}
export interface Round { title: string; matches: Fixture[] }
export interface Section {
  title: string; kind: 'group' | 'bracket' | 'rounds' | 'places' | 'pairs'; players?: string[]; rounds: Round[]
}
/** What POST /tournament/preview answers and GET /tournament/{tid} carries as `plan`. */
export interface Fixtures { matches: number; games: [number, number]; sections: Section[] }
export interface Played { winner: string; legs?: [number, number] | number[] }
export interface TableRow { entrant: string; rank: number; wins: number; losses: number; leg_diff: number }
export interface Look {
  name: (id: string) => string
  /** Before the start: the names are keys, and `picked` is the one tapped. */
  keys?: boolean
  picked?: string | null
  results?: Record<string, Played>
  /** The groups' tables, in the order of the groups. */
  tables?: TableRow[][]
  /** The match on the board now. */
  live?: string | null
  /** The key of a match that can be started, or ''. */
  start?: (id: string) => string
}

export const gamesText = ([min, max]: [number, number] | number[]): string =>
  (min === max ? String(min) : min + '–' + max) + (max === 1 ? ' game each' : ' games each')

export function drawLine(players: number, matches: number, games: [number, number], e: Estimate | null): string {
  return [players + ' players', matchesText(matches), gamesText(games),
    e ? 'about ' + span(e.avgMin) : '', e ? waitText(e) : ''].filter(Boolean).map(whole).join(' · ')
}

export function shuffled<T>(list: T[], random: () => number = Math.random): T[] {
  const out = [...list]
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(random() * (i + 1))
    ;[out[i], out[j]] = [out[j], out[i]]
  }
  return out
}
export const swapped = <T>(list: T[], a: T, b: T): T[] => list.map((x) => x === a ? b : x === b ? a : x)

/** Are two matches of this round joined to one of the next? The two semi-finals also lead to two:
 *  the final and the match for the place under it. */
export function joined(rounds: Round[], r: number): boolean {
  const here = rounds[r].matches.length, next = rounds[r + 1]?.matches || []
  return !!next.length && (here === 2 * next.length || (here === 2 && next.length === 2 && !!next[1].label))
}

/** The groups alone, or everything that comes after them. */
export const finalsPart = (f: Fixtures, finals: boolean): Fixtures =>
  ({ ...f, sections: f.sections.filter((s) => (s.kind !== 'group') === finals) })

/** "Match 7 of 20 · Group A" */
export function whereText(f: Fixtures | null | undefined, id: string): string {
  for (const s of f?.sections || []) {
    for (const r of s.rounds) {
      const m = r.matches.find((x) => x.id === id)
      if (!m || !m.n) continue
      const where = m.label || (f!.sections.length > 1 ? s.title : r.title)
      return 'Match ' + m.n + ' of ' + f!.matches + (where ? ' · ' + where : '')
    }
  }
  return ''
}

const legsOf = (m: Fixture, s: Section): string => [m.label && m.label !== s.title ? m.label : '', m.legs ? legsLabel(m.legs) : ''].filter(Boolean).join(' · ')

/** [a's legs, b's legs], both '' without a result; a walkover has no legs. */
function score(m: Fixture, res: Played | undefined): { legs: [string, string]; walkover: boolean } {
  const [won, lost] = res?.legs || [0, 0]
  if (!res || (!won && !lost)) return { legs: ['', ''], walkover: !!res }
  return { legs: res.winner === m.a || res.winner === m.a2 ? [String(won), String(lost)] : [String(lost), String(won)], walkover: false }
}

function seat(id: string | null | undefined, from: string | undefined, res: Played | undefined, look: Look, key: boolean): string {
  if (!id) return '<span class="tp-from">' + esc(from || 'open') + '</span>'
  if (key) return nameKey(id, look)
  const how = res ? (res.winner === id ? ' tp-won' : ' tp-lost') : ''
  return '<span class="tp-name' + how + '">' + esc(look.name(id)) + '</span>'
}
const nameKey = (id: string, look: Look): string =>
  '<button type="button" class="tp-key" data-swap="' + esc(id) + '" aria-pressed="' + (look.picked === id) + '">'
  + esc(look.name(id)) + '</button>'

const LIVE = '<span class="tp-live">on the board now</span>'

/** One side of a line: a player, or a pair. Its winner is named by one of the two. */
function sideHtml(one: string | null | undefined, two: string | null | undefined, from: string | undefined, res: Played | undefined, look: Look): string {
  if (!two) return seat(one, from, res, look, false)
  const won = res?.winner === one || res?.winner === two
  return [one, two].map((id) => seat(id, undefined, res && { ...res, winner: won ? id! : '' }, look, false))
    .join(' <span class="tp-from">+</span> ')
}

/** One match in one line: a group, a list of pairs, the places without semi-finals. */
function rowHtml(m: Fixture, sec: Section, look: Look): string {
  const id = m.id || '', res = look.results?.[id], s = score(m, res), cap = legsOf(m, sec)
  const end = m.note ? '<span class="tp-from">' + esc(m.note) + '</span>'
    : res ? '<span class="tp-res">' + (s.walkover ? 'walkover' : s.legs.join('–')) + '</span>'
      : look.live === id ? LIVE : look.start?.(id) || ''
  return '<div class="tp-row" data-match="' + esc(id) + '"><span class="tp-n">' + (m.n || '') + '</span><span class="tp-pair">'
    + (cap ? '<span class="tp-cap">' + esc(cap) + '</span>' : '')
    + sideHtml(m.a, m.a2, m.a_from, res, look)
    + (m.note ? '' : ' <span class="tp-from">–</span> ' + sideHtml(m.b, m.b2, m.b_from, res, look))
    + '</span>' + end + '</div>'
}

/** One match of a bracket: a card with a line for each player. */
function cardHtml(m: Fixture, sec: Section, look: Look, first: boolean): string {
  const id = m.id || '', res = look.results?.[id], s = score(m, res), keys = !!look.keys && first
  const line = (who: string | null | undefined, from: string | undefined, end: string) =>
    '<div class="tp-seat">' + seat(who, from, res, look, keys) + (end ? '<span class="tp-res">' + esc(end) + '</span>' : '') + '</div>'
  if (m.note) return '<div class="tp-card tp-bye" data-match="' + esc(id) + '">' + line(m.a, m.a_from, m.note) + '</div>'
  const cap = legsOf(m, sec)
  const foot = res ? '' : look.live === id ? LIVE : look.start?.(id) || ''
  return '<div class="tp-card" data-match="' + esc(id) + '"><div class="tp-cap">' + [m.n ? 'Match ' + m.n : '', esc(cap), s.walkover ? 'walkover' : '']
      .filter(Boolean).join(' · ') + '</div>'
    + line(m.a, m.a_from, s.legs[0]) + line(m.b, m.b_from, s.legs[1]) + foot + '</div>'
}

const roundTitle = (r: Round, s: Section): string => r.title && r.title !== s.title ? '<div class="tp-round">' + esc(r.title) + '</div>' : ''

function bracketHtml(s: Section, look: Look): string {
  const most = Math.max(...s.rounds.map((r) => r.matches.length))
  const tree = s.kind === 'bracket' && s.rounds.length <= 5 && s.rounds.every((r) => most % r.matches.length === 0)
  return '<div class="' + (tree ? 'tp-tree' : 'tp-rounds') + '">' + s.rounds.map((r, i) =>
    '<div class="tp-col' + (tree && joined(s.rounds, i) ? ' tp-joined' : '') + (tree && i && joined(s.rounds, i - 1) ? ' tp-after' : '') + '">'
    + (tree && !r.title ? '<div class="tp-round" aria-hidden="true">&nbsp;</div>' : roundTitle(r, s))
    + '<div class="tp-spots">' + r.matches.map((m) => '<div class="tp-spot">' + cardHtml(m, s, look, i === 0) + '</div>').join('')
    + '</div></div>').join('') + '</div>'
}

const GRID = 'tp-table'
const signed = (d: number): string => (d > 0 ? '+' : d < 0 ? '−' : '') + Math.abs(d)
function tableHtml(rows: TableRow[], look: Look): string {
  return '<div class="' + GRID + ' tp-from"><span></span><span>Player</span><span>W–L</span><span>+/−</span></div>'
    + rows.map((r) => '<div class="' + GRID + '"><span class="tp-n">' + r.rank + '</span><span class="tp-name">'
      + esc(look.name(r.entrant)) + '</span><span>' + r.wins + '–' + r.losses + '</span><span>' + signed(r.leg_diff)
      + '</span></div>').join('')
}

function sectionHtml(s: Section, look: Look, table: TableRow[] | undefined): string {
  const list = s.kind !== 'bracket' && s.kind !== 'rounds'
  const names = table?.length ? '<div class="tp-tbl">' + tableHtml(table, look) + '</div>'
    : look.keys && s.players ? '<div class="tp-names">' + s.players.map((id) => nameKey(id, look)).join('') + '</div>' : ''
  return '<section class="su-card tp-sec"><h3 class="su-h">' + esc(s.title) + '</h3>' + names
    + (list ? s.rounds.map((r) => '<div class="tp-rows">' + roundTitle(r, s) + r.matches.map((m) => rowHtml(m, s, look)).join('') + '</div>').join('')
      : bracketHtml(s, look)) + '</section>'
}

export function fixturesHtml(f: Fixtures, look: Look): string {
  let group = 0
  const parts = f.sections.map((s) => ({ s, html: sectionHtml(s, look, s.kind === 'group' ? look.tables?.[group++] : undefined) }))
  const pair = parts.filter((p) => p.s.kind === 'group')
  const rest = parts.filter((p) => p.s.kind !== 'group').map((p) => p.html).join('')
  return '<div class="tp">' + (pair.length > 1 ? '<div class="tp-cols">' + pair.map((p) => p.html).join('') + '</div>'
    : pair.map((p) => p.html).join('')) + rest + '</div>'
}
