/**
 * Board calibration: re-derive the board
 * geometry on demand, report per-camera reprojection, and hand off to the
 * orientation confirm.
 *
 * Moved VERBATIM out of main.ts. Only edit: LAST_CALIB -> st.LAST_CALIB, which
 * panes/feedback snapshots into a report while this pane is open.
 *
 * The success button carries an inline onclick="hideCalib();openOrient()".
 * That attribute resolves against `window` and has therefore been dead since
 * the script became an ES module — see the note in main.ts. It is moved here
 * unchanged; repairing it is a fix, not an extraction.
*/

import { $, esc } from '../lib/dom'
import { hideScreen, showScreen } from '../app/panes'
import { st } from '../lib/state'
import { openCameras } from './cameras'
import { boardFetch } from '../lib/transport'
import { boardJson } from '../lib/api'
import { AT_BOARD, isAtBoard } from '../lib/admin_session'
import type { GameView } from '../lib/types'
import { requestUnlock } from '../lib/guest_lock'
import { boardCams } from '../lib/camera_notice'
import { icon } from '../lib/icons'
import { attemptLine, calibPhase, cameraTrouble, camLabel, camLabelsFrom, liveLine, stuckHint, type CamLabels } from '../lib/calib_result'

// --- board calibration: re-derive the board geometry on demand ---
function hideCalib(){ hideScreen('calib-pane'); }

/** True when the rig already has a live calibration id (any camera compose).
 *  Prefer the last poll view; fall back to a one-shot /status because the start
 *  screen early-outs the poller and LAST_VIEW is often still null there.*/
async function hasLiveCalibration(): Promise<boolean> {
  const fromView = st.LAST_VIEW && st.LAST_VIEW.calibration && st.LAST_VIEW.calibration.id
  if (fromView) return true
  const out = await boardJson<GameView>('/status')
  const d = out.ok ? out.body : null
  return !!(d && d.calibration && d.calibration.id)
}

/** Start-screen 🎯 button: look first if already calibrated (same rule as the
 * in-game 📷 Cameras button). Fresh install → run the wizard.*/
async function calibStartClick(): Promise<void> {
  if (await hasLiveCalibration()) {
    openCameras()
    return
  }
  await calibrate()
}

// The last /calibrate answer the result page was drawn from. Its orientation flag is NOT the
// truth once the player has been to the orientation screen: the page re-reads /status whenever it
// opens again (showCalibResult) and when an orientation save goes through (noteOrientationSaved).
// Before this it was drawn once from this answer and kept asking for a confirm already given.
type CalibCam = { cam: number|string, ok?: boolean, reproj_mm?: number, wires?: number, interp?: number,
  orientation_resolved?: boolean, error?: string, why?: { code: string, text?: string } | null,
  overlays?: string[], ring_fit?: number, hint?: string, kept?: boolean }
type CalibResult = { rejected: boolean, info: any, cams: CalibCam[], confirmed: boolean, labels: CamLabels,
  hadPrevious: boolean }
let RESULT: CalibResult | null = null
/** Refused attempts since the last calibration that was saved. Closing the page does not reset it: somebody who
 *  goes to turn a camera and comes back is still stuck. */
let REJECTS = 0

/** The home asks a board without a calibration to calibrate first; it hears here that it has one now.*/
let calibratedHook: (() => void) | null = null
export function setCalibratedHook(h: () => void): void { calibratedHook = h }

/** /status once: where each camera sits, whether there is a calibration and whether its orientation is confirmed.*/
async function boardCalibView(): Promise<{ labels: CamLabels, confirmed: boolean | null, calibrated: boolean }> {
  try {
    const out = await boardJson<GameView>('/status')
    const v = out.ok ? out.body : null
    const c = v && v.calibration
    return { labels: camLabelsFrom(v), confirmed: c ? c.orientation_confirmed === true : null, calibrated: !!(c && c.id) }
  } catch { return { labels: {}, confirmed: null, calibrated: false } }
}

