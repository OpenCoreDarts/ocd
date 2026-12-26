/**
 * The opponent's last dart, painted: #dart-crops covers the board on the hosted page.
 *
 * `lib/online/dart_crops.ts` decides which picture sits under which score; this module
 * only turns its tiles into DOM and measures how long that took. It is inert until
 * `initCropStrip` runs, which only the relay boot does — the LAN page has no live lane,
 * so there it never makes a blob or touches an element.
 *
 * Spec:  ("Page side").
*/
// Explicit .ts extensions: node --test resolves this module directly (see relay_boot.ts).
import {
  createCropStrip, createHoldTimer, visitViewerOpenPos, visitViewerShouldAutoAll,
  VISIT_VIEWER_ALL, VISIT_VIEWER_HOLD_MS, VISIT_VIEWER_THIRD,
  type CropMeta, type CropStrip, type HoldScheduler, type OnlineView,
  type Tile, type VisitViewerHint,
} from '../lib/online/dart_crops.ts'
import {
  HIGH_FINISH_HOLD_MS, isHighFinish,
} from '../lib/online/opp_cam.ts'

export type CropSpan = {
  visit: string
  idx: number
  /** Page clock only: image painted minus that dart's score appearing in open_visit.
   *  Negative when the picture beat the score; null while the score has not arrived.*/
  scoreToPaintedMs: number | null
  /** The BOARD's clock, kept beside the span. Never subtracted from a page time.*/
  tHoldMs?: number
  tSentMs?: number
  /** Page clock only: this page's OWN share of the wait — the board's tick heard (its
   *  state moved) to that dart's journal score on screen, i.e. the re-read through the
   *  relay plus the render. null when no unanswered tick came before the score.*/
  tickToScoreMs?: number | null
}

/** Pictures of a visit that has no camera, drawn by whoever hands this in. The board's own
 *  page has none. */
export type VisitPictures = {
  /** True when the standing visit gets its pictures from here. */
  covers: (online: OnlineView | null | undefined) => boolean
  /** Markup for dart `pos`, or for the whole board when `pos` is past the last dart. */
  svg: (online: OnlineView, pos: number) => string
}

type Opts = {
  visitPictures?: VisitPictures | null
  now?: () => number
  schedule?: HoldScheduler['schedule']
  cancel?: HoldScheduler['cancel']
}

const SPANS_KEPT = 200

let strip: CropStrip | null = null
let now: () => number = () => performance.now()
let perf = false
let visitPictures: VisitPictures | null = null
let lastOnline: OnlineView | null | undefined   // replayed into a fresh strip on a re-boot
let shown: string | null = null                 // the url the <img> carries
let dismissed: string | null = null             // the picture the viewer tapped away
/** Their whole board while they check their darts (match-panel rework).
 *  The url belongs to relay_boot (it revokes it); counted only when it arrived after the
 *  visit's third close-up, so a mid-visit board picture never stands for the full visit.*/
let warpUrl: string | null = null
let warpAfter = 0                                // close-ups of this visit when it arrived
/** while they check their darts, their photo full size with a Photo/Board
 *  switch. It goes the moment they confirm / pull: then this player is ready to throw and sees
 *  their own board (test game). `view` is the switch.*/
let view: 'photo' | 'board' = 'photo'
/** Which of their visit's pictures is shown: 0-2 a dart's close-up, 3 the whole
 *  board. Opens on dart 3, then after 1 s switches to All unless the third dart
 *  checked out. `atDoubleHint` is kept so older callers can still pass lastAtDouble. */
