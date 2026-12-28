/**
 * Settings pane (gear) + group membership. The correction prefs it edits live in lib/prefs.
 *
 * Moved VERBATIM out of main.ts. The only edits are the ones a module boundary
 * forces: `export`, imports, `LB_GROUP_ID` -> `st.LB_GROUP_ID` (the leaderboard
 * reads it and both files write it), and FE_BUILD/_jsErrs arriving through
 * init() instead of being free variables in the monolith.
*/
import {
  BACKUP_SCREEN_LINE, DAILY_NO_KEYS, IDS_NUDGE_TEXT, IDS_NUDGE_TITLE, idsNudgeShown, importAsk, importIdsLine,
} from '../lib/board_id'
import { importLeftOutLine, type LeftOut } from '../lib/backup_left_out'
import { $, esc } from '../lib/dom'
import { aiLineFor, type VoiceEntry } from '../lib/caller_voices'
import { hideScreen, showScreen } from '../app/panes'
import { boardJson, boardPost, req } from '../lib/api'
import { loadControl, onUnlink } from './control'
import { init as initModels, loadModels, resetModelEdits } from './models'
import { init as initDartroom, loadDartroom, startDartroomLive, stopDartroomLive } from './dartroom'
import { st } from '../lib/state'
import { saveCorrectionPrefs } from '../lib/prefs'
import { cancelCrosshairEdit, applyPanMode, applyBoardRender, lastDragMeter } from '../lib/board'
import { setTheme, currentTheme } from '../lib/theme'
import { glowEnabled, setGlowEnabled } from '../lib/glow'
import { gamesLabel } from '../lib/labels'
import {
  armLock, askTabletPin, changePin, clearTabletLock, disarmLock, isTabletLockArmed, requestUnlock,
} from '../lib/guest_lock'
import { adminState, beginSettings, boardProtected, endSettings, refusalText, touch } from '../lib/admin_session'
import { screenLockLine } from '../lib/admin_view'
import { init as initAdmins, paint as paintAdmins, refreshAdmins } from './admins'
import { landOnLockedPlay as landAfterArm } from '../lib/guest_lock_gates'
import { isHostedSession } from '../lib/online/hosted_player'
import { adminFetch } from '../lib/admin_fetch'
import { photoHint, photoHosted, photoRow, type PhotoView } from '../lib/photo_pref'
import { CONSENT_BACKUP_NOTE, REPLACE_BOARD_KEY } from '../lib/rescan_key'
import { passphraseWarning } from '../lib/groups'
import { setView } from '../app/views'
import { requestSetPin } from './pin'
import { calloutsOffered, openCallouts } from './callouts'
import { PLAY_LINEUP_KEY, parseLineup } from '../lib/play_lineup'

// --- board renderer: an axis INDEPENDENT of the correction style --------------------------------
// 'svg'    — the live board, 193 nodes. Resolution-independent. Player-facing name: "Vector".
// 'raster' — those nodes baked to ONE <image>. Player-facing name: "Raster".
// Measured on an SM-T510 with the real board: vector panning janked 77.9% of frames, raster 0.5%.
// Opt-in, because a bitmap costs ~38MB and a player's rig has no performance problem to solve.
// The renderer must NEVER read CORR.style: raster composes with both tap and crosshair.
export function loadBoardRender(){
  let r='svg';
  try{ r = localStorage.getItem('dt_board_render') || 'svg'; }catch(e){ /* storage blocked (private mode, site data off): the in-memory default stands*/ }
  return (r==='raster') ? 'raster' : 'svg';         // absent or unknown => svg
}
export function saveBoardRender(r){
  const v = (r==='raster') ? 'raster' : 'svg';
  try{ localStorage.setItem('dt_board_render', v); }catch(e){ /* storage blocked: the choice still applies to this page, it just is not remembered*/ }
  st.RENDER = v;
}
st.RENDER = loadBoardRender();
export const isRaster = ()=> st.RENDER==='raster';

// --- match starter: who throws first in a legged match (rig default; setup can override) ---
// Default is `bulloff_nearest`. Unknown values coerce to `bulloff_nearest` so a corrupt
// localStorage never strands a match start.
export function loadStarterMode(): string {
  let m = 'bulloff_nearest';
  try { m = localStorage.getItem('dt_starter_mode') || 'bulloff_nearest'; } catch(e){ /* storage blocked (private mode, site data off): the in-memory default stands*/ }
  if (m !== 'off' && m !== 'random' && m !== 'bulloff_nearest' && m !== 'bulloff_official') m = 'bulloff_nearest';
  return m;
}
export function saveStarterMode(m: string) {
  const v = (m === 'off' || m === 'random' || m === 'bulloff_nearest' || m === 'bulloff_official') ? m : 'bulloff_nearest';
  try { localStorage.setItem('dt_starter_mode', v); } catch(e){ /* storage blocked: the choice still applies to this page, it just is not remembered*/ }
}
export function onStarterModeChange(){
  const el = $('set-starter') as HTMLSelectElement | null;
  if(!el) return;
  saveStarterMode(el.value);
  syncSettingsUi();
}


// Frontend build stamp. Shown in the gear pane and test-pinned EQUAL to packaging VERSION —
// three rounds of perf fixes were judged on a tablet that may have been running a stale tab
// (hot-swaps don't bump the backend version, so the auto-reload never fires). Never again:
// which build a device runs must be readable off the screen.
// Injected at build time from packaging/ocd-core/VERSION (vite define __FE_BUILD__).
// It must stay a module-level `const` so the bundler can fold it into the ver-info
// string — test_frontend_build_stamp_matches_deb_version greps the built HTML for it.
const FE_BUILD: string = __FE_BUILD__
// _jsErrs is the runtime canary's counter; it stays in main and arrives through init().
let jsErrs: () => number = () => 0;

