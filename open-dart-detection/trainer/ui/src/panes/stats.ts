/** Stats pane — board overview first, then a per-player view.*/
import { $, esc } from '../lib/dom'
import { hideScreen, showScreen } from '../app/panes'
import { boardJson, req } from '../lib/api'
import { detectionCard, detectionMm, detectionPct } from '../lib/detection_card'
import type { RigsPayload } from '../lib/detection_card'
import { LABELS, BOARD_LABELS } from '../lib/labels'
import { openPlayerStatsAt, renderPlayerStats, resetPlayerStats } from './stats_player'
import { statsOpensOn } from '../lib/stats_open'
import { isHostedSession } from '../lib/online/hosted_player'

/** null = whole board; otherwise normalised player name.*/
let STATS_PLAYER: string | null = null
/** Last board payload — drives the player selector even while viewing a person.*/
let BOARD_CACHE: BoardStats | null = null
/** The board's own GET /stats/rigs (the Detection card); null = no answer.*/
let RIGS_CACHE: RigsPayload | null = null
/** The home's player while Stats is being opened from its button: resolved once the board's player
 *  list is in, then cleared, so the selector's own choice is never overridden.*/
let OPEN_ON: string | null = null

type BoardPlayer = {
  player: string
  display: string
  games: number
  finished?: number
  throws: number
  last_ts: number | null
}
type BoardMode = {
  mode: string
  games: number
  finished: number
  abandoned?: number
  throws: number
}
type BoardModel = {
  model_version: string | null
  throws: number
  accepted: number
  corrected: number
  acceptance: number | null
  median_fix_mm: number | null
  early: boolean
  second_look?: boolean
}
type BoardStats = {
  totals: {
    games: number
    finished: number
    abandoned?: number
    throws: number
    corrected?: number
    bounced?: number
    model_throws?: number
    acceptance?: number | null
    players: number
    first_ts: number | null
    last_ts: number | null
  }
  by_mode: BoardMode[]
  by_model: BoardModel[]
  players: BoardPlayer[]
}

/** Fixed column templates so header + body cells share one grid and line up.*/
const COL = {
  mode: 'grid-cols-[minmax(0,1fr)_4.5rem_4.5rem_4.5rem]',
  player: 'grid-cols-[minmax(0,1fr)_4.5rem_4.5rem]',
  model: 'grid-cols-[minmax(0,1.4fr)_5rem_3.5rem_4.75rem]',
} as const

function modeLabel(mode: string): string {
  return BOARD_LABELS[mode] || LABELS[mode] || mode
}

function renderSelector(players: BoardPlayer[]): void {
  const host = $('stats-who')
  if (!host) return
  const opts: { key: string | null; label: string }[] = [
    { key: null, label: 'Whole board' },
  ]
  for (const p of players) {
    opts.push({
      key: p.player,
      label: `${p.display} · ${p.throws} dart${p.throws === 1 ? '' : 's'}`,
    })
  }
  // Keep a selected user in the list even if board cache has no row for them yet
  // (e.g. only central history, no local games).
  if (STATS_PLAYER && !opts.some(o => o.key === STATS_PLAYER)) {
    opts.push({ key: STATS_PLAYER, label: STATS_PLAYER })
  }
  let html = '<label class="text-xs text-ink-muted mr-2">show</label>'
  html += '<select id="stats-player-sel" class="px-3 py-2 rounded-theme bg-surface-2 text-sm max-w-[16rem]">'
  for (const o of opts) {
    const val = o.key == null ? '' : o.key
    const sel = (STATS_PLAYER == null && o.key == null) || STATS_PLAYER === o.key ? ' selected' : ''
    html += `<option value="${esc(val)}"${sel}>${esc(o.label)}</option>`
  }
  html += '</select>'
  host.innerHTML = html
  const sel = $('stats-player-sel') as HTMLSelectElement | null
  if (sel) {
    sel.onchange = () => {
      const v = (sel.value || '').trim()
      STATS_PLAYER = v ? v : null
      OPEN_ON = null          // a pick made while the page loads is never undone by the home's player
      void showStats()
    }
  }
}

