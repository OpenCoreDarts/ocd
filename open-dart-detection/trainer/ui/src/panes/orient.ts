/**
 * Orientation confirm/adjust: rotate each camera so the board's 20 sits under
 * the fixed top "20". Skipping this after a calibrate puts every score a whole
 * sector out, which is the worst failure mode in the product.
 *
 * One camera per page: stacking three full-width square previews
 * overflowed the viewport and the pane used justify-center, which clipped the
 * top/bottom images with no usable scroll. Wizard: cam N of M → Next → Confirm.
 *
 * The per-camera ◀ / ▶ buttons are built as HTML with inline
 * onclick="orot('<cam>',-1)". That attribute resolves against `window`, so
 * those names must stay published on window (see init).
*/

import { $, esc } from '../lib/dom'
import { hideScreen, showScreen } from '../app/panes'
import { req } from '../lib/api'
import { themeColor } from '../lib/theme'
import { st } from '../lib/state'
import { SECTOR_ORDER } from '../lib/score'
import { boardFetch } from '../lib/transport'
import { boardJson } from '../lib/api'
import { adminHeaders } from '../lib/admin_session'
import { camLabel, camLabelsFrom, type CamLabels } from '../lib/calib_result'
import { noteOrientationSaved, showCalibResult } from './calibrate'
import type { GameView } from '../lib/types'

// orientK → st.orientK (panes/feedback's clientState snapshots it)
// The wizard itself is module state; feedback snapshots st.orientK, not the wizard.
type OrientWizard = {
  cams: string[]
  idx: number
  previews: Record<string, string>  // jpeg_b64
}

const WIZ: OrientWizard = { cams: [], idx: 0, previews: {} }
// Where each camera sits (its label), read once per open: "Camera 3 (right)", never "cam 2".
let LABELS: CamLabels = {}
function wizard(): OrientWizard {
  return WIZ
}

function orientOverlay(){
  let s='<svg class="absolute inset-0 pointer-events-none" viewBox="0 0 200 200" style="width:100%;height:100%">';
  s+='<circle cx="100" cy="100" r="92" fill="none" stroke="'+themeColor('accent-text')+'" stroke-width="0.4" opacity="0.3"/>';
  for(let j=0;j<20;j++){
    const th=(90-j*18)*Math.PI/180, x=100+92*Math.cos(th), y=100-92*Math.sin(th), top=j===0;
    s+='<text class="board-num" x="'+x.toFixed(1)+'" y="'+y.toFixed(1)+'" text-anchor="middle" dominant-baseline="central" font-size="'+(top?10:7.4)+'" fill="'+(top?themeColor('ink-bright'):themeColor('accent-text'))+'" stroke="#000" stroke-width="0.7" paint-order="stroke">'+SECTOR_ORDER[j]+'</text>';
  }
  return s+'</svg>';
}

function hideOrient(){
  hideScreen('orient-pane');
  resetWayOut();
}

/** The way out starts every open as Cancel, a quiet key left of the action.*/
function resetWayOut(){
  const closeBtn=$('orient-close');
  if(!closeBtn) return;
  closeBtn.textContent='Cancel';
  closeBtn.classList.add('su-cancel'); closeBtn.classList.remove('su-start');
  $('orient-status').removeAttribute('data-tone');
}