export function syncSettingsUi(){
  // Local names styleEl/confirmEl — never `st` (that is the app state bag).
  const styleEl=$('set-style') as HTMLInputElement, cf=$('set-confirm') as HTMLInputElement,
        hint=$('set-confirm-hint');
  if(!styleEl) return;
  // the TABLET's own style (the fallback), never the thrower's that st.CORR resolves to
  styleEl.value = st.CORR_TABLET.style;
  cf.value = st.CORR_TABLET.confirm;
  const tap = st.CORR_TABLET.style==='tap';
  cf.disabled = tap;
  hint.classList.toggle('hidden', !tap);
  cf.classList.toggle('opacity-40', tap);
  // the hosted page has no Player ID screen: there the tablet's style is the only one
  const corrNote=$('set-corr-note');
  if(corrNote) corrNote.classList.toggle('hidden', isHostedSession());
  const rend=$('set-render') as HTMLInputElement;
  if(rend) rend.value = st.RENDER;
  const starter=$('set-starter') as HTMLSelectElement | null;
  if(starter) starter.value = loadStarterMode();
}
export function onBoardRenderChange(){
  const r = ($('set-render') as HTMLInputElement).value;
  if(typeof cancelCrosshairEdit === 'function') cancelCrosshairEdit('pref');
  saveBoardRender(r);
  applyBoardRender();                 // live swap; the bake is async and keeps vector up meanwhile
  syncSettingsUi();
}
function openSettingsBody(){
  syncSettingsUi();
  beginSettings();       // one admin PIN for this visit
  resetPaneEdits();
  resetModelEdits();
  void refreshAdmins().then(() => { paintAdmins(); syncGuestLockUi(); });
  syncGuestLockUi();
  const vi=$('ver-info');
  const _jsErrs=jsErrs();
  if(vi) vi.textContent = 'fe '+FE_BUILD+' \u00b7 server '+(st.BACKEND_VER||'?')
      +(lastDragMeter()?' \u00b7 '+lastDragMeter():'')+(_jsErrs?' \u00b7 \u26a0 JS ERR \u00d7'+_jsErrs:'');
  showScreen('settings-pane');
  loadGroups();
  loadModels();          // registry fetch is async and may fail; the section renders either way
  loadDartroom();        // hidden unless this board is paired with ocdarts.com
  startDartroomLive();   // keeps the connection line current while the pane is open
  loadBackup();
  syncReplaceKey();
  loadCaller();
  void loadControl();
  void loadPhotos();
}
export function openSettings(){
  // Guest lock gates Settings itself — except the toggle lives inside Settings,
  // so a locked tablet still needs PIN before the gear opens.
  requestUnlock('settings', openSettingsBody);
}
export async function loadGroups(){
  const ul=$('grp-list'); if(!ul) return;
  const d=await req<{ groups?: any[] }>('/settings/groups');
  const rows=(d&&d.groups)||[];
  // Keep the leaderboard "Group" tab label in sync with the local display name (not the hash).
  if(rows.length){
    const active = rows.find((g: any) => g.hash === st.LB_GROUP_ID) || rows[0];
    st.LB_GROUP_ID = active.hash;
    st.LB_GROUP_NAME = active.name || '';
  } else {
    st.LB_GROUP_ID = '';
    st.LB_GROUP_NAME = '';
  }
  ul.innerHTML = rows.length? '' : '<li class="text-xs text-ink-faint">no board group (off)</li>';
  for(const g of rows){
    const li=document.createElement('li');
    li.className='flex items-center gap-2 text-sm bg-surface-2/60 rounded-theme px-3 py-2';
    // Primary: the local group label. Hash is a passphrase fingerprint, not a player id —
    // keep it small and titled, not next to the name as if it were a handle.
    const label = (g.name && String(g.name).trim()) || ('group '+g.hash.slice(0, 6));
    li.innerHTML = '<div class="flex flex-col min-w-0 flex-1">'
      + '<span class="font-bold truncate">' + esc(label) + '</span>'
      + '<span class="text-xs text-ink-faint font-mono" title="fingerprint of the shared passphrase — not a player id">id · '
      + esc(String(g.hash).slice(0, 8)) + '</span></div>';
    const x=document.createElement('button');
    x.className='text-ink-faint active:text-danger-text text-sm shrink-0'; x.textContent='leave';
    x.onclick=async()=>{ await req('/settings/groups/remove',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({hash:g.hash})}); st.LB_GROUP_ID=''; st.LB_GROUP_NAME=''; loadGroups(); };
    li.appendChild(x); ul.appendChild(li);
  }
}
export function closeSettings(){
  hideScreen('settings-pane');
  stopDartroomLive();
  endSettings(); // the admin session ends with the visit
}
/** After arming Guest lock from Settings: close the admin pane and stay on Play.*/
export function landOnLockedPlay(): void {
  landAfterArm(closeSettings, () => setView('play'));
}
export function onCorrectionPrefChange(){
  const next = {
    style: ($('set-style') as HTMLInputElement).value,
    confirm: ($('set-confirm') as HTMLInputElement).value,
  };
  if(next.style!=='tap' && next.style!=='crosshair') next.style='tap';
  if(next.confirm!=='timeout' && next.confirm!=='button') next.confirm='timeout';
  // Spec: pref change cancels any in-flight pending so state never mixes.
  if(typeof cancelCrosshairEdit === 'function') cancelCrosshairEdit('pref');
  st.CORR_TABLET = next;
  saveCorrectionPrefs(st.CORR_TABLET);
  applyPanMode();
  syncSettingsUi();
}

