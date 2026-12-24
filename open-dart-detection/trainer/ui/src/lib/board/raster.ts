/**
 * Raster board renderer — the board baked to ONE bitmap.
 *
 * WHY
 * The board carries 193 SVG nodes, 100 of them <text> (80 in-bed labels at font-size 5, plus the
 * 20 rim numbers). SVG text costs layout + font shaping on EVERY frame the viewBox moves, so
 * panning on an SM-T510 janked 77.9% of frames. Swapping only the scene — same code, same camera —
 * took that to 6%. It was never the renderer; it was the node count.
 *
 * WHAT THIS DOES
 * Hides the four static groups (#segs #rings #wires #numbers) and shows a single <image> holding a
 * pre-rendered bitmap of them. 193 nodes become 1. Measured 0.5% janked frames.
 *
 * WHAT THIS DELIBERATELY DOES NOT DO
 * The camera is untouched. Panning is still a viewBox write, still applyPan(), still the same rAF
 * sites; darts, crosshair, highlight and target stay exactly where they are in the same SVG. An
 * earlier design put a canvas behind an SVG overlay and panned by transforming a wrapper — that
 * measured WORSE (1.9%) and would have required re-verifying getScreenCTM() and every correction
 * path. See
 *
 *  A BITMAP IS NOT FREE: it is fixed-resolution and costs real memory (3072² ≈ 38MB). That is why
 * this is opt-in and vector stays the default — a device without the problem should not pay for it.
*/
import { $ } from '../dom'
import { st } from '../state'

const NS = 'http://www.w3.org/2000/svg'
/** The four groups draw.ts fills with the static board. Everything else in the SVG is dynamic.*/
const STATIC_GROUPS = ['segs', 'rings', 'wires', 'numbers']
const RASTER_MAX = 3072          // sharp at the app's zoomed-in level; ~38MB. A ~5000px canvas
                                 // already took the reference tablet down once — do not raise
                                 // this without measuring on the device.
const RASTER_MIN = 1024
const MAX_ZOOM = 400 / 160       // zoomToDart's viewBox vs the full board (400)

let baked = ''                   // object URL of the current bake (NOT a data URL — see bakeBoard)
let bakedKey = ''                // geometry+size signature; a mismatch means re-bake
let baking = false
let rebakePending = false        // a bake was requested while one was in flight — redo it after

/** Signature of everything the bitmap depends on. Changes ⇒ the bake is stale.*/
function bakeKey(px: number): string {
  const g = st.G || {}
  return px + '|' + JSON.stringify(g)
}

/** Bitmap size the zoomed-in view needs, in device pixels, clamped.*/
function rasterPx(): number {
  const svg = $('board-svg') as unknown as SVGSVGElement
  const css = svg ? Math.max(1, svg.clientWidth) : 800
  const dpr = Math.min(2, window.devicePixelRatio || 1)
  const want = css * dpr * MAX_ZOOM
  return Math.min(RASTER_MAX, Math.max(RASTER_MIN, Math.ceil(want / 256) * 256))
}

/** Serialise the static groups into a standalone SVG document.*/
function staticSvgDoc(px: number): string {
  const parts: string[] = []
  for (const id of STATIC_GROUPS) {
    const g = $(id)
    if (!g) continue
    // Serialise a CLONE with inline styles dropped. showBaked() sets display:none on these groups,
    // so a RE-bake (draw() -> invalidateBake(), which happens on every real load once geometry
    // arrives) would otherwise serialise `style="display: none;"` and produce a fully transparent
    // bitmap — a blank board. Caught by probing the baked PNG's pixels rather than trusting that a
    // 249KB data URL meant it had content.
    const clone = g.cloneNode(true) as SVGElement
    clone.removeAttribute('style')
    clone.querySelectorAll('text').forEach(t => t.remove())   // paintLabels() writes them
    parts.push(new XMLSerializer().serializeToString(clone))
  }
  return '<svg xmlns="' + NS + '" viewBox="-200 -200 400 400" width="' + px + '" height="' + px + '">'
       + parts.join('') + '</svg>'
}

/** Every label of the static board, with the style the page gives it.*/
function staticLabels(): SVGTextElement[] {
  return STATIC_GROUPS.flatMap(id => Array.from($(id)?.querySelectorAll('text') || []))
}

/**
 * Write the labels onto the bitmap. An SVG used as an image is a document of its own: it sees
 * neither the page's stylesheet nor its font files, so text inside it would fall back to a system
 * font. The canvas belongs to the page and can use both.
*/
function paintLabels(g: CanvasRenderingContext2D, px: number): void {
  const k = px / 400
  g.textAlign = 'center'
  for (const t of staticLabels()) {
    const cs = getComputedStyle(t)
    g.font = cs.fontWeight + ' ' + parseFloat(cs.fontSize) * k + 'px ' + cs.fontFamily
    g.textBaseline = cs.dominantBaseline === 'middle' ? 'middle' : 'alphabetic'
    g.globalAlpha = parseFloat(cs.fillOpacity)
    g.fillStyle = cs.fill
    g.fillText(t.textContent || '', (Number(t.getAttribute('x')) + 200) * k, (Number(t.getAttribute('y')) + 200) * k)
  }
  g.globalAlpha = 1
}

