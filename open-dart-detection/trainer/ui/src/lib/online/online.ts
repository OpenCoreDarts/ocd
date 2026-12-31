/**
 * Online 501 chrome — this tablet detects; the scoreboard is the shared
 * @ocd/matchview renderer (same MatchView the hub paints).
 *
 * Driven off GameView (online + state). Never invents a second scoreboard.
*/

import { matchViewFromTrainer, renderMatchView, visitText } from '@ocd/matchview'
import { $, setText } from '../dom'
import { accentIn, inkFor, setRemoteColors } from '../colors'
import { turnRing } from '../turn_ring'
import { matchSettingsLine } from '../labels'
import type { GameView } from '../types'
import { onlineSessionControls } from './online_session'
import { isHostedSession } from './hosted_player'
import { onlineAlert } from './online_alert'
import { bannerLinkText } from './banner_link'
import { getHubFacts, visitBustedFor } from '../turn_view'
import { currentYourWay, noteYourWay, onYourWayRepaint } from './your_way'

export type OnlinePublic = NonNullable<GameView['online']>

export { onlineSessionControls } from './online_session'

let boundSession = false
export function isOnlineBound(): boolean { return boundSession }

function applySessionControls(bound: boolean): void {
  boundSession = bound
  const c = onlineSessionControls(bound, isHostedSession())
  const ng = $('newgame')
  const rp = $('repeatgame')
  const bar = $('online-end')
  if (bar) bar.classList.toggle('hidden', c.endBarHidden)
  if (rp) rp.classList.toggle('hidden', c.repeatHidden)
  if (ng) {
    ng.textContent = c.newGameLabel
    ng.classList.toggle('col-span-3', c.newGameColSpan === 3)
    ng.classList.toggle('col-span-4', c.newGameColSpan === 4)
    // End match is outlined, like Clear visit: the one filled key on the panel is the primary
    ng.classList.toggle('bg-transparent', bound)
    ng.classList.toggle('active:bg-danger-soft', bound)
    ng.classList.toggle('border-2', bound)
    ng.classList.toggle('border-danger', bound)
    ng.classList.toggle('text-danger-text', bound)
    ng.classList.toggle('bg-surface-3', !bound)
    ng.classList.toggle('active:bg-surface-2', !bound)
  }
}

/**
 * The online chrome's own warning row. Built here rather than in index.html so the
 * hosted /board bundle and the LAN page get it from the one source, and so it cannot
 * collide with the fixed top strips (#offline-banner / #low-global-banner / #stale-tab-
 * banner) — it sits directly above the scoreboard that is telling the lie.
 *
 * Same shape as those strips on purpose: loud, full width, tokens only, no buttons
 * injected into the action cluster.
*/
function alertRow(): HTMLElement | null {
  const ban = $('online-banner') as HTMLElement | null
  if (!ban) return null
  let el = ban.querySelector('#online-alert') as HTMLElement | null
  if (!el) {
    el = document.createElement('div')
    el.id = 'online-alert'
    el.setAttribute('role', 'status')
    const meta = $('online-banner-meta')
    if (meta && meta.parentNode === ban) ban.insertBefore(el, meta.nextSibling)
    else ban.insertBefore(el, ban.firstChild)
  }
  return el
}

const ALERT_BASE = 'mb-1 rounded-theme px-2 py-1.5 text-xs font-bold text-center'

/** Paint (or hide) the one warning that matters most right now.*/
export function syncOnlineAlert(online: GameView['online'] | null | undefined): void {
  // A lean /poll tick omits `online` — that is no information, not "all clear".
  if (online === undefined) return
  const el = alertRow()
  if (!el) return
  const a = onlineAlert(online)
  if (!a.kind) {
    el.classList.add('hidden')
    el.textContent = ''
    return
  }
  const cls = a.severe
    ? ALERT_BASE + ' bg-danger text-danger-contrast'
    : ALERT_BASE + ' bg-warn text-warn-contrast'
  if (el.className !== cls) el.className = cls          // idempotent: poll repaints ~2.5x/s
  setText(el, a.text)
  el.classList.remove('hidden')
}