// Theme picker: dt_theme, applied via <html data-theme> (the head FOUC guard
// reads the same key at load). ring-2 / ring-accent-text are full literals so
// the purge scanner keeps them.
function wireTheme(): void {
  const box = $('set-theme'); if (!box) return;
  const paint = () => {
    const cur = currentTheme();
    box.querySelectorAll('button').forEach((b) => {
      const on = (b as HTMLElement).dataset.th === cur;
      b.classList.toggle('ring-2', on);
      b.classList.toggle('ring-accent-text', on);
    });
  };
  box.querySelectorAll('button').forEach((b) => {
    (b as HTMLElement).onclick = () => { setTheme((b as HTMLElement).dataset.th || ''); paint(); };
  });
  paint();
}

// Edge-glow toggle: dt_glow, default on. Same ring-highlight idiom as the theme picker.
function wireGlow(): void {
  const box = $('set-glow'); if (!box) return;
  const paint = () => {
    const cur = glowEnabled() ? 'on' : 'off';
    box.querySelectorAll('button').forEach((b) => {
      const on = (b as HTMLElement).dataset.glow === cur;
      b.classList.toggle('ring-2', on);
      b.classList.toggle('ring-accent-text', on);
    });
  };
  box.querySelectorAll('button').forEach((b) => {
    (b as HTMLElement).onclick = () => {
      setGlowEnabled((b as HTMLElement).dataset.glow === 'on'); paint();
    };
  });
  paint();
}

function guestLockMsg(text: string): void {
  const m = $('guest-lock-msg'); if (m) m.textContent = text;
}

function syncGuestLockUi(): void {
  const section = $('guest-lock-section');
  if (!section) return;
  if (isHostedSession()) {
    section.classList.add('hidden');
    return;
  }
  section.classList.remove('hidden');
  const board = boardProtected();
  const s = adminState();
  // the board's lock with a PIN on the board; else the tablet's own lock, which says so
  const on = board ? !!(s && s.lock_on_play) : isTabletLockArmed();
  const box = $('set-guest-lock') as HTMLInputElement | null;
  // refreshAdmins can land after the player already flipped the box
  if (box && !guestLockEdited) box.checked = on;
  const line = $('guest-lock-line');
  if (line) line.textContent = screenLockLine(s, isTabletLockArmed());
  const change = $('set-guest-pin-change');
  if (change) change.classList.toggle('hidden', board || !on);
  // a tablet lock left armed on a board that has a PIN now (set elsewhere, copied, or the move was
  // cancelled): it moves to the board here, with the old PIN once
  const move = $('set-guest-lock-move');
  if (move) move.classList.toggle('hidden', !(board && isTabletLockArmed()));
}

/** After a lock action the board's value is the one to show, even if the box was flipped.*/
function paintGuestLockFromBoard(): void {
  guestLockEdited = false;
  syncGuestLockUi();
}

async function moveTabletLock(): Promise<void> {
  const old = await askTabletPin();
  if (!old) { guestLockMsg('The old lock stays on this tablet only.'); return; }
  const r = await boardJson('/api/admin/v1/lock_on_play', { method: 'POST',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ on: true }) });
  if (!r.ok) { guestLockMsg(refusalText(r, 'The old lock stays on this tablet only.')); return; }
  clearTabletLock();
  await refreshAdmins();
  paintGuestLockFromBoard();
  guestLockMsg("This tablet's lock is the board's Lock on Play now.");
}

/** Lock on Play, the board's setting: an admin's PIN sets it (the session, or the pad).*/
async function setBoardLock(on: boolean): Promise<void> {
  const r = await boardJson('/api/admin/v1/lock_on_play', { method: 'POST',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ on }) });
  if (!r.ok) { guestLockMsg(refusalText(r, 'could not change the lock')); paintGuestLockFromBoard(); return; }
  await refreshAdmins();
  paintGuestLockFromBoard();
  guestLockMsg(on ? "Every screen of this board stays on Play" : 'Lock on Play is off');
  if (on) landOnLockedPlay();
}

function wireGuestLock(): void {
  const section = $('guest-lock-section');
  if (!section) return;
  if (isHostedSession()) {
    section.classList.add('hidden');
    return;
  }
  syncGuestLockUi();
  const box = $('set-guest-lock') as HTMLInputElement | null;
  if (box) {
    box.onchange = () => {
      guestLockEdited = true;
      if (boardProtected()) {
        const want = box.checked;
        box.checked = !want;
        void setBoardLock(want);
        return;
      }
      if (box.checked) {
        // Turning ON: choose + confirm a PIN, then stay on Play.
        box.checked = false;
        requestSetPin((pin) => {
          if (!armLock(pin)) { guestLockMsg('could not set PIN'); paintGuestLockFromBoard(); return; }
          guestLockMsg('Guest lock on — tablet stays on Play');
          paintGuestLockFromBoard();
          landOnLockedPlay();
        }, () => { paintGuestLockFromBoard(); });
        return;
      }
      // Turning OFF: current PIN required.
      box.checked = true;
      requestUnlock('disarm', (pin) => {
        if (!pin || !disarmLock(pin)) {
          guestLockMsg('could not turn off Guest lock');
          paintGuestLockFromBoard();
          return;
        }
        guestLockMsg('Guest lock off');
        paintGuestLockFromBoard();
      }, () => { paintGuestLockFromBoard(); });
    };
  }
  const moveBtn = $('set-guest-lock-move');
  if (moveBtn) moveBtn.onclick = () => { void moveTabletLock(); };
  const changeBtn = $('set-guest-pin-change');
  if (changeBtn) {
    changeBtn.onclick = () => {
      requestUnlock('change-pin', (oldPin) => {
        requestSetPin((pin) => {
          if (!oldPin || !changePin(oldPin, pin)) {
            guestLockMsg('could not change PIN');
            return;
          }
          guestLockMsg('PIN updated');
          paintGuestLockFromBoard();
        }, () => { paintGuestLockFromBoard(); });
      }, () => { paintGuestLockFromBoard(); });
    };
  }
}

