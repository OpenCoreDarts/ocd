/**
 * Shared top-level OCD view switch: Trainer | Play | Tournaments.
 *
 * Owns localStorage `ocd-view`, the `#ocd-view-bar` paint, show/hide of
 * `#start` / `#play-root` / `#tournaments-root`, and the single `ViewNav`
 * registered with pane_nav (Play and Tournaments both delegate through here —
 * a second setViewNav would clobber the other).
 *
 * `showHome()` is the only path that reveals a home after a game ends/abandons;
 * it goes to the game's owner, else to `launchedFromView` (set at game launch / when the bar
 * switches).
 *
 * pane_nav is injected via initViews(..) so unit tests never import pane_nav's
 * extensionless graph (node --test).
*/
import { $ } from '../lib/dom.ts'
import { isGuestLocked, requestUnlock } from '../lib/guest_lock.ts'
import { isHostedSession } from '../lib/online/hosted_player.ts'
import { SCREENS } from '../lib/screen.ts'
import { st } from '../lib/state.ts'
import { homeClockText } from '../lib/clock_line.ts'

/** Show/hide a view root (not a registered screen). Local so node --test never
 *  walks panes.ts → press/screen extensionless imports.*/
function showRoot(id: string): void {
  const el = $(id)
  if (!el) return
  el.classList.remove('hidden')
  el.classList.add('flex')
}
function hideRoot(id: string): void {
  const el = $(id)
  if (!el) return
  el.classList.add('hidden')
  el.classList.remove('flex')
}

export type OcdView = 'trainer' | 'play' | 'tournaments'

/** Same shape as pane_nav.ViewNav — duplicated here to avoid importing pane_nav.*/
export type ViewNav = { depth: () => number; back: () => boolean }

export type ViewsPaneNav = {
  setViewNav: (v: ViewNav) => void
  viewNavChanged: () => void
}

const VIEWS: OcdView[] = ['trainer', 'play', 'tournaments']
const STORAGE_KEY = 'ocd-view'

export type ViewHooks = {
  /** Steps into this view (0 = not showing). Play root = 1 like Tournaments list.*/
  depth: () => number
  /** One step out. True when it handled the key.*/
  back: () => boolean
  /** Called when setView enters this view (load list, etc.).*/
  onEnter?: () => void
}

let launchedFromView: OcdView = 'trainer'
const hooks: Partial<Record<OcdView, ViewHooks>> = {}
const shownListeners: Array<(v: OcdView) => void> = []

/** Called after every view switch (bar, showHome, restore) with the view now shown. For a piece
 *  of the home that belongs to more than one view — the Resume card.*/
export function onViewShown(fn: (v: OcdView) => void): void {
  shownListeners.push(fn)
}
let barObserver: MutationObserver | null = null
let paneNav: ViewsPaneNav = {
  setViewNav: () => {},
  viewNavChanged: () => {},
}

function parseView(raw: string | null): OcdView {
  return raw === 'play' || raw === 'tournaments' ? raw : 'trainer'
}

export function getView(): OcdView {
  return parseView(localStorage.getItem(STORAGE_KEY))
}

export function getLaunchedFromView(): OcdView {
  return launchedFromView
}

export function setLaunchedFromView(v: OcdView): void {
  launchedFromView = v
}

/** Pane modules register depth/back (and optional onEnter) for their view.*/
export function registerView(v: Exclude<OcdView, 'trainer'>, h: ViewHooks): void {
  hooks[v] = h
}

function rootVisible(id: string): boolean {
  const el = $(id)
  return !!el && !el.classList.contains('hidden')
}

function paintToggle(): void {
  const v = getView()
  const base = 'px-2.5 py-1 text-xs font-bold '
  const off = base + 'bg-surface-2 text-ink'
  const tr = $('view-trainer')
  const pl = $('view-play')
  const to = $('view-tournaments')
  // the chosen view is the brand highlight (Trainer and Play alike); Tournaments keeps its own
  if (tr) tr.className = v === 'trainer' ? base + 'bg-accent text-accent-contrast' : off
  if (pl) pl.className = v === 'play' ? base + 'bg-accent text-accent-contrast' : off
  if (to) to.className = v === 'tournaments' ? base + 'bg-tournament text-tournament-contrast' : off
}