/** While the board looks: what each camera sees, again every second, until the answer is here.*/
function showLooking(): () => void {
  const labels = camLabelsFrom(st.VIEW as GameView);
  $('calib-body').innerHTML='<div class="cal-status" role="status"><p class="cal-status-line">Looking at your board…</p>'
    +'<p class="cal-status-note">Leave it empty: no darts, no hands.</p>'
    +'<p class="cal-status-note" id="calib-wait">This takes a few seconds.</p></div>'
    +'<div class="cal-shots-grid">'
    +boardCams(st.VIEW).map(c=>'<figure class="cal-look"><div class="cal-look-pic"><img data-ovl="/camera/'+c+'.jpg" alt=""></div>'
      +'<figcaption class="cal-shot-cap">'+esc(camLabel(labels, c))+'</figcaption></figure>').join('')
    +'</div>';
  let on = true;
  const slow = setTimeout(() => {
    const w = document.getElementById('calib-wait');
    if (w) w.textContent = 'Still looking. A camera that is hard to read gets a few more pictures.';
  }, 12_000);
  const again = async () => {
    while (on) {
      await paintCalibOverlays($('calib-body'));
      await new Promise(r => setTimeout(r, 1000));
    }
  };
  void again();
  return () => { on = false; clearTimeout(slow); };
}

export async function calibrate(){
  showScreen('calib-pane');
  RESULT = null;
  $('calib-close').classList.add('hidden'); $('calib-fb').classList.add('hidden');
  $('calib-actions').innerHTML='';
  const looked = showLooking();
  const out = await boardJson<any>('/calibrate', { method: 'POST' });
  looked();
  const d = out.body;
  if (!out.status) { calibMessage('Network or camera error. Try again.'); return; }
  st.LAST_CALIB = {
    status: out.status,
    cams: (d && (d.cams || (d.detail && d.detail.cams))) || null,
    error: (d && d.detail && d.detail.error) || null,
  };
  if (isAtBoard(out)) { calibMessage(AT_BOARD); return; }
  if (out.status === 409) {                  // board not empty (visit in progress) or cancelled PIN
    calibMessage(String((d && d.detail) || 'Board not empty: pull the darts first.')); return;
  }
  // A camera that does not pass refuses the whole attempt (422): the board goes on with what it had, if anything.
  const rejected = (out.status === 422);
  if (!out.ok && !rejected) { calibMessage('Server error ' + out.status + '.'); return; }
  REJECTS = rejected ? REJECTS + 1 : 0;
  const info=rejected?(d.detail||{}):d, cams=info.cams||[];
  const board=await boardCalibView();
  RESULT={rejected, info, cams, labels:board.labels,
          // an older board does not say so itself; its status does
          hadPrevious: typeof info.had_previous==='boolean' ? info.had_previous : board.calibrated,
          // the answer's own flag: it describes exactly the calibration just written
          confirmed: !rejected && info.orientation_confirmed===true};
  renderCalibResult();
  if(!rejected && calibratedHook) calibratedHook();
  // A clean fit has nothing to review, and skipping orientation scores every dart a sector off. Anything
  // doubtful stays above: moving on hid a bad fit behind a green tick.
  if(!rejected && info.fit_clean && !RESULT.confirmed){
    hideCalib();
    void (window as unknown as {openOrient: (n?: string) => Promise<void>}).openOrient('✓ The cameras are calibrated');
  }
}

/** A calibration that never produced a result: the one status line, the ✕ and Feedback.*/
function calibMessage(text: string){
  $('calib-body').innerHTML='<div class="cal-status" data-tone="warn"><p class="cal-status-line">'+esc(text)+'</p></div>';
  $('calib-actions').innerHTML='';
  $('calib-close').classList.remove('hidden'); $('calib-fb').classList.remove('hidden');
}

/** Open the result page again (from the orientation screen's "← check the fit overlays"): it
 *  re-reads the board, so an orientation confirmed since then shows as done.*/