let pos = 3
let posFor: string | null = null
let atDoubleHint: boolean | null = null
/** The third dart was a checkout — keep dart 3, never auto-switch to All. */
let checkoutHint = false
/** The player tapped a pill, an arrow, or the Photo/Board switch: no auto-switch. */
let userPinned = false
/** High finish: visit total and the thrower's average, from the last hint. */
let visitTotalHint: number | null = null
let opponentAvgHint: number | null = null
let throwerSeatHint: number | null = null
/** High-finish hold already asked for Player Cam this visit: do not re-arm on later paints. */
let finishHoldDone = false
const defaultSched: HoldScheduler = {
  schedule: (fn, ms) => setTimeout(fn, ms),
  cancel: (id) => { clearTimeout(id as ReturnType<typeof setTimeout>) },
}
let hold = createHoldTimer(defaultSched, VISIT_VIEWER_HOLD_MS)
let finishHold = createHoldTimer(defaultSched, HIGH_FINISH_HOLD_MS)
/** Last completed opponent visit's whole-board photo, kept for review. */
let prevWarp: string | null = null
let lastLiveTiles: Tile[] | null = null
let reviewing = false
let reviewPos = VISIT_VIEWER_THIRD
let myDartCount = 0
/** Told after a high-finish hold: seat to cut to, or null to release Player Cam. */
let highFinishCam: ((seat: number | null) => void) | null = null
const metas = new Map<string, CropMeta>()             // url -> what the board said about it
const captionAt = new Map<number, number>()           // per dart: when its JOURNAL score first showed
const tickSpan = new Map<number, number | null>()     // per dart: tick heard -> that score shown
let tickAt: number | null = null                      // the oldest board tick no read has answered
const awaitingScore = new Map<number, { row: CropSpan; paintedAt: number }>()
const spans: CropSpan[] = []

/** Called by the relay boot once it knows this page's own board identity.*/
export function initCropStrip(ownBoard: string, opts: Opts = {}): void {
  if (strip) strip.onOnline(null)                     // a re-boot: let go of the old pictures
  if (warpUrl) URL.revokeObjectURL(warpUrl)
  warpUrl = null; warpAfter = 0
  dropPrevWarp()
  reviewing = false
  visitPictures = opts.visitPictures ?? null
  now = opts.now ?? (() => performance.now())
  hold.cancel()
  finishHold.cancel()
  const sched = {
    schedule: opts.schedule ?? defaultSched.schedule,
    cancel: opts.cancel ?? defaultSched.cancel,
  }
  hold = createHoldTimer(sched, VISIT_VIEWER_HOLD_MS)
  finishHold = createHoldTimer(sched, HIGH_FINISH_HOLD_MS)
  dismissed = null
  view = 'photo'
  userPinned = false
  checkoutHint = false
  visitTotalHint = null; opponentAvgHint = null; throwerSeatHint = null
  finishHoldDone = false
  lastLiveTiles = null; myDartCount = 0
  strip = createCropStrip({
    ownBoard,
    revoke: (url) => { metas.delete(url); URL.revokeObjectURL(url) },
  })
  // The envelopes seen so far are not sent again: without this the fresh strip knows no
  // seat and no turn until the next render, and refuses the first close-up after a re-boot.
  strip.onOnline(lastOnline)
  paint()
}

/** DT_PERF on this board: record a span per painted close-up.*/
export function setCropPerf(on: boolean): void { perf = on }

/** relay_boot heard the opponent's whole-board picture (board.still/visit.warp).*/
export function noteVisitWarp(url: string): void {
  if (!strip) { URL.revokeObjectURL(url); return }
  const tiles = strip.tiles()
  if (tiles === null && hasPreviousVisit()) {
    // Their board photo arrived after the pull: keep it with the archived visit.
    if (prevWarp && prevWarp !== url) URL.revokeObjectURL(prevWarp)
    prevWarp = url
    paint()
    return
  }
  if (warpUrl && warpUrl !== url) URL.revokeObjectURL(warpUrl)      // this module owns its copy
  warpUrl = url
  // a bounce-out never sends a close-up: it counts as accounted for, or a visit with one would
  // never show their board (and its viewer) at all
  warpAfter = tiles ? tiles.filter(x => x.url || x.bounce).length : 0
  paint()
}

export function cropSpans(): CropSpan[] { return spans }

/** One close-up arrived on the live lane.*/
export function offerCrop(meta: CropMeta, chunks: Uint8Array[]): void {
  if (!strip) return
  const blob = new Blob(chunks.map((c) => { const b = new Uint8Array(c.byteLength); b.set(c); return b.buffer }),
    { type: 'image/jpeg' })
  const url = URL.createObjectURL(blob)
  if (!strip.onCrop(meta, url)) { URL.revokeObjectURL(url); return }
  metas.set(url, meta)
  paint()
}

