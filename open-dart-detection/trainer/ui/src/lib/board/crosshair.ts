/**
 * The crosshair correction session — MOVED VERBATIM from main.ts.
 *
 *  This file carries measured SM-T510 device behaviour. Every
 * requestAnimationFrame site, every `if(el.textContent!==s)` dirty check and the
 * exact ordering around getScreenCTM() encode a fix that was paid for with a
 * spike round. If a line looks redundant it is probably load-bearing:
 * lib/board/README-less rule — move code, do not improve it.
 *
 * Session state lives on `bd` (/owned.ts); app-shared state on `st`.
 * Everything this module needs from the app arrives through wireCrosshairHooks.
*/
import { $ } from '../dom'
import { st, clearSelection } from '../state'
import { isXhair } from '../prefs'
import { localScore, fmtScore } from '../score'
import { bd, ZOOM_HOLD_MS } from './owned'
import { boardMmAtClient, clientAtBoardMm, mmDist } from './geometry'
import { zoomToDart, zoomReset, settleZoom, wirePanCrosshairHooks } from './pan'
import { highlightSeg } from './draw'

export type CrosshairHooks = {
  renderSlots: (held: any[], plan: any) => void
  renderHeld: (held: any[]) => void
  renderReviewHint: (held: any[]) => void
  reviewAdd: (c: any) => Promise<any>
  reviewCorrect: (idx: any, c: any) => Promise<any>
  /** expectMm (optional): the edit's own anchor position (bd.XH.original) — /correct's identity
   * guard, so a stale commit 409s instead of silently landing on the wrong throw. Resolves
   * true/false with whether the server actually applied it.*/
  correctLast: (c: any, expectMm?: any) => Promise<boolean>
}

let _hk: CrosshairHooks | null = null
export function wireCrosshairHooks(hooks: CrosshairHooks): void { _hk = hooks }
/** The bound hooks; a crosshair call before main wired them is a loud Error, not a null crash.*/
function hk(): CrosshairHooks {
  if (!_hk) throw new Error('crosshair hooks not bound (main.ts wireCrosshairHooks)')
  return _hk
}

// The camera (/pan) calls back into the session mid-gesture; registering here keeps the import
// one-way (crosshair → pan). Function declarations are hoisted, so this is safe at the top.
wirePanCrosshairHooks({
  onCrosshairDragTick: () => onCrosshairDragTick(),
  updateCrosshairPendingFromAnchor: () => updateCrosshairPendingFromAnchor(),
})

export function isPendingDirty(edit){
  // edit: {dragged, original, pending, empty}
  if(!edit || !edit.dragged) return false;
  if(edit.empty) return true;
  return mmDist(edit.pending, edit.original) >= st.CORR_DIRTY_MM;
}

export function placeCrosshair(mm){
  // The reticle is the fixed HTML overlay #xh-fixed, positioned ONCE at the screen anchor when the
  // edit begins. It is the anchor made visible: `pending` is DEFINED as the board-mm under it, so
  // drawing it at the anchor and drawing it at pending are the same thing — but the anchor version
  // never moves during a drag (the board slides under it), so no per-frame reticle work exists.
  const o = $('xh-fixed'); if(!o) return;
  const a = (bd.XH && bd.XH.anchorClient) ? bd.XH.anchorClient
                                    : (mm ? clientAtBoardMm(mm.x, mm.y) : null);
  if(!a) return;
  o.style.left = a.x+'px'; o.style.top = a.y+'px'; o.style.display = '';
  if(mm){ setXhBed(fmtScore(localScore(mm.x, mm.y))); xhBedFill(mm.x, mm.y); }
}
function xhBedFill(x, y){                   // fill the bed under the reticle. highlightSeg
  bd._xhHl = true; highlightSeg(x, y);      // writes #seg-hl only when the bed changes — same budget
}                                           // as the #xh-bed label: one write per bed crossing
export function setXhBed(s){                // guarded: write only on bed change (a same-text write
  const el = $('xh-bed');                   // still costs a subtree recalc)
  if(el && el.textContent !== s){ el.textContent = s; if(bd._fm) bd._fm.beds++; }
}
export function hideCrosshair(){
  const o = $('xh-fixed'); if(o) o.style.display = 'none';
  const g = $('crosshair'); if(g) g.style.display = 'none';   // legacy in-SVG reticle stays hidden
  if(bd._xhHl){ bd._xhHl = false; const h = $('seg-hl'); if(h) h.style.display = 'none'; }   // only OUR fill
}

// Crosshair edit session. bd.XH is null when inactive.

//   idx, empty, original: {x,y}|null, pending: {x,y},
//   anchorClient: {x,y},   // FIXED screen point for the reticle
//   dragged: bool,
//   revAtStart: number,    // for race checks
//   timer: number|null,    // idle timer handle (timeout mode)

