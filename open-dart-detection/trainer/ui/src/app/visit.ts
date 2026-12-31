/**
 * The VISIT — the three darts on the board right now, and every piece of chrome
 * that describes them: the slot row, the pins/labels on the board, the visit
 * total, the status line, and the select-a-dart gesture that ties them together.
 *
 * This is the layer between the board (which owns pixels and the drag) and the
 * throw actions (which own the network). It reads app state and the board handle;
 * it never calls renderView and never fetches, so it needs no hooks — imports
 * alone are enough. lib/state's clearSelection() is the one writer of the SEL / ➕ Dart-arm pair.
*/

import { $, esc } from '../lib/dom'
import { st, clearSelection } from '../lib/state'
import { themeColor } from '../lib/theme'
import { fmtScore, segmentPoints, localScore } from '../lib/score'
import {
  bd, NS, placeMarker,
  cancelCrosshairEdit, isPendingDirty, pendingMsgLine,
  beginCrosshairEdit, commitCrosshairIfDirty,
  zoomToDart, zoomReset,
} from '../lib/board'
import { isXhair } from '../lib/prefs'
import { reviewHint, visitText } from '@ocd/matchview'
import { countedLead, visitIsLocal } from '../lib/visit_slots'
import {
  createOppArrivals, createOppZoom, isDramaticOpponentDart, oppSeatColor,
} from '../lib/online/opp_pin_fx'
import { successfulDoubleHit, DOUBLE_HIT_SLOT_CLS } from '../lib/double_hit'
import { reassertOnlineTurn } from './online_turn'
import { closedVisitMsg, pullMsg } from '../lib/turn_view'
import { catchUpMsg } from '../lib/labels'
import { icon, type IconName } from '../lib/icons'
import { choiceOpen, missedOffered } from '../lib/bounce_choice'
import { shortVisit, shortVisitAsk } from '../lib/short_visit'

// Opponent pin FX: one tracker for the standing visit, one brief zoom hold.
const oppArrivals = createOppArrivals({ now: () => performance.now() })
const oppZoom = createOppZoom({
  zoomToDart, zoomReset,
  setTimeout: (fn, ms) => setTimeout(fn, ms),
  clearTimeout: (id) => { clearTimeout(id as ReturnType<typeof setTimeout>) },
})

export function oppZoomHolding(): boolean { return oppZoom.holding() }
export function cancelOppZoom(): void { oppZoom.cancel() }

function oppVisitKey(v: typeof st.VIEW): string {
  const o = v && v.online
  const ov = o && o.open_visit
  const state = v && v.state
  const leg = (v && v.chalk && v.chalk.leg != null) ? v.chalk.leg
    : (state && state.leg != null) ? state.leg : ''
  return `${(o && o.match_id) || ''}:${ov && ov.seat != null ? ov.seat : ''}:${leg}`
}

function boardCoverVisible(): boolean {
  if (typeof document === 'undefined') return false
  const crops = document.getElementById('dart-crops')
  if (crops && !crops.classList.contains('hidden')) return true
  const cam = document.getElementById('opp-cam')
  return !!(cam && !cam.classList.contains('hidden') && !cam.classList.contains('opp-warm'))
}

function oppPinFill(): string {
  const v = st.VIEW
  const o = v && v.online
  const seat = o && o.open_visit ? o.open_visit.seat : null
  return oppSeatColor(o && o.player_colors, seat, themeColor('board-dart'))
}

let lastOppArrival: { index: number, x: number, y: number } | null = null
let oppVisitSeen = ''

/** After the visit is painted: zoom to a dramatic opponent dart that just landed. */
export function syncOppPinFx(held: Array<{ ring?: string | null, confirmed_mm?: { x: number, y: number } | null }>): void {
  const v = st.VIEW
  if (visitIsLocal(v)) {
    oppZoom.reset()
    lastOppArrival = null
    return
  }
  if (!held || !held.length) { oppZoom.reset(); lastOppArrival = null; return }
  if (boardCoverVisible() && oppZoom.holding()) oppZoom.reset()
  const arrived = lastOppArrival
  lastOppArrival = null
  if (!arrived) return
  oppZoom.onArrival(arrived, isDramaticOpponentDart(held[arrived.index], st.G), {
    localVisit: false,
    crosshair: !!bd.XH,
    coverVisible: boardCoverVisible(),
  })
}

