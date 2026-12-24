/**
 * The online turn, said in the status cell, plus the waiting seat's locked controls.
 * The banner over the panel that said it too is gone: the turn is said once, by the
 * status cell. The decision lives in lib/turn_view (DOM-free, tested); this file only
 * paints it.
 *
 * Runs once per FULL envelope, right after renderView's own chain (render.ts wraps the
 * frozen _renderView and calls this afterwards), so whatever that chain wrote into the
 * status bar for a thrower is replaced for the person who is not throwing. Writes only on
 * change: the poll repaints ~2.5×/s and a same-text write still dirties layout on the
 * SM-T510. No per-frame work, no timers.
 *
 * Deliberately does not import app/render (render imports this — no cycle); the WAIT cell
 * is painted here with the same PHASE table setReady uses.
*/
import { $, setText } from '../lib/dom'
import { st } from '../lib/state'
import { themeColor } from '../lib/theme'
import { setGlow } from '../lib/glow'
import { PHASE } from '@ocd/matchview'
import type { GameView } from '../lib/types'
import { syncCropStrip } from './dart_crop_strip'
import { lastDartAtDouble, visitIsCheckout, visitScoreTotal } from '../lib/online/dart_crops'
import { syncBullScreen } from './bull_screen'
import { syncOppCam } from './opp_cam'
import { applyTurnColor, getHubFacts, legWonNotice, rememberHubUrl, shownState, turnView, type TurnInfo, type TurnViewInput } from '../lib/turn_view'

/** The waiting seat's visit controls: locked and dimmed where they stand while they do nothing —
 *  never hidden, the panel does not move between turns. End match / Leaderboard /
 *  Settings stay live.*/
const VISIT_CONTROLS = ['save', 'visit', 'bounce', 'phantom', 'missing', 'bounce-hit', 'bounce-missed', 'bounce-cancel', 'detect']

let last: TurnInfo | null = null
let lastWaitMsg = ''               // the sentence this module last put in #msg (waiting, or my turn's news)
let legsSeen: { match: string; legs: Array<number | null> } | null = null

function paintLock(t: TurnInfo, v: TurnViewInput & { disputed?: boolean; resumable?: boolean }): void {
  // A live dispute or a revertable pull is about THIS board's own visit — the slot that
  // carries it (#save) must stay usable whoever's turn the hub thinks it is.
  const keepSave = !!(v.disputed || v.resumable)
  const reason = t.lock ? (t.msg || t.headline) : ''
  // Re-applied on EVERY envelope, not only when the reason changes: render.ts rewrites
  // #visit's className per render (Clear visit), which silently dropped the dimming — the
  // waiting seat's "Clear visit → dart 1" looked live again. classList.toggle /
  // a same-value `disabled` write are no-ops when nothing changed.
  for (const id of VISIT_CONTROLS) {
    const b = $(id) as HTMLButtonElement | null
    if (!b) continue
    const lock = !!reason && !(id === 'save' && keepSave)
    if (b.disabled !== lock) b.disabled = lock
    // Dimmed in place, not folded away (hiding the keys moved the panel
    // between throws; they used to be hidden). data-turn-lock carries the look (custom.css): an attribute survives render's
    // class repaints, and it out-ranks the opacity class Clear visit carries.
    if (lock) {
      if (b.title !== reason) {
        b.setAttribute('aria-disabled', 'true')
        b.title = reason
      }
      if (!b.dataset.turnLock) b.dataset.turnLock = '1'
    } else if (b.dataset.turnLock) {
      b.removeAttribute('aria-disabled')
      b.removeAttribute('title')
      delete b.dataset.turnLock
    }
  }
}

/** The status bar of the player who is NOT throwing: WAIT + what the other player is doing.*/
function paintWaitStatus(t: TurnInfo, v: { disputed?: boolean }): boolean {
  const say = t.say || t.msg
  if (!t.lock || !say || v.disputed) return false
  setText($('msg'), say)
  lastWaitMsg = say
  const ready = $('ready')
  const bar = $('status-bar') as HTMLElement | null
  const txt = ready && ready.querySelector('.ready-txt')
  if (ready && (!txt || txt.textContent !== 'WAIT')) {
    const hex = themeColor(PHASE.idle.token)
    if (bar) bar.style.borderColor = hex
    ready.innerHTML = '<span style="width:9px;height:9px;border-radius:50%;flex:none;background:' + hex
      + ';box-shadow:0 0 0 4px ' + hex + '33"></span><span class="ready-txt">WAIT</span>'
    setGlow('idle')                        // not this board's throw: the edge goes quiet
  }
  return true
}

/** My own turn with news (the other player busted, their board is down, an early dart counted):
 *  the sentence, but only where the normal chain left the cell empty — its own prompts outrank it.*/
function paintNews(t: TurnInfo, v: { disputed?: boolean }): boolean {
  if (t.lock || !t.say || v.disputed) return false
  const msg = $('msg')
  if (!msg) return false
  const cur = (msg.textContent || '').trim()
  if (cur && cur !== lastWaitMsg) return false
  setText(msg, t.say)
  lastWaitMsg = t.say
  return true
}

/** The headline is a string. A shared board's thrower colour rides the status cell. */
function paintTurnColor(t: TurnInfo): void {
  const cell = $('say')
  if (!cell) return
  const before = cell.getAttribute('data-turn-color') || ''
  applyTurnColor(cell, t)
  const hex = cell.getAttribute('data-turn-color') || ''
  if (hex === before) return
  const msg = $('msg')
  if (msg) msg.style.color = hex
}