// bd.XH_GEN bumps on every cancel / new begin so a stale setTimeout (zoom settle) cannot reopen an
// old edit after a newer throw, takeout, or reselect.
// bd._xhSlotSig: last rendered slot signature; skip the rebuild when it hasn't changed.
// bd._xhRaf:     handle of the drag update queued for the next animation frame.

export function pendingMsgLine(){
  if(!bd.XH) return null;
  const bed = fmtScore(localScore(bd.XH.pending.x, bd.XH.pending.y));
  const dirty = isPendingDirty(bd.XH);
  if(st.CORR.confirm === 'button'){
    return dirty
      ? ('pending '+bed+' — press Confirm')
      : ('pending '+bed+' — drag to adjust');
  }
  return dirty
    ? ('pending '+bed+' — hold still to confirm')
    : ('pending '+bed+' — drag to adjust');
}

export function armCrosshairIdle(){
  if(!bd.XH || st.CORR.confirm !== 'timeout') return;
  if(bd.XH.timer) clearTimeout(bd.XH.timer);
  bd.XH.timer = setTimeout(()=>{ bd.XH.timer = null; onCrosshairIdle(); }, ZOOM_HOLD_MS);
}
export function clearCrosshairIdle(){
  if(bd.XH && bd.XH.timer){ clearTimeout(bd.XH.timer); bd.XH.timer = null; }
}

export function cancelCrosshairEdit(_reason){
  bd.XH_GEN++;                            // invalidate any pending begin timeouts
  cancelCrosshairRaf();                   // drop a drag update queued for the next frame
  bd._xhSlotSig = null;                   // next edit must render its slots fresh, not trust the memo
  if(!bd.XH) return;
  clearCrosshairIdle();
  bd.XH = null;
  hideCrosshair();
  updateAutoConfirmButton();
  // Pin never moved; re-render slots/msg from current view.
  const hd = (st.VIEW && st.VIEW.held) || [];
  hk().renderSlots(hd, st.PLAN);
  hk().renderReviewHint(hd);
}

// Auto (non-batch) crosshair: edit the last committed dart via /correct.
// idx is the sentinel 'auto' so commitCrosshairIfDirty skips SEL and routes to correctLast.
export function beginAutoCrosshair(mm){
  cancelCrosshairEdit('reselect');
  const gen = ++bd.XH_GEN;
  const original = {x: mm.x, y: mm.y};
  zoomToDart(original.x, original.y);
  setTimeout(()=>{
    // Guard: a newer throw / takeout / mode switch may have cancelled us mid-zoom.
    if(gen !== bd.XH_GEN) return;
    if(st.BATCH || !st.AUTO || st.CORR.style!=='crosshair') return;
    if(!st.VISIT_DARTS.length) return;
    settleZoom();      // the anchor is read from the CURRENT viewBox — finish the zoom before reading
    const anchor = clientAtBoardMm(original.x, original.y);
    bd.XH = {
      idx: 'auto',
      empty: false,
      original,
      pending: {x: original.x, y: original.y},
      anchorClient: anchor,
      dragged: false,
      revAtStart: st.REV,
      timer: null,
    };
    placeCrosshair(bd.XH.pending);
    if(st.CORR.confirm === 'timeout') armCrosshairIdle();
    updateAutoConfirmButton();
    $('msg').textContent = pendingMsgLine() || '';
  }, 260);
}

// Button confirm in auto: Save is normally hidden — surface it as Confirm while dirty.
export function updateAutoConfirmButton(){
  if(!(st.AUTO && !st.BATCH && isXhair() && st.CORR.confirm==='button'
       && bd.XH && bd.XH.idx==='auto' && isPendingDirty(bd.XH))){
    if(st.AUTO && !st.BATCH){
      $('save').classList.add('hidden');
      if($('save').textContent === 'Confirm') $('save').textContent = 'Save throw';
    }
    return;
  }
  const sv=$('save');                                        // per-frame during drag: touch the DOM
  if(sv.classList.contains('hidden')) sv.classList.remove('hidden');   // only when state changes
  if(sv.textContent !== 'Confirm') sv.textContent = 'Confirm';
}