// placeMarker → lib/board
// this visit's darts: the current (just-thrown) is the red #marker, earlier ones are transparent blue pins
// VISIT_DARTS → st.VISIT_DARTS
export function renderPreviousDarts(){
  const g=$('prev-darts'); g.innerHTML='';
  for(let i=0;i<st.VISIT_DARTS.length-1;i++){ const d=st.VISIT_DARTS[i];
    const c=document.createElementNS(NS,'circle');
    c.setAttribute('cx',String(d.x)); c.setAttribute('cy',String(-d.y)); c.setAttribute('r','1.6');
    c.setAttribute('fill',themeColor('board-dart')); c.setAttribute('opacity','0.45');
    c.setAttribute('stroke','#000'); c.setAttribute('stroke-width','0.5');
    g.appendChild(c); }
}
export function pushDart(x,y){ st.VISIT_DARTS.push({x,y}); renderPreviousDarts(); placeMarker(x,y); }          // a new dart
export function setCurrentDart(x,y){                                                                // correct the current
  if(!st.VISIT_DARTS.length) st.VISIT_DARTS.push({x,y}); else st.VISIT_DARTS[st.VISIT_DARTS.length-1]={x,y};
  renderPreviousDarts(); placeMarker(x,y);
}
export function clearDarts(){
  if(bd.XH) cancelCrosshairEdit('clear');
  oppArrivals.reset(); oppZoom.reset();
  st.VISIT_DARTS=[]; $('prev-darts').innerHTML=''; $('marker').style.display='none';
  setVisitTotal(''); st.BUST_IDX=null; st.UNOPENED=0; clearSelection(); st.HELD_N=0; st.SAID_UNTIL=0;  st.HOLD_MSG='';   // any reset (new game, pull, new visit) ends a held line
  renderSlots([], st.PLAN); syncBounce([]); }               // slots back to the suggested route
