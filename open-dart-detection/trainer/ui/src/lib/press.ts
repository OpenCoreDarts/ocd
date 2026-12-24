/**
 * A press is acknowledged — one busy state for every button.
 *
 * A pressed button carries `aria-busy="true"` (the frame is one CSS rule in custom.css)
 * from the press until the board has answered what the press asked
 * - at least MIN_MS, so a 30 ms answer still reads as "registered";
 * - while a WRITE to the board is in flight (lib/api counts them here), plus SETTLE_MS in
 * which a follow-up call may start (Save posts the throw, then re-reads the status);
 * - never longer than MAX_MS: a request with no timeout must not leave a dead button.
 * A second press of a button whose write is under way is swallowed — before this only
 * Start was guarded, and Save / Darts pulled could post twice. With nothing in flight
 * every press counts, so a stepper or a keypad takes fast repeats.
 *
 * A write belongs to the button pressed last (while it is still held): only its OWN writes keep
 * a button framed or swallow its next press. Any write on the page used to count, so
 * Players' ✕, pressed while an Add was still posting, stayed held through the next Add, and the
 * next visit's ✕ was swallowed: the Players screen stayed up over the start screen (CI
 * test-trainer-ui-browser on a loaded runner; tests/ui/test_press_owns_its_write.py).
 *
 * No DOM at import (node --test drives lib/api, which imports this). `initPress` wires the
 * one document listener.
*/
export const MIN_MS = 250
export const SETTLE_MS = 120
export const MAX_MS = 8000

type El = {
  setAttribute(k: string, v: string): void
  removeAttribute(k: string): void
  getAttribute(k: string): string | null
}
type Deps = {
  now: () => number
  setTimer: (fn: () => void, ms: number) => unknown
  clearTimer: (id: any) => void
}
/** `owns`: this press's writes still in flight; `settle`: the wait for a follow-up call after its
 *  last one. The Held itself is the token a write ends with.*/
type Held = { since: number; min: unknown; max: unknown; owns: number; settle: unknown }

export type Press = {
  /** A button was pressed. false = swallow the click: its request is still under way.*/
  press(el: El): boolean
  /** A write to the board started (it belongs to the last press still held) / ended.*/
  begin(): unknown
  end(token: unknown): void
  /** Let go of every button (a pane change, a re-render).*/
  sweep(): void
}

export function createPress(d: Deps): Press {
  const held = new Map<El, Held>()
  let last: El | null = null              // the newest press: a write that starts now is its

  const release = (el: El) => {
    const h = held.get(el)
    if (!h) return
    d.clearTimer(h.min); d.clearTimer(h.max); if (h.settle !== null) d.clearTimer(h.settle)
    held.delete(el)
    el.removeAttribute('aria-busy')
  }
  /** Release what has been shown long enough and has no write of its own in flight.*/
  const check = () => {
    const t = d.now()
    for (const [el, h] of [...held]) if (h.owns === 0 && h.settle === null && t - h.since >= MIN_MS) release(el)
  }

  return {
    press(el) {
      if (el.getAttribute('aria-disabled') === 'true') return true
      const h = held.get(el)
      if (h && h.owns > 0) return false
      if (h) { d.clearTimer(h.min); d.clearTimer(h.max); if (h.settle !== null) d.clearTimer(h.settle) }
      el.setAttribute('aria-busy', 'true')
      held.set(el, {
        since: d.now(),
        min: d.setTimer(check, MIN_MS),
        max: d.setTimer(() => release(el), MAX_MS),
        owns: 0,                            // a held press with writes in flight was swallowed above
        settle: null,
      })
      last = el
      return true
    },
    begin() {
      const h = last ? held.get(last) : undefined
      if (!h) return null                   // nothing pressed (a poll, a timer): no button waits on it
      if (h.settle !== null) { d.clearTimer(h.settle); h.settle = null }
      h.owns++
      return h
    },
    end(token) {
      const h = token as Held | null | undefined
      if (!h) return
      h.owns = Math.max(0, h.owns - 1)
      if (h.owns > 0) return
      if (h.settle !== null) d.clearTimer(h.settle)
      h.settle = d.setTimer(() => { h.settle = null; check() }, SETTLE_MS)
    },
    sweep() { for (const el of [...held.keys()]) release(el) },
  }
}

let live: Press | null = null

/** lib/api calls these around every write; no-ops until initPress ran (tests, SSR).*/
export function pressBegin(): unknown { return live ? live.begin() : null }
export function pressEnd(token: unknown): void { live?.end(token) }
export function sweepPress(): void { live?.sweep() }

/** Wire the page: ONE capture listener for every button there is or will be.*/
export function initPress(): void {
  if (live || typeof document === 'undefined') return
  live = createPress({
    now: () => performance.now(),
    setTimer: (fn, ms) => setTimeout(fn, ms),
    clearTimer: (id) => clearTimeout(id),
  })
  document.addEventListener('click', (ev) => {
    const t = ev.target as Element | null
    const el = t && t.closest ? t.closest('button,[role="button"]') : null
    // data-press="off": a surface that is a button only to be tapped away (the board covers).
    if (!el || (el as HTMLButtonElement).disabled || el.getAttribute('data-press') === 'off') return
    if (!live!.press(el)) { ev.stopImmediatePropagation(); ev.preventDefault() }
  }, true)
}