/** Every online envelope: `undefined` = lean tick, `null` = not in a match. */
export function syncCropStrip(o: OnlineView | null | undefined, hint?: VisitViewerHint): void {
  if (hint) {
    atDoubleHint = hint.lastAtDouble ?? atDoubleHint
    if (hint.checkout === true || hint.checkout === false) checkoutHint = hint.checkout
    else if (hint.checkout == null && hint.lastAtDouble != null) { /* lastAtDouble kept for tests */ }
    if (hint.visitTotal !== undefined) visitTotalHint = hint.visitTotal ?? null
    if (hint.opponentAvg !== undefined) opponentAvgHint = hint.opponentAvg ?? null
    if (hint.throwerSeat !== undefined) throwerSeatHint = hint.throwerSeat ?? null
  }
  if (o === null) {
    hold.cancel(); finishHold.cancel(); userPinned = false; checkoutHint = false
    visitTotalHint = null; opponentAvgHint = null; throwerSeatHint = null
    finishHoldDone = false
    closePreviousVisit()
    dropPrevWarp()
    lastLiveTiles = null
    if (highFinishCam) highFinishCam(null)
  }
  if (o !== undefined && (o === null || o.open_visit !== undefined)) lastOnline = o
  if (!strip) return
  const wasLive = strip.tiles() !== null
  strip.onOnline(o)
  const live = strip.tiles()
  if (live) {
    lastLiveTiles = live
    if (reviewing) closePreviousVisit()
  } else if (wasLive) {
    archiveEndedVisit()
    finishHold.cancel()
    finishHoldDone = false
    if (highFinishCam) highFinishCam(null)
  }
  if (o && o !== null && o.is_my_turn === true) {
    const n = Array.isArray(o.open_visit?.darts) ? o.open_visit!.darts!.length : 0
    if (reviewing && n > myDartCount) closePreviousVisit()
    myDartCount = n
  } else if (o && o !== null) {
    myDartCount = 0
  }
  paint()
  // A full envelope is the answer to every tick heard before it. One that arrived while
  // the read was under way loses its span (null) rather than getting a wrong one.
  if (o !== undefined && (o === null || o.open_visit !== undefined)) tickAt = null
}

/** The board's `board.tick` was heard: its state moved and a re-read is on its way.*/
export function noteBoardTick(): void {
  if (perf && tickAt === null) tickAt = now()
}

/**
 * ONE picture, the opponent's last dart, covering the whole board — or no picture at all.
 * Never a partial overlay: the viewer either sees the close-up or
 * sees the full board with every marker on it. A tap takes the picture away until the
 * next dart. A last dart with no picture (bounce-out, manual add, renumbered visit) shows
 * the board, never the previous dart's photo.
*/
/** A caption says what the dart slots say for a bounce-out: BO, never MISS.*/
function tileLabel(t: Tile): string { return t.bounce ? 'BO' : (t.score ?? '') }

/** The opponent's close-ups this visit, as the strip stands: their first one beats the journal.*/
export function cropTileCount(): number {
  const tiles = strip ? strip.tiles() : null
  return tiles ? tiles.length : 0
}

/** One listener told after every paint (app/opp_cam.ts: a close-up takes the camera away).*/
let painted_: (() => void) | null = null
export function onCropPaint(fn: (() => void) | null): void { painted_ = fn }

/** High-finish Player Cam: seat to show, or null to release. Registered by app/opp_cam.ts. */
export function onHighFinishCam(fn: ((seat: number | null) => void) | null): void { highFinishCam = fn }

function dropPrevWarp(): void {
  if (prevWarp) URL.revokeObjectURL(prevWarp)
  prevWarp = null
}

function visitHasPicture(tiles: Tile[] | null, warp: string | null): boolean {
  return !!warp || !!(tiles && tiles.some((t) => t.url))
}

function archiveEndedVisit(): void {
  const endedTiles = lastLiveTiles
  const had = visitHasPicture(endedTiles, warpUrl)
  if (!had) {
    if (warpUrl) URL.revokeObjectURL(warpUrl)
    warpUrl = null; warpAfter = 0
    lastLiveTiles = strip && strip.previous() ? strip.previous()!.tiles : lastLiveTiles
    return
  }
  const libPrev = strip ? strip.previous() : null
  if (!(libPrev && libPrev.tiles.some((t) => t.url)) && strip) strip.dropPrevious()
  if (warpUrl) {
    if (prevWarp && prevWarp !== warpUrl) URL.revokeObjectURL(prevWarp)
    prevWarp = warpUrl
    warpUrl = null; warpAfter = 0
  } else if (prevWarp) {
    URL.revokeObjectURL(prevWarp)
    prevWarp = null
  }
  lastLiveTiles = (strip && strip.previous() && strip.previous()!.tiles.length)
    ? strip.previous()!.tiles : endedTiles
}