function syncReplaceKey(){
  const section = $('replace-key-section');
  if (section) section.classList.toggle('hidden', isHostedSession());
}
function wireReplaceKey(){
  syncReplaceKey();
  const line = $('replace-key-line');
  if (line) line.textContent = REPLACE_BOARD_KEY;
  const ask = $('replace-key');
  const box = $('replace-key-confirm');
  const go = $('replace-key-go');
  const cancel = $('replace-key-cancel');
  const msg = $('replace-key-msg');
  if (ask) ask.onclick = () => {
    if (box) box.classList.remove('hidden');
    ask.classList.add('hidden');
    if (msg) msg.textContent = '';
  };
  if (cancel) cancel.onclick = () => {
    if (box) box.classList.add('hidden');
    if (ask) ask.classList.remove('hidden');
    if (msg) msg.textContent = '';
  };
  if (go) go.onclick = async () => {
    if (msg) msg.textContent = '';
    let said = 'Could not replace the board key.';
    try {
      const r = await adminFetch('/settings/replace-key', { method: 'POST' });
      if (r.ok) said = 'Board key replaced.';
    } catch { /* the pad or the board refused; the line above stands*/ }
    if (msg) msg.textContent = said;
    if (box) box.classList.add('hidden');
    if (ask) ask.classList.remove('hidden');
  };
}

// Add-ons come from GET /plugins/ui. This pane only draws a checkbox per entry the loader published.
function paintAddons(): void {
  const section = $('addons-section');
  const list = $('addons-list');
  const api = window.__OCD_EXT__;
  if (!section || !list) return;
  const items = api ? api.list() : [];
  section.classList.toggle('hidden', items.length === 0);
  list.replaceChildren();
  for (const ext of items) {
    const row = document.createElement('label');
    row.className = 'flex items-center gap-3 py-1';
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.className = 'w-5 h-5 rounded-theme';
    box.checked = api.isEnabled(ext.id);
    box.addEventListener('change', () => { api.setEnabled(ext.id, box.checked); });
    const name = document.createElement('span');
    name.className = 'text-sm';
    name.textContent = ext.label;
    row.append(box, name);
    list.append(row);
  }
}

function wireAddons(): void {
  paintAddons();
  window.addEventListener('ocd:ext-list', paintAddons);
}

export function init(opts: { jsErrs: () => number }): void {
  jsErrs = opts.jsErrs;
  wireTheme();
  wireGlow();
  wireGuestLock();
  wireReplaceKey();
  initAdmins({ onChange: syncGuestLockUi });
  const pane = $('settings-pane');
  if (pane) pane.addEventListener('pointerdown', touch);      // a tap keeps the admin session alive
  // a short typed passphrase is warned about, never refused
  $('grp-pass').oninput=()=>{
    const w=passphraseWarning((($('grp-pass') as HTMLInputElement).value||''));
    $('grp-warn').textContent=w; $('grp-warn').classList.toggle('hidden', !w);
  };
  $('grp-join').onclick=async()=>{
    const pass=(($('grp-pass') as HTMLInputElement).value||'').trim();
    if(!pass){ $('grp-msg').textContent='enter the secret passphrase you agreed with your mates'; return; }
    const label=(($('grp-name') as HTMLInputElement).value||'').trim();
    const out=await boardJson<{ hash?: string; name?: string | null }>('/settings/groups',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({passphrase:pass, name:label})});
    const row=out.ok ? out.body : null;
    if(!out.ok && out.status!==0){ $('grp-msg').textContent=refusalText(out, 'could not join — try again'); return; }
    if(row&&row.hash){
      const shown = (row.name && String(row.name).trim()) || label || 'group';
      $('grp-msg').textContent = 'joined «' + shown + '» — every new game on this board counts for it';
      ($('grp-pass') as HTMLInputElement).value=''; ($('grp-name') as HTMLInputElement).value='';
      st.LB_GROUP_ID=row.hash; st.LB_GROUP_NAME=row.name||label||'';
      loadGroups();
    }
    else $('grp-msg').textContent='could not join — try again';
  };
  $('settings').onclick = openSettings;
  // Same pane from the screens you see BEFORE a game: the start/mode menu, the player-setup
  // step and Play's options. The original ⚙ is on the in-game screen, i.e. unreachable until you are
  // already playing — which is the wrong moment to be choosing a correction style or a model.
  for(const id of ['start-settings','setup-settings','play-opts-settings']){
    const b = $(id); if(b) b.onclick = openSettings;
  }
  $('settings-close').onclick = closeSettings;
  const unlinkBtn = $('control-unlink'); if (unlinkBtn) unlinkBtn.onclick = () => { void onUnlink() };
  initModels();
  initDartroom();
  $('set-style').onchange = onCorrectionPrefChange;
  applyPanMode();   // express the saved camera at startup — HERE, once the board svg exists
  $('set-confirm').onchange = onCorrectionPrefChange;
  $('set-render').onchange = onBoardRenderChange;
  applyBoardRender();   // express the SAVED renderer at startup, same reasoning as applyPanMode
  const starterEl = $('set-starter');
  if(starterEl) starterEl.onchange = onStarterModeChange;
  wirePaneEdits();
  const saveBackup = $('backup-save');
  if(saveBackup) saveBackup.onclick = () => { void saveBackupDir(false); };
  const exportBackupBtn = $('backup-export');
  if(exportBackupBtn) exportBackupBtn.onclick = () => { void exportNow(); };
  const keysBox = $('backup-keys') as HTMLInputElement | null;
  if(keysBox) keysBox.onchange = () => showKeyBox(keysBox.checked);
  const nudgeGo = $('ids-nudge-go');
  if(nudgeGo) nudgeGo.onclick = () => { startKeyBackup(); };
  const nudgeLater = $('ids-nudge-later');
  if(nudgeLater) nudgeLater.onclick = () => { void idsNudgeLater(); };
  wireCaller();
  wireAddons();
  wirePhotos();
}