/** Load the faces the labels use. A missing file must not stop the bake: it takes the fallback.*/
function labelFonts(): Promise<unknown> {
  const fonts = new Set(staticLabels().map(t => {
    const cs = getComputedStyle(t)
    return cs.fontWeight + ' 16px ' + cs.fontFamily
  }))
  return Promise.allSettled(Array.from(fonts, f => document.fonts.load(f, '0123456789DT')))
}

/**
 * Bake the static board to a bitmap, then show it. Async and idempotent.
 *
 * The vector board stays visible until the bitmap is ready — the SVG→image step measured ~400ms,
 * and blanking the board for that long is exactly the flicker complaint fastBoard() carries a
 * warning about.
*/
export function bakeBoard(done?: () => void): void {
  // NOTHING TO BAKE YET. At boot the static groups are empty until draw() fills them (it waits on
  // /board-geometry), and baking then produces a blank bitmap — a blank BOARD on the device. The
  // race showed up as a 50/50 flaky test before it showed up on a rig.
  if (!STATIC_GROUPS.some(id => { const g = $(id); return g && g.childNodes.length })) return
  const px = rasterPx()
  const key = bakeKey(px)
  if (key === bakedKey && baked) { showBaked(); if (done) done(); return }
  // A request arriving mid-bake used to be DROPPED, so the stale (or empty) result stood. draw()
  // calling invalidateBake() while the boot bake was still in flight is exactly that case.
  if (baking) { rebakePending = true; return }
  baking = true
  // OFF THE BOOT PATH. draw() calls invalidateBake(), and draw() runs inside boot() BEFORE the
  // games list is fetched — so a synchronous bake put itself between the board and the game menu.
  // Nothing here is urgent: the
  // vector board stays on screen until the bitmap is ready.
  const later: (f: () => void) => unknown = window.requestIdleCallback
    || ((f: () => void) => setTimeout(f, 0))
  later(() => { labelFonts().then(() => _bake(px, key, done)) })
}

function _bake(px: number, key: string, done?: () => void): void {
  const img = new Image()
  img.onload = () => {
    try {
      // Draw into a canvas ONCE. An <img> whose src is an SVG data URL is still a VECTOR source —
      // the browser re-rasterises it (re-shaping all 100 <text>) on every use. Going through a
      // canvas yields actual pixels, after which the cost no longer tracks board complexity.
      const c = document.createElement('canvas')
      c.width = px; c.height = px
      const g = c.getContext('2d')!
      g.imageSmoothingQuality = 'high'
      g.drawImage(img, 0, 0, px, px)
      paintLabels(g, px)
      // toBlob, NOT toDataURL. toDataURL base64-encodes the whole bitmap on the MAIN THREAD —
      // at 3072x3072 that is a 9.4-megapixel PNG encode plus a ~35% size penalty from base64, and
      // it measured as seconds of freeze on the tablet. toBlob hands the encode to the browser and
      // returns a URL that costs nothing to hand to <image>.
      c.toBlob((blob) => {
        if (!blob) { baking = false; if (done) done(); return }
        const prev = baked
        baked = URL.createObjectURL(blob)
        bakedKey = key
        if (prev) { try { URL.revokeObjectURL(prev) } catch (e) { /* ignore*/ } }
        showBaked()
        baking = false
        if (done) done()
        if (rebakePending) { rebakePending = false; bakeBoard() }
      }, 'image/png')
      return
    } catch (e) { /* leave vector visible — a failed bake must never blank the board*/ }
    baking = false
    if (done) done()
    if (rebakePending) { rebakePending = false; bakeBoard() }
  }
  img.onerror = () => {
    baking = false
    if (done) done()
    if (rebakePending) { rebakePending = false; bakeBoard() }
  }
  img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(staticSvgDoc(px))
}

function showBaked(): void {
  const im = $('board-baked') as unknown as SVGImageElement
  if (!im || !baked) return
  im.setAttributeNS('http://www.w3.org/1999/xlink', 'href', baked)
  im.setAttribute('href', baked)
  im.style.display = ''
  for (const id of STATIC_GROUPS) { const g = $(id); if (g) g.style.display = 'none' }
}

function showVector(): void {
  const im = $('board-baked')
  if (im) im.style.display = 'none'
  for (const id of STATIC_GROUPS) { const g = $(id); if (g) g.style.display = '' }
}

/**
 * Express the saved renderer. Called at startup, on the settings change, and after draw() —
 * draw() rebuilds the static groups, which makes any existing bake stale.
*/
export function applyBoardRender(): void {
  if (st.RENDER === 'raster') bakeBoard()
  else showVector()
}

/** draw() replaced the static groups: any bake is now stale.*/
export function invalidateBake(): void {
  bakedKey = ''
  if (st.RENDER === 'raster') bakeBoard()
}
