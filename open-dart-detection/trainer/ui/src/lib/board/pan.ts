/**
 * Board camera — zoom, pan, the drag jank meter, and the pointer listeners.
 * MOVED VERBATIM from main.ts; the retired glide (native-scroll) driver was later
 * deleted, so the classic viewBox drag is the only pan driver.
 *
 *  Every rule in here was bought with a failed spike round; do not
 * "simplify" any of it. Keep every requestAnimationFrame site and the exact
 * ordering around getScreenCTM(). Move code, do not improve it.
 *
 * Camera state lives on `bd` (/owned.ts). The tap dispatcher `place()` stays in
 * main (it is app logic, not camera) and arrives through wirePanHooks.
*/
import { $ } from '../dom'
import { isXhair } from '../prefs'
import { bd, ZOOM_HOLD_MS } from './owned'
import { recordDrag, recordTrace } from '../perf'

export type PanHooks = {
  /** Tap dispatcher: place / correct / re-enter the crosshair. App logic.*/
  place: (ev: any) => void
  /** Finger down on the board: a manual pan or tap. Optional.*/
  onUserBoardTouch?: () => void
}

let _hk: PanHooks | null = null
export function wirePanHooks(hooks: PanHooks): void { _hk = hooks }
function hk(): PanHooks {
  if (!_hk) throw new Error('pan hooks not bound (main.ts wirePanHooks)')
  return _hk
}

/** The two crosshair-session calls the camera makes mid-gesture. ./crosshair imports this
 *  module, so pan must not import it back (that was an import cycle): crosshair registers
 *  these at its own module evaluation, which the board barrel guarantees runs before any
 *  listener initBoardInput() attaches can fire.*/
export type PanCrosshairHooks = {
  onCrosshairDragTick: () => void
  updateCrosshairPendingFromAnchor: () => void
}
let _xh: PanCrosshairHooks | null = null
export function wirePanCrosshairHooks(hooks: PanCrosshairHooks): void { _xh = hooks }
function xh(): PanCrosshairHooks {
  if (!_xh) throw new Error('pan crosshair hooks not bound (lib/board/crosshair registers them)')
  return _xh
}

/** Last drag's meter line, shown in the gear pane on open.*/
export function lastDragMeter(): string { return bd._lastDrag }

// How long the board stays zoomed on the dart you are correcting. It used to be 1s and it deselected
// on expiry — so a tap that landed slightly off left you zoomed OUT and DESELECTED, and you had to
// re-select the dart and wait for the re-zoom before trying again. "when
// correcting sometimes it needs 3, 4 taps to get the correction right."

// Now: 2s, and EVERY interaction restarts it — a correcting tap, and a drag to pan. So the zoom
// lives as long as you are working, and only lets go once you actually stop.
// ZOOM_HOLD_MS → board/owned
export function holdZoom(fn){     // (re)arm the zoom-out; any interaction calls this to extend it
  if(bd._zoomOutT) clearTimeout(bd._zoomOutT);
  bd._zoomOutT = setTimeout(()=>{ bd._zoomOutT = null; fn(); }, ZOOM_HOLD_MS);
}
export function bumpZoom(){       // still working: push the zoom-out further away
  if(bd._zoomOutT) { const f = bd._zoomOutHandler; if(f) holdZoom(f); }
}

