/** What an open pool shows beside the parts every tournament has: who is ready, and its open matches. */
import { $, esc } from '../lib/dom'
import { st } from '../lib/state'
import { boardJson } from '../lib/api'
import { isDoubles } from '../lib/tournament_formats'
import { averageNote, gamesNote, gamesPlayed, hereNow, isAway, noPairsText, openPairs, pairsLine, type Pool, type Row, type Slot } from '../lib/tournament_pool'
import { rulesText } from '../lib/tournament_setup'

/** Open matches shown before "Show all". */
const SHORT_LIST = 6

/** Who was tapped as standing at the board. Kept on the page only, until the next match starts. */
let ready: string[] = []
let all = false
/** Doubles: the board's matches for whoever was tapped, and the question they answer. */
let answer: { to: string; slots: Slot[] } | null = null
let asking = ''

export function forgetReady(): void { ready = []; all = false; answer = null; asking = '' }

/** The open matches for whoever is ready, the best suggestion first. */
export function poolMatches(t: Pool, slots: Slot[], cup: string, redraw: () => void): Slot[] {
  const here = hereNow(t)
  ready = ready.filter((id) => here.includes(id))
  if (!isDoubles(t.format)) return openPairs(slots, ready)
  if (!ready.length) return slots
  if (ready.length > 4) return []
  // another answer once a match is played, or somebody came or left
  const now = [Object.keys(t.engine?.results || {}).length, ...here]
  const to = cup + '/matches?who=' + ready.map(encodeURIComponent).join(',') + '#' + now.join()
  if (answer?.to === to) return answer.slots
  if (asking !== to) {
    asking = to
    void boardJson<{ matches: Slot[] }>(to.split('#')[0]).then((r) => {
      if (asking !== to) return                       // somebody else was tapped since
      asking = ''
      // no answer: the board's own list still says which of these can be played
      answer = { to, slots: r.ok && r.body ? r.body.matches
        : slots.filter((s) => ready.every((id) => [s.a, s.b, s.a2, s.b2].includes(id))) }
      redraw()
    })
  }
  return answer?.slots || slots                       // what stood here stays until the answer is in
}

/** The names to tap: who is ready, and after them who is away. A tap on those brings them `back`. */
export function renderReady(t: Pool, show: boolean, redraw: () => void, back: (id: string) => void): void {
  const block = $('t-who')!
  block.classList.toggle('hidden', !show)
  block.classList.toggle('flex', show)
  if (!show) return
  $('t-who-say')!.textContent = isDoubles(t.format) ? 'Tap who is ready, up to four' : 'Tap who is ready'
  const clear = $('t-who-clear')!
  clear.classList.toggle('invisible', !ready.length)      // keeps its room: the chips never move
  clear.onclick = () => { forgetReady(); redraw() }
  const box = $('t-who-chips')!
  box.innerHTML = ''
  const n = gamesPlayed(t)
  for (const id of [...hereNow(t), ...(t.engine?.away || [])]) {
    const e = t.entrants[id]
    if (isAway(t, id)) {
      const b = document.createElement('button')
      b.type = 'button'
      b.className = 'font-bold text-ink-muted'
      b.dataset.back = id
      b.textContent = e.name + ' · away'                // a player name is user input
      b.setAttribute('aria-label', e.name + ' is away. Tap: back in')
      b.onclick = () => { b.disabled = true; back(id) }
      box.appendChild(b)
      continue
    }
    const on = ready.includes(id)
    const b = document.createElement('button')
    b.type = 'button'
    b.setAttribute('aria-pressed', on ? 'true' : 'false')
    b.className = 'font-bold' + (on ? ' bg-accent text-accent-contrast' : '')     // one weight: a tap never widens a name
    const colour = st.PLAYER_COLORS[e.name.toLowerCase()]
    if (colour) { const dot = document.createElement('i'); dot.style.background = colour; b.appendChild(dot) }
    b.appendChild(document.createTextNode(e.name + ' · ' + (n[id] || 0)))      // a player name is user input
    b.onclick = () => {
      ready = on ? ready.filter((x) => x !== id) : [...ready, id]
      all = false
      redraw()
    }
    box.appendChild(b)
  }
}

/** A key that starts one match; `data-start` is read by the view's one click handler. */
export function startKey(t: Pool, s: Slot): string {
  return '<button type="button" data-start="' + esc(s.slot_id) + '" aria-label="Start ' + esc(pairsLine(t, s))
    + '" class="flex-none px-4 rounded-theme bg-surface-3 active:bg-surface-1 font-bold text-sm">Start</button>'
}