export async function showCalibResult(): Promise<void> {
  showScreen('calib-pane');
  if (!RESULT) return;
  const board = await boardCalibView();
  // only ever UP to confirmed: a save made on the orientation screen this session stands, so a
  // /status answer that raced it can never bring the stale warning back
  if (board.confirmed === true) RESULT.confirmed = true;
  if (Object.keys(board.labels).length) RESULT.labels = board.labels;
  renderCalibResult();
}

/** The orientation screen saved: the result page, if it is open again later, is done.*/
export function noteOrientationSaved(confirmed: boolean): void {
  if (!RESULT || RESULT.rejected) return;
  RESULT.confirmed = confirmed;
  renderCalibResult();
}

/** Draw the result page from RESULT. Segments, top to bottom: the status cell · each
 *  camera's numbers · what each camera saw · the action bar under it.*/
function renderCalibResult(){
  if (!RESULT) return;
  const { rejected, info, cams, labels } = RESULT;
  const phase = calibPhase(rejected, RESULT.confirmed);
  let s;
  if(phase==='rejected'){
    const { hadPrevious } = RESULT, stuck = stuckHint(REJECTS);
    const some=cams.some(c=>c.ok && !c.why);
    // Only a board that keeps the cameras that are done may promise it (`had_previous` came with it).
    const steps='Follow the steps below, then press Try again.'
      +(some && typeof info.had_previous==='boolean' ? ' A camera that is done stays done while nothing moves.' : '');
    s='<div class="cal-status" data-tone="warn">'
     +'<p class="cal-status-label">'+(hadPrevious?'Not saved':'Not calibrated yet')+'</p>'
     +'<p class="cal-status-line">'+esc(attemptLine(labels, cams)).replace(/Camera (\d)/g,'Camera&nbsp;$1')+'</p>'
     +'<p class="cal-status-note">'+steps+'</p>'
     // "It keeps the previous one" reads as reassurance, and it is one only while the setup has not changed. Which
     // case this is only the player knows, so ask instead of implying the safe one.
     +(hadPrevious
        ? '<p class="cal-status-note">The board keeps its previous calibration. If nothing was moved, it is still good.</p>'
         +'<p class="cal-status-note"><b class="text-danger-text">Did you move the board or a camera?</b> '
         +'Then the previous one no longer fits and <b class="text-danger-text">scores will be wrong</b>: '
         +"don't play on until a calibration succeeds.</p>"
        : '')
     +(stuck
        ? '<p class="cal-status-note" id="calib-stuck-hint">'+esc(stuck.lead)
         +' <button type="button" id="calib-stuck-fb" class="cal-link">'+esc(stuck.action)+'</button> '
         +esc(stuck.tail)+'</p>'
        : '')
     +'</div>';
  }else if(phase==='confirm'){
    s='<div class="cal-status" data-tone="danger">'
     +'<p class="cal-status-label">One step left</p>'
     +'<p class="cal-status-line">✓ The cameras are calibrated</p>'
     +'<p class="cal-status-note">Now show the board where the 20 is. '
     +'Until you confirm it, every score can be a whole field off.</p></div>';
  }else{
    s='<div class="cal-status" data-tone="ok">'
     +'<p class="cal-status-label">Ready</p>'
     +'<p class="cal-status-line">✓ The cameras are calibrated and the 20 is confirmed</p>'
     +'<p class="cal-status-note">Scores are live. '
     +'<button type="button" id="calib-orient-again" onclick="hideCalib();openOrient()" class="cal-link">Check the 20 again</button></p></div>';
  }
  s+='<div class="cal-cams">';
  for(const c of cams){
    const name=camLabel(labels, c.cam);
    if(rejected){ s+=attemptRow(c, name, info.limits && info.limits.min_wires); continue; }
    s+='<div class="cal-cam"><span>'+esc(name)+'</span><span class="cal-cam-num text-ok-text">'
      +esc(c.reproj_mm+' mm · '+c.wires+' wires'+(c.interp?' · ⚠ '+c.interp+' guessed':''))+'</span></div>';
  }
  s+='</div>';
  // WHAT EACH CAMERA ACTUALLY SAW. A number cannot tell a defocused lens from a bracket across the board from a
  // black frame; the picture can, in one glance. Cache-busted per attempt: the file is overwritten, and a stale
  // picture here would be worse than none, you would be diagnosing the attempt before.
  const withShots = cams.filter(c => (c.overlays||[]).length);
  if(withShots.length){
    let dots=false;                // a picture with the solver's own marks is among them
    s+='<div class="cal-shots">'
      +'<p class="cal-shots-head">What each camera saw · tap for a live view</p>'
      +'<div class="cal-shots-grid">';
    for(const c of withShots){
      // The solved board (rings on the metal), else what the camera saw, else the marks of the wire search.
      const ovs=c.overlays||[];
      const stage=['stage3_blueprint','stage0_picture','stage2_wires'].find(n=>ovs.includes(n)) || ovs[0];
      if(stage==='stage2_wires') dots=true;
      // data-ovl, not src: on ocdarts.com the page's origin is the HUB, so a bare
      // board path in an <img> never reaches the Pi at all. paintCalibOverlays()
      // fills these through boardFetch, which is the one place the transport is
      // swapped — LAN fetches the route, hosted streams it over the byte lane.
      const url='/calibrate/overlay/'+c.cam+'/'+stage;
      s+='<figure class="m-0">'
        +'<img data-ovl="'+esc(url)+'" alt="'+esc(camLabel(labels, c.cam))+'" onclick="liveCalibCam('+Number(c.cam)+')" '
        +'class="w-full aspect-square object-cover rounded-theme bg-black border '
        +(c.ok && !c.why ? 'border-ok-active' : 'border-warn')+'"/>'
        +'<figcaption class="cal-shot-cap">'+esc(camLabel(labels, c.cam))+'</figcaption>'
        +'</figure>';
    }
    s+='</div>'
      +(dots?'<p class="cal-shots-note">'
        +'<span style="color:#f0f">●</span> wire found &nbsp; '
        +'<span style="color:#0ff">●</span> <b>guessed</b> (it could not see that wire) &nbsp; '
        +'<span style="color:#ff0">—</span> the ray it measured along. '
        +'The dots should sit on the wire ends, at the outer edge of the double ring.</p>'
       :'<p class="cal-shots-note">Drawn rings and wires should lie on the metal.</p>')
      +'</div>';
  }
  $('calib-body').innerHTML=s;
  const stuckBtn = document.getElementById('calib-stuck-fb');
  if (stuckBtn) stuckBtn.onclick = () => $('calib-fb').click();
  void paintCalibOverlays($('calib-body'));
  // The action bar: ONE filled button, under the work. Success AND rejection both stay on
  // this page — never auto-dismiss: the player reviews the fit, can send feedback, and only then
  // moves on (auto-returning to the game hid a bad fit behind a green tick).
  let a;
  if(phase==='confirm'){
    a='<button type="button" id="calib-orient" onclick="hideCalib();openOrient()" class="su-start pg-calib">'+icon('target')+' Find the 20</button>';
  }else if(phase==='done'){
    // Done leaves, like ✕: nothing here restarts the flow
    a='<button type="button" id="calib-done" onclick="hideCalib()" class="su-start">Done</button>';
  }else{
    a='<button type="button" id="calib-retry" onclick="calibrate()" class="su-start pg-calib">'+icon('repeat')+' Try again</button>';
  }
  $('calib-actions').innerHTML=a;
  $('calib-close').classList.remove('hidden');
  // Feedback is the other exit from this page — available on success too, not only on reject.
  $('calib-fb').classList.remove('hidden');
}