// insert: ➕ Dart armed — place a NEW dart at this slot even when it is filled (the darts after it
// shift down). It runs as an empty-slot edit, so the commit routes to reviewAdd, not reviewCorrect.
export function beginCrosshairEdit(held, idx, insert = false){
  cancelCrosshairEdit('reselect');
  const gen = ++bd.XH_GEN;
  const empty = insert || !(held[idx]);
  let original = null;
  let pending;
  if(!empty){
    // A bounce has no confirmed_mm (never landed). Correcting it is a supported flow (server
    // clears the bounce flag on /review/correct) — start from its proposal, else board centre.
    const cm = held[idx].confirmed_mm || held[idx].proposed_mm || {x:0,y:0};
    original = {x: cm.x, y: cm.y};
    pending = {x: original.x, y: original.y};
    zoomToDart(original.x, original.y);
  } else {
    zoomReset();
    // v1: viewBox centre in board mm (bull on full board). Clean pending never POSTs.
    pending = {x: bd._vb[0] + bd._vb[2]/2, y: -(bd._vb[1] + bd._vb[3]/2)};
  }
  const captureAnchor = ()=>{
    if(empty){
      const r = bd.svg.getBoundingClientRect();
      return {x: r.left + r.width/2, y: r.top + r.height/2};
    }
    return clientAtBoardMm(original.x, original.y);
  };
  const start = ()=>{
    // Guard: reselect / rev cancel / mode switch during zoom wait
    if(gen !== bd.XH_GEN) return;
    if(st.SEL !== idx) return;
    settleZoom();      // finish the zoom before the anchor reads the viewBox off getScreenCTM()
    const anchor = captureAnchor();
    if(empty){
      pending = boardMmAtClient(anchor.x, anchor.y);
    } else {
      pending = {x: original.x, y: original.y};
    }
    bd.XH = {
      idx, empty, original, pending,
      anchorClient: anchor,
      dragged: false,
      revAtStart: st.REV,
      timer: null,
    };
    placeCrosshair(bd.XH.pending);
    if(st.CORR.confirm === 'timeout') armCrosshairIdle();
    hk().renderSlots(held, st.PLAN);
    hk().renderReviewHint(held);
  };
  // Wait for zoom animation (~250ms) so CTM matches final view, then anchor.
  // Screen-point anchor (NOT viewBox centre) — zoomToDart clamps to ±110mm.
  setTimeout(start, 260);
}

// The ONLY thing a drag can change in renderSlots() output: the button-mode "Confirm → <bed>"
// label on the selected slot. In timeout mode the slots are byte-identical every frame.
export function crosshairSlotSig(){
  if(!bd.XH || !isXhair() || st.CORR.confirm!=='button') return 'n/a';
  return isPendingDirty(bd.XH) ? (bd.XH.idx+'|'+fmtScore(localScore(bd.XH.pending.x, bd.XH.pending.y))) : 'clean';
}
export function updateCrosshairPendingFromAnchor(){
  if(!bd.XH) return;
  if(bd._drag && bd._drag.moved && bd._drag.pendAtDown){
    // Mid-drag: PURE MATH, no getScreenCTM (a layout read), no DOM at all. The board slid
    // (dx,dy) px under the fixed anchor, so pending moves by the inverse at the viewBox scale —
    // the exact same rect/vb approximation commitPan() uses, so they always agree.
    const d=bd._drag, sx=d.vb[2]/d.rect.width, sy=d.vb[3]/d.rect.height;
    bd.XH.pending = {x: Math.round((d.pendAtDown.x-(d.lastX-d.x0)*sx)*10)/10,
                     y: Math.round((d.pendAtDown.y+(d.lastY-d.y0)*sy)*10)/10};
  } else {
    bd.XH.pending = boardMmAtClient(bd.XH.anchorClient.x, bd.XH.anchorClient.y);
  }
  // no placeCrosshair here: the reticle is the fixed overlay — it does not move during a drag.
  setXhBed(fmtScore(localScore(bd.XH.pending.x, bd.XH.pending.y)));   // live readout AT the fingertip
  xhBedFill(bd.XH.pending.x, bd.XH.pending.y);
  if(bd._drag && bd._drag.moved){
    // MID-DRAG: the reticle label above is the ONLY DOM this frame may touch. A #msg/save write
    // reflows the whole page (~130ms on the SM-T510 — measured: one jank per bed crossing, worst
    // stall constant across builds while everything else got faster). The page-level status/save
    // sync happens ONCE, on release (pointerup calls this again with _drag cleared). The idle
    // timer is armed by our caller (onCrosshairDragTick).
    return;
  }
  const hd = (st.VIEW && st.VIEW.held) || [];
  // renderSlots() does innerHTML='' then rebuilds all three buttons — ~12 elements torn down and
  // recreated. Doing that per drag update cost 0.161ms/event vs 0.006ms for a tap-mode pan (27x),
  // and the getScreenCTM() read above then forced a synchronous reflow of what we'd just dirtied.
  // Measured on desktop; a tablet is ~10-20x slower, which is where it showed up as "laggy".
  // Only rebuild when the slots would actually LOOK different.
  const sig = crosshairSlotSig();
  if(sig !== bd._xhSlotSig){ bd._xhSlotSig = sig; hk().renderSlots(hd, st.PLAN); }
  hk().renderReviewHint(hd);                                 // the pending bed DOES change — one textContent
  updateAutoConfirmButton();
  // Auto has no slots owning #msg — keep pending line live while dragging.
  if(bd.XH && bd.XH.idx==='auto'){ const s=pendingMsgLine() || '', el=$('msg');
    if(el.textContent!==s) el.textContent=s; }              // per-frame: write only on change
}