/** Paint the turn line for this envelope. `legNote` = a leg-win announcement that is due;
 *  `msgFreed` = this module's waiting sentence was taken back out of #msg (the wait ended —
 *  e.g. the match finished while it said "wait — your buttons come back…"),
 *  so the caller should let the status chain fill the line again.*/
export function syncOnlineTurn(v: GameView | null | undefined): { legNote: string | null; msgFreed: boolean } {
  if (!v || v.online === undefined) return { legNote: null, msgFreed: false }   // lean tick
  if (v.online && v.online.bound) rememberHubUrl(v.online.hub_url)
  // The opponent's per-dart close-ups (hosted page only; inert on LAN).
  // The viewer opens on dart 3, then after 1 s switches to All unless they checked out.
  // Their score after the visit is the board's own replay of the match; the darts are the hub's.
  const on: any = v.online && v.online.bound ? v.online : null
  const ov = on && on.open_visit
  const seat = ov && typeof ov.seat === 'number' ? ov.seat : null
  const rem = (v as any).state && Array.isArray((v as any).state.remaining) && seat !== null
    ? (v as any).state.remaining[seat] : null
  const scores = ov && Array.isArray(ov.darts) ? ov.darts.map((d: any) => String((d && d.score) || '')) : []
  const checkout = visitIsCheckout(rem) || !!(ov && ov.leg_won)
  const stt = (v as any).state || {}
  const avgList = Array.isArray(stt.match_avg) ? stt.match_avg
    : Array.isArray(stt.three_dart_avg) ? stt.three_dart_avg : null
  const opponentAvg = seat !== null && avgList && typeof avgList[seat] === 'number' ? avgList[seat] : null
  syncCropStrip(on, {
    lastAtDouble: lastDartAtDouble(rem, scores, ov ? ov.busted ?? null : null), checkout,
    visitTotal: visitScoreTotal(scores), opponentAvg, throwerSeat: seat,
  })
  // Their shared camera over the board until their first dart (hosted page only: the host puts
  // the picture in; inert on LAN).
  syncOppCam(on, (v as any).state)
  // The online bull-off and the handover to leg 1 (both pages; pictures hosted only).
  syncBullScreen(v as any)
  const t = turnView(v, getHubFacts())
  last = t
  paintLock(t, v)
  let msgFreed = false
  if (!paintWaitStatus(t, v) && !paintNews(t, v) && lastWaitMsg) {
    const msg = $('msg')
    if (msg && msg.textContent === lastWaitMsg) { msg.textContent = ''; msgFreed = true }
    lastWaitMsg = ''
  }
  paintTurnColor(t)
  return { legNote: legNotice(v), msgFreed }
}

function legNotice(v: GameView): string | null {
  const o = v.online
  // The PREVIEW legs: the winner hears it the moment the winning dart lands, not after the
  // pull. Correcting that dart away drops the count, and a re-win re-announces.
  const s = v.state ? shownState(v) : null
  if (!o || !o.bound || !s || !Array.isArray(s.legs)) return null
  const match = String(o.match_id || '')
  const prev = legsSeen && legsSeen.match === match ? legsSeen.legs : null
  legsSeen = { match, legs: s.legs.slice() }
  return legWonNotice(prev, v)
}

/** The headline of a shared board's own turn: "<name>'s turn" or "Bull-off: <name> throws".
 *  "Your turn" is a one-seat board and is not this. */
function sharedHeadline(headline: string): boolean {
  const head = headline.trim()
  if (!head || head === 'Your turn') return false
  return /'s turn$/.test(head) || /^Bull-off: .+ throws$/.test(head)
}

/**
 * The shared-board turn line owns #msg. Keyed off the headline, so a bust, a
 * board that is down, an out-of-turn note, or a twice warning after the bull line is
 * kept — say does not have to equal the headline. One-seat news ("Your turn" / "Bob
 * busted") is not this: paintNews still yields when the cell already holds a prompt.
 */
function sharedTurnLine(t: TurnInfo): string {
  const say = (t.say || '').trim()
  if (!say || t.lock || !sharedHeadline(t.headline)) return ''
  return say
}

/** Put that sentence back even when a later writer already replaced #msg (the review hint,
 *  or the takeout path's idle line). paintNews will not: it leaves a cell that already says
 *  something else. */
function paintSharedLine(t: TurnInfo, v: { disputed?: boolean }): boolean {
  if (v.disputed) return false
  const line = sharedTurnLine(t)
  if (!line) return false
  const msg = $('msg')
  if (!msg) return false
  setText(msg, line)
  lastWaitMsg = line
  return true
}

/**
 * Re-assert the turn line after a writer that runs AFTER renderView (the takeout branch's
 * idle line, renderReviewHint's review hint). Returns true when it owns the line — the
 * caller then leaves #msg alone. A locked wait stays on paintWaitStatus.
 */
export function reassertOnlineTurn(): boolean {
  if (!last) return false
  const v = (st.VIEW || {}) as { disputed?: boolean }
  if (paintWaitStatus(last, v)) return true
  return paintSharedLine(last, v)
}

/** Hub facts arrived (hosted): repaint the turn from the last envelope, nothing else.*/
export function refreshOnlineTurn(): void {
  const v = st.VIEW
  if (!v || v.online === undefined) return
  const t = turnView(v, getHubFacts())
  last = t
  paintLock(t, v)
  paintWaitStatus(t, v)
  paintTurnColor(t)
}