function renderBoard(d: BoardStats, rigs: RigsPayload | null): string {
  const t = d.totals || {
    games: 0, finished: 0, abandoned: 0, throws: 0, players: 0,
    corrected: 0, bounced: 0, acceptance: null,
  }
  if (!t.throws && !t.games) {
    // A Stats-off board has throws the games list hides. The Detection card can still speak.
    const card = detectionCard(rigs)
    if (card) return '<div class="st-grid">' + card + '</div>'
    return '<p class="text-ink-muted mt-1">no throws on this board yet — play a game!</p>'
  }
  const abandoned = t.abandoned != null ? t.abandoned : Math.max(0, (t.games || 0) - (t.finished || 0))
  let s = ''
  // the page's cards (the setup screen's .su-card): side by side where there is room
  s += '<div class="st-grid">'

  // —— Overview tiles ——
  s += '<section class="su-card"><h3 class="su-h">This board</h3>'
  s += '<div class="grid grid-cols-3 gap-2">'
  s += tile('Darts', String(t.throws))
  s += tile('Finished games', String(t.finished))
  s += tile('Players', String(t.players))
  s += '</div>'
  if (abandoned > 0) {
    s += '<p class="su-note">'
      + esc(abandoned) + ' game' + (abandoned === 1 ? '' : 's')
      + ' started but not finished (abandoned / still open)</p>'
  }

  // Extra board-level meters (not a model table)
  const bits: string[] = []
  // "left as scored" is over the darts the model proposed only. It is NOT the Detection card's
  // share (every dart the board should have seen, phantoms included): two numbers, two names.
  if (t.acceptance != null) bits.push('model darts left as scored <b id="stats-left-as-scored" class="text-ok-text">' + detectionPct(t.acceptance) + '</b>')
  if (t.corrected != null) bits.push(esc(t.corrected) + ' corrected')
  if (t.bounced != null && t.bounced > 0) bits.push(esc(t.bounced) + ' bounce')
  if (bits.length) {
    s += '<p class="text-sm text-ink">' + bits.join(' · ') + '</p>'
  }
  s += '</section>'

  // —— Detection: how often the board got a dart right by itself ——
  s += detectionCard(rigs)

  // —— By game mode ——
  s += '<section class="su-card"><h3 class="su-h">By game mode</h3>'
  if (!d.by_mode || !d.by_mode.length) {
    s += '<p class="su-note">no games yet</p>'
  } else {
    s += '<div class="rounded-theme bg-surface-2 overflow-hidden text-sm">'
    s += row(COL.mode, true,
      cell('Mode', false),
      cell('Darts', true),
      cell('Finished', true),
      cell('Abandoned', true))
    for (const m of d.by_mode) {
      const ab = m.abandoned != null ? m.abandoned : Math.max(0, m.games - m.finished)
      s += row(COL.mode, false,
        cell(modeLabel(m.mode), false),
        cell(String(m.throws), true, 'font-bold'),
        cell(String(m.finished), true),
        cell(ab ? String(ab) : '—', true, 'text-ink-faint'))
    }
    s += '</div>'
    s += '<p class="su-note">Finished = game completed. Abandoned = started then left / replaced.</p>'
  }
  s += '</section>'

  // —— Players ——
  if (d.players && d.players.length) {
    s += '<section class="su-card"><h3 class="su-h">Players on this board</h3>'
    s += '<div class="rounded-theme bg-surface-2 overflow-hidden text-sm">'
    s += row(COL.player, true,
      cell('Player', false),
      cell('Darts', true),
      cell('Games', true))
    for (const p of d.players) {
      s += '<button type="button" data-stats-player="' + esc(p.player) + '" '
        + 'class="w-full grid ' + COL.player + ' gap-x-2 px-3 py-2 border-b border-line/60 last:border-0 text-left active:bg-surface-3 items-baseline">'
      s += cell(p.display, false, 'font-semibold')
      s += cell(String(p.throws), true)
      s += cell(String(p.games), true)
      s += '</button>'
    }
    s += '</div>'
    s += '<p class="su-note">Tap a name for personal heatmap &amp; profile</p></section>'
  }

  // —— Models last (board-level detection history) ——
  s += '<section class="su-card"><h3 class="su-h">Models</h3>'
  if (!d.by_model || !d.by_model.length) {
    s += '<p class="su-note">no model-scored darts yet</p>'
  } else {
    s += '<div class="rounded-theme bg-surface-2 overflow-hidden text-sm">'
    s += row(COL.model, true,
      cell('Version', false),
      cell('Accept', true),
      cell('Darts', true),
      cell('Fix', true))
    for (const m of d.by_model) {
      const ver = (m.model_version || '(unknown)') + (m.second_look ? ' + second look' : '')
      const early = m.early ? ' <span class="text-ink-faint text-xs">early</span>' : ''
      const fix = detectionMm(m.median_fix_mm)
      s += row(COL.model, false,
        '<span class="font-mono text-xs truncate min-w-0" title="' + esc(ver) + '">' + esc(ver) + early + '</span>',
        '<span class="text-right font-bold text-ok-text tabular-nums">' + detectionPct(m.acceptance) + '</span>',
        cell(String(m.throws), true),
        cell(fix, true, 'text-ink-muted'))
    }
    s += '</div>'
    s += '<p class="su-note">Accept = left as the board scored them. Fix = median correction distance. “+ second look” = darts scored while the second look was on.</p>'
  }
  s += '</section>'

  s += '</div>'
  return s
}

