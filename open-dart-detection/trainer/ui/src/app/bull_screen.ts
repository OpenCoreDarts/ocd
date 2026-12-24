/**
 * The online bull-off screen, painted: #bull-screen covers the board from "throw at the
 * bull" until leg 1 has a dart. `lib/online/bull_screen.ts` decides what it says; this
 * module turns that into DOM and keeps the opponent's bull close-ups until their round is
 * revealed (`lib/online/bull_pics.ts`).
 *
 * Full cover or nothing: a tap takes the screen away so the board
 * can be read or a dart tapped; it comes back when the instruction changes.
 *
 * It works on the LAN page too — without pictures, which only the hosted page receives.
*/
// Explicit .ts extensions: node --test resolves this module directly (see relay_boot.ts).
import { bullScreen, heldBullDart, type BullLane, type BullScreen, type BullScreenInput } from '../lib/online/bull_screen.ts'
import { createBullPics, type BullCropMeta, type BullPics } from '../lib/online/bull_pics.ts'
import { matchSettingsLine } from '../lib/labels.ts'
import { accentIn, inkFor } from '../lib/colors.ts'
import { getHubFacts, turnView } from '../lib/turn_view.ts'

let pics: BullPics | null = null
let lastView: BullScreenInput | null = null
/** My own bull dart as it last stood in the board: shown in my lane once it is pulled.*/
let myBull: BullScreenInput['my_bull'] = null
let dismissed: string | null = null          // the instruction the viewer tapped away
let shownKey: string | null = null
/** When the "who throws first" screen first showed; it steps aside by itself after
 *  HANDOVER_MS so the BOARD is what the thrower looks at. The turn line keeps saying who throws.*/
let handover: { key: string; at: number } | null = null
let handoverTimer: ReturnType<typeof setTimeout> | null = null
export const HANDOVER_MS = 6000
/** How long the match scores keep the fly-in class after the handover steps aside.*/
export const HANDOVER_ENTER_MS = 450
let now: () => number = () => Date.now()
/** True while the decided cover was on screen, so stepping aside can fly the scores in.*/
let handoverCoverOn = false
let enterTimer: ReturnType<typeof setTimeout> | null = null
const ENTER_IDS = ['match-ui-root', 'status-bar', 'match-board']

/** Called by the relay boot once it knows this page's own board identity.*/
export function initBullPics(ownBoard: string): void {
  if (pics) pics.clear()
  pics = createBullPics({ ownBoard, revoke: (url) => URL.revokeObjectURL(url) })
  seat()
  paint()
}

/** One bull-off close-up arrived on the live lane (its `bull` attribute names the round).*/
export function offerBullCrop(meta: BullCropMeta, chunks: Uint8Array[]): void {
  if (!pics) return
  const blob = new Blob(chunks.map((c) => { const b = new Uint8Array(c.byteLength); b.set(c); return b.buffer }),
    { type: 'image/jpeg' })
  const url = URL.createObjectURL(blob)
  if (!pics.onCrop(meta, url)) { URL.revokeObjectURL(url); return }
  paint()
}

/** Every FULL status envelope (the caller drops lean ticks).*/
export function syncBullScreen(v: BullScreenInput | null | undefined): void {
  lastView = v || null
  const mine = heldBullDart(lastView)
  if (mine) myBull = mine
  else if (!lastView?.online?.bound || !lastView.online.bull) myBull = null    // the bull-off is over
  seat()
  paint()
}

function seat(): void {
  if (!pics) return
  const o = lastView?.online
  const players = (lastView as { state?: { players?: unknown[] | null } | null } | null)?.state?.players
  const n = Array.isArray(players) && players.length > 2 ? players.length : 2
  pics.setSeat(o && o.bound && typeof o.slot === 'number' ? o.slot : null, n)
}