function photosMsg(text: string): void {
  const el = $('set-photos-msg');
  if (el) el.textContent = text;
}

let _globalWithoutPhotos = false;   // the stats server's last answer for this board

async function loadPhotos(): Promise<void> {
  const card = $('photos-section');
  const none = $('photos-none');
  const box = $('set-photos') as HTMLInputElement | null;
  const hint = $('set-photos-hint');
  const note = $('set-photos-note');
  if (!card || !box || !hint) return;
  const hosted = photoHosted();
  if (!hosted.ask) {
    card.classList.add('hidden');
    if (none) none.classList.add('hidden');
    return;
  }
  const v = await req<PhotoView>('/settings/photos');
  if (!v) { card.classList.add('hidden'); if (none) none.classList.add('hidden'); return; }
  const row = photoRow(v);
  card.classList.toggle('hidden', !row.show);
  if (none) {
    none.textContent = row.line;
    none.classList.toggle('hidden', v.stats_server !== false);
  }
  box.checked = v.send_dart_photos !== false;
  box.disabled = !!v.fixed;
  _globalWithoutPhotos = v.global_without_photos === true;
  hint.textContent = photoHint(box.checked, _globalWithoutPhotos);
  if (note) note.textContent = row.show ? row.line : '';
}

function wirePhotos(): void {
  const box = $('set-photos') as HTMLInputElement | null;
  if (!box) return;
  box.onchange = async () => {
    const hint = $('set-photos-hint');
    const was = !box.checked;
    if (hint) hint.textContent = photoHint(box.checked, _globalWithoutPhotos);
    photosMsg('');
    try {
      const r = await adminFetch('/settings/photos', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ send_dart_photos: box.checked }),
      });
      if (!r.ok) {
        box.checked = was;
        if (hint) hint.textContent = photoHint(box.checked, _globalWithoutPhotos);
        photosMsg('Could not save the photo choice.');
        return;
      }
    } catch {
      box.checked = was;
      if (hint) hint.textContent = photoHint(box.checked, _globalWithoutPhotos);
      photosMsg('Could not save the photo choice.');
      return;
    }
    void loadPhotos();
  };
}

// --- caller (board file <out_dir>/caller.json — never localStorage) -----------------------------
// #caller-msg holds the last 422. loadCaller repaints the controls and must not touch it.
let callerGen = 0

type CallerPiReport = { running?: boolean; sink?: string | null } | null
type CallerView = {
  mode?: string
  volume?: number
  each_dart?: boolean
  online?: boolean
  pi_user?: string
  voice_installed?: boolean
  voice?: string
  voices?: VoiceEntry[]
  pi?: CallerPiReport
}

function callerStatusText(body: CallerView): string {
  if (!body.voice_installed) return 'Voice not installed'
  // The Pi's speaker only matters when the Pi plays (Tablet mode said
  // "No speaker found on the board" while the tablet called fine).
  if (body.mode === 'off') return 'Caller off'
  if (body.mode === 'tablet') return 'Calls play on this tablet'
  const pi = body.pi
  const sink = pi && typeof pi.sink === 'string' ? pi.sink : ''
  if (!pi || pi.running !== true || sink === '') return 'No speaker found on the board'
  return sink
}

function showCallerEcho(mode: string): void {
  const echo = $('caller-echo')
  if (!echo) return
  echo.classList.toggle('hidden', mode !== 'both')
}

/** The Voice choice: only the voices installed on this board, and only when there are two
 *  (never a choice the board ignores).*/
function paintCallerVoices(body: CallerView): void {
  const row = $('caller-voice-row'), sel = $('caller-voice') as HTMLSelectElement | null
  if (!row || !sel) return
  const list = Array.isArray(body.voices) ? body.voices : []
  const keep = callerEdited.voice ? sel.value : ''
  row.classList.toggle('hidden', list.length < 2)
  sel.innerHTML = list.map(v => '<option value="' + esc(v.key) + '">' + esc(v.label) + '</option>').join('')
  if (callerEdited.voice && keep) sel.value = keep
  else if (body.voice) sel.value = body.voice
  // a synthetic voice says how it was made, under the choice (EU AI Act; Soundpack v2)
  const ai = $('caller-voice-ai')
  const paintAi = () => {
    if (!ai) return
    const line = list.length >= 2 ? aiLineFor(list, sel.value) : ''
    ai.textContent = line
    ai.classList.toggle('hidden', !line)
  }
  paintAi()
  sel.oninput = paintAi
}

