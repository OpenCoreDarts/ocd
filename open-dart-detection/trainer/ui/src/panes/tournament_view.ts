/**
 * A tournament as it is read: its rules in one line, the table with the winner, and the rounds. For
 * the Tournaments page, which adds the keys, and for a phone that follows it (app/follow.ts).
 * Strings in, markup out; `t` is GET /tournament/{tid}.
 */
import { esc } from '../lib/dom'
import { finalsPart, fixturesHtml } from '../lib/fixtures'
import { isPoolFormat, pairName } from '../lib/tournament_formats'
import { entrantName, playedLines, poolMeta, type Row, type Slot } from '../lib/tournament_pool'
import { formatLabel, legsLabel, rulesText } from '../lib/tournament_setup'
import { poolTableHtml, type NameKeys } from './tournament_pool'

type Detail = any                                       // the board's whole answer, open-ended

/** The rules in one line. */
export function metaText(c: any): string {
  return [formatLabel(c.format || ''), rulesText(c.start, c.out),
    legsLabel(c.legs_to_win) + (c.then_legs ? ', then ' + legsLabel(c.then_legs) : ''),
    c.final_legs_to_win ? 'final ' + legsLabel(c.final_legs_to_win) : null, c.handicap ? 'handicap' : null,
    c.ranked ? 'ranked when both have an ID' : 'friendly'].filter(Boolean).join(' · ')
}

/** The rules as they are played: the finals can be longer or shorter than they were planned.*/
function playedCfg(t: Detail): any {
  const cfg = t.cfg || {}, f = t.format === 'groups_finals' && t.engine?.finals
  if (!f || !f.open) return cfg
  return { ...cfg, then_legs: f.legs_to_win !== cfg.legs_to_win ? f.legs_to_win : null,
    final_legs_to_win: f.final_legs_to_win !== f.legs_to_win ? f.final_legs_to_win : null }
}

export function metaLine(t: Detail): string {
  const cfg = playedCfg(t)
  return [
    isPoolFormat(t.format) ? poolMeta(t) + ' · ' + (cfg.ranked ? 'ranked when both have an ID' : 'friendly')
      : metaText({ ...cfg, format: t.format }),
    t.cancelled ? 'deleted' : (t.completed ? 'complete' : null),
  ].filter(Boolean).join(' · ')
}

/** Played to its end. A deleted one has no winner.*/
export const isComplete = (t: Detail): boolean => !t.cancelled && !!(t.completed || t.engine?.complete)
/** A finished tournament opens on its winner, a round robin on its table; elsewhere the matches come first.*/
export const tableFirst = (t: Detail): boolean => isComplete(t) || t.format === 'round_robin'

/** The winner gets a moment of their own, not a table row. A pair that won the final shares the
 *  first place.*/
function winnerHtml(t: Detail, rows: Row[], playedOff: boolean): string {
  const w = rows[0], mate = rows[1]?.rank === w.rank ? rows[1] : null
  return '<div class="rounded-theme bg-gradient-to-r from-accent/25 via-accent/10 '
    + 'to-transparent ring-1 ring-accent-text/50 px-4 py-3 mb-2 text-center">'
    + '<div class="text-3xl leading-none">🏆</div>'
    + '<div class="text-[1.6rem] font-extrabold text-accent-text mt-1">'
    + esc(pairName(entrantName(t, w.entrant), mate && entrantName(t, mate.entrant))) + '</div>'
    + '<div class="text-xs text-accent-text/70 mt-0.5">tournament winner' + (mate ? 's' : '')
    + (w.wins != null && !mate ? ' · ' + (playedOff ? 'pool ' : '') + esc(w.wins) + 'W ' + esc(w.losses || 0) + 'L' : '') + '</div></div>'
}

interface Award { kind: string; value: number; entrants: string[]; beaten?: string }

/** Who did it: a number several players reached names the first three. */
const awardNames = (t: Detail, ids: string[]): string =>
  ids.slice(0, 3).map((id) => entrantName(t, id)).join(', ') + (ids.length > 3 ? ' and ' + (ids.length - 3) + ' more' : '')