/** One camera of a rejected attempt: done, or what is wrong, what to do, and its live view. The engine's own words
 *  stay in the feedback report (st.LAST_CALIB).*/
function attemptRow(c: CalibCam, name: string, needed?: number): string {
  if(c.ok && !c.why)
    return '<div class="cal-cam"><span>'+esc(name)+'</span><span class="cal-cam-num text-ok-text">✓ '
      +(c.kept?'still done':'done')+'</span></div>';
  const code=c.why?c.why.code:'';
  const t=cameraTrouble({code, hint:c.hint, wires:c.wires}, code==='wires'||code==='few_wires'?needed:undefined);
  return '<div class="cal-cam cal-cam-bad"><span>'+esc(name)+'</span>'
    +'<span class="cal-cam-num text-warn-text">✗ '+esc(t.what)+'</span>'
    +'<p class="cal-cam-todo">'+esc(t.todo)+'</p>'
    +(code==='no_picture'?''
      :'<button type="button" class="cal-link" aria-label="'+esc('Live view of '+name)+'" onclick="liveCalibCam('+Number(c.cam)+')">Live view</button>')
    +'</div>';
}

/** Fill every `data-ovl` tile through boardFetch, as a blob URL.
 *
 * The overlay is a ramdisk file overwritten by the next attempt, so it is
 * cache-busted per request — a stale image here is worse than none, you would be
 * diagnosing the previous run. Each tile fails on its own: one unreadable
 * overlay must still leave the other two showing.*/