export function setVisitTotal(txt){
  // Number only (v15): −30 / +30 / 💥. Red is BUST and nothing else.
  const e=$('dart-score'), bust=/💥|BUST/.test(txt);
  e.classList.toggle('hidden', !txt);
  e.classList.toggle('obj-bust', bust);
  e.textContent=txt;
}
export function visitPoints(held){
  // The visit total as a NUMBER — the match501 card shows it in brackets on the thrower's
  // card (the 2-player layout has no "N this visit" fourth field).
  if(!held || !held.length || st.BUST_IDX!==null) return 0;
  return held.slice(st.UNOPENED).reduce((a,h)=>a+segmentPoints(h.score),0);
}
export function visitLine(held){
  // The per-dart scores now live in the slots (renderSlots) — finger-sized and always visible. This
  // line carries only what a slot cannot: the VISIT TOTAL, the one number you actually announce.
  if(!held.length) return '';
  if(st.BUST_IDX!==null) return '💥 BUST';
  // target games (ATC, doubles routes...) score by hit/miss, and group_builder by grouping in mm —
  // a points sum means nothing in either, so don't print one.
  const target = st.HELD_HITS.some(h=>h===true||h===false);
  if(target || st.MODE==='group_builder') return '';
  // The points as a plain number, as on every score card (// no minus in front of the small visit number). No words.
  // Nothing while every dart came before the opening double.
  return held.length > st.UNOPENED ? visitText(visitPoints(held)) : '';
}
export function selectDart(held,i){
  // Selecting a dart is the ONE gesture: pick the slot, then act on it (tap the board to place or
  // move it, or press Bounce-out). Works on an EMPTY slot too — that is how you add a dart the
  // cameras never saw, which is why there is no "＋ add dart" button any more.
  if(!st.BATCH) return;      // no review: a field only shows its dart, nothing can be picked
  if(bd._zoomOutT){ clearTimeout(bd._zoomOutT); bd._zoomOutT=null; }
  if(!visitIsLocal(st.VIEW)) cancelOppZoom();
  // Leading COUNTED darts (the hub kept them across a board restart) are
  // display-only; everything after them is the local visit, addressed by LOCAL index.
  const full = held, lead = countedLead(held);
  if(i < lead){
    const h = held[i];
    if(h && h.confirmed_mm) zoomToDart(h.confirmed_mm.x, h.confirmed_mm.y);
    return;
  }
  if(lead){ held = held.slice(lead); i -= lead; }
  // Computer / opponent standing darts are display-only — correcting them would POST
  // /review/* against an empty local hold buffer.
  if(!visitIsLocal(st.VIEW)){
    const h = held[i];
    if(h && h.confirmed_mm) zoomToDart(h.confirmed_mm.x, h.confirmed_mm.y);
    return;
  }

  // Button mode + dirty: pressing the selected slot COMMITS (label is Confirm).
  if(isXhair() && bd.XH && st.SEL===i && isPendingDirty(bd.XH) && st.CORR.confirm==='button'){
    commitCrosshairIfDirty();
    return;
  }

  const was = st.SEL;
  if(bd.XH){
    if(isPendingDirty(bd.XH) && i!==was){
      // Switching slots with a MOVED crosshair COMMITS the pending correction and then selects
      // the tapped slot. Dismissing the pending correction forced re-doing the whole
      // drag. Order matters: commit's sync guards need SEL untouched, so call it BEFORE the
      // reassignment below; its XH_GEN guard then leaves the new slot's edit alone when the
      // network round-trip finishes.
      commitCrosshairIfDirty();
    } else {
      cancelCrosshairEdit('reselect');   // untouched crosshair: nothing to save
    }
  }

  st.SEL = (i===was) ? null : i;
  // Picking a slot is PART of the add flow, not a cancellation of it. Clearing the arm here meant
  // the natural order — ➕ Dart, then pick the slot it belongs in, then tap — silently disarmed and
  // the tap fell through to "correct", OVERWRITING the dart already in that slot instead of pushing
  // it down (adding a dart in the middle overwrote the dart
  // already there). The documented order (slot first, THEN ➕ Dart) is the reverse of what anyone
  // would try. So the arm now SURVIVES a slot change; only deselecting drops it.
  if(st.SEL==null) clearSelection();
  renderHeld(full); renderSlots(full, st.PLAN); renderReviewHint(full);
  syncBounce(held);
  if(st.ADD_ARMED && st.SEL!=null){          // keep the armed prompt pointed at the CURRENT slot
    $('msg').textContent='tap the board where dart '+(st.SEL+1)+' landed'
                       + (st.SEL < st.HELD_N ? ' — the darts after it shift down' : '');
  }

  if(st.SEL==null){
    zoomReset();
    return;
  }
  if(isXhair()){
    beginCrosshairEdit(held, st.SEL, st.ADD_ARMED);   // armed ➕ Dart: aim the NEW dart
  } else {
    const h = held[st.SEL];
    if(h && h.confirmed_mm) zoomToDart(h.confirmed_mm.x, h.confirmed_mm.y); else zoomReset();
  }
}
export function syncBounce(_held){
  // Bounce-out needs to know WHICH dart bounced, but it stays FULLY LIT either way — a greyed-out
  // button reads as "not here" (it was invisible on the tablet). Press it with nothing picked and it
  // tells you to pick; it never just sits there dead.
  const armed=(st.SEL!=null);
  // Do not rewrite className — layout spans live in the markup (half-row 3-col grid).
  // Only the armed ring and the label change.
  const b=$('bounce');
  b.classList.toggle('ring-2', armed);
  b.classList.toggle('ring-danger-text', armed);
  keyLabel(b, 'bounce', 'text-danger-text', armed ? st.SEL+1 : null, 'Bounce');
  const ph=$('phantom');
  ph.classList.toggle('ring-2', armed);
  ph.classList.toggle('ring-accent-text', armed);
  keyLabel(ph, 'ghost', 'text-warn-text', armed ? st.SEL+1 : null, 'Phantom');
  const ms=$('missing');
  ms.classList.toggle('ring-2', armed);
  ms.classList.toggle('ring-info-text', armed);
  keyLabel(ms, 'plus', 'text-info-text', armed ? st.SEL+1 : null, 'Dart');
  syncBounceChoice();
  syncShortAsk();
}
/** A correction key's face: its tinted icon, then the armed dart's number or its word (in a <span>,
 *  which a narrow row hides). Rewritten only when it changes — this runs on every render.*/
function keyLabel(el: HTMLElement, name: IconName, tint: string, armedDart: number | null, word: string){
  const html = icon(name, tint) + (armedDart != null ? ' ' + armedDart : '<span> ' + word + '</span>');
  if(el.dataset.keyLabel === html) return;
  el.dataset.keyLabel = html;
  el.innerHTML = html;
}
/** ✓ Confirm with darts missing asks "Pass the turn?" in its own row, for as long as those are the
 *  visit's darts: the next dart, a pull or a dispute answers it.*/
