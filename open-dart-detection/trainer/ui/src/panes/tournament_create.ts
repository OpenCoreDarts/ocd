/**
 * New tournament: the format, its rules, who is in already, and how long it will take.
 *
 * What is asked is data (lib/tournament_setup) drawn with the setup screen's controls. A party
 * started from Play brings its players along; from + New the players are entered afterwards, and
 * the time is reckoned for a number of players to pick.
 */
import { $ } from '../lib/dom'
import { boardJson } from '../lib/api'
import { optHtml, radio, wireOpts } from '../lib/opt_controls'
import { allOpts, coerce, settle, shown } from '../lib/setup_schema'
import type { Ctx, SeatValues, Values } from '../lib/setup_schema'
import { seatRows } from '../lib/seat_rows'
import {
  GROUPS_MIN, PARTY_VALUES, TOURNAMENT, partyName, planOf, playoffsNote, startFor, starterFor, tournamentBody, tournamentValues,
} from '../lib/tournament_setup'
import { estimateText, estimateTournament, longNote, type Pace, type Plan } from '../lib/tournament_time'
import { loadStarterMode } from './settings'

const GUESSES = [4, 6, 8, 10]

let values: Values = tournamentValues('bulloff_nearest')
let seats: SeatValues = {}
let players: string[] = []
let guess = 6
/** Who throws first, once somebody picked it here. */
let starter: string | null = null
/** The start, once somebody picked it here. */
let start: number | null = null
let pace: (Pace & { source?: string }) | null = null

/** The board's own pace; the last answer stays while a new one is on its way. */
export async function loadPace(): Promise<Pace | null> {
  const r = await boardJson<Pace & { source?: string }>('/tournament/pace')
  if (r.ok && r.body) pace = r.body
  return pace
}

const listed = (): boolean => players.length > 0
const ctx = (): Ctx => ({ n: listed() ? players.length : guess, values, seats })

/** `names`: the players checked in Play, in throw order. `doubles`: Play is set to teams. */
export function openCreateForm(names: string[] = [], doubles = false): void {
  players = [...names]
  seats = {}
  starter = null
  start = null
  values = { ...tournamentValues(loadStarterMode()), ...(listed() ? PARTY_VALUES : { unlisted: true }),
    ...(doubles ? { format: 'open_doubles' } : {}) }
  $('t-create-go')!.textContent = listed() ? 'Overview →' : 'Create'
  ;($('t-create-name') as HTMLInputElement).value = listed() ? partyName(new Date()) : ''
  render()
  void loadPace().then(renderTime)
}

function render(): void {
  if (!listed() && values.format === 'groups_finals') guess = Math.max(guess, GROUPS_MIN)
  values.start = startFor(String(values.format), listed() ? players.length : null, start)
  values.starter = starterFor((Number(values.best_of) + 1) / 2, loadStarterMode(), starter)
  values = settle(TOURNAMENT, ctx())
  const c = ctx()
  const box = $('t-create-opts')!
  box.innerHTML = shown(allOpts(TOURNAMENT), c).map((o) => optHtml(o, c, 't-create-')).join('')
  wireOpts(box, values, (id, raw) => {
    const o = allOpts(TOURNAMENT).find((x) => x.id === id)
    if (!o) return
    values[id] = coerce(o, raw)
    if (id === 'starter') starter = String(values[id])
    if (id === 'start') start = Number(values[id])
    render()
  })
  renderPlayers()
  renderTime()
}

function renderPlayers(): void {
  const card = $('t-create-players')!
  card.classList.toggle('hidden', !listed())
  const box = $('t-create-names')!
  box.textContent = ''
  if (!listed()) return
  const rows = seatRows(TOURNAMENT, ctx(), players, (id, row) => {
    seats = { ...seats, [id]: row }
    render()
  })
  if (rows) box.appendChild(rows)
  else box.textContent = players.join(' · ')
}

function renderTime(): void {
  const c = ctx()
  const plan = planOf(c, listed())
  const e = estimateTournament(plan, pace)
  $('t-create-time')!.classList.toggle('hidden', !e)
  if (!e) return
  const pick = $('t-create-guess')!
  pick.classList.toggle('hidden', listed())
  const seg = $('t-create-n')!
  seg.innerHTML = GUESSES.filter((n) => plan.format !== 'groups_finals' || n >= GROUPS_MIN).map((n) => radio(String(n), 'data-n="' + n + '"', n === guess)).join('')
  for (const b of seg.querySelectorAll<HTMLElement>('[data-n]')) {
    b.onclick = () => { guess = Number(b.dataset.n); render() }
  }
  $('t-create-estimate')!.textContent = estimateText(e)
  $('t-create-long')!.textContent = longNote(plan, e)
  $('t-create-playoffs')!.textContent = playoffsNote(plan, pace)
  $('t-create-pace')!.textContent = pace?.source === 'board'
    ? 'Reckoned from the last matches on this board.' : 'Reckoned from a usual pace.'
}

/** What Create sends, or the one thing to fix. */
export function createRequest(): { body: Record<string, unknown> } | { error: string } {
  const name = (($('t-create-name') as HTMLInputElement).value || '').trim()
  return name.length < 2 ? { error: 'Give the tournament a name first.' } : { body: tournamentBody(name, ctx(), players) }
}

/** The players are in already, so the overview comes before the tournament. */
export const playersListed = (): boolean => listed()
export const createTime = (): Plan => planOf(ctx(), listed())
