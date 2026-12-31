/**
 * An open pool as its page reads it: which open matches fit the players standing at the board, and
 * the sentences around them. Pure — no page, no fetch.
 */
import { namesText, ordinal } from './labels.ts'
import { isDoubles, pairName, playersNeeded } from './tournament_formats.ts'
import { formatLabel, legsLabel, rulesText } from './tournament_setup.ts'

/** `a2`, `b2`: in doubles, who plays with a and with b. */
export interface Slot {
  slot_id: string; a: string | null; b: string | null; a2?: string | null; b2?: string | null
  legs_to_win: number; friendly?: string
}
export interface Entrant { name: string; retired?: boolean; npub?: string; start?: number; out?: string }
export interface Row {
  entrant: string; rank?: number; wins?: number; losses?: number; played?: number; win_pct?: number
  leg_diff?: number; qualified?: boolean; left?: boolean; note?: string; avg?: number
  /** With a handicap: the average against the own start orders this player and another. */
  by_start?: boolean
}
/** What this file reads of GET /tournament/{tid}. */
export interface Pool {
  format: string
  cfg: { start?: number; out?: string; legs_to_win?: number; target_games?: number | null; handicap?: boolean
    starter_mode?: string; ranked?: boolean; final_legs_to_win?: number | null }
  entrants: Record<string, Entrant>
  /** `need`: the games a win rate is taken over, at least. `level`: who is level after every rule of
   *  the table, as places in it (whoever left is not counted). `away`: who is not at the board for
   *  a bit. An older board sends none of them. */
  engine: { phase?: string; results?: Record<string, { winner: string; legs: number[] }>; need?: number; level?: number[][]; away?: string[] } | null
  standings: Row[] | null
}

export function entrantName(t: Pick<Pool, 'entrants'> | null, id: string | null | undefined): string {
  if (!id || !t) return 'TBD'
  const e = t.entrants && t.entrants[id]
  if (!e) return '?'                       // never an internal id
  return e.retired ? e.name + ' (retired)' : e.name
}

/** Who plays, side by side: "Ann vs Bob", in doubles "Ann + Dan vs Bob + Cat". */
export function pairsLine(t: Pick<Pool, 'entrants'>, s: Pick<Slot, 'a' | 'b' | 'a2' | 'b2'>): string {
  const side = (one: string | null, two?: string | null) => pairName(entrantName(t, one), two && entrantName(t, two))
  return side(s.a, s.a2) + ' vs ' + side(s.b, s.b2)
}
type Played = { winners: string[]; losers: string[]; legs: number[] }
/** "Ann + Cat beat Bob + Dan 2–1". */
function playedLine(t: Pick<Pool, 'entrants'>, m: Played): string {
  const side = (ids: string[]) => pairName(entrantName(t, ids[0]), ids[1] && entrantName(t, ids[1]))
  return side(m.winners) + ' beat ' + side(m.losers) + ' ' + m.legs.join('–')
}
/** The match that was just played; '' without one.*/
export const lastMatchLine = (t: Pick<Pool, 'entrants'> & { last_match?: Played | null }): string =>
  t.last_match ? playedLine(t, t.last_match) : ''
/** Every match of a pool so far, the newest first. The board sends the results in the order they were
 *  played, and a match's id names its players by their place in the order they joined; so a full
 *  evening needs no second list in an answer that has little room left. Nothing for a format whose
 *  rounds show each result.*/
export function playedLines(t: Pick<Pool, 'entrants' | 'engine'> & { order?: string[] }): string[] {
  const lines: string[] = [], who = t.order || []
  for (const [id, r] of Object.entries(t.engine?.results || {})) {
    const m = /^(?:pool-(\d+)-(\d+)|dbl-\d+-(\d+)\.(\d+)-(\d+)\.(\d+))$/.exec(id)
    if (!m) continue
    const [a, b] = (m[1] ? [[m[1]], [m[2]]] : [[m[3], m[4]], [m[5], m[6]]]).map((side) => side.map((i) => who[Number(i)]))
    const won = a.includes(r.winner)
    lines.unshift(playedLine(t, { winners: won ? a : b, losers: won ? b : a, legs: r.legs }))
  }
  return lines
}
/** One tapped = that player's open matches; two or more = the open matches among them. In doubles
 *  the board says who can play (it asks for them): every match here has everybody tapped in it. */
export function openPairs<S extends Slot>(slots: S[], picked: string[]): S[] {
  if (!picked.length) return slots
  const hits = (s: S) => [s.a, s.b].filter((id) => id !== null && picked.includes(id)).length
  return slots.filter((s) => hits(s) === Math.min(2, picked.length))
}

export const isAway = (t: Pick<Pool, 'engine'>, id: string): boolean => !!t.engine?.away?.includes(id)
/** Who can be given a match now. */
export const hereNow = (t: Pool): string[] => Object.keys(t.entrants).filter((id) => !t.entrants[id].retired && !isAway(t, id))

/** Why no match is offered, and who is away: they may be what is missing. */
export function noPairsText(t: Pool, picked: string[]): string {
  const here = hereNow(t), away = (t.engine?.away || []).map((id) => entrantName(t, id))
  const gone = away.length ? ` ${namesText(away)} ${away.length > 1 ? 'are' : 'is'} away.` : ''
  if (isDoubles(t.format)) {
    if (picked.length > 4) return 'Four play at a time. Tap somebody out.'
    return here.length < 4 ? 'Doubles take four players. ' + (here.length === 1 ? '1 is' : here.length + ' are') + ' still here.' + gone : ''
  }
  if (picked.length > 1) return 'They have already played each other. Tap another player, or clear.'
  if (!here.length) return 'Everybody is away.'
  if (here.length === 1) return entrantName(t, here[0]) + ' is the only one still here.' + gone
  return (picked.length ? entrantName(t, picked[0]) + ' has played everybody here.'
    : gone ? 'Everybody here has played everybody else here.' : 'Everybody has played everybody.') + gone
}

