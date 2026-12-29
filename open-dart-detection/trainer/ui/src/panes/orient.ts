/**
 * Orientation confirm/adjust: rotate each camera so the board's 20 sits under
 * the fixed top "20". Skipping this after a calibrate puts every score a whole
 * sector out, which is the worst failure mode in the product.
 *
 * One camera per page: stacking three full-width square previews
 * overflowed the viewport and the pane used justify-center, which clipped the
 * top/bottom images with no usable scroll. Wizard: cam N of M → Next → Confirm.
 *
 * The board suggests where the 20 is (lib/orient_view says from what); the player checks it, taps the 20
 * where it is wrong, and confirms.
 *
 * The per-camera turn buttons are built as HTML with inline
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
import { camLabel, camLabelsFrom, type CamLabels } from '../lib/calib_result'
import { icon } from '../lib/icons'
import { orientStatus, tappedFields, type Suggestion } from '../lib/orient_view'
import { noteOrientationSaved, showCalibResult } from './calibrate'
import type { GameView } from '../lib/types'

// orientK → st.orientK (panes/feedback's clientState snapshots it)
// The wizard itself is module state; feedback snapshots st.orientK, not the wizard.
type OrientWizard = {
  cams: string[]
  idx: number
  previews: Record<string, string>  // jpeg_b64
  extent: number  // what the picture shows from its middle to its edge, in mm of the board
  suggested: Record<string, Suggestion>
}

const WIZ: OrientWizard = { cams: [], idx: 0, previews: {}, extent: 200, suggested: {} }
/** Pictures arrive in any order when the arrows are tapped fast: only the newest one asked for is shown.*/
let asked = 0
// Where each camera sits (its label), read once per open: "Camera 3 (right)", never "cam 2".
let LABELS: CamLabels = {}
function wizard(): OrientWizard {
  return WIZ
}

/** The numbers as they have to stand, between the double ring and the printed ones.*/
const DRAWN_MM = 184;
function orientOverlay(){
  const r=100*DRAWN_MM/wizard().extent, small=8*r/100, big=11*r/100;
  let s='<svg class="absolute inset-0 pointer-events-none" viewBox="0 0 200 200" style="width:100%;height:100%">';
  s+='<circle cx="100" cy="100" r="'+r.toFixed(1)+'" fill="none" stroke="'+themeColor('accent-text')+'" stroke-width="0.4" opacity="0.3"/>';
  for(let j=0;j<20;j++){
    const th=(90-j*18)*Math.PI/180, x=100+r*Math.cos(th), y=100-r*Math.sin(th), top=j===0;
    s+='<text class="board-num" x="'+x.toFixed(1)+'" y="'+y.toFixed(1)+'" text-anchor="middle" dominant-baseline="central" font-size="'+(top?big:small).toFixed(1)+'" fill="'+(top?themeColor('ink-bright'):themeColor('accent-text'))+'" stroke="#000" stroke-width="0.7" paint-order="stroke">'+SECTOR_ORDER[j]+'</text>';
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
  say('');
}

/** The one status cell: its line, what stands under it, and the way back to what the board read.*/
function say(line: string, note = '', tone = '', back: number | null = null){
  $('orient-msg').textContent=line;
  const n=$('orient-note'), use=$('orient-use');
  $('orient-why').textContent=note;
  n.classList.toggle('hidden',!note);
  use.classList.toggle('hidden',back===null);
  use.onclick=()=>{ const c=shownCam(); if(c&&back!==null) void turnTo(c, back); };
  if(tone) $('orient-status').setAttribute('data-tone',tone);
  else $('orient-status').removeAttribute('data-tone');
}
function shownCam(): string { const w=wizard(); return w.cams[w.idx]||''; }
function sayCamera(){
  const c=shownCam();
  if(!c) return;
  const s=orientStatus(wizard().suggested[c], st.orientK[c]);
  say(s.line, s.note, s.tone, s.back);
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
    // The arrow is the way the PICTURE turns: the board is turned, not the numbers around it. Straight arrows
    // read as "move the 20 this way", which is the wrong way round while it lies at the bottom; round ones do not.
    // k+1 turns the warped board 18° COUNTER-clockwise on screen (measured through apply_rotation +
    // warp_camera_to_canonical).
    +'<button type="button" onclick="orot(\''+c+'\',1)" aria-label="Turn the picture anticlockwise" class="cal-turn">'+icon('turnleft')+'</button>'
    // the turn count is the board's own number, not the player's: said to a screen reader only
    +'<span id="ok'+c+'" class="sr-only">'+esc(turnWords(st.orientK[c]))+'</span>'
    +'<button type="button" onclick="orot(\''+c+'\',-1)" aria-label="Turn the picture clockwise" class="cal-turn">'+icon('turnright')+'</button>'
    +'</div>'
    +'<p class="cal-orient-hint">The <b class="text-accent-text">20</b> printed on the board belongs at the top. '
    +'Tap it and it jumps there.</p>'
    +'</div></div>';
  $('oimg'+c).onclick=(e: MouseEvent)=>{
    const box=$('oimg'+c).getBoundingClientRect();
    const fields=tappedFields(e.clientX-box.left, e.clientY-box.top, box.width);
    if(fields) void turnTo(c, st.orientK[c]+fields);   // that many fields clockwise from the top: turn back by as many
  };
  sayCamera();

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
  wizard().cams=[];
  $('orient-cams').innerHTML='';
  $('orient-step').textContent='';
  $('orient-back').classList.add('hidden');
  $('orient-next').classList.add('hidden');
  $('orient-confirm').classList.add('hidden');
  // Reset the way out in case a previous confirm made it Done.
  resetWayOut();
  say('Reading the numbers around the board…');

  // where each camera sits; an older board without the moved-camera check falls back to numbers
  void boardJson<GameView>('/status').then(out => {
    LABELS = out.ok ? camLabelsFrom(out.body) : {}
    if (wizard().cams.length) $('orient-step').textContent = stepText()
  }).catch(() => { /* numbers it is*/ })
  // boardJson asks for the PIN where the board has one: refused in silence, every camera would start at a guess
  const found = await boardJson<{ proposed?: Record<string, Suggestion> }>('/calibrate/orientation/autodetect', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
  });
  const prop: Record<string, Suggestion> = (found.ok && found.body && found.body.proposed) || {};
  const q=Object.keys(prop).map(c=>'k'+c+'='+prop[c].k).join('&');
  let d: any = null;
  try{
    d=await (await boardFetch('/calibrate/orientation/preview'+(q?('?'+q):''))).json();
  }catch(_e){ /* said below*/ }
  if(!Object.keys((d&&d.cams)||{}).length){
    say('No picture from the cameras', 'Press Cancel and open this page again.', 'warn');
    return;
  }

  st.orientK={};
  // Cam ids are interpolated into an inline onclick="orot('<id>',…)" — a JS string inside an
  // attribute, where HTML escaping does not help. The board only ever sends '0'/'1'/'2'.
  const cams=Object.keys(d.cams||{}).filter(c=>/^\w+$/.test(c)).sort();
  const w = wizard();
  w.cams = cams;
  w.idx = 0;
  w.previews = {};
  w.suggested = prop;
  w.extent = d.extent_mm || 200;
  for(const c of cams){
    st.orientK[c]=d.cams[c].k;
    w.previews[c]=d.cams[c].jpeg_b64||'';
  }
  renderOrientStep();
}