async function paintCalibOverlays(root: HTMLElement): Promise<void> {
  const imgs = Array.from(root.querySelectorAll('img[data-ovl]')) as HTMLImageElement[];
  await Promise.all(imgs.map(async img => {
    const p = img.getAttribute('data-ovl');
    if (!p) return;
    try {
      const r = await boardFetch(p + '?t=' + Date.now(), { cache: 'no-store' });
      if (!r.ok) return;
      const url = URL.createObjectURL(await r.blob());
      img.onload = () => URL.revokeObjectURL(url);
      img.src = url;
    } catch { /* a missing overlay just leaves an empty tile*/ }
  }));
}

/** Full-screen a calibration overlay. Thumbnails are ~100px on a tablet — enough to see that a
 *  camera is black, not enough to see that a wire is soft or a bracket clips the double ring.
 *  Built as one throwaway element so it cannot leak state between attempts, and dismissed by a tap
 *  anywhere: on a board-side tablet a small ✕ is the wrong target.*/
export function zoomCalibShot(src: string): void {
  const old = document.getElementById('calib-zoom');
  if (old) old.remove();
  const d = document.createElement('div');
  d.id = 'calib-zoom';
  d.className = 'fixed inset-0 z-[80] bg-black/95 flex items-center justify-center p-2';
  d.innerHTML = '<img src="' + esc(src) + '" class="max-w-full max-h-full object-contain rounded-theme"/>'
    + '<div class="absolute bottom-4 text-ink-muted text-sm">tap anywhere to close</div>';
  d.onclick = () => d.remove();
  document.body.appendChild(d);
}

/** Live per-camera view for physically re-aiming a camera whose calibration was rejected.
 *  Polls /calibrate/live/{cam}.jpg — which draws the current solve on the current frame and reports
 *  the verdict and its reason in headers — and re-requests only after each image loads, so it self-throttles
 *  to the Pi's solve rate instead of piling up requests. The banner turns green the moment the
 *  wireframe locks on the metal, which is the "stop adjusting, calibrate now" signal.
 *  One throwaway element with its own ✕; polling stops on close.*/