// pointermove fires faster than the screen refreshes (120Hz+ on some tablets), so coalesce to at
// most ONE update per animation frame. Extra ticks between frames could never be seen anyway.
export function cancelCrosshairRaf(){ if(bd._xhRaf){ cancelAnimationFrame(bd._xhRaf); bd._xhRaf = 0; } }

export function onCrosshairDragTick(){
  if(!bd.XH) return;
  bd.XH.dragged = true;           // must latch per EVENT, not per frame — it drives the dirty rule
  if(bd._xhRaf) return;           // an update is already queued for this frame
  bd._xhRaf = requestAnimationFrame(()=>{
    bd._xhRaf = 0;
    if(!bd.XH) return;            // cancelled between the move and the frame
    updateCrosshairPendingFromAnchor();
    if(st.CORR.confirm === 'timeout') armCrosshairIdle();   // idle = you stopped moving
  });
}

export async function commitCrosshairIfDirty(){
  if(!bd.XH || !isPendingDirty(bd.XH)) return false;
  const idx = bd.XH.idx;
  const c = {x: bd.XH.pending.x, y: bd.XH.pending.y};
  const original = bd.XH.original;   // identity anchor — /correct's expect_mm guard
  const empty = bd.XH.empty;
  const revSnap = bd.XH.revAtStart;
  const autoEdit = (idx === 'auto');
  if(st.REV !== revSnap){ cancelCrosshairEdit('rev'); return false; }
  if(autoEdit){
    // Auto path: SEL is not used; guard on AUTO still being live.
    if(!st.AUTO || st.BATCH){ cancelCrosshairEdit('auto-mode'); return false; }
  } else if(st.SEL !== idx){ cancelCrosshairEdit('sel'); return false; }
  clearCrosshairIdle();
  const commitGen = bd.XH_GEN; // if a newer edit starts during await, finalize must not clobber it
  bd.XH = null;           // clear before await so poll cannot double-commit
  hideCrosshair();
  updateAutoConfirmButton();
  let ok = true;          // whether the server actually applied it — surfaced so a swallowed 409
                          // (req() returns null on one) doesn't look identical to a real save
  if(st.BATCH){
    if(empty) await hk().reviewAdd(c);
    else await hk().reviewCorrect(idx, c);
  } else if(st.AUTO || autoEdit){
    // Strict preview-on-commit: do NOT setCurrentDart before server
    ok = await hk().correctLast(c, original);
  }
  // A second select/begin during the network RTT bumps XH_GEN and may set a new XH — leave it alone.
  if(bd.XH || bd.XH_GEN !== commitGen) return ok;
  // reviewCorrect re-zooms + holdZoom-keeps selection; crosshair commit must deselect.
  if(bd._zoomOutT){ clearTimeout(bd._zoomOutT); bd._zoomOutT=null; }
  bd._zoomOutHandler = null;
  // SEL is force-nulled OUT OF BAND here (a commit, not the user re-selecting), so any surviving
  // ➕ Dart arm must die with it — otherwise the NEXT unrelated tap calls reviewAdd() with SEL
  // already null and the server appends a phantom dart instead of inserting one.
  clearSelection();
  hideCrosshair();
  if(st.BATCH){
    zoomReset();
    const hd = (st.VIEW && st.VIEW.held) || [];
    hk().renderHeld(hd); hk().renderSlots(hd, st.PLAN); hk().renderReviewHint(hd);
  }
  // Auto: correctLast already renderView + zoomToDart + pin update; leave zoom on the dart.
  return ok;
}

export async function onCrosshairIdle(){
  if(!bd.XH) return;
  if(bd._fm) bd._fm.idles++;          // idle COMMIT while the finger is still down = a real bug
  if(isPendingDirty(bd.XH)){
    await commitCrosshairIfDirty();
  } else {
    // Clean: deselect + zoom out, no POST
    const autoEdit = (bd.XH.idx === 'auto');
    // Same out-of-band deselect as commitCrosshairIfDirty above: idle-timeout can fire after the
    // user picked a slot and armed ➕ Dart but hasn't tapped yet — a surviving arm here would let
    // the next stray tap insert a phantom dart with idx=null.
    clearSelection();
    cancelCrosshairEdit('idle-clean');
    zoomReset();
    // Do not renderHeld([]) on auto — that would wipe the VISIT_DARTS pins.
    if(!autoEdit){
      const hd = (st.VIEW && st.VIEW.held) || [];
      hk().renderHeld(hd); hk().renderSlots(hd, st.PLAN); hk().renderReviewHint(hd);
    }
  }
}