export function shortAskOpen(): boolean {
  return st.SHORT_ASK > 0 && !st.DISPUTED && st.SHORT_ASK === shortVisit(st.VIEW)
}
export function syncShortAsk(): void {
  const open = shortAskOpen()
  if(open) $('short-pass').textContent = shortVisitAsk(st.SHORT_ASK, st.VIEW).yes
  else st.SHORT_ASK = 0
  for(const id of ['short-keep', 'short-pass']) $(id).classList.toggle('hidden', !open)
}
/** 💥's Hit / Missed choice takes the row's place while it is open and gives it
 *  back when it closes. Only a CHANGE touches `hidden`: outside batch review the row stays hidden.*/
const CHOICE_KEYS = ['bounce-hit', 'bounce-missed', 'bounce-cancel']
const ROW_KEYS = ['bounce', 'phantom', 'missing']
export function syncBounceChoice(): void {
  const open = choiceOpen(st.BOUNCE_CHOICE, {
    sel: st.SEL, heldN: st.HELD_N, missedOk: missedOffered(st.VIEW, st.MISSED_REFUSED) })
  if(!open) st.BOUNCE_CHOICE = null
  const shown = !$('bounce-hit').classList.contains('hidden')
  if(open === shown) return
  for(const id of CHOICE_KEYS) $(id).classList.toggle('hidden', !open)
  for(const id of ROW_KEYS) $(id).classList.toggle('hidden', open)
}
// LOWCONF → st.LOWCONF
// What renderSlots last drew in each slot row (see the keep below).
const _slotSig = new WeakMap<HTMLElement, string>();

/** Did this slot's dart hit the double that was the target? */
function doubleHitCtx(held: Array<{ score?: string }>, slotIdx: number, localIdx: number) {
  const v = st.VIEW;
  const s = v && v.state;
  const preview = v && st.BATCH && v.preview_state ? v.preview_state : s;
  const remaining = preview && typeof preview.score === 'number' ? preview.score
    : (s && typeof s.score === 'number' ? s.score : null);
  const scores = (held || []).map((d) => (d && d.score) || '');
  return {
    mode: st.MODE,
    targetRing: v ? v.target_ring : null,
    target: (st.BATCH && v && v.preview_target !== undefined) ? v.preview_target : (v ? v.target : null),
    plan: st.PLAN,
    planKind: st.PLAN_KIND,
    hit: localIdx >= 0 ? st.HELD_HITS[localIdx] : null,
    remainingAfter: remaining,
    visitScores: scores,
    dartIndex: slotIdx,
    busted: st.BUST_IDX !== null,
    checkedOut: !!(v && (v.preview_success || remaining === 0)),
  };
}