export function liveCalibCam(cam: number): void {
  const name = camLabel(RESULT ? RESULT.labels : null, cam);   // "Camera 3 (right)", never "cam 2"
  const old = document.getElementById('calib-live');
  if (old) old.remove();
  const d = document.createElement('div');
  d.id = 'calib-live';
  d.className = 'fixed inset-0 z-[80] bg-app flex flex-col';
  d.innerHTML = '<div class="su-page pg-page pg-act cal-page"><div class="su-head"><h2 class="su-title">' + esc(name) + '</h2>'
    + '<button id="calib-live-close" type="button" class="su-icon" title="Close" aria-label="Close">✕</button></div>'
    + '<div class="pg-body cal-body"><div class="cal-col">'
    + '<div id="calib-live-badge" class="cal-status cal-live-status" role="status"><p class="cal-status-line">Looking…</p>'
    + '<p class="cal-status-note"></p></div>'
    + '<img id="calib-live-img" class="cal-live-pic" alt="">'
    + '<p class="cal-shots-note">This picture is live. Move the camera or turn its lens until the box turns green.</p></div></div>'
    + '<div class="su-bar pg-narrow cal-bar"><button id="calib-live-retry" type="button" class="hidden su-start pg-calib">'
    + icon('repeat') + ' Try again</button></div></div>';
  document.body.appendChild(d);

  let alive = true;
  const close = () => { alive = false; d.remove(); };
  const img = d.querySelector('#calib-live-img') as HTMLImageElement;
  const badge = d.querySelector('#calib-live-badge') as HTMLElement;
  const retry = d.querySelector('#calib-live-retry') as HTMLButtonElement;
  (d.querySelector('#calib-live-close') as HTMLButtonElement).onclick = close;
  retry.onclick = () => { close(); void calibrate(); };
  const say = (v: { line: string, note: string, ok: boolean }) => {
    badge.setAttribute('data-tone', v.ok ? 'ok' : 'warn');
    (badge.querySelector('.cal-status-line') as HTMLElement).textContent = v.line;
    (badge.querySelector('.cal-status-note') as HTMLElement).textContent = v.note;
    retry.classList.toggle('hidden', !(v.ok && !!RESULT && RESULT.rejected));   // a refused attempt waits behind it
  };
  const tick = async () => {
    if (!alive) return;
    try {
      const r = await boardFetch('/calibrate/live/' + cam + '.jpg?t=' + Date.now(), { cache: 'no-store' });
      if (r.status === 503) say(liveLine(name, { ok: false, why: 'no_picture' }));
      if (r.ok) {
        const h = (k: string) => r.headers.get('x-cal-' + k);
        say(liveLine(name, { ok: h('ok') === '1', why: h('why'), hint: h('hint'), wires: h('wires'),
          reproj: h('reproj-mm'), rings: h('rings') }));
        const blob = await r.blob();
        const url = URL.createObjectURL(blob);
        img.onload = () => { URL.revokeObjectURL(url); if (alive) setTimeout(tick, 150); };
        img.src = url;
        return;
      }
    } catch { /* transient — retry below*/ }
    if (alive) setTimeout(tick, 700);           // no frame / error: back off, keep trying
  };
  tick();
}

export function init(): void {

// The UI GENERATES inline handlers in innerHTML strings (e.g. the Find the 20
// button, the rotate arrows, the drift-warning link). An inline onclick="foo()" is evaluated
// in GLOBAL scope, but since 0.7.0 this file is an ES module, so its top-level functions are
// module-scoped and those attributes resolved to nothing — clicking them threw
// "ReferenceError: foo is not defined" and silently did nothing. That killed the orientation
// confirm, the step a board needs after it was turned: skip it and every score is a sector off.
// Publish exactly the names the generated markup names. Guarded by
// test_every_inline_onclick_target_is_reachable, which scans the shipped page for ANY inline
// handler and asserts its target resolves — so a future one cannot regress the same way.
  // Guest lock: outside entry points ask for PIN; in-pane Recalibrate stays ungated
  // (the user already unlocked to open cameras / the wizard).
  window.calibrate = async () => { requestUnlock('calib', () => { void calibrate() }) };
  window.hideCalib = hideCalib;
  window.zoomCalibShot = zoomCalibShot;
  window.liveCalibCam = liveCalibCam;

  $('calib-close').onclick=hideCalib;
  // Look first when a calibration already exists: same policy as
  // #calib → openCameras. Never-calibrated /status still launches the wizard.
  $('calib-start').onclick = $('firstrun-calib').onclick = () => {
    requestUnlock('calib', () => { void calibStartClick() })
  }
  // #calib utility-row button is owned by panes/cameras (📷 Cameras → openCameras).
  // calibrate() stays on window for setup-pane, Recalibrate, and the never-calibrated status link.
}