function archivedTiles(): Tile[] | null {
  const prev = strip ? strip.previous() : null
  if (prev && prev.tiles.length) return prev.tiles
  return lastLiveTiles
}

export function hasPreviousVisit(): boolean {
  if (!strip) return false
  return visitHasPicture(archivedTiles(), prevWarp)
}

export function isReviewingPrevious(): boolean { return reviewing }

export function openPreviousVisit(): void {
  if (!hasPreviousVisit() || liveViewerOpen() || bullOpen()) return
  reviewing = true
  reviewPos = visitViewerOpenPos()
  view = 'photo'
  paint()
}

export function closePreviousVisit(): void {
  if (!reviewing) return
  reviewing = false
  paint()
}

function liveViewerOpen(): boolean {
  const tiles = strip ? strip.tiles() : null
  if (!tiles || tiles.length < 3 || !tiles.every((x) => x.score !== null)) return false
  if (drawnVisit()) return true
  return !!warpUrl && warpAfter >= 3
}

/** The standing visit has no camera and brings its own pictures. */
function drawnVisit(): boolean {
  return !!visitPictures && visitPictures.covers(lastOnline)
}

/** Markup for the picture at `at` (past the last dart: the whole board), '' when that dart has
 *  a photo or nothing can be drawn. */
function drawnFor(at: number, tiles: Tile[]): string {
  const t = at < tiles.length ? tiles[at] : null
  if (!visitPictures || !lastOnline || (t && t.url)) return ''
  return visitPictures.svg(lastOnline, at)
}

/** What the drawn box holds. Kept here: a browser gives innerHTML back rewritten, so comparing
 *  with it would redraw the whole picture on every poll. */
let drawnShown = ''

function showDrawn(svg: string): void {
  if (typeof document === 'undefined') return
  const img = document.getElementById('dart-crop-img') as HTMLImageElement | null
  const box = document.getElementById('dart-crop-svg')
  if (img) {
    img.hidden = true
    img.onload = null
    img.removeAttribute('src')
    shown = null
  }
  if (box) {
    box.hidden = false
    if (drawnShown !== svg) { drawnShown = svg; box.innerHTML = svg }
  }
}

function showPhotoEl(): void {
  if (typeof document === 'undefined') return
  const img = document.getElementById('dart-crop-img') as HTMLImageElement | null
  const box = document.getElementById('dart-crop-svg')
  if (img) img.hidden = false
  if (box) { box.hidden = true; if (drawnShown) box.innerHTML = '' }
  drawnShown = ''
}

function bullOpen(): boolean {
  if (typeof document === 'undefined') return false
  const bull = document.getElementById('bull-screen')
  return !!bull && !bull.classList.contains('hidden')
}

function liveCoverOpen(): boolean {
  if (typeof document === 'undefined') return false
  const cover = document.getElementById('dart-crops')
  return !!cover && !cover.classList.contains('hidden') && !reviewing
}

function paintReviewButton(): void {
  if (typeof document === 'undefined') return
  const btn = document.getElementById('dart-crop-review')
  if (!btn) return
  const show = !!strip && hasPreviousVisit() && !reviewing && !liveViewerOpen()
    && !liveCoverOpen() && !bullOpen()
  if (show) { btn.classList.remove('hidden'); btn.onclick = () => openPreviousVisit() }
  else { btn.classList.add('hidden'); btn.onclick = null }
}

function highFinishNow(): boolean {
  return checkoutHint && isHighFinish(visitTotalHint, opponentAvgHint)
}

function paint(): void {
  paintCover()
  if (painted_) painted_()
}