function orot(c: string, delta: number): Promise<void> { return turnTo(c, st.orientK[c]+delta); }

async function turnTo(c: string, k: number): Promise<void> {
  st.orientK[c]=(k%20+20)%20;
  sayCamera();
  const turn=++asked;
  const lab = $('ok'+c);
  if(lab) lab.textContent=turnWords(st.orientK[c]);
  const q=Object.keys(st.orientK).map(k=>'k'+k+'='+st.orientK[k]).join('&');
  try{
    const d=await (await boardFetch('/calibrate/orientation/preview?'+q)).json();
    if(turn!==asked) return;
    if(d.cams[c]&&d.cams[c].jpeg_b64){
      wizard().previews[c]=d.cams[c].jpeg_b64;
      const img = $('oimg'+c) as HTMLImageElement|null;
      if(img) img.src='data:image/jpeg;base64,'+d.cams[c].jpeg_b64;
    }
  }catch(_e){
    // The turn has already moved and Confirm saves it — the picture must not silently lag.
    if(turn===asked) say('The picture did not follow', 'It still shows the turn before. Tap again.', 'warn');
  }
}
function stepText(): string {
  const w = wizard();
  const i = Math.max(0, Math.min(w.idx, w.cams.length-1));
  return camLabel(LABELS, w.cams[i])+' · '+(i+1)+' of '+w.cams.length;
}
function turnWords(k: number): string { return 'turned '+k+' of 20 sectors'; }

function orientNext(){
  const w = wizard();
  if(w.idx < w.cams.length-1){ w.idx++; renderOrientStep(); }
}

function orientBack(){
  const w = wizard();
  if(w.idx > 0){ w.idx--; renderOrientStep(); }
}

/** Saved: every camera once more, the 20 at the top, and no key that would change nothing any more.*/
function showSaved(){
  const w = wizard();
  $('orient-step').textContent='';
  $('orient-fit').classList.add('hidden');
  $('orient-cams').innerHTML='<div class="cal-shots-grid w-full">'+w.cams.map(c=>'<figure class="m-0">'
    +'<div class="relative aspect-square"><img src="data:image/jpeg;base64,'+esc(w.previews[c]||'')+'" alt="" class="w-full h-full object-contain rounded-theme bg-black"/>'
    +orientOverlay()+'</div><figcaption class="cal-shot-cap">'+esc(camLabel(LABELS, c))+'</figcaption></figure>').join('')
    +'</div><button type="button" id="orient-again" class="cal-link">Something looks wrong? Check them again</button>';
  $('orient-again').onclick=()=>{ w.idx=0; resetWayOut(); renderOrientStep(); };
}

async function confirmOrient(){
  say('Saving…');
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
    showSaved();
    say('✓ Your board is ready', 'It knows where every field is. Have a good game!', 'ok');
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
    say($('msg').textContent||'save failed', '', 'warn');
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