function paintCaller(body: CallerView): void {
  const mode = $('caller-mode') as HTMLSelectElement | null
  if (mode && body.mode && !callerEdited.mode) mode.value = body.mode
  showCallerEcho(mode ? mode.value : '')
  paintCallerVoices(body)
  const vol = $('caller-volume') as HTMLInputElement | null
  if (vol && typeof body.volume === 'number' && !callerEdited.volume) vol.value = String(body.volume)
  const each = $('caller-each') as HTMLInputElement | null
  if (each && !callerEdited.each_dart) each.checked = !!body.each_dart
  const online = $('caller-online') as HTMLInputElement | null
  if (online && !callerEdited.online) online.checked = !!body.online
  const user = $('caller-pi-user') as HTMLInputElement | null
  if (user && !callerEdited.pi_user) user.value = body.pi_user || ''
  const status = $('caller-status')
  if (status) status.textContent = callerStatusText(body)
}

export async function loadCaller(): Promise<void> {
  const gen = ++callerGen
  const out = await boardJson<CallerView>('/caller/settings')
  if (gen !== callerGen || !out.ok || !out.body) return
  paintCaller(out.body)
}

function callerPatch(key: string): Record<string, string | number | boolean> | null {
  if (key === 'mode') {
    const el = $('caller-mode') as HTMLSelectElement | null
    return el ? { mode: el.value } : null
  }
  if (key === 'voice') {
    const el = $('caller-voice') as HTMLSelectElement | null
    return el && el.value ? { voice: el.value } : null
  }
  if (key === 'volume') {
    const el = $('caller-volume') as HTMLInputElement | null
    return el ? { volume: Number(el.value) } : null
  }
  if (key === 'each_dart') {
    const el = $('caller-each') as HTMLInputElement | null
    return el ? { each_dart: el.checked } : null
  }
  if (key === 'online') {
    const el = $('caller-online') as HTMLInputElement | null
    return el ? { online: el.checked } : null
  }
  if (key === 'pi_user') {
    const el = $('caller-pi-user') as HTMLInputElement | null
    return el ? { pi_user: (el.value || '').trim() } : null
  }
  return null
}

function setCallerMsg(text: string): void {
  const msg = $('caller-msg')
  if (msg) msg.textContent = text
}

export async function onCallerChange(key: string): Promise<void> {
  const patch = callerPatch(key)
  if (!patch) return
  if (key === 'mode') showCallerEcho(String(patch.mode))
  const out = await boardPost('/caller/settings', patch)
  // the save (or the refusal) is the board's value again: the next paint may write this field
  if (key in callerEdited) callerEdited[key as keyof typeof callerEdited] = false
  if (!out.ok) {
    setCallerMsg(typeof out.detail === 'string' ? out.detail : '')
    await loadCaller()
    return
  }
  setCallerMsg('')
  await loadCaller()
}

function wireCaller(): void {
  const mode = $('caller-mode')
  if (mode) mode.onchange = () => { void onCallerChange('mode') }
  const voice = $('caller-voice')
  if (voice) voice.onchange = () => { void onCallerChange('voice') }
  const vol = $('caller-volume')
  if (vol) vol.onchange = () => { void onCallerChange('volume') }
  const each = $('caller-each')
  if (each) each.onchange = () => { void onCallerChange('each_dart') }
  const online = $('caller-online')
  if (online) online.onchange = () => { void onCallerChange('online') }
  const user = $('caller-pi-user')
  if (user) user.onchange = () => { void onCallerChange('pi_user') }
  $('caller-callouts-row')?.classList.toggle('hidden', !calloutsOffered())
  const own = $('caller-callouts')
  if (own) own.onclick = () => {
    void openCallouts(parseLineup(localStorage.getItem(PLAY_LINEUP_KEY)), () => { void loadCaller() })
  }
}

// --- local backup folder (server-side: the daily timer cannot see the tablet) -------------------
const _MONTHS = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
type BackupArchive = {
  name: string
  games?: number | null
  throws?: number | null
  created_ts?: string | null
  keys?: 'plain' | 'sealed' | null
  rig_id?: string | null
  unreadable?: boolean
};
type BackupState = {
  dir: string; daily: boolean; dir_ok?: boolean; dir_error?: string; archives?: BackupArchive[]
  /** The one-time "back up your players' IDs once" line; absent on an older board. */
  ids_nudge?: boolean
  /** True when this board holds a consent pass.*/
  consent_passes?: boolean
};
type ImportIds = { continued?: string[]; newer_key_backup?: boolean; kept_newer?: string[] };
type ExportKeys = {
  rig_id: string; sealed: boolean; board_key: boolean; pairing: boolean; players: number
  board_key_in_config: boolean
};
type ImportKeys = {
  action: 'same' | 'restore' | 'set_config'; rig_id: string; board_key: boolean
  pairing: boolean; players: number; restart: boolean; config_token_wins: boolean
  pending_uploads?: number
};
let backupBusy = false;
let backupGen = 0;
// Set on input so a GET that returns after the player typed cannot put the stored value back.
let backupDirEdited = false;
let backupDailyEdited = false;
let guestLockEdited = false;
const callerEdited = {
  mode: false, voice: false, volume: false, each_dart: false, online: false, pi_user: false,
};

function resetPaneEdits(): void {
  backupDirEdited = false;
  backupDailyEdited = false;
  guestLockEdited = false;
  callerEdited.mode = false;
  callerEdited.voice = false;
  callerEdited.volume = false;
  callerEdited.each_dart = false;
  callerEdited.online = false;
  callerEdited.pi_user = false;
}

function markCallerEdited(key: keyof typeof callerEdited): void {
  callerEdited[key] = true;
}