/** Show/hide the online strip and start-screen suppression.*/
export function syncOnlineChrome(online: GameView['online'] | null | undefined): void {
  const ban = $('online-banner') as HTMLElement | null
  if (!ban) return
  // Lean /poll ticks omit `online` — do not flash the strip off mid-match.
  if (online === undefined) return

  const bound = !!(online && online.bound)
  ban.classList.toggle('hidden', !bound)
  applySessionControls(bound)
  syncOnlineAlert(online)
  if (!bound) return

  const line = $('online-banner-line')
  const link = $('online-banner-link') as HTMLAnchorElement | null
  const turn = online!.is_my_turn
  const status = online!.hub_status || ''
  const name = online!.name || 'you'
  let msg = 'Scoreboard below matches ocdarts.com. This board detects.'
  // More than two seats (bridge `other_boards`): there is no one opponent to name.
  const many = Array.isArray((online as { other_boards?: unknown }).other_boards)
  const whose = many ? `${(online as { waiting_for?: string | null }).waiting_for || 'Another player'}’s throw` : 'Opponent’s throw'
  if (status === 'open') {
    msg = many ? 'Waiting for the other players to join the hub match…' : 'Waiting for opponent to join the hub match…'
  } else if (status === 'done') {
    msg = 'Match over'
  } else if (status === 'live') {
    if (turn === true) msg = `Your throw (${name})`
    else if (turn === false) {
      // say it plainly if they have already thrown. The darts are in the board and
      // they are safe — the one thing the player needs to know is that they still count.
      const early = Number(online!.pending_early || 0)
      msg = early > 0
        ? `${whose} — wait. ${early} dart${early === 1 ? '' : 's'} you already threw ${early === 1 ? 'is' : 'are'} held and will count.`
        : `${whose} — wait`
    }
    else msg = `Online (${status})`
  }
  // The alert row above already says the loud part in full — appending it here as well
  // just truncates both (the line is `truncate`).
  if (online!.last_error && !onlineAlert(online).kind) {
    msg += ' · ' + online!.last_error
  }
  if (line) line.textContent = msg

  const url = online!.play_url || ''
  if (link) {
    if (url) {
      link.href = url
      link.textContent = bannerLinkText(url, isHostedSession())
      link.classList.remove('hidden')
    } else {
      link.classList.add('hidden')
    }
  }

  // Headless: free-play start picker is wrong while bound to a hub match.
  const start = $('start') as HTMLElement | null
  if (start && online!.headless_game_ui !== false) {
    start.style.display = 'none'
  }
}

/**
 * One card per seat: index.html carries the two cards of every 2-seat match;
 * a match of more seats gets copies of the seat-1 card — the same card — on
 * a grid of that many equal columns. A 2-seat match that follows gets the two cards back, untouched.
*/
export function seatCards(root: HTMLElement, nSeats: number): void {
  const second = root.querySelector("[data-mu-seat='1']") as HTMLElement | null
  const grid = second?.parentElement
  if (!second || !grid) return
  for (const extra of Array.from(grid.querySelectorAll('[data-mu-extra]'))) {
    const s = Number((extra as HTMLElement).dataset.muSeat)
    if (!(s < nSeats)) extra.remove()
  }
  for (let s = 2; s < nSeats; s++) {
    if (grid.querySelector(`[data-mu-seat='${s}']`)) continue
    const card = second.cloneNode(true) as HTMLElement
    card.dataset.muSeat = String(s)
    card.dataset.muExtra = ''
    card.classList.remove('is-turn', 'is-waiting')
    grid.appendChild(card)
  }
  // Literal class names: Tailwind keeps only what it finds in the sources.
  grid.classList.toggle('grid-cols-2', nSeats <= 2)
  grid.classList.toggle('grid-cols-3', nSeats === 3)
  grid.classList.toggle('grid-cols-4', nSeats >= 4)
}

/** No dart of the match thrown yet (no leg won, no dart counted): the one time the format shows.*/
export function noDartYet(s: Record<string, any> | null | undefined): boolean {
  if (!s) return true
  if ((Array.isArray(s.legs) ? s.legs : []).some((x: unknown) => Number(x) > 0)) return false
  const d = s.darts ?? s.darts_thrown
  return (Array.isArray(d) ? d.reduce((x: number, y: unknown) => x + (Number(y) || 0), 0) : Number(d || 0)) === 0
}

