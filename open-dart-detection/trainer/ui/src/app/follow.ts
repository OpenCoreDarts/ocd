/**
 * The page a phone opens from a tournament's code (`?viewer=1&follow=<tournament>`): the match on the
 * board, the next one, the table and the rounds. It reads only, like every viewer, but it scrolls:
 * somebody holds it. It asks once in a while and never opens the event stream, whose few places
 * belong to the board's own screens and lights.
 */
import { $, esc } from '../lib/dom'
import { boardFetch } from '../lib/transport'
import { liveMatch, nextUp, type LiveMatch } from '../lib/follow'
import { whereText } from '../lib/fixtures'
import { throwersLine } from '../lib/tournament_formats'
import { legsLabel } from '../lib/tournament_setup'
import { lastMatchLine, pairsLine } from '../lib/tournament_pool'
import type { PollResponse } from '../lib/types'
import { metaLine, paintPlayed, roundsHtml, standingsHtml, tableFirst } from '../panes/tournament_view'

const READ_MS = 3000
/** Players come and go, a match is paused: the table is read again at least this often.*/
const TABLE_MS = 10_000
/** When the tournament is over, or gone: a result can still be taken back, so it is asked, but seldom.*/
const OVER_MS = 30_000
/** Reads that failed in a row before the page says so.*/
const LOST_AFTER = 3

let tid = ''
let detail: any = null
let live: LiveMatch | null = null
let readFor: string | null = null, readAt = 0
let failed = 0, reading = false, over = false, askedAt = 0
let version: string | null = null

function liveHtml(m: LiveMatch): string {
  const where = [whereText(detail?.plan, m.slot), legsLabel(detail?.live_match?.legs_to_win)].filter(Boolean).join(' · ')
  return '<h2>On the board now</h2>'
    + m.sides.map((s) => '<div class="fo-side' + (s.turn ? ' is-turn' : '') + (s.won ? ' is-won' : '') + '">'
      + '<span class="fo-name">' + esc(s.name) + '</span>'
      + (m.legs ? '<span class="fo-legs" aria-label="' + s.legs + ' legs">' + s.legs + '</span>' : '')
      + '<span class="fo-left">' + (s.won ? '🏆' : m.opening || s.left === null ? '' : s.left) + '</span></div>').join('')
    + '<p class="fo-darts">' + (m.opening ? 'Throwing for the start'
      : esc([m.thrower, m.darts.join(' · ')].filter(Boolean).join(': ')) || '&nbsp;') + '</p>'
    + (where ? '<p class="fo-sub">' + esc(where) + '</p>' : '')
}

function paint(): void {
  $('follow-lost').classList.toggle('hidden', failed < LOST_AFTER)
  if (!detail) return
  $('follow-name').textContent = detail.name || 'Tournament'
  $('follow-meta').textContent = metaLine(detail)
  const now = $('follow-live'), next = $('follow-next'), after = nextUp(detail)
  const paused = !live && detail.live_match, last = lastMatchLine(detail)
  now.classList.toggle('hidden', !live && !paused && !last)
  now.innerHTML = live ? liveHtml(live)
    : paused ? '<h2>Paused</h2><p class="fo-pair">' + esc(throwersLine(paused.players?.length ? paused.players
      : (paused.entrants || []).map((id: string) => detail.entrants?.[id]?.name || '?'))) + '</p>'
      : last ? '<h2>Last match</h2><p class="fo-pair">' + esc(last) + '</p>' : ''
  next.classList.toggle('hidden', !after || !!detail.completed || !!detail.cancelled)
  next.innerHTML = after ? '<h2>Next up</h2><p class="fo-pair">' + esc(pairsLine(detail, after)) + '</p>' : ''
  const parts = [standingsHtml(detail), roundsHtml(detail)]
  if (!tableFirst(detail)) parts.reverse()
  $('follow-table').innerHTML = parts.map((html) => html && '<div class="space-y-1">' + html + '</div>').join('')
  paintPlayed($('follow-played'), detail)
}

function say(text: string): void {
  detail = null
  live = null
  for (const id of ['follow-live', 'follow-next']) $(id).classList.add('hidden')
  $('follow-table').innerHTML = ''
  paintPlayed($('follow-played'), null)
  $('follow-name').textContent = 'Tournament'
  $('follow-meta').textContent = text
}

async function readTable(key: string): Promise<void> {
  const r = await boardFetch('/tournament/' + encodeURIComponent(tid))
  if (r.ok) detail = await r.json()
  else if (r.status === 404) say('This tournament is not on the board any more.')
  else return                                            // asked again in three seconds
  over = !detail || !!detail.completed || !!detail.cancelled
  readFor = key
  readAt = Date.now()
}

async function read(): Promise<void> {
  if (reading || document.hidden) return                 // a phone in a pocket asks for nothing
  reading = true
  askedAt = Date.now()
  try {
    const r = await boardFetch('/status')
    if (!r.ok) throw new Error('status ' + r.status)
    const v = await r.json() as PollResponse
    live = liveMatch(v, tid)
    // another match, or its end: the table and the next match are new
    const key = JSON.stringify([live?.slot, live?.sides.some((s) => s.won), live?.sides.map((s) => s.legs)])
    if (key !== readFor || Date.now() - readAt > TABLE_MS) await readTable(key)
    if (version === null) version = v.version ?? null
    else if (v.version && v.version !== version) location.reload()     // the board was updated
    failed = 0
  } catch { failed++ } finally { reading = false }
  document.documentElement.dataset.viewer = 'follow'
  paint()
}

export function startFollow(tournament: string): void {
  tid = tournament
  void read()
  setInterval(() => { if (!over || Date.now() - askedAt >= OVER_MS) void read() }, READ_MS)
  document.addEventListener('visibilitychange', () => { void read() })
}