export function renderSlots(held, plan, planKind = st.PLAN_KIND){
  // The visit, always three slots. A slot is either:
  //   thrown  — the real dart, tap to correct it
  //   planned — SHADED: what you should throw (the checkout route, the next target). Not a score;
  //             it disappears the moment a real dart lands in that slot. Setup/leave routes (when
  //             this visit cannot finish: bogey >3 darts or after a miss) paint in warn yellow with
  //             a "setup" corner tag so they never read as a checkout.
  //   empty   — nothing to suggest. Tap it to place a dart the cameras missed.
  const g=$('darts'); if(!g) return;
  plan = plan||[];
  const built: {cls: string, html: string}[] = [];
  const isSetup = planKind === 'setup';
  const lead=countedLead(held);                 // counted hub darts first; SEL/BUST are local
  for(let i=0;i<3;i++){
    const h=held[i], li=i-lead, on=(li===st.SEL && i>=lead), counted=(i<lead);
    const suggest = h ? null : (plan[i-held.length] || null);      // plan covers the darts still to throw
    const bust=(st.BUST_IDX===li && !counted), dead=(st.BUST_IDX!==null && li>st.BUST_IDX && !counted);
    let cls='relative rounded-theme py-0 leading-none text-center border-2 select-none flex flex-col justify-center ';
    // the theme's brightest ink, not white: the light theme's surfaces are near-white
    if(on)         cls+='border-danger-text bg-line text-ink-bright';   // selection outranks everything
    else if(bust)  cls+='border-danger-text bg-danger-soft text-ink-bright';
    else if(dead)  cls+='border-surface-3 bg-surface-2 text-ink-faint';
    else if(h && visitIsLocal(st.VIEW) && successfulDoubleHit(h, doubleHitCtx(held, i, li)))
                   cls+=DOUBLE_HIT_SLOT_CLS;
    else if(h)     cls+='border-line bg-surface-2 text-ink-bright';
    // The "suggested" caption was dropped (it truncated) and the planned number was given
    // the same weight as a thrown dart, trusting yellow + dashed to say "plan". A dashed S5
    // then read as a dart already thrown. So a plan is now NOT filled and NOT full-strength
    // (slot-sug in custom.css: hollow, dimmed, italic, an "aim" corner tag drawn by CSS) —
    // still no caption in the text, still the same fitted size (legibility is kept, only the ink drops).
    // Setup/leave routes use warn yellow + "setup" tag (slot-setup) so a non-finishing visit is
    // unmistakable from a real checkout.
    else if(suggest) cls+=isSetup
      ? 'slot-sug slot-setup border-dashed border-warn-text text-warn-text font-semibold'
      : 'slot-sug border-dashed border-accent-text text-accent-text font-semibold';
    else           cls+='border-dashed border-surface-3 text-ink-faint';
    // the ✓/✗ leaves the value LINE and becomes a corner badge. It cost 4px of
    // font size — "BOUNCE ✗" used to be the widest string; bounce is now BO (v16) and
    // Confirm is the wide case. ✗ is a corner badge so it never caps the value.
    const hitMark = st.HELD_HITS[li]===true?'✓' : st.HELD_HITS[li]===false?'✗' : '';   // target games (local index)
    // shadow confidence gate (display-only): a proposal the model itself barely believes gets a
    // visible mark so the player double-checks it BEFORE it commits — the conf-0.13 dart that scored
    // S7 would have worn one. Threshold provisional; central now records conf.
    const lowconf = h && h.source==='model' && !h.bounce && typeof h.confidence==='number' && h.confidence<st.LOWCONF;
    let main = h ? fmtScore(h) : (suggest ? fmtScore(suggest) : '–');  // hit marker is a corner badge now
    // An empty slot the game says cannot finish (43 with one dart) — the GAME's word,
    // not a bust; the dart may still be thrown.
    if(!h && !suggest && !bust && !dead && st.EMPTY_NOTE) main = st.EMPTY_NOTE.toUpperCase();
    // no "suggested" caption — yellow + dashed border already say that.
    // Keep notes only for states the border does not carry (bust / dead / low-conf).
    let note = bust?'💥 BUST' : dead?'dead' : lowconf?'⚠' : (counted && !h.saved)?'counted' : '';
    let noteCls = bust?'text-danger-text': lowconf?'text-warn-text font-bold' :'text-accent-text/70';
    // Dirty crosshair + button confirm: selected slot becomes Confirm → pending bed.
    if(isXhair() && st.CORR.confirm==='button' && on && bd.XH && bd.XH.idx===li && isPendingDirty(bd.XH)){
      main = 'Confirm';
      note = '→ '+fmtScore(localScore(bd.XH.pending.x, bd.XH.pending.y));
      noteCls = 'text-ok-text';
    }
    // the NUMBER is the slot. Suggested targets use the same weight as a
    // recorded dart — the dashed yellow border is what distinguishes a plan from a hit.
    // Font size is fitted to THIS value (a "5" can be huge; "Confirm" still cannot overflow).
    // The "dart 1/2/3" label is gone: position already says which dart it is.
    // A label of two words ("NO OUT") stands on two lines and is fitted as one block (one line was wider than the slot on the portrait tablet).
    built.push({cls, html: '<div class="slot-val font-extrabold leading-none">'+String(main).split(' ').map(esc).join('<br>')+'</div>'
      +(note ? '<div class="slot-note text-[9px] '+noteCls+' leading-none">'+esc(note)+'</div>' : '')
      +(hitMark ? '<span class="slot-hit '
          +(hitMark==='✓'?'text-ok-text':'text-danger-text')+'">'+hitMark+'</span>' : '')});
  }
  // The same three slots as on screen: keep them. Rebuilding them made the browser lay the page out
  // again at the next size read — on the SM-T510 that forced layout WAS renderView's cost (device
  // profile: 1.1 s of 1.9 s in the first read after the rebuild). Only the taps are new
  // (they close over this render's `held`).
  // Held in memory, never in the DOM: as an attribute, its separators (U+0001/U+0002) are
  // characters XML forbids, and the feedback / Share capture serialises the page as XML — every
  // picture came out empty (test_summary).
  const sig = built.map(x => x.cls + '\u0001' + x.html).join('\u0002');
  const kept = _slotSig.get(g) === sig && g.children.length === built.length;
  if(!kept){
    g.innerHTML='';
    for(const x of built){
      const b=document.createElement('button');
      b.className=x.cls;
      b.innerHTML=x.html;
      g.appendChild(b);
    }
    _slotSig.set(g, sig);
  }
  [...g.children].forEach((b, i) => {
    (b as HTMLElement).onclick=()=>selectDart(held,i);   // empty slots included — that IS "add dart"
  });
  if(kept) return;
  _watchSize(g);
  sizeSlotText(g);
  requestAnimationFrame(() => sizeSlotText(g));         // flex rows settle one frame later
}