function paintReview(): void {
  const tiles = archivedTiles()
  const cover = document.getElementById('dart-crops')
  const img = document.getElementById('dart-crop-img') as HTMLImageElement | null
  const cap = document.getElementById('dart-crop-cap')
  const photo = prevWarp
  showSwitch(false)
  const t = reviewPos < 3 && tiles ? tiles[reviewPos] : null
  const url = reviewPos < 3 ? (t && t.url) || null : photo
  if (img && shown !== url) {
    shown = url; img.onload = null
    if (url) img.src = url; else img.removeAttribute('src')
  }
  if (cap) cap.textContent = reviewPos < 3 && !url ? 'No picture for this dart' : ''
  showViewer(true)
  setHint('')
  showReviewBar(true)
  if (cover) {
    cover.classList.remove('hidden'); cover.classList.add('flex', 'is-visit')
    cover.onclick = () => { closePreviousVisit() }
  }
}

function paintCover(): void {
  if (!strip || typeof document === 'undefined') return
  if (reviewing && hasPreviousVisit()) {
    paintReview()
    paintReviewButton()
    return
  }
  if (reviewing) reviewing = false
  showReviewBar(false)
  const tiles = strip.tiles()
  const cover = document.getElementById('dart-crops')
  const img = document.getElementById('dart-crop-img') as HTMLImageElement | null
  const cap = document.getElementById('dart-crop-cap')
  if (tiles === null) {
    captionAt.clear(); tickSpan.clear(); awaitingScore.clear(); dismissed = null
    view = 'photo'
    hold.cancel(); finishHold.cancel(); finishHoldDone = false; userPinned = false; posFor = null
  }
  // Only the JOURNAL's score starts the clock: the one the board said with its picture
  // would make every span zero and hide the delay this measures.
  else tiles.forEach((t, i) => { if (t.score !== null && !t.provisional) scoreShown(i) })
  const i = tiles ? tiles.length - 1 : -1
  const last = i >= 0 ? tiles![i]! : null
  // Their visit is complete and its board picture came after the third dart: while they check
  // their darts, the cover shows one of the visit's four pictures — dart 1, 2, 3 or their whole
  // board — with ◀ ▶ and four pills to move between them. It opens on the last
  // dart when that dart was at a double, else on the whole board. A tap on the picture shows this
  // page's board.
  const full = !!tiles && tiles.length >= 3 && tiles.every(x => x.score !== null)
  const drawnFull = full && drawnVisit()
  const live = (full && !!warpUrl && warpAfter >= 3) || drawnFull
  const photo = live ? { url: warpUrl || `drawn:${lastOnline?.open_visit?.seat ?? ''}` } : null
  showSwitch(!!photo)
  if (photo) {
    if (posFor !== photo.url) {
      posFor = photo.url
      userPinned = false
      pos = visitViewerOpenPos()
      hold.cancel()
      finishHoldDone = false
      if (visitViewerShouldAutoAll({ checkout: checkoutHint })) {
        hold.arm(() => {
          if (userPinned || checkoutHint) return
          pos = VISIT_VIEWER_ALL
          paint()
        })
      } else if (highFinishNow()) {
        armHighFinishHold()
      }
    } else if (checkoutHint) {
      hold.cancel()
      if (!userPinned) pos = visitViewerOpenPos()
      if (highFinishNow() && !userPinned && !finishHold.pending() && !finishHoldDone) {
        armHighFinishHold()
      }
    } else {
      finishHold.cancel()
    }
    if (view === 'photo') {
      const t = pos < 3 ? tiles![pos] : null
      const url = pos < 3 ? (t && t.url) || null : (warpUrl || null)
      if (url) {
        showPhotoEl()
        if (img && shown !== url) {
          shown = url; img.onload = null
          img.src = url
        }
        if (cap) cap.textContent = ''
      } else if (drawnVisit()) {
        showDrawn(drawnFor(pos, tiles!))
        if (cap) cap.textContent = ''
      } else {
        showPhotoEl()
        if (img && shown !== url) {
          shown = url; img.onload = null
          img.removeAttribute('src')
        }
        if (cap) cap.textContent = pos < 3 && !url ? 'No picture for this dart' : ''
      }
      showViewer()
      setHint('')
      if (cover) {
        cover.classList.remove('hidden'); cover.classList.add('flex', 'is-visit')
        cover.onclick = () => { userPinned = true; hold.cancel(); finishHold.cancel(); finishHoldDone = true; view = 'board'; paint() }
      }
    } else {
      hideViewer()
      if (cover) { cover.classList.add('hidden'); cover.classList.remove('flex', 'is-visit'); cover.onclick = null }
    }
    paintReviewButton()
    return
  }
  posFor = null
  hold.cancel(); finishHold.cancel(); finishHoldDone = false
  hideViewer()
  cover?.classList.remove('is-visit')
  view = 'photo'
  setHint("Opponent's last dart · tap to see the board")
  const url = last ? last.url : null
  if (url) {
    showPhotoEl()
    if (img && shown !== url) {
      shown = url
      img.onload = () => { painted(i, url) }
      img.src = url
    }
    if (cap) cap.textContent = last && last.score !== null ? tileLabel(last) : ''
  } else if (drawnVisit() && last && tiles) {
    showDrawn(drawnFor(i, tiles))
    if (cap) cap.textContent = ''
  } else {
    showPhotoEl()
    if (img && shown !== url) {
      shown = url
      img.onload = null
      img.removeAttribute('src')
    }
    if (cap) cap.textContent = ''
  }
  const drawnKey = drawnVisit() && last && tiles ? `drawn:${i}:${tiles.length}` : null
  const on = (!!url && url !== dismissed) || (!!drawnKey && drawnKey !== dismissed)
  if (cover) {
    if (on) { cover.classList.remove('hidden'); cover.classList.add('flex') }
    else { cover.classList.add('hidden'); cover.classList.remove('flex') }
    cover.onclick = on ? () => { dismissed = url || drawnKey; paint() } : null
  }
  paintReviewButton()
}

