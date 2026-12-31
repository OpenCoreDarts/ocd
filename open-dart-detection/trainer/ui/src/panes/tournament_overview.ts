/**
 * The overview before a tournament starts: who plays whom, how many matches, how long. Nothing is
 * written before Start tournament; until then Shuffle draws again and two tapped names change places.
 *
 * The board works the plan out once (POST /tournament/preview) for places in the draw, "0", "1", ...
 * A new draw only puts other players on those places, so it needs no second question.
 */
import { $ } from '../lib/dom'
import { UNKNOWN, boardErrorText, boardJson, usable } from '../lib/api'
import { drawLine, fixturesHtml, shuffled, swapped, type Fixtures } from '../lib/fixtures'
import { isPoolFormat } from '../lib/tournament_formats'
import { playoffsNote } from '../lib/tournament_setup'
import { estimateTournament, longNote, type Pace, type Plan } from '../lib/tournament_time'
import { loadPace } from './tournament_create'

export interface Entered { name: string; start?: number; out?: string }
export interface Draft {
  title: string
  /** The rules in words, as over a running tournament. */
  meta: string
  /** The body of POST /tournament/new, without the players. */
  rules: Record<string, unknown>
  players: Entered[]
  time: Plan
}

let draft: Draft | null = null
/** The draw: for each place, which of `draft.players` stands there. */
let draw: number[] = []
/** The player tapped first, waiting for the one to change places with. */
let picked: number | null = null
let plan: Fixtures | null = null
let pace: Pace | null = null

/** Opened again with the same players (only a rule was changed), the draw stays as it was. */
export function openOverview(d: Draft): void {
  if (draft?.players.map((p) => p.name).join('\n') !== d.players.map((p) => p.name).join('\n')) {
    draw = d.players.map((_p, i) => i)
  }
  draft = d
  picked = null
  plan = null
  $('t-plan-name')!.textContent = d.title
  $('t-plan-meta')!.textContent = d.meta
  $('t-plan-say')!.textContent = ''
  ;($('t-plan-go') as HTMLButtonElement).disabled = false
  render()
  void ask(d)
  void loadPace().then((p) => { pace = p; render() })
}

export const drawnPlaces = (): number[] => [...draw]
/** What starts it: POST /tournament/new with everybody in the order of the draw. */
export const startRequest = (): Record<string, unknown> =>
  ({ ...draft!.rules, entrants: draw.map((i) => draft!.players[i]), draw: true })

async function ask(d: Draft): Promise<void> {
  const out = await boardJson<{ plan: Fixtures | null }>('/tournament/preview', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...d.rules, entrants: d.players }),
  })
  if (d !== draft) return
  plan = usable(out) ? out.body!.plan : null
  const refused = !usable(out) && !UNKNOWN.includes(out.status)
  ;($('t-plan-go') as HTMLButtonElement).disabled = refused
  $('t-plan-say')!.textContent = refused ? boardErrorText(out)
    : plan ? '' : 'This board shows the matches here after its next update. You can start without it.'
  render()
}

function render(): void {
  if (!draft) return
  const d = draft, n = d.players.length
  const e = estimateTournament(d.time, pace)
  // a pool shows its first matches only; how many it plays is its own setting
  const all = d.rules.format === 'open_pool' && !d.time.target_games
  $('t-plan-line')!.textContent = plan
    ? drawLine(n, all ? (n * (n - 1)) / 2 : plan.matches, all ? [n - 1, n - 1] : plan.games, e) : ''
  $('t-plan-long')!.textContent = longNote(d.time, e)
  $('t-plan-playoffs')!.textContent = playoffsNote(d.time, pace)
  for (const id of ['t-plan-hint', 't-plan-shuffle']) $(id)!.classList.toggle('hidden', !plan)
  $('t-plan-hint')!.textContent = picked === null ? 'Tap two names to swap them.'
      + (isPoolFormat(String(d.rules.format)) ? ' Any order is fine: later you start whichever match is ready.' : '')
    : 'Now tap who changes places with ' + d.players[picked].name + '.'
  $('t-plan-body')!.innerHTML = plan ? fixturesHtml(plan, {
    name: (place) => d.players[draw[Number(place)]].name, keys: true,
    picked: picked === null ? null : String(draw.indexOf(picked)),
  }) : ''
}

export function shuffleDraw(): void {
  draw = shuffled(draw)
  picked = null
  render()
}

export function tapPlace(place: string): void {
  const who = draw[Number(place)]
  if (picked === null) picked = who
  else {
    if (picked !== who) draw = swapped(draw, picked, who)
    picked = null
  }
  render()
}