// Fitted per displayed string so a single-digit ATW target can fill the slot, while
// "Confirm" still cannot overflow. Height is a second cap so a taller
// visit row actually produces a bigger number.
const SLOT_FS_MAX = 72;
const SLOT_FS_MIN = 14;
const SLOT_FIT_AT = 20;              // trial size for the Range measure

/** The size a value fits at, from its box measured at the trial size SLOT_FIT_AT.*/
function _fitFs(box: {width: number, height: number}, innerW: number, availH: number): number {
  const tw = box.width;
  const th = box.height || SLOT_FIT_AT;
  return Math.max(SLOT_FS_MIN, Math.min(
    SLOT_FS_MAX,
    tw > 0 ? SLOT_FIT_AT * (innerW / tw) : SLOT_FS_MAX,
    th > 0 ? SLOT_FIT_AT * (availH / th) : SLOT_FS_MAX,
  ));
}

function _textBox(el: HTMLElement): DOMRect {
  const r = document.createRange();
  r.selectNodeContents(el);
  return r.getBoundingClientRect();
}

// The slot row's size, without reading it: a ResizeObserver counts each real change (and fits the
// row again). Reading clientWidth instead forced a layout on every check — after a slot rebuild
// that one read cost the tablet more than the whole fit (device profile).
const _sizeEpoch = new WeakMap<HTMLElement, number>();
const _watched = new WeakSet<HTMLElement>();
function _watchSize(g: HTMLElement): void {
  if (_watched.has(g) || typeof ResizeObserver === 'undefined') return;
  _watched.add(g);
  new ResizeObserver(() => { _sizeEpoch.set(g, (_sizeEpoch.get(g) || 0) + 1); sizeSlotText(g); }).observe(g);
}

/** What a fit depends on: every slot's classes, value markup and note, the row's size (the
 *  observer's count; read from the boxes where there is no ResizeObserver) and whether the fonts
 *  have loaded. The same key gives the same size, so it is put back without measuring.*/
function _fitKey(g: HTMLElement, slots: HTMLElement[]): string {
  const size = _watched.has(g) ? 'e' + (_sizeEpoch.get(g) || 0) : slots.map(s => s.clientWidth + 'x' + s.clientHeight).join(',');
  return document.fonts?.status + '|' + size + '|' + slots.map(slot => {
    const val = slot.querySelector('.slot-val');
    const note = slot.querySelector('.slot-note');
    return slot.className + ':' + (val ? val.innerHTML : '') + ':' + (note ? note.textContent : '');
  }).join('|');
}

// The last fit of each slot row: its key and the size it came to. renderView repaints the slots
// several times a dart (and once more a frame later), almost always with the same values in the
// same boxes; measuring them again each time was 89 % of renderView on the SM-T510 (~80 ms a
// repaint, every repaint a long task — perf run). Same key: the size is put back, no
// measuring.
const _lastFit = new WeakMap<HTMLElement, {key: string, size: string}>();