const ESC: Record<string, string> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }
const esc = (s: unknown) => String(s ?? '').replace(/[&<>"']/g, (c) => ESC[c]!)

/** The empty frame of a lane whose photo has not come (a square, so it sizes as a photo does).*/
const EMPTY_PIC = 'data:image/svg+xml,' + encodeURIComponent(
  '<svg xmlns="http://www.w3.org/2000/svg" width="480" height="480" viewBox="0 0 480 480"/>')

/** The player's name on the player's colour — the LED colour the board shows for them.*/
function whoHtml(l: BullLane, players: ReadonlyArray<string>): string {
  const c = accentIn(players, l.seat)
  return '<div class="bull-who"><span class="bull-who-name" style="background:' + esc(c) + ';color:' + esc(inkFor(c))
    + '">' + esc(l.name) + '</span>' + (l.you ? ' <span class="bull-you">you</span>' : '') + '</div>'
}

/** One lane. A shown dart always has the same rows in the same order — name, photo, score,
 *  distance, tag — so the lanes' shared grid gives every photo the same square
 * (every photo is the same size). `frames`: some lane has a photo, so a
 *  lane whose photo has not come keeps an empty frame of the same size.*/
function laneHtml(l: BullLane, decided = false, frames = false, players: ReadonlyArray<string> = []): string {
  const cls = 'bull-lane' + (l.you ? ' is-you' : '') + (l.best ? ' is-best' : '')
    + (l.best && decided ? ' bull-winner-focus' : '') + ' is-' + l.state
  const who = whoHtml(l, players)
  let body: string
  if (l.state === 'shown') {
    // Whole millimetres: the two distances come from two boards, a decimal would claim more
    // than they measure.
    const mm = '<div class="bull-mm">' + (l.mm === null ? '&nbsp;' : esc(Math.round(l.mm)) + ' mm from the centre') + '</div>'
    const pic = l.url ? '<img class="bull-pic" alt="' + esc(l.name) + '’s bull-off dart" src="' + esc(l.url) + '"/>'
      : frames ? '<img class="bull-pic is-empty" alt="" src="' + EMPTY_PIC + '"/>' : ''
    body = pic + '<div class="bull-score">' + esc(l.score ?? '—') + '</div>' + mm
      + (l.best ? '<div class="bull-tag">closest</div>' : '<div class="bull-tag" aria-hidden="true">&nbsp;</div>')
  } else if (l.state === 'in') {
    body = '<div class="bull-wait">dart is in</div><div class="bull-mm">'
      + (l.you ? 'shown when both are pulled' : 'hidden until both are pulled') + '</div>'
  } else if (l.state === 'out') {
    // More than two seats: out of the bull-off, or out of the round being revealed —
    // never an empty dart.
    body = '<div class="bull-wait">' + (decided ? 'out of that round' : 'out of the bull-off') + '</div>'
  } else {
    body = '<div class="bull-wait">to throw</div>'
  }
  return '<div class="' + cls + '">' + who + body + '</div>'
}

function lastHtml(s: BullScreen): string {
  if (!s.last) return ''
  const one = (l: BullLane) => l.state === 'out' ? esc(l.name) + ' <b>out of that round</b>'
    : esc(l.name) + ' <b>' + esc(l.score ?? '—') + '</b>'
    + (l.mm === null ? '' : ' ' + esc(Math.round(l.mm)) + ' mm')
  // Every photo of the tied round at one size, in seat order, not just the first.
  const pics = s.last.lanes.filter((l) => l.url)
    .map((l) => '<img class="bull-pic bull-pic-sm" alt="' + esc(l.name) + '’s dart" src="' + esc(l.url) + '"/>').join('')
  return (pics ? '<div class="bull-last-pics">' + pics + '</div>' : '')
    + '<div><div class="bull-last-h">Round ' + esc(s.last.round) + ' — ' + esc(s.last.reason) + '</div>'
    + '<div>' + s.last.lanes.map(one).join(' · ') + '</div></div>'
}

const NOT_SCORING = 'Not scoring yet · Bull-off'

/** OnlineBull publishes remaining 501 for the match about to start. Those numbers are
 *  not a score while the bull-off is open, so the cards read as the overlay does. */
function paintBullScores(open: boolean): void {
  if (!open || typeof document.querySelectorAll !== 'function') return
  for (const el of document.querySelectorAll("#match-ui-root [data-mu='remaining']")) {
    el.textContent = '—'
  }
}

/** The match has not started scoring: a badge on the cover, and the same words on the
 *  panel while the board is showing (the cover is away so the dart can be checked).*/
function paintNotScoring(active: boolean, coverOn = false): void {
  const badge = document.getElementById('bull-not-scoring')
  if (badge) {
    badge.textContent = NOT_SCORING
    badge.classList.toggle('hidden', !active)
  }
  const cover = document.getElementById('bull-screen')
  if (cover) {
    if (active) cover.dataset.scoring = 'off'
    else delete cover.dataset.scoring
  }
  if (document.body) {
    if (active) document.body.dataset.bullScoring = 'off'
    else delete document.body.dataset.bullScoring
  }
  // The panel flag is for when the board is showing (own dart in, or a tap took the
  // cover away). While the cover is up it would steal board height and shrink the photos.
  const showFlag = active && !coverOn
  const banner = document.getElementById('online-banner')
  if (!banner || typeof document.createElement !== 'function') {
    const existing = document.getElementById('bull-board-flag')
    if (existing && !showFlag) existing.classList.add('hidden')
    return
  }
  let flag = document.getElementById('bull-board-flag')
  if (showFlag) {
    if (!flag) {
      flag = document.createElement('div')
      flag.id = 'bull-board-flag'
      flag.className = 'bull-not-scoring'
      flag.setAttribute('role', 'status')
      const meta = document.getElementById('online-banner-meta')
      if (meta && meta.parentNode === banner) banner.insertBefore(flag, meta)
      else banner.insertBefore(flag, banner.firstChild)
    }
    flag.textContent = NOT_SCORING
    flag.classList.remove('hidden')
  } else if (flag) {
    flag.classList.add('hidden')
  }
}

function clearHandoverEnter(): void {
  if (enterTimer) { clearTimeout(enterTimer); enterTimer = null }
  for (const id of ENTER_IDS) document.getElementById(id)?.classList.remove('bull-handover-enter')
}

/** After the decided cover steps aside, the scores and status fly in. Never blocks a tap.*/
function flyInMatch(): void {
  clearHandoverEnter()
  for (const id of ENTER_IDS) document.getElementById(id)?.classList.add('bull-handover-enter')
  enterTimer = setTimeout(() => { enterTimer = null; clearHandoverEnter() }, HANDOVER_ENTER_MS + 40)
  ;(enterTimer as { unref?: () => void }).unref?.()
}

function paint(): void {
  if (typeof document === 'undefined') return
  const cover = document.getElementById('bull-screen')
  if (!cover) return
  const s = bullScreen(lastView ? { ...lastView, my_bull: myBull } : lastView,
    (r, seatIdx) => (pics ? pics.get(r, seatIdx) : null))
  if (!s) {
    // Past the handover (or no match): the pictures have had their reveal.
    if (shownKey !== null && pics && !lastView?.online?.bull) pics.clear()
    const fly = handoverCoverOn
    shownKey = null; dismissed = null; handover = null; handoverCoverOn = false
    cover.classList.add('hidden'); cover.classList.remove('flex')
    document.body?.classList.remove('bull-on')
    cover.onclick = null
    paintNotScoring(false, false)
    paintBullScores(false)
    const starts = document.getElementById('bull-starts')
    if (starts) { starts.textContent = ''; starts.classList.add('hidden') }
    if (fly) flyInMatch()
    return
  }
  const key = s.kind + ':' + s.round + ':' + s.action
  shownKey = key
  // Nothing left for this player to do on this screen: show it for a moment, then the board.
  if (s.kind === 'handover' && s.action !== 'pull') {
    if (!handover || handover.key !== key) {
      handover = { key, at: now() }
      if (handoverTimer) clearTimeout(handoverTimer)
      handoverTimer = setTimeout(() => { handoverTimer = null; paint() }, HANDOVER_MS + 50)
      ;(handoverTimer as { unref?: () => void }).unref?.()      // node --test: never hold the process
    }
    if (now() - handover.at >= HANDOVER_MS) dismissed = key
  } else {
    handover = null
  }
  const set = (id: string, html: string, text = false) => {
    const el = document.getElementById(id)
    if (!el) return
    if (text) el.textContent = html
    else el.innerHTML = html
  }
  set('bull-title', s.kind === 'handover' ? 'Bull-off · decided' : 'Bull-off · round ' + s.round + ' · ' + s.rule.toLowerCase(), true)
  // What is being decided: the joining player had no way to see the match settings.
  set('bull-game', matchSettingsLine((lastView as { state?: Record<string, any> } | null)?.state, getHubFacts()), true)
  const game = document.getElementById('bull-game')
  // The decided screen already names the winner and who starts; the settings line
  // would take the photos' room on a phone.
  if (game) game.classList.toggle('hidden', s.kind === 'handover')
  // A shared board names the thrower on this same line. One instruction, the turn view's words.
  const turn = lastView ? turnView(lastView, getHubFacts()) : null
  const named = turn && /^Bull-off: .+ throws$/.test(turn.headline) ? turn.headline : ''
  set('bull-headline', named || s.headline, true)
  const head = document.getElementById('bull-headline')
  if (head && head.style && typeof head.getAttribute === 'function') {
    const hex = named && turn && turn.color ? turn.color : ''
    if ((head.getAttribute('data-turn-color') || '') !== hex) {
      if (hex) head.setAttribute('data-turn-color', hex)
      else head.removeAttribute('data-turn-color')
      head.style.color = hex
    }
  }
  set('bull-detail', s.detail, true)
  const starts = document.getElementById('bull-starts')
  if (starts) {
    starts.textContent = s.starts || ''
    starts.classList.toggle('hidden', !s.starts)
  }
  const on = key !== dismissed && !(s.action === 'pull' && s.kind !== 'handover')
  // The badge is for the open bull-off. Once the round is decided the cover names the
  // winner and who starts; "not scoring yet" would sit on top of that news.
  paintNotScoring(s.kind === 'bull', on)
  paintBullScores(s.kind === 'bull')
  const players = s.lanes.map((l) => l.name)
  const frames = s.lanes.some((l) => l.state === 'shown' && !!l.url)
  set('bull-lanes', s.lanes.map((l) => laneHtml(l, s.kind === 'handover', frames, players)).join(''))
  set('bull-last', lastHtml(s))
  const lastEl = document.getElementById('bull-last')
  if (lastEl) lastEl.classList.toggle('hidden', !s.last)
  cover.dataset.action = s.action
  cover.dataset.kind = s.kind
  // The board usually sees the pull itself. When it does not (its pull check can rate a pull
  // "disputed" — 33 s of "Pull your dart" with the dart already out), this is
  // the way out: the same as the panel's Confirm, which closes the visit and sends the pull.
  const out = document.getElementById('bull-out')
  if (out) {
    out.classList.toggle('hidden', s.action !== 'pull')
    out.onclick = s.action === 'pull'
      ? (e: Event) => { e.stopPropagation(); document.getElementById('save')?.click() }
      : null
  }
  // While this player's own bull dart is in (`pull`), the BOARD shows, not this cover: the
  // drawing's mark is where OCD scored the dart, and the player checks or corrects it there
  // like any visit. The panel's Confirm is the pull then.
  // The decided round's handover keeps the cover: the result is the news there, and the
  // turn line no longer says "pull" once the bull phase is over (test: never steps aside).
  if (on) { cover.classList.remove('hidden'); cover.classList.add('flex') }
  else { cover.classList.add('hidden'); cover.classList.remove('flex') }
  // The decided cover stepped aside: the match scores and status come in.
  if (handoverCoverOn && !on && s.kind === 'handover') flyInMatch()
  handoverCoverOn = on && s.kind === 'handover' && s.action !== 'pull'
  // The floating "last visit" card must not sit on top of this cover.
  document.body?.classList.toggle('bull-on', on)
  cover.onclick = on ? () => { dismissed = key; paint() } : null
}

export function setBullClockForTest(fn: (() => number) | null): void { now = fn || (() => Date.now()) }

export function resetBullScreenForTest(): void {
  now = () => Date.now()
  pics = null; lastView = null; myBull = null; dismissed = null; shownKey = null; handover = null
  handoverCoverOn = false
  if (handoverTimer) { clearTimeout(handoverTimer); handoverTimer = null }
  clearHandoverEnter()
}
