/**
 * Long-press quick info (feedback from a player's phone). A touch
 * screen has no hover, and at phone width the correction keys and the menu row are icons only.
 * Holding any element that carries `data-tip` for HOLD_MS shows a small popover with
 * `data-tip-title` (bold), `data-tip` and `data-tip-foot` — and the release does NOT press the
 * button. A tap shorter than HOLD_MS is an ordinary press; moving MOVE_CANCEL_PX or more is a
 * scroll and cancels the hold.
 *
 * Only `[data-tip]` elements take part. The board (#board-svg) and the dart slots (#darts)
 * carry none, so the crosshair drag and the slot taps never meet this code.
 *
 * `createLongPress` and `placeTip` are pure (node --test drives them); `initLongPressTip`
 * wires the document once from main.ts.
*/
export const HOLD_MS = 450
export const MOVE_CANCEL_PX = 10
export const SHOW_MS = 4000
/** How long after the release a click on the held element is still swallowed.*/
export const SUPPRESS_MS = 600
export const PAD_PX = 8
export const GAP_PX = 8

export type Rect = { left: number; top: number; width: number; height: number }

/** Where the popover goes: centred above the anchor, below it when there is no room above,
 *  and always PAD_PX inside the viewport horizontally.*/
export function placeTip(anchor: Rect, tip: { width: number; height: number },
  view: { width: number; height: number }, pad = PAD_PX, gap = GAP_PX): { left: number; top: number; below: boolean } {
  let top = anchor.top - gap - tip.height
  let below = false
  if (top < pad) {
    top = anchor.top + anchor.height + gap
    below = true
    if (top + tip.height > view.height - pad) top = Math.max(pad, view.height - pad - tip.height)
  }
  const maxLeft = view.width - pad - tip.width
  let left = anchor.left + anchor.width / 2 - tip.width / 2
  left = maxLeft < pad ? pad : Math.min(Math.max(left, pad), maxLeft)
  return { left, top, below }
}

type Deps<E> = {
  now: () => number
  setTimer: (fn: () => void, ms: number) => unknown
  clearTimer: (id: unknown) => void
  show: (el: E) => void
  hide: () => void
}

export type LongPress<E> = {
  /** A pointer went down on `el` (a `[data-tip]` element, or null for anything else).*/
  down(el: E | null, x: number, y: number, pointerId?: number): void
  move(x: number, y: number, pointerId?: number): void
  up(pointerId?: number): void
  /** pointercancel: the browser took the gesture (a scroll). A shown tip stays.*/
  cancel(pointerId?: number): void
  /** A click reached `el`'s subtree: true = swallow it (it is the release of a hold).*/
  click(target: E | null): boolean
  /** Escape, scroll, a pane change: close the tip.*/
  dismiss(): void
  readonly shown: boolean
}

export function createLongPress<E>(d: Deps<E>): LongPress<E> {
  let pending: { el: E; x: number; y: number; id?: number; timer: unknown } | null = null
  let shown = false
  let autoHide: unknown = null
  let swallow: { el: E; until: number | null } | null = null

  const stopPending = () => {
    if (pending) d.clearTimer(pending.timer)
    pending = null
  }
  const dismiss = () => {
    if (autoHide !== null) { d.clearTimer(autoHide); autoHide = null }
    if (shown) { shown = false; d.hide() }
  }
  const fire = () => {
    if (!pending) return
    const el = pending.el
    pending.timer = null
    swallow = { el, until: null }        // until the release, then SUPPRESS_MS more
    shown = true
    d.show(el)
    if (autoHide !== null) d.clearTimer(autoHide)
    autoHide = d.setTimer(() => { autoHide = null; dismiss() }, SHOW_MS)
  }
  const mine = (id?: number) => !pending || pending.id === undefined || id === undefined || pending.id === id

  return {
    down(el, x, y, id) {
      dismiss()                          // the next touch anywhere closes the tip
      stopPending()
      swallow = null
      if (el === null) return
      pending = { el, x, y, id, timer: d.setTimer(fire, HOLD_MS) }
    },
    move(x, y, id) {
      if (!pending || pending.timer === null || !mine(id)) return
      if (Math.hypot(x - pending.x, y - pending.y) >= MOVE_CANCEL_PX) stopPending()
    },
    up(id) {
      if (!mine(id)) return
      if (swallow && swallow.until === null) swallow.until = d.now() + SUPPRESS_MS
      stopPending()
    },
    cancel(id) {
      if (!mine(id)) return
      if (swallow && swallow.until === null) swallow.until = d.now() + SUPPRESS_MS
      stopPending()
    },
    click(target) {
      if (!swallow || target === null) return false
      if (swallow.until !== null && d.now() > swallow.until) { swallow = null; return false }
      if (target !== swallow.el) return false
      swallow = null
      return true
    },
    dismiss,
    get shown() { return shown },
  }
}