/** The open matches under the suggested one. */
export function poolListHtml(t: Pool, matches: Slot[]): string {
  if (!matches.length) return '<div class="text-sm text-ink-muted">' + esc(noPairsText(t, ready)) + '</div>'
  const rest = matches.slice(1)
  if (!rest.length) return ''
  const rows = all ? rest : rest.slice(0, SHORT_LIST)
  return '<div class="text-xs text-ink-faint">More open matches</div>'
    + rows.map((s) => '<div class="flex items-center gap-2 rounded-theme bg-surface-2 pl-3 pr-1.5 py-1.5" data-pair="' + esc(s.slot_id) + '">'
      + '<span class="flex-1 min-w-0 break-words text-sm font-semibold">' + esc(pairsLine(t, s)) + '</span>'
      + startKey(t, s) + '</div>').join('')
    + (rest.length > rows.length
      ? '<button type="button" id="t-pool-all" class="self-start px-4 rounded-theme bg-surface-2 font-bold text-sm">Show all '
        + matches.length + ' matches</button>' : '')
}
export function showAllMatches(): void { all = true }

const GRID = 'grid grid-cols-[2rem_minmax(0,1fr)_3.5rem_3.25rem_2.75rem] gap-2 px-3 items-center'

/** What a tap on a name in the table opens while the pool runs: whose keys are open, and who can
 *  leave for good now (not in the middle of their match). */
export interface NameKeys { open: string; retirable: string[] }

function nameKeysHtml(id: string, away: boolean, leaves: boolean): string {
  const key = 'class="px-4 rounded-theme bg-surface-3 active:bg-surface-1 font-bold text-sm'
  return '<div class="flex flex-wrap gap-2 px-3 pb-1" data-keys="' + esc(id) + '">'
    + '<button type="button" data-away="' + (away ? '' : '1') + '" ' + key + '">' + (away ? 'Back in' : 'Away for a bit') + '</button>'
    + (leaves ? '<button type="button" data-leave ' + key + ' text-warn-text">Leaves for good…</button>' : '') + '</div>'
}

/** A pool's table: rank, name, won and lost, win rate, leg difference. With `keys` a name can be
 *  tapped. */
export function poolTableHtml(t: Pool, done: boolean, keys: NameKeys | null = null): string {
  const tag = (r: Row, i: number): string => {
    const e = t.entrants[r.entrant] || { name: '' }
    return [t.cfg.handicap && (e.start || e.out) ? rulesText(e.start || t.cfg.start, e.out || t.cfg.out) : '',
      gamesNote(t, r), averageNote(t, i)].filter(Boolean).join(' · ')
  }
  const name = (r: Row, note: string): string => {
    const tap = !!keys && !r.left
    const words = '<span' + (tap ? ' class="underline decoration-dotted underline-offset-4"' : '') + '>' + esc(t.entrants[r.entrant]?.name || '?') + '</span>'
      + (note ? '<span class="block text-xs font-normal text-ink-muted">' + esc(note) + '</span>' : '')
    const look = 'min-w-0 break-words font-semibold' + (r.left || isAway(t, r.entrant) ? ' text-ink-muted' : '')
    return tap ? '<button type="button" data-name="' + esc(r.entrant) + '" aria-expanded="' + (keys?.open === r.entrant)
      + '" class="' + look + ' text-left">' + words + '</button>'
      : '<span class="' + look + '">' + words + '</span>'
  }
  return '<div class="' + GRID + ' text-xs text-ink-faint"><span>#</span><span>Player</span>'
    + '<span class="text-right">W–L</span><span class="text-right">Win %</span><span class="text-right">+/−</span></div>'
    + (t.standings || []).map((r, i) => {
      const note = tag(r, i)
      const first = done && r.rank === 1             // a pair that won the final shares it
      const d = r.leg_diff || 0
      return '<div class="' + GRID + ' rounded-theme py-1.5 text-sm tabular-nums ' + (first ? 'bg-accent/10 ring-1 ring-accent-text/40' : 'bg-surface-1')
        + '" data-row="' + esc(r.entrant) + '"><span class="text-ink-faint">' + esc(r.rank) + '</span>'
        + name(r, note)
        + '<span class="text-right">' + esc(r.wins) + '–' + esc(r.losses) + '</span>'
        + '<span class="text-right">' + (r.played ? esc(r.win_pct) : '–') + '</span>'
        + '<span class="text-right">' + (d > 0 ? '+' : d < 0 ? '−' : '') + Math.abs(d) + '</span></div>'
        + (keys && keys.open === r.entrant && !r.left
          ? nameKeysHtml(r.entrant, isAway(t, r.entrant), keys.retirable.includes(r.entrant)) : '')
    }).join('')
}