// --- board zoom: on a motion-detected throw, zoom into the dart so the pin is easy to
// judge + gives a big target to tap-correct; reset to the full board on a correction/pull ---
const _sameVB=(a,b)=>a.every((v,i)=>Math.abs(v-b[i])<0.5);
export function fastBoard(on){
  // Rasterize the 140 segment nodes cheaply while the view is moving — WITHOUT hiding them.
  // This used to be display:none, which blanked the beds AND the in-board numbers (they live in
  // #segs) for the whole 250ms. "every board change flickers... shows the
  // board without numbers and then redraws everything."
  bd.svg.style.shapeRendering = on ? 'optimizeSpeed' : '';
}
function _scrollBox(){ return $('board-scroll'); }
export function applyPanMode(){
  // Express the current camera on the svg: stop any zoom in flight and write the viewBox.
  // #board-scroll is inert (the svg fills it), so its offsets stay at 0. Called on pref change
  // and once at startup.
  const c=_scrollBox(); if(!c) return;
  cancelAnimationFrame(bd._vbAnim); fastBoard(false);
  c.scrollLeft=0; c.scrollTop=0;
  bd.svg.setAttribute('viewBox', bd._vb.join(' '));
}
function _applyVB(v){ bd._vb=v.slice(); bd.svg.setAttribute('viewBox', v.join(' ')); }
export function setViewBox(t, animate){
  // Already there? Do nothing. zoomReset() fires on EVERY dart, and when the board is already at
  // full view the old code still ran a 250ms animation — blanking the board for a quarter second to
  // move it precisely nowhere. That was the flicker, on every single throw.
  if(_sameVB(t,bd._vb)){ cancelAnimationFrame(bd._vbAnim); bd._vbTarget=null; fastBoard(false); return; }
  if(!animate){ cancelAnimationFrame(bd._vbAnim); bd._vbTarget=null; _applyVB(t); return; }
  const s=bd._vb.slice(), t0=performance.now();
  cancelAnimationFrame(bd._vbAnim);
  bd._vbTarget=t.slice();                          // so settleZoom() can snap us here if asked
  fastBoard(true);
  (function step(now){ let k=Math.min(1,(now-t0)/250); k=k*(2-k);   // ease-out
    _applyVB(s.map((v,i)=>v+(t[i]-v)*k));
    if(k<1){ bd._vbAnim=requestAnimationFrame(step); }
    else { _applyVB(t); fastBoard(false); bd._vbTarget=null; }
  })(performance.now());
}
// Force any in-flight zoom to its final position NOW. The crosshair anchor is a screen point read
// off getScreenCTM(), which reflects the CURRENT (mid-animation) viewBox — so anchoring while a zoom
// is still playing pins the reticle to a transient frame. That is the "first correction of a game
// lands the crosshair in the wrong place, and it vanishes when you drag" bug: the first correction
// is the busiest the main thread ever is (first detection + slot render), the 250ms rAF zoom falls
// behind the fixed 260ms anchor wait, and the anchor is captured against a half-done zoom. Settling
// first makes the anchor independent of how far behind the animation ran.
export function settleZoom(){
  if(!bd._vbTarget) return;
  cancelAnimationFrame(bd._vbAnim);
  _applyVB(bd._vbTarget);
  fastBoard(false);
  bd._vbTarget=null;
}
export function zoomToDart(x,y){          // centred on the dart (a little less zoom than before)
  const W=180, h=W/2;
  const cx=Math.max(-200+h,Math.min(200-h,x)), cy=Math.max(-200+h,Math.min(200-h,-y));
  setViewBox([cx-h,cy-h,W,W], true);
}
export function zoomReset(){ setViewBox([-200,-200,400,400], true); }

// tap = place/correct; drag = pan the (zoomed) view so an off-screen correct spot is reachable.
// PERF history (the crosshair "laggy on tablet" reports): 0.4.2 memoized the slot rebuild; 0.4.4
// coalesced everything to one update/frame + killed the reflow storm; 0.4.5 tried compositor-only
// panning (translate3d, SVG untouched) — cheap but it CLIPPED the leading edge (rejected: worse
// UX than the lag). Current shape: ONE viewBox write per frame (the zoom animation does the same
// and is smooth on the tablet), rect cached at pointerdown, `pending` is pure math (no CTM reads
// mid-drag), the reticle is a fixed HTML overlay (zero per-frame reticle work), and per-EVENT work
// is two float stores. The jank meter (badge) measures every drag so regressions are numbers.
// bd._drag, bd._panRaf
// Drag jank meter: a rAF loop measures REAL frame deltas for the duration of a drag (rAF fires
// every displayed frame regardless of input, so a stall shows as a big delta). Result lands in the
// corner badge on release: "drag 120f · 3 jank · worst 84ms". Ground truth from the device itself —
// if janks are ~0 and it still FEELS laggy, rendering is innocent and the hunt moves to input latency.
// bd._fm, bd._fmRaf
// Per-frame trace of ONE gesture, pointerdown -> pointerup. Flat number arrays on purpose: the
// recorder must allocate almost nothing per frame or it becomes the stall it is hunting.
// Per-gesture buffer caps: a long drag stops recording instead of growing the arrays.
const TRACE_MAX_MARKS = 6000;    // 3 numbers per mark → 2000 marks
const TRACE_MAX_FRAMES = 3600;   // 3 numbers per frame → 1200 frames, ~20 s at 60 fps
const LAG_MAX_MS = 2000;         // input→frame lags at or past this are dropped as outliers
export function fmMark(code:number, dur:number){
  const f=bd._fm; if(!f || !f.trace) return;
  if(f.trace.marks.length < TRACE_MAX_MARKS) f.trace.marks.push(Math.round(performance.now()-f.trace.t0), code, Math.round(dur*10)/10);
}
/** Time `fn`, mark it in the trace, return its result. Setup/teardown live OUTSIDE the old
 *  measured window, which is exactly why a drag could stall on touch-down and on release while
 *  reporting perfect steady-state numbers.*/