/** What else is worth saying at the end, a tile each. '' without one, and from a board that knows none.*/
export function awardsHtml(t: Detail): string {
  const tiles = ((t.awards || []) as Award[]).map((a): [string, string, string] | null => {
    const who = awardNames(t, a.entrants)
    if (a.kind === 'checkout') return ['Highest checkout', String(a.value), who]
    if (a.kind === 'visit') return ['Biggest visit', String(a.value), who]
    if (a.kind !== 'surprise' || !a.beaten) return null
    const first = (t.standings || []).find((r: Row) => r.entrant === a.beaten)?.rank === 1
    return ['Biggest surprise', who, 'beat ' + entrantName(t, a.beaten) + (first ? ', the winner' : ', who finished ' + a.value + ' places higher')]
  }).filter((x) => x !== null)
  return tiles.length ? '<div class="tp-awards" role="list">' + tiles.map(([what, big, small]) =>
    '<div role="listitem"><div class="tp-award-what">' + what + '</div><div class="tp-award-big">' + esc(big)
    + '</div><div class="tp-award-small">' + esc(small) + '</div></div>').join('') + '</div>' : ''
}

/** The table, under its winner. '' while a bracket or the groups say themselves who stands where.*/
export function standingsHtml(t: Detail, keys: NameKeys | null = null): string {
  const rows: Row[] = t.standings || t.engine?.standings || []
  const complete = isComplete(t), pool = isPoolFormat(t.format)
  if (!rows.length || !(complete || pool || t.format === 'round_robin')) return ''
  const playedOff = pool && !!t.engine?.playoffs?.size       // the figures are the pool's own
  const html = (complete ? winnerHtml(t, rows, playedOff) + awardsHtml(t) : '')
    + '<div class="text-xs text-ink-faint mb-1">Standings' + (playedOff ? ' · games of the pool' : '')
    + (keys ? ' · tap a name if somebody steps away or leaves' : '') + '</div>'
  if (pool) return html + poolTableHtml(t, complete, keys)
  return html + rows.map((row) => {
    const isW = complete && row === rows[0]
    return '<div class="flex gap-2 text-sm rounded-theme px-3 py-1.5 '
      + (isW ? 'bg-accent/10 ring-1 ring-accent-text/40' : 'bg-surface-1') + '">'
      + '<span class="text-ink-faint w-6">' + (isW ? '🏆' : '#' + esc(row.rank)) + '</span>'
      + '<span class="flex-1 font-semibold' + (isW ? ' text-accent-text' : '') + '">'
      + esc(entrantName(t, row.entrant)) + '</span>'
      + (row.wins != null
        ? '<span class="' + (isW ? 'text-accent-text/90' : 'text-ink-muted') + '">'
          + esc(row.wins) + 'W' + (row.losses != null ? ' ' + esc(row.losses) + 'L' : '') + '</span>'
        : '')
      + (row.note ? '<span class="text-accent-text text-xs">' + esc(row.note) + '</span>' : '')
      + '</div>'
  }).join('')
}

/** The matches already played, into `box`: a head and a list. On the tournament's page it is a fold,
 *  which stays in the page, so a list somebody has opened stays open when the table is drawn again.*/
export function paintPlayed(box: HTMLElement, t: Detail | null): void {
  const lines = t ? playedLines(t) : []
  box.classList.toggle('hidden', !lines.length)
  box.firstElementChild!.textContent = 'Played matches · ' + lines.length
  box.lastElementChild!.innerHTML = lines.map((l) => '<li>' + esc(l) + '</li>').join('')
}

/** The groups, the bracket or the pairs, as the board plans them, with every result so far. '' for a
 *  pool, which has none. `start`: the key of a match that can be started. `groupsOnly`: the finals
 *  are being set.*/
export function roundsHtml(t: Detail, opts: { start?: (id: string) => string; groupsOnly?: boolean; open?: Slot[] } = {}): string {
  const eng = t.engine, name = (id: string) => entrantName(t, id)
  if (!eng) return ''
  if (!t.plan) {
    // a pool that ended without playoffs has none; an older board does not send one
    const open = opts.open || []
    return isPoolFormat(t.format) && !eng.playoffs?.size ? '' : fixturesHtml({ matches: open.length, games: [0, 0], sections: [
      { title: 'Open matches', kind: 'pairs', rounds: [{ title: '', matches: open.map((x) => ({ id: x.slot_id, a: x.a, b: x.b })) }] },
    ] }, { name, start: opts.start }) + '<div class="su-note">This board shows all matches here after its next update.</div>'
  }
  return fixturesHtml(opts.groupsOnly ? finalsPart(t.plan, false) : t.plan, {
    name, results: eng.playoffs?.results || eng.results, tables: eng.tables, live: t.live_match?.slot_id, start: opts.start,
  })
}