/** Home surfaces only — never mid-game. Hosted hides the bar entirely.*/
export function updateViewBar(): void {
  const bar = $('ocd-view-bar')
  if (!bar) return
  if (isHostedSession()) {
    bar.classList.add('hidden')
    bar.classList.remove('flex')
    return
  }
  const startEl = $('start')
  const play = rootVisible('play-root')
  const tour = rootVisible('tournaments-root')
  const home = (!!startEl && startEl.style.display !== 'none') || play || tour
  if (home) { bar.classList.remove('hidden'); bar.classList.add('flex') }
  else { bar.classList.add('hidden'); bar.classList.remove('flex') }
  updateHomeBar()
}

function shownEl(el: HTMLElement | null): boolean {
  return !!el && !el.classList.contains('hidden') && el.style.display !== 'none'
}

/** The start screen's floating bottom bar: the three home views only. Trainer's
 *  start screen, Play's home, and Tournaments' list — never a game (the homes are hidden then), a
 *  tournament's own step (New, a cup), any full-screen pane over a home (setup, Settings, the
 *  cameras… — every registered screen), or the hosted page (it has no home).*/
export function homeBarShown(): boolean {
  return homeOpen() && !SCREENS.some(s => shownEl($(s.pane)))
}

/** One of the three home views is open, also while a full-screen pane covers it.*/
export function homeOpen(): boolean {
  if (isHostedSession()) return false
  const v = getView()
  return v === 'play' ? rootVisible('play-root')
    : v === 'tournaments' ? rootVisible('tournaments-root') && shownEl($('t-screen-list'))
    : shownEl($('start'))
}

export function updateHomeBar(): void {
  const bar = $('home-bar')
  if (!bar) return
  bar.classList.toggle('hidden', !homeBarShown())
}

/** Every pane over a home, the tournament steps and the homes themselves decide whether the bar
 *  shows; the bar's own height is the room each view leaves at the end of its scroll.*/
function watchHomeBar(): void {
  const bar = $('home-bar')
  if (!bar || typeof MutationObserver === 'undefined') return
  const mo = new MutationObserver(updateHomeBar)
  for (const id of ['start', 'play-root', 'tournaments-root', 't-screen-list', ...SCREENS.map(s => s.pane)]) {
    const el = $(id)
    if (el) mo.observe(el, { attributes: true, attributeFilter: ['class', 'style'] })
  }
  if (typeof ResizeObserver !== 'undefined') {
    new ResizeObserver(() => {
      const h = bar.getBoundingClientRect().height
      if (h > 0) document.documentElement.style.setProperty('--home-bar-h', Math.ceil(h) + 'px')
    }).observe(bar)
  }
}

/**
 * Presentation-only. Does not touch server game state.
 * Persists `ocd-view`, paints the bar, shows the matching home, updates launchedFromView.
 * When Guest lock is armed, leaving Play asks for the PIN first.
*/
export function setView(view: OcdView): void {
  if (!VIEWS.includes(view)) view = 'trainer'
  if (view !== 'play' && getView() === 'play' && isGuestLocked()) {
    requestUnlock('leave-play', () => applySetView(view))
    return
  }
  applySetView(view)
}

function applySetView(view: OcdView): void {
  localStorage.setItem(STORAGE_KEY, view)
  launchedFromView = view
  paintToggle()

  if (view === 'play') {
    const start = $('start')
    if (start) start.style.display = 'none'
    hideRoot('tournaments-root')
    showRoot('play-root')
    hooks.play?.onEnter?.()
  } else if (view === 'tournaments') {
    const start = $('start')
    if (start) start.style.display = 'none'
    hideRoot('play-root')
    showRoot('tournaments-root')
    hooks.tournaments?.onEnter?.()
  } else {
    hideRoot('play-root')
    hideRoot('tournaments-root')
    // If no live game, show the Trainer start screen again.
    if (!st.MODE) {
      const start = $('start')
      if (start) start.style.display = ''
    }
  }
  updateViewBar()
  paneNav.viewNavChanged()
  for (const fn of shownListeners) fn(view)
}

