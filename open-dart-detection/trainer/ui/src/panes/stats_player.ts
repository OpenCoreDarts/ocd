/** One player's windowed stats — layout A: sticky pickers, jump chips, one scroll.
 *
 *  Everything here comes from LOCAL /stats/player. The central XP strip is a bonus
 *  row: it renders if /profile answers and is skipped if it does not, so the view
 *  is complete with the network unplugged.
*/
import { $ } from '../lib/dom'
import { req } from '../lib/api'
import { esc, renderSection, type Section } from '../lib/statblocks'
import { boardFetch } from '../lib/transport'
import { PERIODS, isPeriod, periodNote, windowQuery, type StatsWindow } from '../lib/stats_period.ts'
import { idLine } from '../lib/detached_copy.ts'
import { matchAverageLine } from '../lib/match_average.ts'

type ModeEntry = { key: string; label: string; units: number; unit: string }
type WindowInfo = {
  unit: string; n: number; current: number; previous: number
  career: number; trend_ok: boolean; excluded_incomplete: number
}
type Payload = {
  display: string
  label: string | null
  window: WindowInfo
  modes: ModeEntry[]
  suppressed: { stat: string; why: string }[]
  sections: Section[]
}

let MODE: string | null = null
// The page's window: a count of games/legs, or a time range. Remembered on the tablet.
const WIN_KEY = 'dt_stats_win'
function savedWin(): StatsWindow {
  try {
    const v = localStorage.getItem(WIN_KEY)
    if (isPeriod(v)) return v
    if (v && COUNTS.includes(Number(v))) return Number(v)
  } catch (e) { /* storage blocked (private mode, site data off): the default stands*/ }
  return 10
}
function setWin(w: StatsWindow): void {
  WIN = w
  try { localStorage.setItem(WIN_KEY, String(w)) } catch (e) { /* the choice applies to this page, it is just not remembered*/ }
}
const COUNTS = [5, 10, 100]
let WIN: StatsWindow = 10
let WIN_LOADED = false
let SPY: IntersectionObserver | null = null

/** Open on this mode and bring one of its cards into view (the result's "See all targets",
 *). The window stays the one this tablet remembers. An unknown key falls back to the
 *  player's first mode, as always.*/
let JUMP: string | null = null
export function openPlayerStatsAt(modeKey: string, section: string): void {
  MODE = modeKey
  JUMP = section
}

export function resetPlayerStats(): void {
  JUMP = null
  MODE = null
  WIN = savedWin()
  if (SPY) { SPY.disconnect(); SPY = null }
}

function pickers(d: Payload): string {
  let s = '<div class="sticky top-0 z-10 bg-app pb-2">'
  s += '<div class="flex flex-wrap gap-2 items-center">'
  s += '<select id="stats-mode-sel" class="px-3 py-2 rounded-theme bg-surface-2 text-sm max-w-[14rem]">'
  for (const m of d.modes) {
    const sel = m.key === MODE ? ' selected' : ''
    s += '<option value="' + esc(m.key) + '"' + sel + '>' + esc(m.label) + '</option>'
  }
  s += '</select>'
  s += '<div class="inline-flex bg-surface-2 rounded-theme p-1">'
  const cls = (on: boolean) => on
    ? 'px-3 py-1 rounded-theme text-sm font-bold bg-surface-3 text-ink-bright'
    : 'px-3 py-1 rounded-theme text-sm text-ink-muted'
  for (const n of COUNTS) {
    s += '<button type="button" id="stats-win-' + n + '" class="' + cls(n === WIN) + '">' + n + '</button>'
  }
  s += '</div>'
  s += '<span class="text-xs text-ink-muted">' + esc(d.window.unit) + '</span>'
  // ...or a time range: this week / month / year against the one before.
  s += '<div class="inline-flex bg-surface-2 rounded-theme p-1">'
  for (const p of PERIODS) {
    s += '<button type="button" id="stats-win-' + p.key + '" class="' + cls(p.key === WIN) + '">' + p.label + '</button>'
  }
  s += '</div>'
  s += '</div>'
  s += '<p id="stats-window-note" class="text-xs text-ink-faint mt-1">' + esc(windowNote(d)) + '</p>'
  s += '</div>'
  return s
}

function windowNote(d: Payload): string {
  const w = d.window
  if (isPeriod(WIN)) return periodNote(WIN, w)
  // Include the selected window size so the 5/10/100 buttons have a visible effect
  // even when career is shorter than the window (e.g. "last 1 of 1" with n=5).
  const bits: string[] = [
    'window ' + w.n,
    'last ' + w.current + ' of ' + w.career + ' ' + w.unit,
  ]
  if (!w.trend_ok) {
    bits.push('too few to compare — no trend shown')
  } else if (w.previous < w.n) {
    bits.push('vs previous ' + w.previous)
  } else {
    bits.push('vs previous ' + w.previous)
  }
  if (w.excluded_incomplete > 0) {
    bits.push(w.excluded_incomplete + ' unfinished ' + w.unit
      + ' left out, so these will not match the board totals')
  }
  return bits.join(' · ')
}