/** The arrows and the four pills of their visit. A tap on either moves the
 *  picture; it never reaches the cover (whose tap shows the drawn board).*/
function showViewer(review = false): void {
  if (typeof document === 'undefined') return
  const at = () => review ? reviewPos : pos
  const setAt = (k: number) => { if (review) reviewPos = k; else pos = k }
  const step = (d: number) => (e: Event) => {
    e.stopPropagation()
    if (!review) { userPinned = true; hold.cancel(); finishHold.cancel(); finishHoldDone = true }
    setAt((at() + d + 4) % 4)
    paint()
  }
  const prev = document.getElementById('dart-prev'), next = document.getElementById('dart-next')
  if (prev) { prev.classList.remove('hidden'); prev.onclick = step(-1) }
  if (next) { next.classList.remove('hidden'); next.onclick = step(1) }
  const pills = document.getElementById('dart-pills')
  if (!pills) return
  pills.classList.remove('hidden')
  // Each button names only which dart — 1 · 2 · 3 · All:
  // the dart slots right below carry each score, once, so a correction changes nothing here.
  pills.querySelectorAll('.dart-pill').forEach((b) => {
    const el = b as HTMLElement
    const k = Number(el.dataset.pos)
    const text = k < 3 ? String(k + 1) : 'All'
    if (el.textContent !== text) el.textContent = text
    el.classList[k === at() ? 'add' : 'remove']('is-on')
    el.setAttribute('aria-pressed', k === at() ? 'true' : 'false')
    el.setAttribute('aria-label', k < 3 ? 'Dart ' + (k + 1) : 'Their whole board')
    el.onclick = (e) => {
      e.stopPropagation()
      if (!review) { userPinned = true; hold.cancel(); finishHold.cancel(); finishHoldDone = true }
      setAt(k)
      paint()
    }
  })
}

function showReviewBar(on: boolean): void {
  if (typeof document === 'undefined') return
  const bar = document.getElementById('dart-crop-review-bar')
  const close = document.getElementById('dart-crop-review-close')
  if (bar) {
    if (on) bar.classList.remove('hidden'); else bar.classList.add('hidden')
  }
  if (close) close.onclick = on ? (e: Event) => { e.stopPropagation(); closePreviousVisit() } : null
}

function hideViewer(): void {
  if (typeof document === 'undefined') return
  for (const id of ['dart-prev', 'dart-next', 'dart-pills']) document.getElementById(id)?.classList.add('hidden')
}