/** One size for every slot — the largest that still fits the widest value (v15).*/
export function sizeSlotText(g): void {
  const slots = [...g.querySelectorAll(':scope > button')] as HTMLElement[];
  const key = _fitKey(g, slots);
  const last = _lastFit.get(g);
  if (last && last.key === key) {
    for (const slot of slots) {
      const val = slot.querySelector('.slot-val') as HTMLElement | null;
      if (val && val.textContent && val.style.fontSize !== last.size) val.style.fontSize = last.size;
    }
    return;
  }
  // Reads first, then writes, then reads: each read after a write lays the page out again, so
  // the rooms are measured for every slot at once, then every value is set to the trial size,
  // then every box is read (two layouts, not two per slot).
  const fitted: {val: HTMLElement, slot: HTMLElement, room: {w: number, h: number}}[] = [];
  for (const slot of slots) {
    const val = slot.querySelector('.slot-val') as HTMLElement | null;
    if (!val || !val.textContent) continue;
    const room = _slotRoom(slot);
    if (!room) continue;
    fitted.push({val, slot, room});
  }
  for (const {val} of fitted) val.style.fontSize = SLOT_FIT_AT + 'px';
  let shared = SLOT_FS_MAX;
  for (const {val, room} of fitted) shared = Math.min(shared, _fitFs(_textBox(val), room.w, room.h));
  const apply = () => { const used = shared.toFixed(1) + 'px'; for (const {val} of fitted) val.style.fontSize = used; };
  apply();
  // The trial measure scales linearly from SLOT_FIT_AT, but the real box does not quite: CI's
  // Chromium drew the two-line "NO / OUT" 6 % taller than the scaled guess and it overflowed the
  // slot (0.11.36). So measure the value's real box at the size used — against the slot's room
  // measured again, as the row may have moved with the font — and step down until every value
  // fits in width AND height, under whatever font the device has.
  for (let pass = 0; pass < 6 && shared > SLOT_FS_MIN; pass++) {
    let worst = 0;
    for (const {val, slot} of fitted) {
      const room = _slotRoom(slot);
      if (!room) continue;
      const r = document.createRange();
      r.selectNodeContents(val);
      const box = r.getBoundingClientRect();
      worst = Math.max(worst, box.width / room.w, box.height / room.h);
    }
    if (worst <= 1) break;
    shared = Math.max(SLOT_FS_MIN, shared / worst * 0.97);
    apply();
  }
  _lastFit.set(g, {key, size: shared.toFixed(1) + 'px'});
  // The score box is sized by the stylesheet now (container units on #objective): it is the
  // panel's hero, not a fourth slot, so it no longer borrows the slots' font.
}

/** The room a slot's value has: inside padding and border, less its note line.*/
function _slotRoom(slot: HTMLElement): {w: number, h: number} | null {
  const cs = getComputedStyle(slot);
  const w = slot.clientWidth
    - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight)
    - parseFloat(cs.borderLeftWidth) - parseFloat(cs.borderRightWidth);
  const innerH = slot.clientHeight
    - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom)
    - parseFloat(cs.borderTopWidth) - parseFloat(cs.borderBottomWidth);
  if (!(w > 0) || !(innerH > 0)) return null;
  const note = slot.querySelector('.slot-note') as HTMLElement | null;
  const noteH = note ? note.getBoundingClientRect().height + 2 : 0;
  return {w, h: Math.max(SLOT_FS_MIN, innerH - noteH)};
}

