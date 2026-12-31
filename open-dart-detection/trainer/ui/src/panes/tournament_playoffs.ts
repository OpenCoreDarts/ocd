/**
 * The end of an open pool: how many play on, or the leader wins now. A step inside the tournament.
 * The board draws the bracket each choice leads to. Where players are level at the cut, the card
 * says who, and they play it out or somebody taps who goes on.
 */
import { $ } from '../lib/dom'
import { UNKNOWN, boardErrorText, boardJson, usable } from '../lib/api'
import { fixturesHtml, type Fixtures } from '../lib/fixtures'
import { ordinal } from '../lib/labels'
import { optHtml, wireOpts } from '../lib/opt_controls'
import { allOpts, coerce, settle, shown } from '../lib/setup_schema'
import type { Ctx, Values } from '../lib/setup_schema'
import { isDoubles } from '../lib/tournament_formats'
import { PLAYOFFS, playoffsOf, playoffsStart } from '../lib/tournament_setup'
import {
  awayPlaysOn, cutTie, entrantName, pairsLine, seedsOf, seedsWith, tieText, type Pool, type Slot, type Tie,
} from '../lib/tournament_pool'
import { estimatePlayoffs, estimateText, type Pace } from '../lib/tournament_time'
import { loadPace } from './tournament_create'

type Detail = Pool & { playable_slots?: Slot[] }

let t: Detail | null = null
let path = ''
let values: Values = {}
/** Who plays on, best first: the table's order until somebody level was tapped. */
let seeds: string[] = []
let plan: Fixtures | null = null
/** The board cannot draw the bracket yet: the names stand in a list. */
let older = false
let pace: Pace | null = null
let asked = 0

const ctx = (): Ctx => ({ n: seeds.length, values })
const cut = (): number => playoffsOf(ctx()).size || 1

/** The step is on screen with this tournament; what was chosen stays while it is open. */
export function openPlayoffs(detail: Detail, cup: string): void {
  const there = path === cup ? values : null
  t = detail
  path = cup
  seeds = seedsOf(detail)
  values = {
    ...(there || playoffsStart(seeds.length, isDoubles(detail.format))),
    played: Object.keys(detail.engine?.results || {}).length, any_size: detail.engine?.need !== undefined,
  }
  if (!there) { plan = null; older = false }
  render()
  void ask()
  void loadPace().then((p) => { pace = p; render() })
}

export function closePlayoffs(): void { path = '' }

/** The names are sent only when somebody chose them; else the board takes its own table. */
export const playoffsRequest = (): Record<string, unknown> => {
  const own = seedsOf(t).slice(0, cut())
  const now = seeds.slice(0, cut())
  return { ...playoffsOf(ctx()), ...(now.join() === own.join() ? {} : { seeds: now }) }
}

async function ask(): Promise<void> {
  const mine = ++asked
  const say = $('t-po-no')!
  if (!playoffsOf(ctx()).size) { plan = null; say.textContent = ''; render(); return }
  const out = await boardJson<{ plan: Fixtures }>(path + '/playoffs/preview', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(playoffsRequest()),
  })
  if (mine !== asked) return                          // a later choice is on screen
  plan = usable(out) ? out.body!.plan : null
  older = !usable(out) && UNKNOWN.includes(out.status)
  say.textContent = plan || older ? '' : boardErrorText(out)
  render()
}

function render(): void {
  if (!t) return
  values = settle(PLAYOFFS, ctx())
  const c = ctx()
  const box = $('t-po-opts')!
  box.innerHTML = shown(allOpts(PLAYOFFS), c).map((o) => optHtml(o, c, 't-po-')).join('')
  wireOpts(box, values, (id, raw) => {
    const o = allOpts(PLAYOFFS).find((x) => x.id === id)
    if (!o) return
    values[id] = coerce(o, raw)
    if (id === 'size') seeds = seedsOf(t)             // another cut, other players are level there
    render()
    void ask()
  })
  const p = playoffsOf(c)
  renderNames(older && p.size ? seeds.slice(0, p.size) : [])
  renderTie(cutTie(t, t.playable_slots || [], p.size), p.size)
  const pairs = isDoubles(t.format)
  $('t-po-title')!.textContent = pairs ? 'The end of the doubles' : 'Playoffs'
  const open = pairs ? 0 : (t.playable_slots || []).length      // doubles never run out of matches
  $('t-po-open')!.textContent = open
    ? (open === 1 ? '1 pool match stays unplayed.' : open + ' pool matches stay unplayed.') + ' Nobody can join after this.'
    : pairs ? 'Nobody can join after this.' : 'Every pool match is played.'
  $('t-po-away')!.textContent = p.size ? awayPlaysOn(t, seeds.slice(0, p.size)) : ''
  const e = estimatePlayoffs({ format: t.format, players: seeds.length, legs_to_win: p.legs_to_win,
    start: Number(t.cfg.start) || 501, out: String(t.cfg.out || 'double'), starter_mode: String(t.cfg.starter_mode || 'off'),
    handicap: t.cfg.handicap, seats: t.cfg.handicap ? seeds.slice(0, p.size).map((id) => t!.entrants[id]) : undefined,
  }, p, pace)
  $('t-po-estimate')!.textContent = e ? estimateText(e) : ''
  $('t-po-go')!.textContent = p.size ? (pairs ? 'Start the final' : 'Start playoffs') : 'Crown ' + entrantName(t, seeds[0])
  $('t-po-plan')!.innerHTML = plan && p.size ? fixturesHtml(plan, { name: (id) => entrantName(t, id) }) : ''
}

function renderNames(ids: string[]): void {
  const list = $('t-po-seeds')!
  list.classList.toggle('hidden', !ids.length)
  list.textContent = ''
  for (const id of ids) {
    const li = document.createElement('li')
    li.textContent = entrantName(t, id)                 // a player name is user input
    list.appendChild(li)
  }
}

function renderTie(tie: Tie | null, size: number): void {
  const box = $('t-po-tie')!
  box.classList.toggle('hidden', !tie)
  box.classList.toggle('flex', !!tie)
  if (!tie) return
  const n = tie.places.length
  const tap = !size ? 'Tap who wins' : n === 1 ? 'Tap who plays on' : n + ' of them play on: tap a name to put it on top'
  $('t-po-tie-say')!.textContent = tieText(t!, tie) + ' ' + tap + (tie.slot ? ', or play it out first.' : '.')
  const names = $('t-po-tie-names')!
  names.textContent = ''
  for (const id of tie.players) {
    const at = seeds.indexOf(id), on = at < (size || 1)
    const b = document.createElement('button')
    b.type = 'button'
    b.setAttribute('aria-pressed', on ? 'true' : 'false')
    b.className = 'font-bold' + (on ? ' bg-accent text-accent-contrast' : '')
    b.textContent = entrantName(t, id)
    if (n > 1) {                                        // which place, in a width that never changes
      const place = document.createElement('span')
      place.className = 'key-state'
      place.textContent = on ? ordinal(at + 1) : ''
      b.append(place)
    }
    b.onclick = () => { seeds = seedsWith(seeds, tie, id); render(); void ask() }
    names.appendChild(b)
  }
  const play = $('t-po-tie-play')!
  play.classList.toggle('hidden', !tie.slot)
  if (!tie.slot) return
  play.textContent = 'Play ' + pairsLine(t!, tie.slot)
  play.dataset.slot = tie.slot.slot_id
}