/** The one popover element, created on first use. Text only (textContent): a tip is copy.*/
function popover(): HTMLElement {
  let pop = document.getElementById('tip-popover')
  if (pop) return pop
  pop = document.createElement('div')
  pop.id = 'tip-popover'
  pop.className = 'tip-pop hidden'
  pop.setAttribute('role', 'tooltip')
  document.body.appendChild(pop)
  return pop
}

function paint(pop: HTMLElement, el: HTMLElement): void {
  pop.textContent = ''
  const add = (cls: string, text: string | undefined) => {
    if (!text) return
    const n = document.createElement('div')
    n.className = cls
    n.textContent = text
    pop.appendChild(n)
  }
  add('tip-title', el.dataset.tipTitle)
  add('tip-body', el.dataset.tip)
  add('tip-foot', el.dataset.tipFoot)
}

let wired = false

export function initLongPressTip(): void {
  if (wired || typeof document === 'undefined') return
  wired = true
  const tipEl = (t: EventTarget | null): HTMLElement | null => {
    const n = t instanceof Element ? t.closest<HTMLElement>('[data-tip]') : null
    return n && n.dataset.tip ? n : null
  }
  const lp = createLongPress<HTMLElement>({
    now: () => Date.now(),
    setTimer: (fn, ms) => window.setTimeout(fn, ms),
    clearTimer: id => window.clearTimeout(id as number),
    show: el => {
      const pop = popover()
      paint(pop, el)
      pop.classList.remove('hidden')
      const r = el.getBoundingClientRect()
      const at = placeTip(r, { width: pop.offsetWidth, height: pop.offsetHeight },
        { width: window.innerWidth, height: window.innerHeight })
      pop.style.left = at.left + 'px'
      pop.style.top = at.top + 'px'
      pop.dataset.side = at.below ? 'below' : 'above'
      el.setAttribute('aria-describedby', 'tip-popover')
    },
    hide: () => {
      const pop = document.getElementById('tip-popover')
      if (pop) pop.classList.add('hidden')
      for (const n of document.querySelectorAll('[aria-describedby="tip-popover"]')) n.removeAttribute('aria-describedby')
    },
  })
  // Capture on window: it runs before lib/press's document listener and the buttons' own.
  window.addEventListener('pointerdown', e => {
    if (e.button !== 0 && e.pointerType === 'mouse') return
    lp.down(tipEl(e.target), e.clientX, e.clientY, e.pointerId)
  }, true)
  window.addEventListener('pointermove', e => lp.move(e.clientX, e.clientY, e.pointerId), true)
  window.addEventListener('pointerup', e => lp.up(e.pointerId), true)
  window.addEventListener('pointercancel', e => lp.cancel(e.pointerId), true)
  window.addEventListener('click', e => {
    if (lp.click(tipEl(e.target))) { e.preventDefault(); e.stopImmediatePropagation() }
  }, true)
  // A held [data-tip] opens no long-press menu of its own (the CSS stops the callout too).
  window.addEventListener('contextmenu', e => { if (tipEl(e.target)) e.preventDefault() }, true)
  window.addEventListener('keydown', e => { if (e.key === 'Escape') lp.dismiss() }, true)
  window.addEventListener('scroll', () => { if (lp.shown) lp.dismiss() }, true)
}