function renderOrientStep(){
  const w = wizard();
  const cams = w.cams;
  if(!cams.length){
    $('orient-cams').innerHTML='';
    $('orient-step').textContent='';
    $('orient-back').classList.add('hidden');
    $('orient-next').classList.add('hidden');
    $('orient-confirm').classList.add('hidden');
    return;
  }
  const i = Math.max(0, Math.min(w.idx, cams.length-1));
  w.idx = i;
  const c = cams[i];
  const last = i === cams.length-1;
  const first = i === 0;
  $('orient-step').textContent = stepText();
  // One full-width square; max height leaves room for chrome so nothing clips.
  // One picture, its turn keys and the hint: stacked on a portrait tablet, side by side in
  // landscape so the picture keeps its size and nothing hides under the action bar.
  $('orient-cams').innerHTML =
    '<div class="cal-orient">'
    +'<div class="cal-orient-pic relative aspect-square">'
    +'<img id="oimg'+c+'" src="data:image/jpeg;base64,'+esc(w.previews[c]||'')+'" class="w-full h-full object-contain rounded-theme bg-black"/>'
    +orientOverlay()+'</div>'
    +'<div class="cal-orient-ctl">'
    +'<div class="flex gap-3 items-center justify-center">'
    // The arrow is the way the PICTURE turns ("you turn the board, not the mask").
    // k+1 turns the warped board 18° COUNTER-clockwise on screen (measured through apply_rotation +
    // warp_camera_to_canonical), so ◀ is +1 and ▶ is −1 — it used to be the other way round.
    +'<button type="button" onclick="orot(\''+c+'\',1)" aria-label="Turn the picture anticlockwise" class="px-6 py-3 rounded-theme bg-surface-3 active:bg-surface-2 text-xl">◀</button>'
    // the turn count is the board's own number, not the player's: said to a screen reader only
    +'<span id="ok'+c+'" class="sr-only">'+esc(turnWords(st.orientK[c]))+'</span>'
    +'<button type="button" onclick="orot(\''+c+'\',-1)" aria-label="Turn the picture clockwise" class="px-6 py-3 rounded-theme bg-surface-3 active:bg-surface-2 text-xl">▶</button>'
    +'</div>'
    +'<p class="cal-orient-hint">Tap ◀ ▶ until the board\'s <b class="text-accent-text">20</b> sits under the big “20” at the top.</p>'
    +'</div></div>';

  $('orient-back').classList.toggle('hidden', first);
  // Next on intermediate cams; Confirm only on the last.
  $('orient-next').classList.toggle('hidden', last);
  $('orient-confirm').classList.toggle('hidden', !last);
}

/** fitNote: arriving straight from a clean calibration. Says why the result page was skipped, and goes back to it.*/
async function openOrient(fitNote?: string){
  const fit=$('orient-fit'), back=$('orient-fit-back');
  fit.textContent=fitNote||'';
  fit.classList.toggle('hidden',!fitNote);
  back.classList.toggle('hidden',!fitNote);
  // Back to the result page, which re-reads the board: an orientation saved here shows there as
  // done, never as the stale "confirm it now".
  back.onclick=()=>{ hideOrient(); void showCalibResult(); };
  showScreen('orient-pane');
  $('orient-msg').textContent='capturing & auto-detecting…';
  $('orient-cams').innerHTML='';
  $('orient-step').textContent='';
  $('orient-back').classList.add('hidden');
  $('orient-next').classList.add('hidden');
  $('orient-confirm').classList.add('hidden');
  // Reset the way out in case a previous confirm made it Done.
  resetWayOut();

  // where each camera sits; an older board without the moved-camera check falls back to numbers
  void boardJson<GameView>('/status').then(out => {
    LABELS = out.ok ? camLabelsFrom(out.body) : {}
    if (wizard().cams.length) $('orient-step').textContent = stepText()
  }).catch(() => { /* numbers it is*/ })
  let prop: Record<string, {k?: number}> = {};
  try{
    const ar = await boardFetch('/calibrate/orientation/autodetect', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...adminHeaders() },
      body: '{}',
    });
    if (ar.ok) {
      const a = await ar.json();
      prop = a.proposed || {};
    }
  }catch(_e){ /* no autodetect (old rig / VLM down): every cam starts at its saved k*/ }
  const q=Object.keys(prop).map(c=>'k'+c+'='+prop[c].k).join('&');
  let d: any;
  try{
    d=await (await boardFetch('/calibrate/orientation/preview'+(q?('?'+q):''))).json();
  }catch(_e){
    $('orient-msg').textContent='preview failed — retry';
    return;
  }
  const np=Object.keys(prop).length;
  $('orient-msg').textContent = np
    ? ('🤖 auto-detected '+np+' camera'+(np>1?'s':'')+' — check each page, then Confirm')
    : ROTATE_HINT;

  st.orientK={};
  // Cam ids are interpolated into an inline onclick="orot('<id>',…)" — a JS string inside an
  // attribute, where HTML escaping does not help. The board only ever sends '0'/'1'/'2'.
  const cams=Object.keys(d.cams||{}).filter(c=>/^\w+$/.test(c)).sort();
  const w = wizard();
  w.cams = cams;
  w.idx = 0;
  w.previews = {};
  for(const c of cams){
    st.orientK[c]=d.cams[c].k;
    w.previews[c]=d.cams[c].jpeg_b64||'';
  }
  renderOrientStep();
}