export function fmTimed(code:number, fn:()=>any){
  const f=bd._fm;
  if(!f || !f.trace) return fn();
  const t0=performance.now();
  try{ return fn(); } finally{ fmMark(code, performance.now()-t0); }
}
export function meterStart(){
  // starts at pointerDOWN now: `counting` gates the AGGREGATES to the moving phase (so jank% stays
  // comparable to previous releases) while the TRACE covers the whole gesture, end to end.
  bd._fm={t:performance.now(), frames:0, jank:0, worst:0, beds:0, polls:0, idles:0, lags:[],
          counting:false,
          trace:{t0:performance.now(), frames:[], marks:[], longtasks:[]}};
  const tick=(t)=>{ if(!bd._fm) return;
    const dt=t-bd._fm.t; bd._fm.t=t;
    if(bd._fm.counting){                          // aggregates: moving phase only, as before
      bd._fm.frames++;
      if(dt>34){ bd._fm.jank++; if(dt>bd._fm.worst) bd._fm.worst=dt; } }
    const tr=bd._fm.trace;                        // trace: EVERY frame, finger-down to finger-up
    if(tr && tr.frames.length < TRACE_MAX_FRAMES) tr.frames.push(Math.round(t-tr.t0), Math.round(dt*10)/10, -1);
    bd._fmRaf=requestAnimationFrame(tick); };
  bd._fmRaf=requestAnimationFrame(tick);
}
export function meterStop(){
  if(!bd._fm) return;
  cancelAnimationFrame(bd._fmRaf); bd._fmRaf=0;
  if(bd._fm.frames>5) bd._lastDrag='drag '+bd._fm.frames+'f · '
      +bd._fm.jank+' jank'+(bd._fm.jank?' · worst '+Math.round(bd._fm.worst)+'ms':'')
      +' · beds'+bd._fm.beds+' poll'+bd._fm.polls+' idle'+bd._fm.idles;   // attribution: what ran mid-drag
  // Hand the aggregate to telemetry, tagged with the driver that was active. Deliberately the
  // numbers already computed above — nothing per-frame is added to this path, whose SM-T510
  // tuning is the reason the meter exists at all.
  if(bd._fm.frames>5) recordDrag(isXhair() ? 'crosshair' : 'tap',
                                 bd._fm.frames, bd._fm.jank, Math.round(bd._fm.worst),
                                 {lags:bd._fm.lags, beds:bd._fm.beds,
                                  polls:bd._fm.polls, idles:bd._fm.idles});
  const tr=bd._fm.trace;
  if(tr && bd._fm.frames>5) recordTrace({
    mode: isXhair()?'crosshair':'tap',
    dur_ms: Math.round(performance.now()-tr.t0),
    frames: tr.frames, marks: tr.marks, longtasks: tr.longtasks});
  bd._fm=null;
}
export function applyPan(){
  // Real viewBox pan, once per frame. The 0.4.5 compositor-translate version was cheaper but
  // CLIPPED the board at the leading edge (content can't scroll into view if the viewBox never
  // moves) — worse UX than the lag. The board's own observation justifies this: the zoom
  // animation writes the viewBox every frame too, and it IS smooth on the tablet.
  if(!bd._drag || !bd._drag.moved) return;
  const d=bd._drag, sx=d.vb[2]/d.rect.width, sy=d.vb[3]/d.rect.height;
  setViewBox([d.vb[0]-(d.lastX-d.x0)*sx, d.vb[1]-(d.lastY-d.y0)*sy, d.vb[2], d.vb[3]], false);
}
export function commitPan(){  // land exactly on the final position even if a queued frame was dropped
  if(!bd._drag) return;
  if(bd._panRaf){ cancelAnimationFrame(bd._panRaf); bd._panRaf=0; }
  applyPan();
}

/** Capture the #board-svg element. initBoardInput() calls it, so the board's listeners can never
 *  attach to a null svg; call it directly only if something needs bd.svg earlier.*/
export function initBoardSvg(): void {
  bd.svg = $('board-svg') as unknown as SVGSVGElement
}