function wirePaneEdits(): void {
  const dir = $('backup-dir');
  if (dir) dir.addEventListener('input', () => { backupDirEdited = true; });
  const daily = $('backup-daily');
  if (daily) {
    daily.addEventListener('input', () => { backupDailyEdited = true; });
    daily.addEventListener('change', () => { backupDailyEdited = true; });
  }
  const mode = $('caller-mode');
  if (mode) mode.addEventListener('input', () => { markCallerEdited('mode'); });
  const voice = $('caller-voice');
  if (voice) voice.addEventListener('input', () => { markCallerEdited('voice'); });
  const vol = $('caller-volume');
  if (vol) vol.addEventListener('input', () => { markCallerEdited('volume'); });
  const each = $('caller-each');
  if (each) each.addEventListener('input', () => { markCallerEdited('each_dart'); });
  const online = $('caller-online');
  if (online) online.addEventListener('input', () => { markCallerEdited('online'); });
  const user = $('caller-pi-user');
  if (user) user.addEventListener('input', () => { markCallerEdited('pi_user'); });
}

function backupMsg(text: string): void {
  const el = $('backup-msg'); if (el) el.textContent = text;
}

function formatWhen(ts: string | null | undefined): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(ts || '');
  if (!m) return '';
  const month = _MONTHS[Number(m[2]) - 1];
  if (!month) return '';
  return Number(m[3]) + ' ' + month + ' ' + m[1];
}


function archiveLabel(a: BackupArchive): string {
  const when = formatWhen(a.created_ts);
  const games = (a.games == null) ? '' : gamesLabel(a.games);
  const keys = a.keys === 'sealed' ? 'keys of ' + (a.rig_id || '?') + ', locked'
    : a.keys === 'plain' ? 'keys of ' + (a.rig_id || '?') : '';
  if (a.unreadable) return a.name + ' — the board cannot read this file (see Import)';
  return [games, when, keys].filter(Boolean).join(', ') || a.name;
}

function showKeyBox(on: boolean): void {
  const box = $('backup-keys-box'); if (!box) return;
  box.classList.toggle('hidden', !on);
  box.classList.toggle('flex', on);
}

function keyPassword(): string {
  return (($('backup-pass') as HTMLInputElement | null)?.value || '');
}

function clearKeyPassword(): void {
  const el = $('backup-pass') as HTMLInputElement | null; if (el) el.value = '';
}

function folderProblem(state: BackupState): string {
  return state.dir_error || 'that folder is not there, or this board cannot write to it';
}

function exportKeysText(k: ExportKeys): string {
  const what: string[] = [];
  if (k.board_key) what.push('board key');
  if (k.pairing) what.push('dart-room pairing');
  if (k.players) what.push(k.players + (k.players === 1 ? ' player key' : ' player keys'));
  let s = what.length ? ' with ' + what.join(', ') + (k.sealed ? ' (locked)' : ' (NOT locked)') : ' (no keys found)';
  if (!k.board_key && k.board_key_in_config)
    s += '. The board key is set in config.env and is not in the file';
  return s;
}

function importKeysText(k: ImportKeys): string {
  if (k.action === 'set_config')
    return ' Player keys are back. This board is configured as a different board: set DT_RIG_ID='
      + k.rig_id + ' in /etc/ocd-core/config.env, restart, and import again for the board key.';
  let s = ' Keys are back for ' + k.rig_id + '.';
  if (k.restart) s += ' Restart the trainer to finish.';
  if (k.action === 'restore') s += ' After the restart it uploads as ' + k.rig_id + ' again.';
  if (k.pending_uploads)
    s += ' ' + k.pending_uploads + ' uploads waiting under the old id will be refused and stay on the board.';
  if (k.config_token_wins) s += ' Note: DT_CENTRAL_TOKEN in config.env still wins over the restored key.';
  return s + ' Keep the old card offline.';
}

/** How many backups the list shows before "show all" (v61: a long list pushed "got it" off the page).*/
const ARCHIVES_SHOWN = 7;
let archivesAll = false;      // "show all" was tapped; stays for this page, a reload folds it again

function renderArchives(all: BackupArchive[]): void {
  const ul = $('backup-list'); if (!ul) return;
  ul.innerHTML = '';
  // Newest first is the server's order. Folding is display only: no archive is touched.
  const rows = archivesAll ? all : all.slice(0, ARCHIVES_SHOWN);
  if (!rows.length) {
    const li = document.createElement('li');
    li.className = 'text-xs text-ink-faint';
    li.textContent = 'no backups in this folder yet';
    ul.appendChild(li);
    return;
  }
  for (const a of rows) {
    const li = document.createElement('li');
    li.className = 'flex items-center gap-2 text-sm bg-surface-2/60 rounded-theme px-3 py-2';
    const span = document.createElement('span');
    span.className = 'flex-1 min-w-0';
    const label = archiveLabel(a);
    span.textContent = label;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'text-sm shrink-0 px-3 py-1 rounded-theme bg-surface-3 active:bg-surface-2';
    btn.textContent = 'Import';
    btn.onclick = () => { void importArchive(a.name, label, a.keys || null); };
    li.appendChild(span);
    li.appendChild(btn);
    ul.appendChild(li);
  }
  if (all.length > ARCHIVES_SHOWN) {
    const li = document.createElement('li');
    const more = document.createElement('button');
    more.type = 'button';
    more.id = 'backup-more';
    more.className = 'w-full text-xs text-ink-muted py-2 rounded-theme active:bg-surface-2';
    more.textContent = archivesAll ? 'show only the newest ' + ARCHIVES_SHOWN
                                   : 'show all ' + all.length + ' backups';
    more.onclick = () => { archivesAll = !archivesAll; renderArchives(all); };
    li.appendChild(more);
    ul.appendChild(li);
  }
}