/** The Photo/Board switch: shown while there is a photo to switch to, on both views.*/
function showSwitch(on: boolean): void {
  if (typeof document === 'undefined') return
  const sw = document.getElementById('dart-crop-switch')
  if (!sw) return
  if (on) { sw.classList.remove('hidden'); sw.classList.add('flex') } else { sw.classList.add('hidden'); sw.classList.remove('flex') }
  // The switch floats at the top of the board area; their photo starts below it, never under it
  //.
  const cover = document.getElementById('dart-crops')
  if (cover) cover.classList[on ? 'add' : 'remove']('has-switch')
  const ph = document.getElementById('dart-view-photo'), bd = document.getElementById('dart-view-board')
  if (ph) { ph.onclick = () => { userPinned = true; hold.cancel(); finishHold.cancel(); finishHoldDone = true; view = 'photo'; paint() }; ph.classList[view === 'photo' ? 'add' : 'remove']('is-on') }
  if (bd) { bd.onclick = () => { userPinned = true; hold.cancel(); finishHold.cancel(); finishHoldDone = true; view = 'board'; paint() }; bd.classList[view === 'board' ? 'add' : 'remove']('is-on') }
}

function setHint(text: string): void {
  const h = typeof document === 'undefined' ? null : document.getElementById('dart-crop-hint')
  if (h && h.textContent !== text) h.textContent = text
}

function scoreShown(i: number): void {
  if (captionAt.has(i)) return
  const t = now()
  captionAt.set(i, t)
  const span = tickAt === null ? null : Math.round(t - tickAt)
  tickSpan.set(i, span)
  const w = awaitingScore.get(i)
  if (w) {
    w.row.scoreToPaintedMs = Math.round(w.paintedAt - t)
    w.row.tickToScoreMs = span
    awaitingScore.delete(i)
  }
}

function painted(i: number, url: string): void {
  if (!perf || shown !== url) return
  const m = metas.get(url)
  if (!m) return
  const t = now()
  const at = captionAt.get(i)
  const row: CropSpan = {
    visit: m.visit, idx: m.idx,
    scoreToPaintedMs: at === undefined ? null : Math.round(t - at),
    tHoldMs: m.tHoldMs, tSentMs: m.tSentMs,
    tickToScoreMs: at === undefined ? null : (tickSpan.get(i) ?? null),
  }
  if (at === undefined) awaitingScore.set(i, { row, paintedAt: t })
  spans.push(row)
  if (spans.length > SPANS_KEPT) spans.shift()
  ;(globalThis as any).__dartCropSpans = spans
}

/** Test helper: fire the pending 1 s hold, as the clock would. */
export function flushVisitViewerHoldForTest(): void {
  hold.cancel()
  if (userPinned || checkoutHint) return
  pos = VISIT_VIEWER_ALL
  paint()
}

function armHighFinishHold(): void {
  finishHold.arm(() => {
    finishHoldDone = true
    if (userPinned || !highFinishNow()) return
    if (highFinishCam) highFinishCam(throwerSeatHint)
  })
}

/** Test helper: fire the pending high-finish hold, as the clock would. */
export function flushHighFinishHoldForTest(): void {
  if (!finishHold.pending()) return
  finishHold.cancel()
  finishHoldDone = true
  if (userPinned || !highFinishNow()) return
  if (highFinishCam) highFinishCam(throwerSeatHint)
}

export function resetCropStripForTest(): void {
  hold.cancel()
  finishHold.cancel()
  hold = createHoldTimer(defaultSched, VISIT_VIEWER_HOLD_MS)
  finishHold = createHoldTimer(defaultSched, HIGH_FINISH_HOLD_MS)
  strip = null; perf = false; visitPictures = null; drawnShown = ''; lastOnline = undefined; shown = null; dismissed = null
  warpUrl = null; warpAfter = 0; view = 'photo'; pos = 3; posFor = null; atDoubleHint = null
  checkoutHint = false; userPinned = false
  visitTotalHint = null; opponentAvgHint = null; throwerSeatHint = null
  finishHoldDone = false
  prevWarp = null; lastLiveTiles = null; reviewing = false
  reviewPos = VISIT_VIEWER_THIRD; myDartCount = 0
  now = () => performance.now()
  metas.clear(); captionAt.clear(); tickSpan.clear(); awaitingScore.clear(); tickAt = null
  spans.length = 0
  delete (globalThis as any).__dartCropSpans
}
