/** Keeps every guest pass's time left current. An element shows
 *  `<data-guest-pre><time left>`; one timer, started on first use, refreshes all of them twice a
 *  minute, so no screen has to redraw for it.*/

import { guestLeft } from './player_status.ts'

const TICK_MS = 30_000
let timer: ReturnType<typeof setInterval> | null = null

/** Paint every marked element in `root` (the whole page by default).*/
export function tickGuestClocks(root: ParentNode = document, nowS: number = Date.now() / 1000): void {
  for (const el of Array.from(root.querySelectorAll<HTMLElement>('[data-guest-exp]'))) {
    const exp = Number(el.dataset.guestExp)
    if (!Number.isFinite(exp) || exp <= 0) continue
    el.textContent = (el.dataset.guestPre ?? '') + guestLeft(exp, nowS)
  }
}

/** Mark `el` as showing a pass that ends at `exp` (unix seconds), behind `pre`.*/
export function markGuestClock(el: HTMLElement, exp: number, pre = ''): void {
  el.dataset.guestExp = String(exp)
  el.dataset.guestPre = pre
  ensureGuestClock()
}

/** The attributes for markup built as a string (escaped by the caller's esc).*/
export function guestClockAttrs(exp: number | null | undefined, pre: string): string {
  if (!exp) return ''
  ensureGuestClock()
  return ' data-guest-exp="' + Math.floor(exp) + '" data-guest-pre="' + pre + '"'
}

function ensureGuestClock(): void {
  if (timer !== null || typeof setInterval !== 'function') return
  timer = setInterval(() => tickGuestClocks(), TICK_MS)
  // node (the unit tests) must still be able to exit; a browser timer has no unref
  ;(timer as { unref?: () => void }).unref?.()
}
