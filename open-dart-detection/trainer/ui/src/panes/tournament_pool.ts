/** What an open pool shows beside the parts every tournament has: who is ready, and its open matches. */
import { $, esc } from '../lib/dom'
import { st } from '../lib/state'
import { gamesPlayed, noPairsText, openPairs, pairsLine, type Pool, type Slot } from '../lib/tournament_pool'
import { rulesText } from '../lib/tournament_setup'

/** Open matches shown before "Show all". */
const SHORT_LIST = 6

/** Who was tapped as standing at the board. Kept on the page only, until the next match starts. */
let ready: string[] = []
let all = false

export function forgetReady(): void { ready = []; all = false }

/** The open matches for whoever is ready, the best suggestion first. */
export function poolMatches(t: Pool, slots: Slot[]): Slot[] {
  ready = ready.filter((id) => t.entrants[id] && !t.entrants[id].retired)
  return openPairs(slots, ready)
}

export function renderReady(t: Pool, show: boolean, redraw: () => void): void {
  const block = $('t-who')!
  block.classList.toggle('hidden', !show)
  block.classList.toggle('flex', show)
  if (!show) return
  const clear = $('t-who-clear')!
  clear.classList.toggle('invisible', !ready.length)      // keeps its room: the chips never move
  clear.onclick = () => { forgetReady(); redraw() }
  const box = $('t-who-chips')!
  box.innerHTML = ''
  const n = gamesPlayed(t)
  for (const [id, e] of Object.entries(t.entrants)) {
    if (e.retired) continue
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

/** A pool's table: rank, name, won and lost, win rate, leg difference. */
export function poolTableHtml(t: Pool, done: boolean): string {
  const tag = (id: string, r: { qualified?: boolean; left?: boolean }): string => {
    const e = t.entrants[id] || { name: '' }
    return [t.cfg.handicap && (e.start || e.out) ? rulesText(e.start || t.cfg.start, e.out || t.cfg.out) : '',
      r.left ? 'left' : (r.qualified === false ? 'fewer than 2 games' : '')].filter(Boolean).join(' · ')
  }
  return '<div class="' + GRID + ' text-xs text-ink-faint"><span>#</span><span>Player</span>'
    + '<span class="text-right">W–L</span><span class="text-right">Win %</span><span class="text-right">+/−</span></div>'
    + (t.standings || []).map((r, i) => {
      const note = tag(r.entrant, r)
      const first = done && i === 0
      const d = r.leg_diff || 0
      return '<div class="' + GRID + ' rounded-theme py-1.5 text-sm tabular-nums ' + (first ? 'bg-accent/10 ring-1 ring-accent-text/40' : 'bg-surface-1')
        + '" data-row="' + esc(r.entrant) + '"><span class="text-ink-faint">' + esc(r.rank) + '</span>'
        + '<span class="min-w-0 break-words font-semibold' + (r.left ? ' text-ink-muted' : '') + '">'
        + esc(t.entrants[r.entrant]?.name || '?')
        + (note ? '<span class="block text-xs font-normal text-ink-muted">' + esc(note) + '</span>' : '') + '</span>'
        + '<span class="text-right">' + esc(r.wins) + '–' + esc(r.losses) + '</span>'
        + '<span class="text-right">' + (r.played ? esc(r.win_pct) : '–') + '</span>'
        + '<span class="text-right">' + (d > 0 ? '+' : d < 0 ? '−' : '') + Math.abs(d) + '</span></div>'
    }).join('')
}