function chips(d: Payload): string {
  let s = '<div id="stats-chips" class="flex gap-1 overflow-x-auto pb-2">'
  for (const sec of d.sections) {
    s += '<button type="button" data-stats-jump="' + esc(sec.key) + '" '
      + 'class="whitespace-nowrap px-3 py-1 rounded-theme bg-surface-2 text-xs text-ink-muted">'
      + esc(sec.label) + '</button>'
  }
  return s + '</div>'
}

function suppressed(d: Payload): string {
  if (!d.suppressed.length) return ''
  const names = d.suppressed.map(r => r.stat).join(', ')
  return '<p class="text-xs text-ink-faint mb-3">' + esc(names)
    + ' are hidden here — ' + esc(d.suppressed[0].why) + '.</p>'
}

async function centralStrip(player: string): Promise<string> {
  // Bonus only. A rig with no central must not see an error, so this never throws.
  // Identity + XP remain optional; the local windowed view below is complete offline.
  try {
    const qs = '?player=' + encodeURIComponent(player)
    const [pr, idv] = await Promise.all([
      boardFetch('/profile' + qs).then(r => (r.ok ? r.json() : null)).catch(() => null),
      // /identity/status 501s on crypto-less rigs — raw fetch, never throw into the pane.
      boardFetch('/identity/status' + qs).then(r => (r.ok ? r.json() : null)).catch(() => null),
    ])
    let s = ''
    if (idv && idv.claimed && idv.npub) {
      // the ID as "ID ✓", never the key's text. Offline: the check alone.
      s += '<div class="text-xs text-ink-muted mb-1">'
        + esc(idLine(!!(pr && pr.offline), !!(pr && pr.xp != null))) + '</div>'
    }
    if (pr && pr.xp != null) {
      s += '<div class="text-sm text-info-text mb-2">⭐ Level ' + esc(pr.level)
        + ' · 🔥 ' + esc(pr.streak) + '-day streak</div>'
    }
    const avg = matchAverageLine(pr && pr.match_average)
    if (avg) {
      s += '<div class="text-sm text-info-text mb-2">' + esc(avg) + '</div>'
    }
    return s
  } catch {
    return ''
  }
}

function wireSpy(host: HTMLElement): void {
  if (SPY) SPY.disconnect()
  const chipEls = Array.from(host.querySelectorAll('[data-stats-jump]')) as HTMLElement[]
  const on = 'whitespace-nowrap px-3 py-1 rounded-theme bg-accent text-xs text-accent-contrast font-bold'
  const off = 'whitespace-nowrap px-3 py-1 rounded-theme bg-surface-2 text-xs text-ink-muted'
  // IntersectionObserver, never a scroll handler: per-frame work on the SM-T510 is
  // exactly what the jank work bought its way out of.
  SPY = new IntersectionObserver(entries => {
    for (const e of entries) {
      if (!e.isIntersecting) continue
      const key = e.target.id.replace('stats-sec-', '')
      for (const c of chipEls) {
        c.className = c.getAttribute('data-stats-jump') === key ? on : off
      }
    }
  }, { rootMargin: '-20% 0px -70% 0px' })
  for (const sec of Array.from(host.querySelectorAll('[id^="stats-sec-"]'))) {
    SPY.observe(sec)
  }
  for (const c of chipEls) {
    c.onclick = () => {
      const target = host.querySelector('#stats-sec-' + c.getAttribute('data-stats-jump'))
      if (target) (target as HTMLElement).scrollIntoView({ behavior: 'smooth', block: 'start' })
    }
  }
}

export async function renderPlayerStats(player: string, host: HTMLElement): Promise<void> {
  if (!WIN_LOADED) { WIN_LOADED = true; WIN = savedWin() }   // at first open, not at import: storage can throw
  const qs = '?player=' + encodeURIComponent(player)
    + (MODE ? '&mode=' + encodeURIComponent(MODE) : '')
    + windowQuery(WIN, new Date())
  const d = (await req('/stats/player' + qs)) as Payload | null
  if (!d || !d.modes.length) {
    host.innerHTML = '<p class="text-ink-muted mt-2">no finished games yet for '
      + esc(player) + ' — play a game!</p>'
    return
  }
  MODE = d.modes.some(m => m.key === MODE) ? MODE : d.modes[0].key

  let html = '<div class="st-player">'
  html += await centralStrip(player)
  html += pickers(d)
  html += chips(d)
  html += suppressed(d)
  for (const sec of d.sections) html += renderSection(sec)
  html += '</div>'
  host.innerHTML = html

  const sel = $('stats-mode-sel') as HTMLSelectElement | null
  if (sel) {
    sel.onchange = () => { MODE = sel.value; void renderPlayerStats(player, host) }
  }
  for (const w of [...COUNTS, ...PERIODS.map(p => p.key)] as StatsWindow[]) {
    const b = $('stats-win-' + w)
    if (b) b.onclick = () => { setWin(w); void renderPlayerStats(player, host) }
  }
  wireSpy(host)
  if (JUMP) {
    const card = $('stats-sec-' + JUMP)
    JUMP = null
    if (card) card.scrollIntoView({ block: 'start' })
  }
}