/** The one-time line at the top of Settings, shown while the board says so.*/
function renderIdsNudge(state: { ids_nudge?: boolean } | null | undefined): void {
  const box = $('ids-nudge'); if (!box) return;
  const on = idsNudgeShown(state);
  box.classList.toggle('hidden', !on);
  if (!on) return;
  const title = $('ids-nudge-title'); if (title) title.textContent = IDS_NUDGE_TITLE;
  const text = $('ids-nudge-text'); if (text) text.textContent = IDS_NUDGE_TEXT;
}

/** Back up now: the Backup card with the player keys ticked, ready for a password and Export now.*/
function startKeyBackup(): void {
  const box = $('backup-keys') as HTMLInputElement | null;
  if (box) box.checked = true;
  showKeyBox(true);
  $('backup-section')?.scrollIntoView({ block: 'start' });
  ($('backup-pass') as HTMLInputElement | null)?.focus();
}

async function idsNudgeLater(): Promise<void> {
  const out = await boardPost<{ ids_nudge?: boolean }>('/backup/nudge', { answer: 'not_now' });
  renderIdsNudge(out.ok && out.body ? out.body : { ids_nudge: false });
}

async function loadBackup(): Promise<void> {
  if (!$('backup-section')) return;
  const gen = ++backupGen;
  // board-made Player IDs live only here until backed up: say what backs them up
  const ids = $('backup-ids-line');
  if (ids) ids.textContent = BACKUP_SCREEN_LINE;
  const noKeys = $('backup-daily-no-keys');
  if (noKeys) noKeys.textContent = DAILY_NO_KEYS;         // said plainly
  const consent = $('backup-consent-note');
  if (consent) consent.classList.add('hidden');
  const out = await boardJson<BackupState>('/backup');
  if (gen !== backupGen) return;
  renderIdsNudge(out.ok ? out.body : null);
  if (!out.ok || !out.body) {
    backupMsg(out.detail || 'could not read backup settings');
    return;
  }
  const dir = $('backup-dir') as HTMLInputElement | null;
  const daily = $('backup-daily') as HTMLInputElement | null;
  if (dir && !backupDirEdited) dir.value = out.body.dir || '';
  if (daily && !backupDailyEdited) daily.checked = !!out.body.daily;
  if (consent) {
    consent.textContent = CONSENT_BACKUP_NOTE;
    consent.classList.toggle('hidden', !out.body.consent_passes);
  }
  renderArchives(out.body.archives || []);
  if (out.body.dir && out.body.dir_ok === false)
    backupMsg(folderProblem(out.body));
}

async function saveBackupDir(quiet: boolean): Promise<boolean> {
  const dir = (($('backup-dir') as HTMLInputElement | null)?.value || '').trim();
  const daily = !!($('backup-daily') as HTMLInputElement | null)?.checked;
  const out = await boardPost<BackupState>('/backup', { dir, daily });
  if (!out.ok || !out.body) {
    backupMsg(out.detail || 'could not save the folder');
    return false;
  }
  renderArchives(out.body.archives || []);
  if (!quiet) backupMsg(dir ? 'folder saved' : 'daily backup waits until a folder is set');
  if (out.body.dir && out.body.dir_ok === false)
    backupMsg(folderProblem(out.body));
  return true;
}

async function exportNow(): Promise<void> {
  if (backupBusy) return;
  backupBusy = true;
  try {
    backupMsg('saving…');
    if (!await saveBackupDir(true)) return;
    const keys = !!($('backup-keys') as HTMLInputElement | null)?.checked;
    const password = keys ? keyPassword() : '';
    if (keys && !password && !window.confirm('Write the keys WITHOUT a password? Anyone who gets the file can use them.'))
      return;
    backupMsg('writing backup…');
    const out = await boardPost<{ name: string; games: number; keys?: ExportKeys }>(
      '/backup/export', keys ? { keys: true, password } : {});
    if (!out.ok || !out.body) {
      backupMsg(out.detail || 'export failed');
      return;
    }
    clearKeyPassword();
    backupMsg('wrote ' + out.body.name + ' (' + gamesLabel(out.body.games) + ')'
      + (out.body.keys ? exportKeysText(out.body.keys) : ''));
    await loadBackup();
  } finally {
    backupBusy = false;
  }
}

async function importArchive(name: string, label: string, keys: 'plain' | 'sealed' | null): Promise<void> {
  if (backupBusy) return;
  const password = keys === 'sealed' ? keyPassword() : '';
  if (keys === 'sealed' && !password) {
    const box = $('backup-keys') as HTMLInputElement | null;
    if (box) box.checked = true;
    showKeyBox(true);
    backupMsg('this backup\'s keys are locked: type its key password above, then tap Import again');
    return;
  }
  const q = importAsk(keys ? 'It also puts back the board key, the dart-room pairing and the player keys. ' : null);
  if (!window.confirm(q + (label ? '\n\n' + label : ''))) return;
  backupBusy = true;
  try {
    backupMsg('importing…');
    const out = await boardPost<{ keys?: ImportKeys, ids?: ImportIds, left_out?: LeftOut }>(
      '/backup/import', password ? { name, password } : { name });
    if (!out.ok) {
      backupMsg(out.detail || 'import failed');
      return;
    }
    clearKeyPassword();
    backupMsg('imported ' + (label || name) + ' — the previous copies are still on the board.'
      + (out.body?.keys ? importKeysText(out.body.keys) : '') + importIdsLine(out.body?.ids)
      + importLeftOutLine(out.body?.left_out));
    await loadBackup();
  } finally {
    backupBusy = false;
  }
}