/** Paint remaining / legs / turn from the same adapter the hub uses.*/
export function paintOnlineMatch(v: GameView): void {
  const root = $('match-ui-root') as HTMLElement | null
  if (!root) return
  // Lean /poll ticks omit `online` — do not blank the last painted scoreboard.
  if (v.online === undefined) return
  if (!v.online.bound) { setRemoteColors(null, null); return }
  const view = matchViewFromTrainer(v)
  // Each seat's own picked colour, from the hub — held for the lean ticks between
  // full envelopes, so the cards never flicker back to the defaults.
  setRemoteColors(view.players, v.online.player_colors)
  const nSeats = Math.max(2, view.players.length)
  seatCards(root, nSeats)
  renderMatchView(root, view)
  // The bull-off game publishes remaining 501 for the match about to start. Those
  // cards are painted before the bull-off screen, so the 501 would show until that
  // screen hid them; the match has not started scoring yet.
  if (view.inBull) {
    for (const el of root.querySelectorAll("[data-mu='remaining']")) {
      (el as HTMLElement).textContent = '—'
    }
  }
  // A tapped card opens its player's visits sheet (app/visits_sheet.ts) — only
  // for a seat whose column the board has (the match port's journal chalk, both seats).
  const cols = (v as { chalk?: { cols?: unknown[] } | null }).chalk?.cols
  for (const card of root.querySelectorAll('[data-mu-seat]')) {
    const i = Number((card as HTMLElement).dataset.muSeat)
    if (Array.isArray(cols) && cols[i]) {
      card.setAttribute('data-vs-seat', String(i))
      card.setAttribute('role', 'button')
      card.setAttribute('tabindex', '0')
      card.setAttribute('aria-label', (view.players[i] || '') + ': show the visits of this leg')
    } else {
      for (const a of ['data-vs-seat', 'role', 'tabindex', 'aria-label', 'aria-expanded']) card.removeAttribute(a)
    }
  }
  // Numbers only (v15): −visit, player-color fill. Ø is MatchView.threeDartAvg
  // (shared renderer) — never recomputed from remaining/darts.
  // The outline follows whose darts are ON THE BOARD (display_current), not `cur`: cur rotates
  // on the thrower's dart 3, so during the opponent's check-and-pull window the WAITING
  // player's card lit up as if it were their turn (same rule as the local 501 cards and as
  // the bridge's is_my_turn).
  const turnSeat = view.displayCurrentSeat ?? view.currentSeat
  const live = view.status === 'live' && !view.isOver
  const hub = getHubFacts()
  const gameLine = root.querySelector("[data-mu='game-line']") as HTMLElement | null
  if (gameLine) gameLine.textContent = matchSettingsLine(v.state as Record<string, any> | null, hub)
  // The format is said once: on the cards until the match's first dart.
  // custom.css hides the line otherwise.
  root.toggleAttribute('data-fresh', noDartYet(v.state as Record<string, any> | null))
  const inBull = v.state?.game === 'bulloff'
  for (let seat = 0; seat < nSeats; seat++) {
    const col = root.querySelector(`[data-mu-seat='${seat}']`) as HTMLElement | null
    if (!col) continue
    const ac = accentIn(view.players, seat)
    col.style.background = ac
    col.style.color = inkFor(ac)
    col.style.setProperty('--turn-c', turnRing(ac))
    col.classList.toggle('is-turn', live && turnSeat === seat)
    col.classList.toggle('is-waiting', live && turnSeat != null && turnSeat !== seat)
    const visitEl = col.querySelector("[data-mu='visit-total']") as HTMLElement | null
    if (visitEl) {
      const n = Math.abs(parseInt((visitEl.textContent || '').replace(/[^\d-]/g, ''), 10) || 0)
      // A busted visit scores nothing: "-180" on the card told the waiting player it counted.
      // Same field, the one word that is true.
      const bust = n && visitBustedFor(v, seat, hub)
      // A bull-off dart scores nothing: "-19" under 501 said it had.
      visitEl.textContent = visitText(n, { busted: !!bust, inBull })
    }
    // Round, legs "(n)", first 9, the whole-match brackets and the starter dot are the shared
    // card painter's — the same for the hosted match page.
  }
  // My way at their score is the three dart fields, not this row. The row
  // stays in the markup and is left empty; the stylesheet collapses it.
  noteYourWay(v.online.your_way, inBull)
  paintYourWay(root)
}

/** The old "Your way" row. It stays empty: the route is in the dart fields.*/
function paintYourWay(root: HTMLElement): void {
  const line = currentYourWay()
  for (const el of root.querySelectorAll("[data-mu-seat] [data-mu='your-way']")) {
    const seat = Number((el.closest('[data-mu-seat]') as HTMLElement).dataset.muSeat)
    const text = line && line.seat === seat ? line.text : ''
    if (el.textContent !== text) el.textContent = text
  }
}

onYourWayRepaint(() => {
  const root = typeof document !== 'undefined' ? document.getElementById('match-ui-root') : null
  if (root) paintYourWay(root)
})