async function orot(c: string, delta: number){
  st.orientK[c]=((st.orientK[c]+delta)%20+20)%20;
  const lab = $('ok'+c);
  if(lab) lab.textContent=turnWords(st.orientK[c]);
  const q=Object.keys(st.orientK).map(k=>'k'+k+'='+st.orientK[k]).join('&');
  try{
    const d=await (await boardFetch('/calibrate/orientation/preview?'+q)).json();
    if(d.cams[c]&&d.cams[c].jpeg_b64){
      wizard().previews[c]=d.cams[c].jpeg_b64;
      const img = $('oimg'+c) as HTMLImageElement|null;
      if(img) img.src='data:image/jpeg;base64,'+d.cams[c].jpeg_b64;
    }
    if($('orient-msg').textContent===PREVIEW_STALE) $('orient-msg').textContent=ROTATE_HINT;
  }catch(_e){
    // The k label has already moved and Confirm saves it — the picture must not silently lag.
    $('orient-msg').textContent=PREVIEW_STALE;
  }
}
function stepText(): string {
  const w = wizard();
  const i = Math.max(0, Math.min(w.idx, w.cams.length-1));
  return camLabel(LABELS, w.cams[i])+' · '+(i+1)+' of '+w.cams.length;
}
function turnWords(k: number): string { return 'turned '+k+' of 20 sectors'; }
const PREVIEW_STALE='preview failed — the picture is stale, tap ◀ ▶ again';
const ROTATE_HINT='Check each camera, then Confirm all';

function orientNext(){
  const w = wizard();
  if(w.idx < w.cams.length-1){ w.idx++; renderOrientStep(); }
}

function orientBack(){
  const w = wizard();
  if(w.idx > 0){ w.idx--; renderOrientStep(); }
}

async function confirmOrient(){
  $('orient-msg').textContent='saving…';
  const cams: Record<string, number> = {};
  for(const c in st.orientK) cams[c]=st.orientK[c];
  const r=await req<{ ok?: boolean }>('/calibrate/orientation',{
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({cams}),
  });
  if(r&&r.ok){
    // Stay put. Auto-closing after 600ms (pre-0.9.25) dumped the player back to the
    // game before they could send feedback or re-check a cam that still looked wrong.
    $('orient-msg').textContent='✓ orientation saved — look at the cameras if anything still looks off, or press Done';
    $('orient-status').setAttribute('data-tone','ok');
    $('orient-confirm').classList.add('hidden');
    $('orient-next').classList.add('hidden');
    $('orient-back').classList.add('hidden');
    // Re-label Cancel → Done: the save went through, so this is the exit, not an abort.
    // It is the one thing left to press, so it takes the primary's place and fill.
    const closeBtn=$('orient-close');
    if(closeBtn){ closeBtn.textContent='Done'; closeBtn.classList.remove('su-cancel'); closeBtn.classList.add('su-start'); }
    // the result page behind "← check the fit overlays" is done now too
    noteOrientationSaved((r as { orientation_confirmed?: boolean }).orientation_confirmed !== false);
  }else{
    $('orient-msg').textContent=($('msg').textContent||'save failed');
  }
}

export function init(): void {
  window.openOrient = openOrient;
  window.orot = orot;
  window.orientNext = orientNext;
  window.orientBack = orientBack;

  $('orient-close').onclick=hideOrient;
  $('orient-confirm').onclick=confirmOrient;
  $('orient-next').onclick=orientNext;
  $('orient-back').onclick=orientBack;
}
