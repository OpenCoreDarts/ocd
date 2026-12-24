// LED-parity edge glow: the screen edge speaks the same phase language as the room's
// LED ring: green throw, yellow pull, red bust, idle off. Colours and
// hold-through-settle come from PHASE in @ocd/matchview — do not keep a second map here.
// Phase arrives from setReady(), i.e. from the /poll envelope like everything else
// on screen — the SSE stream stays a doorbell, never data. Unlike the LED strip this
// faces the PLAYER, not the board, so the anchor-poisoning class that killed the
// mid-settle LED cues does not apply here.

// One #glow node for the page lifetime, last child of #game-shell — never a
// page-level position:fixed overlay (those steal edge pointer events on Android
// Chromium even with pointer-events:none; a crosshair drag near the edge was stolen).
// 50% lives in the shadow colour (themeColor alpha), not element opacity —
// opacity != 1 promotes a compositor layer whose box-shadow then sticks on the
// SM-T510 class of tablets (/20).
// Home surfaces (#start, #play-root, #tournaments-root) are a view: glow.ts watches
// them and clears the vignette. Call sites that show the picker must not special-case idle.
import { themeColor } from './theme'
import { lookupPhase } from '@ocd/matchview'

const KEY = 'dt_glow'
const ALPHA = 0.5

let lastState = 'idle'

export function glowEnabled(): boolean {
  try { return localStorage.getItem(KEY) !== 'off' } catch (e) { return true }
}

export function setGlowEnabled(on: boolean): void {
  try { localStorage.setItem(KEY, on ? 'on' : 'off') } catch (e) { /* storage blocked: the choice still applies to this page, it just is not remembered*/ }
  apply()
}

/** Same home-surface test as app/views.ts updateViewBar.*/
function gameChrome(): boolean {
  const start = document.getElementById('start')
  const play = document.getElementById('play-root')
  const t = document.getElementById('tournaments-root')
  const picker = !!start && start.style.display !== 'none'
  const playOn = !!play && !play.classList.contains('hidden')
  const tour = !!t && !t.classList.contains('hidden')
  return !picker && !playOn && !tour
}

function apply(): void {
  const el = document.getElementById('glow')
  if (!el) return
  const p = lookupPhase(lastState)
  const token = (glowEnabled() && gameChrome()) ? p?.glow : null
  el.dataset.state = lastState
  // Runtime pin: CSS already has these; keep them even if a class fight starts.
  el.style.pointerEvents = 'none'
  el.style.touchAction = 'none'
  el.style.boxShadow = token
    ? 'inset 0 0 var(--glow-r) ' + themeColor(token, ALPHA)
    : ''
}

export function initGlow(): void {
  const sync = () => { apply() }
  const mo = new MutationObserver(sync)
  const start = document.getElementById('start')
  if (start) mo.observe(start, { attributes: true, attributeFilter: ['style'] })
  for (const id of ['play-root', 'tournaments-root']) {
    const el = document.getElementById(id)
    if (el) mo.observe(el, { attributes: true, attributeFilter: ['class'] })
  }
  window.addEventListener('themechange', sync)
  apply()
}

/** Called from setReady() — one site, every game mode, envelope-derived.*/
export function setGlow(state: string): void {
  const p = lookupPhase(state)
  if (p?.hold) return                       // busy: hold steady through settle, like the LED
  lastState = state
  apply()
}
