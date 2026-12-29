/** The end of an open pool: how many play on, or the leader wins now. A step inside the tournament. */
import { $ } from '../lib/dom'
import { optHtml, wireOpts } from '../lib/opt_controls'
import { allOpts, coerce, settle, shown } from '../lib/setup_schema'
import type { Ctx, Values } from '../lib/setup_schema'
import { PLAYOFFS, playoffsOf } from '../lib/tournament_setup'
import { entrantName, type Pool, type Slot } from '../lib/tournament_pool'
import { estimatePlayoffs, estimateText, type Pace } from '../lib/tournament_time'
import { loadPace } from './tournament_create'

type Detail = Pool & { playable_slots?: Slot[] }

let t: Detail | null = null
let values: Values = {}
let pace: Pace | null = null

const seeds = (): string[] => (t?.standings || []).filter((r) => !r.left).map((r) => r.entrant)
const ctx = (): Ctx => ({ n: seeds().length, values })

export function openPlayoffs(detail: Detail): void {
  t = detail
  const played = Object.keys(detail.engine?.results || {}).length
  values = { size: seeds().length >= 4 ? 4 : 2, bronze: false, best_of: 3, final_of: 0, played }
  render()
  void loadPace().then((p) => { pace = p; render() })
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
    render()
  })
  const p = playoffsOf(c)
  const who = $('t-po-seeds')!
  who.textContent = ''
  for (const id of seeds().slice(0, p.size || 1)) {
    const li = document.createElement('li')
    li.textContent = entrantName(t, id)                 // a player name is user input
    who.appendChild(li)
  }
  const open = (t.playable_slots || []).length
  $('t-po-open')!.textContent = open
    ? (open === 1 ? '1 pool match stays unplayed.' : open + ' pool matches stay unplayed.') + ' Nobody can join after this.'
    : 'Every pool match is played.'
  const e = estimatePlayoffs({ format: 'open_pool', players: seeds().length, legs_to_win: p.legs_to_win,
    start: Number(t.cfg.start) || 501, out: String(t.cfg.out || 'double'), starter_mode: String(t.cfg.starter_mode || 'off'),
    handicap: t.cfg.handicap, seats: t.cfg.handicap ? seeds().slice(0, p.size).map((id) => t!.entrants[id]) : undefined,
  }, p, pace)
  $('t-po-estimate')!.textContent = e ? estimateText(e) : ''
  $('t-po-go')!.textContent = p.size ? 'Start playoffs' : 'Crown ' + entrantName(t, seeds()[0])
}

export const playoffsRequest = (): Record<string, unknown> => ({ ...playoffsOf(ctx()) })