/**
 * Reveal the home after a game ends / is abandoned: `owner`, the view the game belongs to
 * (lib/rematch), else the one it was launched from. Call sites must not paint `#start` directly.
*/
export function showHome(msg?: string, owner?: OcdView | null): void {
  setView(owner || launchedFromView)
  // The home's status line is the bottom bar's, on every view: say this return's word, or
  // nothing — never a line left over from before the game.
  const m = $('msg-start')
  if (m) m.textContent = msg ?? homeClockText()
}

/** Hide Play + Tournaments homes (e.g. mid-game tablet reload with a live board).*/
export function hideHomes(): void {
  hideRoot('play-root')
  hideRoot('tournaments-root')
  updateViewBar()
}

/**
 * True only for the Trainer start picker — stamp contact, skip /poll.
 * Play and Tournaments homes must NOT skip (same as today's tournaments path).
*/
export function shouldSkipGamePoll(): boolean {
  const start = $('start')
  return !!start && start.style.display !== 'none'
}

function playDepth(): number {
  return rootVisible('play-root') ? 1 : 0
}

function playBack(): boolean {
  if (playDepth() === 0) return false
  setView('trainer')
  return true
}

function navDepth(): number {
  const v = getView()
  if (v === 'trainer') return 0
  if (v === 'play') return hooks.play?.depth() ?? playDepth()
  return hooks.tournaments?.depth() ?? (rootVisible('tournaments-root') ? 1 : 0)
}

function navBack(): boolean {
  const v = getView()
  if (v === 'trainer') return false
  if (v === 'play') return hooks.play?.back() ?? playBack()
  return hooks.tournaments?.back() ?? false
}

const sharedNav: ViewNav = { depth: navDepth, back: navBack }

export function initViews(nav?: ViewsPaneNav): void {
  if (nav) paneNav = nav
  // Default Play nav until a later edit registers a richer one (options drawer, etc.).
  if (!hooks.play) {
    hooks.play = { depth: playDepth, back: playBack }
  }
  paintToggle()
  paneNav.setViewNav(sharedNav)

  const bar = $('ocd-view-bar')
  if (isHostedSession()) {
    if (bar) { bar.classList.add('hidden'); bar.classList.remove('flex') }
    $('home-bar')?.classList.add('hidden')
  } else {
    if (!barObserver) {
      watchHomeBar()
      barObserver = new MutationObserver(updateViewBar)
      const startEl = $('start')
      if (startEl) barObserver.observe(startEl, { attributes: true, attributeFilter: ['style'] })
      for (const id of ['play-root', 'tournaments-root']) {
        const el = $(id)
        if (el) barObserver.observe(el, { attributes: true, attributeFilter: ['class'] })
      }
    }
    updateViewBar()
  }

  const tr = $('view-trainer')
  const pl = $('view-play')
  const to = $('view-tournaments')
  if (tr) tr.onclick = () => setView('trainer')
  if (pl) pl.onclick = () => setView('play')
  if (to) to.onclick = () => setView('tournaments')

  // Restore after pane modules register their onEnter (tournaments init follows).
  // Skip when boot already attached a live game — setView('play') would cover it.
  // Guest lock keeps the tablet on Play.
  const saved = isGuestLocked() ? 'play' : getView()
  launchedFromView = saved
  if (saved !== 'trainer') {
    setTimeout(() => { if (!st.MODE) setView(saved) }, 0)
  }
}

/** Test seams — not for production call sites.*/
export function resetViewsForTest(): void {
  launchedFromView = 'trainer'
  for (const k of Object.keys(hooks) as OcdView[]) delete hooks[k]
  shownListeners.length = 0
  hooks.play = { depth: playDepth, back: playBack }
  barObserver = null
  paneNav = { setViewNav: () => {}, viewNavChanged: () => {} }
}

export function viewNavForTest(): ViewNav {
  return sharedNav
}
