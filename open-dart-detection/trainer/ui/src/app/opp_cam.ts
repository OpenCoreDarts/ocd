/**
 * The thrower's camera over the board, before their first dart (any number
 * of seats — "the opponent" is the seat throwing now).
 *
 * `lib/online/opp_cam.ts` decides when the page WANTS it; this module paints `#opp-cam`, a full
 * cover over the board area — never a part of it. The video in it is put there by
 * the page's host, not by this bundle: on the hosted page the host's script watches `data-want`
 * (`seat-N`, the thrower's seat), subscribes to that seat's shared camera while it is set, and marks
 * the cover `data-feed="live"` + `data-feed-cam` (whose camera) while the picture plays. The cover
 * shows only when both hold AND the playing camera is the thrower's — never another seat's — so a
 * player who does not share changes nothing, and the board's own LAN page (no host script) never
 * shows it.
 *
 * Their first scoring dart takes the picture away — the journal's or a close-up that outran it
 * (the close-up then has the board). A miss brings the picture back over that close-up. A tap
 * shows the board until their next visit. While it is not the picture, the match keeps ONE stream
 * subscribed (`data-arm` = `seat-N`: the thrower, else the next opponent to throw) and, once it is
 * playing, decoding (`opp-warm`, not `.hidden`).
*/
// Explicit .ts extensions: node --test resolves this module directly (see relay_boot.ts).
import { createHoldTimer, type HoldScheduler } from '../lib/online/dart_crops.ts'
import {
  createOppCam, HIGH_FINISH_CAM_MS, type OppCamTurn, type OppCamView,
} from '../lib/online/opp_cam.ts'
import { cropTileCount, onCropPaint, onHighFinishCam } from './dart_crop_strip.ts'
import { setYourWayCovered } from '../lib/online/your_way.ts'

let gate = createOppCam()
let watched: Element | null = null
let hidCrops = false
/** High-finish cut: the thrower's seat while Player Cam may cover the winning dart. */
let finishSeat: number | null = null
const defaultSched: HoldScheduler = {
  schedule: (fn, ms) => setTimeout(fn, ms),
  cancel: (id) => { clearTimeout(id as ReturnType<typeof setTimeout>) },
}
let finishCam = createHoldTimer(defaultSched, HIGH_FINISH_CAM_MS)
let finishSched: HoldScheduler = defaultSched

/** Every online envelope (online_turn.ts): `null` = not in a match, `undefined` = lean tick.
 *  `turn`: the board's replica (`state`), which says who is at the oche with three or more seats.*/
export function syncOppCam(o: OppCamView | null | undefined, turn?: OppCamTurn): void {
  if (o === null) releaseHighFinishCam()
  else if (o && o.open_visit !== undefined && finishSeat !== null) {
    const darts = o.open_visit && Array.isArray(o.open_visit.darts) ? o.open_visit.darts : []
    const standing = darts.length > 0 && !o.bull
      && (o.waiting_on === 'opponent_throwing' || o.waiting_on === 'opponent_not_pulled')
    if (!standing) releaseHighFinishCam()
  }
  gate.onOnline(o, turn)
  paintOppCam()
}

/** Injectable clock for the 6 s Player Cam window (tests). */
export function setOppCamScheduler(sched?: HoldScheduler): void {
  finishCam.cancel()
  finishSched = sched ?? defaultSched
  finishCam = createHoldTimer(finishSched, HIGH_FINISH_CAM_MS)
}

function releaseHighFinishCam(): void {
  finishCam.cancel()
  finishSeat = null
}

function cutToHighFinishCam(seat: number | null): void {
  if (seat === null || !Number.isInteger(seat) || seat < 0) { releaseHighFinishCam(); paintOppCam(); return }
  finishSeat = seat
  finishCam.arm(() => { finishSeat = null; paintOppCam() })
  paintOppCam()
}

function setValue(el: Element, name: string, value: string | null): void {
  if (value === el.getAttribute(name)) return
  if (value === null) el.removeAttribute(name); else el.setAttribute(name, value)
}

/** The playing camera is this seat's (the host's `data-feed-cam` is the publisher's identity):
 *  its board camera or Share Cam, or the room's board angle — which the hub lists only when there
 *  is one opponent, so it is theirs. No identity (an older host): two seats only.*/
function feedIsSeat(el: Element, seat: number | null): boolean {
  if (seat === null) return false
  const cam = el.getAttribute('data-feed-cam') ?? ''
  if (!cam) return !gate.many()
  return cam.startsWith(`cam-seat-${seat}-`) || cam.startsWith('cam-board-')
}

export function paintOppCam(): void {
  if (typeof document === 'undefined') return
  const el = document.getElementById('opp-cam')
  if (!el) return
  watch(el)
  const finish = finishSeat !== null
  const want = finish || gate.wanted(cropTileCount())
  const arm = gate.armed() || finish
  const seat = finish ? finishSeat : gate.seat()
  const armSeat = finish ? finishSeat : gate.armSeat()
  setValue(el, 'data-want', want && seat !== null ? `seat-${seat}` : null)
  setValue(el, 'data-arm', armSeat !== null ? `seat-${armSeat}` : null)
  const live = el.getAttribute('data-feed') === 'live'
  const show = want && live && feedIsSeat(el, seat)
  const warm = !show && arm && live
  setYourWayCovered(show)          // their camera is the picture of their visit
  el.classList[warm ? 'add' : 'remove']('opp-warm')
  if (show || warm) el.classList.remove('hidden')
  else el.classList.add('hidden')
  if (show) el.classList.add('flex')
  else el.classList.remove('flex')
  if (warm) el.setAttribute('aria-hidden', 'true')
  else el.removeAttribute('aria-hidden')
  const crops = document.getElementById('dart-crops')
  if (crops) {
    // only a cover the strip had OPEN: claiming an already-hidden one would open it later
    if (show && !crops.classList.contains('hidden')) { crops.classList.add('hidden'); hidCrops = true }
    else if (!show && hidCrops) { crops.classList.remove('hidden'); hidCrops = false }
  }
  const away = () => {
    if (finishSeat !== null) { releaseHighFinishCam(); paintOppCam(); return }
    gate.dismiss(); paintOppCam()
  }
  ;(el as HTMLElement).onclick = show ? away : null
  ;(el as HTMLElement).onkeydown = show
    ? (e: KeyboardEvent) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); away() } }
    : null
}

/** The host flips `data-feed` (and `data-feed-cam`); those are the only attributes watched — never what paint writes
 *  (an attribute write queues a record even when the value does not change: board_cam's loop).*/
function watch(el: Element): void {
  if (watched === el || typeof MutationObserver === 'undefined') return
  watched = el
  new MutationObserver(() => paintOppCam()).observe(el, { attributes: true, attributeFilter: ['data-feed', 'data-feed-cam'] })
}

onCropPaint(paintOppCam)
onHighFinishCam(cutToHighFinishCam)

/** Test helper: end the 6 s Player Cam window without waiting. */
export function flushHighFinishCamForTest(): void {
  if (!finishCam.pending() && finishSeat === null) return
  finishCam.cancel()
  finishSeat = null
  paintOppCam()
}

export function resetOppCamForTest(): void {
  releaseHighFinishCam()
  finishSched = defaultSched
  finishCam = createHoldTimer(defaultSched, HIGH_FINISH_CAM_MS)
  gate = createOppCam()
  watched = null
  hidCrops = false
}