// Rotation must re-derive the size IMMEDIATELY: since the side panel became "whatever the
// board leaves", a landscape slot is WIDER than a portrait one, so the stale
// size overflows for the second until the next poll repaint. Before that change landscape
// was the narrow case and the stale size merely looked small.
window.addEventListener('resize', () => { const g = $('darts'); if (g) sizeSlotText(g); });
if (typeof document !== 'undefined' && document.fonts) {
  document.fonts.addEventListener('loadingdone', () => { const g = $('darts'); if (g) sizeSlotText(g); });
}
export function renderHeld(held){
  const g=$('prev-darts'); g.innerHTML=''; $('marker').style.display='none';
  const lead=countedLead(held);                 // labels count the whole visit, SEL is local
  const local=visitIsLocal(st.VIEW);
  const oppFill=local ? null : oppPinFill();
  if(local){ oppArrivals.reset(); lastOppArrival=null; oppVisitSeen=''; }
  else if(!held.length){
    oppArrivals.reset(); lastOppArrival=null; oppVisitSeen=''; oppZoom.reset();
  } else {
    const key=oppVisitKey(st.VIEW);
    if(key!==oppVisitSeen){ oppVisitSeen=key; oppZoom.reset(); }
    const arrived=oppArrivals.note(key, held);
    if(arrived) lastOppArrival=arrived;
  }
  held.forEach((h,i)=>{
    if(!h.confirmed_mm) return;   // bounce: no position — slot chip still shows BO via fmtScore
    const x=h.confirmed_mm.x, y=h.confirmed_mm.y, on=(i>=lead && i-lead===st.SEL);
    const c=document.createElementNS(NS,'circle');
    c.setAttribute('cx',String(x)); c.setAttribute('cy',String(-y)); c.setAttribute('r',on?'2.2':'1.6');
    c.setAttribute('fill',on?themeColor('board-dart-hot'):(oppFill || themeColor('board-dart'))); c.setAttribute('stroke','#fff'); c.setAttribute('stroke-width','0.5');
    c.style.cursor='pointer'; c.onclick=(e)=>{ e.stopPropagation(); selectDart(held,i); };
    g.appendChild(c);
    const t=document.createElementNS(NS,'text'); t.setAttribute('x',String(x)); t.setAttribute('y',String(-y-4));
    t.setAttribute('text-anchor','middle'); t.setAttribute('font-size','10'); t.setAttribute('font-weight','bold');
    t.setAttribute('fill','#fff'); t.setAttribute('stroke','#000'); t.setAttribute('stroke-width','0.7'); t.setAttribute('paint-order','stroke');
    // (75%), lowered to 33%: label fill mostly transparent
    // so it doesn't cover the board; fill-opacity dims ONLY the inner fill — outline stays solid.
    t.setAttribute('fill-opacity','0.33');
    t.textContent=(i+1)+'·'+fmtScore(h); g.appendChild(t);
  });
  // One ripple per landing: a poll re-render keeps the same ring with a negative delay
  // so wiping #prev-darts does not restart the pulse.
  if(!local){
    const rip=oppArrivals.ripple();
    if(rip){
      const ring=document.createElementNS(NS,'circle');
      ring.setAttribute('class','opp-pin-ripple');
      ring.setAttribute('cx',String(rip.x)); ring.setAttribute('cy',String(-rip.y));
      ring.setAttribute('r','2.2'); ring.setAttribute('fill','none');
      ring.setAttribute('stroke', oppFill || themeColor('board-dart'));
      ring.setAttribute('stroke-width','1.2');
      if(rip.ageMs>0) ring.style.animationDelay = (-rip.ageMs)+'ms';
      g.appendChild(ring);
    }
  }
}
/** How long the bounce-out confirmation owns #msg before the review hint may replace it.*/
const BOUNCE_LINE_HOLD_MS = 20000;
export function renderReviewHint(held){
  // Right cell only: explanations. Left (#ready) already holds the short verb (v16).
  // Crosshair edit owns the line while active (survives poll re-renders).
  const pend = (isXhair() && bd.XH) ? pendingMsgLine() : null;
  if(pend){ const el=$('msg'); if(el.textContent!==pend) el.textContent=pend; return; }
  if(st.CLEARING) return;                     // Clear visit's "checking the board…"   // runs per drag frame: write only on change (a same-text write still dirties layout, and the next frame's CTM read pays for it)
  const v = st.VIEW;
  if(shortAskOpen()){ $('msg').textContent = shortVisitAsk(st.SHORT_ASK, st.VIEW).ask; return; }
  // Online, not this board's turn: the review hint below ("all good? just pull") is the
  // THROWER's prompt — the waiting player was told to pull the opponent's darts.
  if(reassertOnlineTurn()) return;
  // Do not clobber a sentence that already explains bust / win / dispute / bounce.
  if(v && (v.is_over || v.preview_over || v.preview_busted || v.disputed || v.anchor_suspect))
    return;
  // the visit closed on a checkout / leg won before dart 3: the line is the pull (render.ts)
  const cuTxt = v ? catchUpMsg((st.BATCH && v.preview_state) ? v.preview_state : v.state) : '';
  if(v && st.BATCH && v.preview_visit_closed){ $('msg').textContent = cuTxt || closedVisitMsg(v.mode || st.MODE); return; }
  if(st.SEL==null && st.BOUNCE_TS && (Date.now()-st.BOUNCE_TS)<BOUNCE_LINE_HOLD_MS) return;
  // A confirmation just written (reviewAdd's "dart added → …") keeps the line for a moment: a poll
  // answering right behind the add used to replace it with the status line before it could be read.
  if(st.SEL==null && Date.now()<st.SAID_UNTIL) return;
  const hint = reviewHint({
    selectedIdx: st.SEL, heldCount: held.length, cap: v?.visit_cap || 3,
    awaitingPull: !!(v && (v.awaiting_pull || v.throw_in_visit>=(v.visit_cap||3))),
  });
  // Online the throw after the pull is the opponent's — reviewHint's "then throw" is LAN copy.
  // The catch-up round outranks the plain pull line: it left the cards' footer,
  // so the cell is the one place that says it.
  const said = (hint === 'pull the darts off the board, then throw') ? (cuTxt || pullMsg(v)) : hint;
  if(st.HOLD_MSG && held.length) st.HOLD_MSG = '';            // the first dart: the held line has done its job
  if(st.HOLD_MSG && said == null){ if($('msg').textContent!==st.HOLD_MSG) $('msg').textContent = st.HOLD_MSG; return; }
  $('msg').textContent = said ?? (cuTxt || st.STATUS_LINE);   // idle/mid-visit: catch-up or round + darts thrown
}