function cell(text: string, right: boolean, extra = ''): string {
  const align = right ? 'text-right' : 'text-left'
  return '<span class="' + align + ' tabular-nums min-w-0 ' + extra + '">' + esc(text) + '</span>'
}

function row(cols: string, header: boolean, ...cells: string[]): string {
  const base = 'grid ' + cols + ' gap-x-2 px-3 items-baseline '
  const cls = header
    ? base + 'py-1.5 text-xs text-ink-muted border-b border-line'
    : base + 'py-2 text-sm border-b border-line/60 last:border-0'
  return '<div class="' + cls + '">' + cells.join('') + '</div>'
}

function tile(label: string, value: string): string {
  return '<div class="rounded-theme bg-surface-2 px-3 py-2 text-center">'
    + `<div class="fig text-2xl font-bold text-ok-text tabular-nums">${esc(value)}</div>`
    + `<div class="text-xs text-ink-muted">${esc(label)}</div>`
    + '</div>'
}

export async function showStats() {
  showScreen('stats-pane')
  const title = $('stats-title')
  const body = $('stats-body')
  body.innerHTML = '<p class="text-ink-muted">loading…</p>'

  // Always refresh board payload (player list + board view).
  // /stats/rigs not through req(): a board that cannot answer (an older trainer behind a newer
  // hosted page, or the hosted page, where it is not relayed) shows no Detection card and no
  // error. Asked for beside /stats/board, not after it: both read the whole of stats.db.
  const [board, rigs] = await Promise.all([
    req('/stats/board') as Promise<BoardStats | null>,
    STATS_PLAYER == null ? boardJson<RigsPayload>('/stats/rigs') : Promise.resolve(null),
  ])
  if (board) BOARD_CACHE = board
  if (rigs) RIGS_CACHE = (rigs.ok && rigs.body) ? rigs.body : null
  const players = (BOARD_CACHE && BOARD_CACHE.players) || []
  if (OPEN_ON != null) {
    STATS_PLAYER = statsOpensOn(OPEN_ON, players, isHostedSession())
    OPEN_ON = null
  }
  renderSelector(players)

  if (STATS_PLAYER == null) {
    if (title) title.textContent = 'Board stats'
    body.innerHTML = BOARD_CACHE
      ? renderBoard(BOARD_CACHE, RIGS_CACHE)
      : '<p class="text-ink-muted">could not load board stats</p>'
    // Wire player row taps
    body.querySelectorAll('[data-stats-player]').forEach(el => {
      (el as HTMLElement).onclick = () => {
        STATS_PLAYER = (el as HTMLElement).getAttribute('data-stats-player')
        OPEN_ON = null
        void showStats()
      }
    })
    return
  }

  if (title) {
    const row = players.find(p => p.player === STATS_PLAYER)
    const disp = row ? row.display : STATS_PLAYER
    title.textContent = disp
  }
  await renderPlayerStats(STATS_PLAYER, body)
}

/** The Stats page on one player's mode, one card in view: opened from the result of a drill.
 *  The caller hides its own screen in the same turn, so ✕ returns to it.*/
export function showStatsAt(player: string, modeKey: string, section: string): Promise<void> {
  STATS_PLAYER = player
  OPEN_ON = null
  resetPlayerStats()
  openPlayerStatsAt(modeKey, section)
  return showStats()
}

export function init(): void {
  $('show-stats')!.onclick = () => {
    // Open on the home's player when they have a finished game here, else the whole board; the
    // other is one selector step away (it used to always open the board).
    STATS_PLAYER = null
    OPEN_ON = (($('name') as HTMLInputElement | null)?.value) || ''
    resetPlayerStats()
    void showStats()
  }
  $('stats-close')!.onclick = () => {
    if (!$('stats-pane')) return
    resetPlayerStats()
    hideScreen('stats-pane')
  }
}
