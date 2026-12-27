/**
 * The ways out of a screen that are not its own button (back or close, the same on every screen).
 *
 * The back key (Android, the browser's back) and Escape do what the top screen's own
 * way out does: they press its ✕ / Cancel. Each open screen holds one history entry, so back
 * closes a screen before it ever leaves the page.
 *
 * A screen opened FROM another screen closes back to it. "From" is read off the DOM:
 * one screen went away in the same turn another came up (Leaderboards → ⚙ → Settings). Only
 * the way out returns; an action that moves on (Start, Send) does not.
 *
 * Nothing here knows how a screen closes: it presses the button the screen already has.
 * The list of screens lives in lib/screen.ts. A screen with no entry is not closable (the bull-off).
*/

import { EXITS } from '../lib/screen'
import { showScreen } from './panes'

/** A VIEW with steps of its own that are not screens (the Tournaments view: list → a cup → its
 *  draw). `depth` is how many steps in it is now (0 = its root, or the view is not showing);
 *  `back` takes one step out and says whether it did. The back key and Escape reach it only
 *  when no screen is open above it.*/
export interface ViewNav { depth: () => number; back: () => boolean }
let view: ViewNav | null = null
let viewMoved: () => void = () => {}

export function setViewNav(v: ViewNav): void { view = v }
/** The view took a step: settle the history entries (one per step, like a screen).*/
export function viewNavChanged(): void { viewMoved() }

type Screen = { id: string; el: HTMLElement; exit: HTMLElement; shown: boolean }

export function initPaneNav(): void {
  const screens: Screen[] = []
  for (const [p, x] of EXITS) {
    const el = document.getElementById(p), exit = document.getElementById(x)
    if (el && exit) screens.push({ id: p, el, exit, shown: !el.classList.contains('hidden') })
  }
  const opener = new Map<string, { from: Screen }>()
  let exiting: string | null = null      // the screen whose way out was just pressed
  let depth = 0                          // history entries we hold

  let syncing = false
  /** A history entry for every open screen, so back has something to take. Settled a turn later
   *  (a screen that closes back to its opener is one out, one in). An entry is NEVER taken back
   *  when a button closes a screen: history.go() is asynchronous and raced the next screen's
   *  entry. The spare entry is reused by the next screen, or passed over by the back key.*/
  const syncHistory = (): void => {
    syncing = false
    const want = screens.filter(x => x.shown).length + (view ? view.depth() : 0)
    while (depth < want) { history.pushState({ ocdScreen: depth + 1 }, ''); depth++ }
  }
  /** What the player sees: the highest layer, and on one layer the later element of the page.*/
  const top = (): Screen | null => {
    let best: Screen | null = null, bz = -1
    for (const s of screens) {
      if (s.el.classList.contains('hidden')) continue
      const z = parseInt(getComputedStyle(s.el).zIndex, 10) || 0
      const later = best && best.el.compareDocumentPosition(s.el) & Node.DOCUMENT_POSITION_FOLLOWING
      if (z > bz || (z === bz && later)) { best = s; bz = z }
    }
    return best
  }
  /** Press the top screen's way out. True when a screen is open (the key is used up).*/
  const pressExit = (): 'none' | 'closed' | 'stayed' => {
    const t = top()
    if (!t) return 'none'
    const b = t.exit as HTMLButtonElement
    if (b.disabled || b.getClientRects().length === 0) return 'stayed'   // no way out right now
    b.click()
    return t.el.classList.contains('hidden') ? 'closed' : 'stayed'
  }

  for (const s of screens) {
    s.exit.addEventListener('click', () => {
      exiting = s.id
      setTimeout(() => { if (exiting === s.id) exiting = null }, 0)
    }, true)
  }

  const obs = new MutationObserver(() => {
    const came: Screen[] = [], went: Screen[] = []
    for (const s of screens) {
      const now = !s.el.classList.contains('hidden')
      if (now === s.shown) continue
      s.shown = now
      ;(now ? came : went).push(s)
    }
    for (const s of came) {
      const from = went.find(w => w.id !== exiting)
      if (from) opener.set(s.id, { from })
      else opener.delete(s.id)
    }
    for (const s of went) {
      const o = opener.get(s.id)
      opener.delete(s.id)
      // showScreen applies that screen's own flex flag. The old class string is not a second source.
      if (o && exiting === s.id && !came.length) showScreen(o.from.id)
    }
    // a screen came up and none went: its entry now, so a back key that follows at once finds it
    if (came.length && !went.length) syncHistory()
    else if (!syncing) { syncing = true; setTimeout(syncHistory, 0) }
  })
  for (const s of screens) obs.observe(s.el, { attributes: true, attributeFilter: ['class'] })

  viewMoved = () => { if (!syncing) { syncing = true; setTimeout(syncHistory, 0) } }

  window.addEventListener('popstate', () => {
    if (depth <= 0) return
    depth--                                                // the entry back just left was ours
    const r = pressExit()
    if (r === 'stayed') { history.pushState({ ocdScreen: depth + 1 }, ''); depth++ }   // no way out now: stay
    else if (r === 'none' && !(view && view.back())) history.back()   // a spare entry: keep going
  })
  document.addEventListener('keydown', ev => {
    if (ev.key !== 'Escape' || ev.defaultPrevented) return
    const r = pressExit()
    if (r !== 'none' || (view && view.back())) ev.preventDefault()
  })
}