export function poolMeta(t: Pool): string {
  const n = Object.keys(t.engine?.results || {}).length
  return [formatLabel(t.format), rulesText(t.cfg.start, t.cfg.out), legsLabel(t.cfg.legs_to_win),
    t.cfg.handicap ? 'handicap' : '', n + ' played'].filter(Boolean).join(' · ')
}

export function gamesPlayed(t: Pool): Record<string, number> {
  return Object.fromEntries((t.standings || []).map((r) => [r.entrant, r.played || 0]))
}

/** Where the numbers do not come out even, a few are still short when the others are done: fewer
 *  than a match takes, or two. */
const fewShort = (t: Pool): number => Math.max(2, playersNeeded(t.format) - 1)
/** Said once whoever is still here has the games they set out to play, or nearly all of them. */
export function poolDoneText(t: Pool): string {
  const goal = t.cfg.target_games
  const here = (t.standings || []).filter((r) => !r.left)
  if (!goal || !here.length) return ''
  const short = here.filter((r) => (r.played || 0) < goal).map((r) => entrantName(t, r.entrant))
  if (!short.length) return `Everybody has played ${goal} games. Play on, or start the ${isDoubles(t.format) ? 'final' : 'playoffs'}.`
  if (short.length > fewShort(t) || short.length === here.length) return ''
  return `${namesText(short)} still ${short.length > 1 ? 'need' : 'needs'} a match for ${goal} games each.`
}

/** Beside a name in the table: why its share of wins counts for less, or that the player is not here. */
export function gamesNote(t: Pool, r: Row): string {
  if (r.left) return 'left'
  if (isAway(t, r.entrant)) return 'away'
  if (r.qualified !== false) return ''
  return r.played ? `fewer than ${t.engine?.need ?? 2} games` : 'no game yet'
}

/** The average, where the figures on screen are the same and it orders them. */
export function averageNote(t: Pool, i: number): string {
  const rows = t.standings || []
  if (t.cfg.handicap) {
    const r = rows[i], start = t.entrants[r.entrant]?.start || t.cfg.start || 501
    return r.by_start && r.avg !== undefined ? `average ${r.avg.toFixed(1)} from ${start}` : ''
  }
  const same = (r: Row | undefined) => !!r && r.wins === rows[i].wins && r.losses === rows[i].losses && r.leg_diff === rows[i].leg_diff
  let from = i, to = i
  while (same(rows[from - 1])) from--
  while (same(rows[to + 1])) to++
  const run = rows.slice(from, to + 1)
  const ordered = run.every((r, k) => r.avg !== undefined && (!k || run[k - 1].avg! >= r.avg))
  return run.length > 1 && ordered ? 'average ' + rows[i].avg!.toFixed(1) : ''
}

/** Players who are level where the playoffs cut the table: `places` are left for `players`. */
export interface Tie { players: string[]; places: number[]; slot?: Slot }
export const seedsOf = (t: Pool | null): string[] =>
  (t?.standings || []).filter((r) => !r.left).map((r) => r.entrant)

/** `slot`: an open match between two of them. `size` 0 crowns the leader. */
export function cutTie(t: Pool, slots: Slot[], size: number): Tie | null {
  const cut = size || 1, seeds = seedsOf(t)
  const block = (t.engine?.level || []).find((b) => b[0] < cut && b[b.length - 1] >= cut)
  if (!block) return null
  const players = block.map((i) => seeds[i])
  return { players, places: block.filter((i) => i < cut).map((i) => i + 1),
    slot: isDoubles(t.format) ? undefined : slots.find((s) => players.includes(s.a!) && players.includes(s.b!)) }
}

export function tieText(t: Pool, tie: Tie): string {
  const away = tie.slot ? [] : tie.players.filter((id) => isAway(t, id))      // they are offered no match
  return namesText(tie.players.map((id) => entrantName(t, id))) + ' are level for '
    + namesText(tie.places.map(ordinal)) + (tie.players.length === 2 && tie.slot ? " and haven't played each other." : '.')
    + (away.length ? ` ${namesText(away.map((id) => entrantName(t, id)))} ${away.length > 1 ? 'are' : 'is'} away.` : '')
}

/** Who of these is away and gets a place in the playoffs all the same, and what to do if they are gone. */
export function awayPlaysOn(t: Pool, ids: string[]): string {
  const away = ids.filter((id) => isAway(t, id))
  if (!away.length) return ''
  return namesText(away.map((id) => entrantName(t, id))) + (away.length > 1 ? ' are away and still play on.' : ' is away and still plays on.')
    + ' Not coming back? Tap ← Back, then the name in the table: Leaves for good.'
}

/** The order with `who` first of those who are level. Who was out is in then, and the last of them
 *  out; who was in changes places with the others who are. */
export function seedsWith(seeds: string[], tie: Pick<Tie, 'players' | 'places'>, who: string): string[] {
  const from = tie.places[0] - 1
  const block = seeds.slice(from, from + tie.players.length)
  return [...seeds.slice(0, from), who, ...block.filter((id) => id !== who), ...seeds.slice(from + block.length)]
}

/** Why a match of a ranked tournament can not be ranked, whoever plays it. */
export function friendlyWhy(why: string | undefined): string {
  return why ? ({ start: 'ranked is 501', out: 'ranked is double out', handicap: 'handicap',
    legs: 'one leg is never ranked' } as Record<string, string>)[why] || '' : ''
}