/**
 * Attach the board's pointer + scroll listeners.
 *
 * Called from main at exactly the point in script order where these
 * addEventListener calls used to sit inline. It CANNOT run at module scope: ESM
 * evaluates every import before main's body runs. It captures bd.svg itself
 * (initBoardSvg) and throws if #board-svg is missing, instead of attaching to null.
*/
export function initBoardInput(): void {
  initBoardSvg();
  if(!bd.svg) throw new Error('initBoardInput: #board-svg is not in the document');
  // Kill the OS long-press menu ("Save image" / share) on the board — it fires on a still
  // finger over the raster <image> and is useless mid-game.
  const killCtx = (ev: Event) => { ev.preventDefault(); };
  bd.svg.addEventListener('contextmenu', killCtx);
  const sc = _scrollBox();
  if (sc) {
    sc.addEventListener('contextmenu', killCtx);
    sc.addEventListener('dragstart', killCtx);
  }

  bd.svg.addEventListener('pointerdown',ev=>{
    ev.preventDefault();
    if(_hk && _hk.onUserBoardTouch) _hk.onUserBoardTouch();
    bd._drag={x0:ev.clientX,y0:ev.clientY,lastX:ev.clientX,lastY:ev.clientY,
           vb:bd._vb.slice(),rect:bd.svg.getBoundingClientRect(),   // cached ONCE: CSS box can't change mid-drag
           pendAtDown:(bd.XH ? {x:bd.XH.pending.x, y:bd.XH.pending.y} : null),
           moved:false};
    meterStart();                     // from finger-DOWN: setup cost is part of how a drag feels
    try{ bd.svg.setPointerCapture(ev.pointerId); }catch(e){ /* pointer already gone: the drag still works uncaptured*/ } });
  bd.svg.addEventListener('pointermove',ev=>{
    if(!bd._drag)return;
    bd._drag.lastX=ev.clientX; bd._drag.lastY=ev.clientY;     // per-EVENT work: two float stores
    bd._drag.pendTs=ev.timeStamp;                             // ...and one more, for touch-to-paint
    if(!bd._drag.moved){ if(Math.hypot(ev.clientX-bd._drag.x0,ev.clientY-bd._drag.y0)<8)return;
                      bd._drag.moved=true;
                      fmTimed(7, ()=>fastBoard(true));   // cheap raster while moving — the same mode
                                        // the (smooth) zoom animation renders in. TIMED: this used to
                                        // run before the meter existed, so its cost was invisible.
                      if(bd._fm) bd._fm.counting=true; }
    // TOUCH-TO-PAINT: the rAF timestamp shares performance.now()'s origin with ev.timeStamp, so the
    // delta is how far the painted board trails the finger. Frame cadence cannot see this, and it is
    // the number that distinguishes "smooth" from "smooth but lagging" — measured, not inferred.
    if(!bd._panRaf) bd._panRaf=requestAnimationFrame((t)=>{ bd._panRaf=0;
      if(bd._fm && bd._drag && bd._drag.pendTs){
        const lg=t-bd._drag.pendTs; bd._drag.pendTs=0;
        if(lg>=0 && lg<LAG_MAX_MS){ bd._fm.lags.push(lg);
          const tr=bd._fm.trace;                        // stamp it onto the frame it belongs to
          if(tr && tr.frames.length>=3) tr.frames[tr.frames.length-1]=Math.round(lg*10)/10; } }
      fmTimed(1, applyPan);
      if(!(isXhair() && bd.XH)) bumpZoom(); });  // tap-mode: hold zoom while panning
    if(isXhair() && bd.XH) xh().onCrosshairDragTick();  // latches dragged per EVENT; its rAF
    });                                                        // does pure-math pending, no DOM reads
  bd.svg.addEventListener('pointerup',ev=>{
    if(!bd._drag)return; const d=bd._drag;
    // TEARDOWN IS PART OF THE GESTURE. These three ran after meterStop(), so a drag that stalls on
    // release reported clean. Trace them, THEN stop — one more frame, so the stall they cause lands
    // in the trace rather than after it.
    fmTimed(8, commitPan); bd._drag=null;
    if(d.moved){ fmTimed(9, ()=>fastBoard(false));      // back to full quality once still
      if(bd.XH) fmTimed(10, xh().updateCrosshairPendingFromAnchor); }  // deferred page sync: msg/save/slots
    else hk().place(ev);
    requestAnimationFrame(()=>meterStop()); });
  bd.svg.addEventListener('pointercancel',()=>{
    const moved=bd._drag&&bd._drag.moved;
    commitPan(); bd._drag=null; meterStop(); if(moved) fastBoard(false); });
}
