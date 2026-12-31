/**
 * The board page as a viewer (`?viewer=1`), for a second screen or a stream: the live game and its
 * result, or a waiting screen. It takes no input and only reads (lib/viewer).
 *
 * main.ts calls enterViewer() before anything else runs, and startViewer() in place of the page's
 * own start. The panes a viewer never shows are not started at all.
*/
import { st } from '../lib/state'
import { boardFetch, lanTransport, setBoardTransport } from '../lib/transport'
import { IDLE, nextShown, RESULT_AFTER_MS, viewerTransport } from '../lib/viewer'
import type { GameView, PollResponse } from '../lib/types'
import { draw, zoomReset } from '../lib/board'
import { visitForSlots } from '../lib/visit_slots'
import { shareBoardEvent } from '../lib/ui_extensions'
import { announce, renderView } from './render'
import { parseEnvelope } from './poll'
import { clearDarts, renderReviewHint } from './visit'
import { hideScreen } from './panes'
import { openSummary } from '../panes/summary'

/** The start menu's rate. The event stream makes a read come sooner, never instead: the board
 *  refuses a stream above its limit.*/
const READ_MS = 3000

const INPUT = ['pointerdown', 'pointermove', 'pointerup', 'mousedown', 'mouseup', 'click', 'dblclick', 'auxclick',
  'contextmenu', 'touchstart', 'touchmove', 'touchend', 'wheel', 'keydown', 'keypress', 'keyup', 'beforeinput',
  'paste', 'dragstart', 'drop', 'submit']

/** What scrolls a page. Somebody holds the phone that follows a tournament.*/
const SCROLLS = new Set(['pointerdown', 'pointermove', 'pointerup', 'touchstart', 'touchmove', 'touchend', 'wheel'])

/** One gate for the whole page. Only what a person does is stopped: the page presses some of its
 *  own buttons in code.*/
function takeNoInput(scrolls: boolean): void {
  const stop = (ev: Event): void => {
    if (!ev.isTrusted) return
    ev.stopImmediatePropagation()
    ev.preventDefault()
  }
  for (const type of INPUT) if (!scrolls || !SCROLLS.has(type)) window.addEventListener(type, stop, { capture: true, passive: false })
}

/** A normal tab of the same browser keeps its own settings: a viewer writes none.*/
function storeNothing(): void {
  Storage.prototype.setItem = () => {}
  Storage.prototype.removeItem = () => {}
  Storage.prototype.clear = () => {}
}

export function enterViewer(scrolls = false): void {
  document.documentElement.dataset.viewer = 'on'
  takeNoInput(scrolls)
  storeNothing()
  setBoardTransport(viewerTransport(lanTransport()))
}

let now = IDLE
let version: string | null = null
let reading = false, again = false

function show(next: typeof IDLE): void {
  now = next
  document.documentElement.dataset.viewer = next.shown
  if (next.shown === 'result') openSummary({ onlyIfOver: true })
  else hideScreen('summary-pane')
}

function follow(v: PollResponse): void {
  const game = v.state ? { run: v.run_id ?? null, over: !!v.is_over } : null
  if (game) {
    if (v.events && v.events.length && v.events_rev !== st.EVENTS_REV_SEEN) {
      st.EVENTS_REV_SEEN = v.events_rev ?? null
      announce(v.events)
    }
    renderView(v as GameView)
    zoomReset()
    renderReviewHint(visitForSlots(v))
  } else if (st.MODE) {
    st.MODE = null
    clearDarts()
  }
  const wasOver = now.overAt
  show(nextShown(now, game, Date.now()))
  if (now.overAt !== null && now.overAt !== wasOver) {
    setTimeout(() => { void read() }, RESULT_AFTER_MS)
  }
  // The board was updated: this page is the old one. Not under a running game.
  if (version === null) version = v.version ?? null
  else if (v.version && v.version !== version && now.shown !== 'game') location.reload()
}

/** One read at a time. A bell during a read asks for one more after it.*/
async function read(): Promise<void> {
  if (reading) { again = true; return }
  reading = true
  try {
    const r = await boardFetch('/status')
    if (r.ok) follow(await r.json() as PollResponse)
  } catch { /* the board is away: the last picture stays*/ } finally {
    reading = false
    if (again) { again = false; void read() }
  }
}

export function startViewer(): void {
  void boardFetch('/board-geometry').then((r) => r.json()).then((g) => { st.G = g; draw() }).catch(() => {})
  void read()
  setInterval(() => { void read() }, READ_MS)
  try {
    const bell = new EventSource('/events')  // lan-only: the hosted build has no viewer. not-a-board-path: '/events' is the board's own origin here
    bell.onmessage = (msg) => {
      void read()
      // Not to the caller: a viewer is silent.
      const envelope = parseEnvelope(msg)
      if (envelope) shareBoardEvent(envelope)
    }
  } catch { /* no event stream: the timed read carries on*/ }
}
