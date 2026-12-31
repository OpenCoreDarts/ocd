/**
 * Groups and finals, once the groups are done: how the finals are played. The card opens on what was
 * planned, so leaving it as it is takes one tap; every other choice shows at once who plays whom and
 * how long it takes. It can be opened again until the first of the finals was played.
 */
import { $ } from '../lib/dom'
import { boardErrorText, boardJson, usable } from '../lib/api'
import { finalsPart, fixturesHtml, type Fixtures, type Played } from '../lib/fixtures'
import { optHtml, wireOpts } from '../lib/opt_controls'
import { allOpts, coerce, settle, shown } from '../lib/setup_schema'
import type { Ctx, Values } from '../lib/setup_schema'
import { FINALS, finalsOf, finalsValues, type FinalsState } from '../lib/tournament_setup'
import { entrantName, type Pool } from '../lib/tournament_pool'
import { estimateFinals, estimateText, matchesText, type Pace } from '../lib/tournament_time'
import { loadPace } from './tournament_create'

/** What this file reads of GET /tournament/{tid}. */
export interface Groups extends Omit<Pool, 'engine'> {
  engine: (FinalsState & { groups_done: boolean; finals: { open: boolean; fixed: boolean } }) | null
  in_flight: boolean
  completed: boolean
}
/** POST …/finals/preview: `left` leaves out the walkovers of whoever left. */
interface Ahead { plan: Fixtures; results: Record<string, Played>; left: number }

const running = (d: Groups | null): boolean =>
  !!d && d.format === 'groups_finals' && !!d.engine?.finals && d.engine.groups_done && !d.completed && !d.in_flight
/** The groups are done and nobody has said how to go on. */
export const finalsDue = (d: Groups | null): boolean => running(d) && !d!.engine!.finals.open
/** Said already, and no match of the finals was played yet. */
export const finalsChangeable = (d: Groups | null): boolean =>
  running(d) && d!.engine!.finals.open && !d!.engine!.finals.fixed

let t: Groups | null = null
let path = ''
/** What the choices on screen started from; the same answer again keeps them. */
let from = ''
let values: Values = {}
let ahead: Ahead | null = null
let pace: Pace | null = null
let asked = 0

const here = (): string[] => Object.keys(t?.entrants || {}).filter((id) => !t!.entrants[id].retired)
const ctx = (): Ctx => ({ n: here().length, values })

export function openFinals(detail: Groups, cup: string): void {
  const now = cup + JSON.stringify([detail.engine!.semis, detail.engine!.finals])
  if (now !== from) {
    from = now
    values = finalsValues(detail.engine!)
    ahead = null
  }
  t = detail
  path = cup
  const again = detail.engine!.finals.open
  $('t-fi-say')!.textContent = again ? 'No finals match has been played yet, so you can still change them.'
    : 'The groups are done. Start the finals as planned, or change them now.'
  $('t-fi-go')!.textContent = again ? 'Save finals' : 'Start finals'
  $('t-fi-cancel')!.classList.toggle('hidden', !again)
  render()
  void ask()
  void loadPace().then((p) => { pace = p; render() })
}

/** Closed without an answer: opened again it starts from what the board has. */
export function closeFinals(): void { from = '' }

export const finalsRequest = (): Record<string, unknown> => ({ ...finalsOf(ctx()) })

async function ask(): Promise<void> {
  const mine = ++asked
  const out = await boardJson<Ahead>(path + '/finals/preview', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(finalsRequest()),
  })
  if (mine !== asked) return                          // a later choice is on screen
  ahead = usable(out) ? out.body! : null
  $('t-fi-no')!.textContent = ahead ? '' : boardErrorText(out)
  render()
}

function render(): void {
  if (!t) return
  values = settle(FINALS, ctx())
  const c = ctx()
  const box = $('t-fi-opts')!
  box.innerHTML = shown(allOpts(FINALS), c).map((o) => optHtml(o, c, 't-fi-')).join('')
  wireOpts(box, values, (id, raw) => {
    const o = allOpts(FINALS).find((x) => x.id === id)
    if (!o) return
    values[id] = coerce(o, raw)
    render()
    void ask()
  })
  const e = ahead && estimateFinals({
    format: t.format, players: here().length, legs_to_win: 1, start: Number(t.cfg.start) || 501,
    out: String(t.cfg.out || 'double'), starter_mode: String(t.cfg.starter_mode || 'off'), handicap: t.cfg.handicap,
    seats: t.cfg.handicap ? here().map((id) => t!.entrants[id]) : undefined,
  }, finalsOf(c), ahead.left, pace)
  $('t-fi-estimate')!.textContent = e ? estimateText(e) : ahead ? matchesText(ahead.left) : ''
  $('t-fi-plan')!.innerHTML = ahead ? fixturesHtml(finalsPart(ahead.plan, true), {
    name: (id) => entrantName(t, id), results: ahead.results,
  }) : ''
}
