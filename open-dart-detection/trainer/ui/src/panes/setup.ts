/**
 * The Trainer's game setup: the pane between picking a mode and /game/new. It seats ONE player;
 * a game for several starts in Play (panes/play).
 *
 * ONE renderer for every game mode.
 * What a mode asks is data in lib/setup_schema — per-player answers and rows, options from four
 * control kinds, and how the answers become the config. This file draws the Player card and
 * the Game card from that data, and the Start bar. Play's options sheet draws the same data; the two
 * keep their own memory.
 *
 * Starting a game hands control back to the core loop (app/render, app/visit — plain
 * imports). What lives in panes/start and panes/play, which import this module, arrives through
 * bindSetupHooks().
*/

import { type IdStatus, closedName, signedIn, slotIdLabel } from '../lib/player_status'
import { guestClockAttrs, markGuestClock } from '../lib/guest_clock'
import { openGuestPane } from './guest'
import { $, esc } from '../lib/dom'
import { hideScreen, showScreen } from '../app/panes'
import { boardPost, rosterPlayers, said } from '../lib/api'
import { adminFetch } from '../lib/admin_fetch'
import { st } from '../lib/state'
import { LABELS, BOARD_LABELS } from '../lib/labels'
import { zoomReset } from '../lib/board'
import { PICKER_COLORS, accent, checkoutStyle, normName } from '../lib/colors'
import { validPlayer, refreshUserChip, photoToJpegBase64, openPlayerIdFor, openKeyConfirmFor, openResidentApprovalFor } from './users'
import { isHostedSession, mergeHostedPlayer } from '../lib/online/hosted_player'
import { idPopHtml } from '../lib/player_id'
import { loadStarterMode } from './settings'
import { showHelp } from './help'
import { startWithAnswers } from './sharing'
import { kickPoll } from '../app/poll'
import { renderView } from '../app/render'
import { clearDarts } from '../app/visit'
import { boardFetch } from '../lib/transport'
import { liveScanAvailable, scanFailedText, scanLive } from '../lib/live_scan'
import {
  setupFor, allOpts, initialValues, shown, playerRows, coerce, presetValues, presetSeats,
  seatOpts, seatAnswers, settle, shownChoices,
} from '../lib/setup_schema'
import type { ModeSetup, Opt, SeatOpt, SeatValues, Values, Ctx } from '../lib/setup_schema'
import { withOrigin } from '../lib/play_lineup'
export { parseRoutes } from '../lib/setup_schema'

export type SetupHooks = {
  renderStartMsg: (v: any, fallback: string) => void
  /** panes/start: a game may start from this page.*/
  canStartFromHere: () => boolean
  /** Show Play's home (setup is hidden already).*/
  openPlay: () => void
}
let hooks: SetupHooks | null = null
export function bindSetupHooks(h: SetupHooks): void { hooks = h }
function hooksOrThrow(): SetupHooks {
  if (!hooks) throw new Error('panes/setup: bindSetupHooks() was not called')
  return hooks
}

// ── the pane's state: which mode, who plays, the answers ─────────────────────────────────
let SETUP_MODE = ''
let SETUP: ModeSetup = setupFor('')
let VALUES: Values = {}
let SEATS: SeatValues = {}                // the player's own answers (X01's Finish)
/** The card shows the name field and the roster chips. Otherwise a valid name is the compact row
 *  "colour · name · from home · ID · Change": the home already picked the player, so setup shows it
 *  instead of asking again.*/
let EDITING = false
let ROSTER: any[] = []
/** name (lower-case) -> that player's ID status on this board. Filled by refreshClaims().*/
const STATUS: Record<string, IdStatus> = {}
const isSignedIn=(n:string)=>signedIn(STATUS[(n||'').trim().toLowerCase()])
const ctx = (): Ctx => ({ n: 1, values: VALUES, seats: SEATS })
const stored = (k: string): string | null => { try { return localStorage.getItem(k) } catch (e) { return null } }

/** How the result screen's practice button opens setup.*/
export type SetupOpts = {
  /** The card opens on this player, not on the tablet's home player. Spelled as the roster
   *  spells the name (stats keys are lower case, a typed name may not be).*/
  player?: string
  /** The screen setup is opened from. It goes away in the turn setup comes up, which is what
   *  makes Cancel, Escape and the back key return to it (app/pane_nav).*/
  from?: string
  /** Start does not overwrite what this tablet remembers for the mode's options.*/
  keepStored?: boolean
}
let OPENED: SetupOpts = {}
/** The name the card opens on.*/
const firstName = (): string => (OPENED.player || ($('name') as HTMLInputElement).value || '').trim()

export async function showSetup(mode, preset?: Record<string, unknown>, opts: SetupOpts = {}){
  OPENED=opts;
  // A game of several players opens as the plain game for one: its own answers belong to a game
  // that starts in Play, and so do its players. A 501 match is always one.
  const match=mode==='match501';
  if(match) mode='x01';
  if(match || (preset && Array.isArray(preset.players) && preset.players.length>1)) preset=undefined;
  SETUP_MODE=mode; SETUP=setupFor(mode);
  SEATS=presetSeats(SETUP, preset); EDITING=false;
  // The name re-seeds from the home's player: one left in the DOM from the previous setup
  // showed as "the player from home".
  $('setup-slots').innerHTML='';
  // the starter's default is the one chosen in Settings, not a constant of the mode
  // a recent game's card passes its own settings: they win over the stored ones 
  VALUES=initialValues(SETUP, stored, { starter: loadStarterMode(), ...presetValues(SETUP, preset) });
  mirrorAll();
  say('');
  // Never clobber a good roster with a failed fetch, and retry once when empty: a deb update
  // auto-reloads the page on version change, and opening setup within seconds of that races the
  // trainer's boot — the fetch refuses, and an empty catch left ONLY the default "player" in the
  // dropdown until a manual reload (three restarts that night).
  { const _r=(await rosterPlayers())||[]; if(_r.length){ ROSTER=_r; ingestCheckout(ROSTER); } }
  if(!ROSTER.length){ setTimeout(async()=>{ const _r=(await rosterPlayers())||[];
    if(_r.length){ ROSTER=mergeHostedPlayer(_r); ingestCheckout(ROSTER); renderSetup(); } }, 1500); }
  ROSTER=mergeHostedPlayer(ROSTER);
  if(opts.player){
    const k=opts.player.trim().toLowerCase();
    const hit=ROSTER.find(p=>String(p.name||'').trim().toLowerCase()===k);
    if(hit) OPENED={ ...opts, player: String(hit.name) };
  }
  renderSetup();
  if(opts.from) hideScreen(opts.from);
  showScreen('setup-pane');
}

/** The line above Start. `err` = something to fix (danger colour); otherwise progress or a
 *  confirmation. Cleared by the next answer (wired once in init), so it never goes stale.*/
function say(text: string, err = false){
  const el=$('setup-msg'); el.textContent=text; el.classList.toggle('is-err', err && !!text);
}
function paintTitle(){
  $('setup-title').textContent = SETUP.title ? SETUP.title(ctx())
    : (BOARD_LABELS[SETUP_MODE]||LABELS[SETUP_MODE]||SETUP_MODE);
}
/** Options that feed shared state (the leaderboard opens on the variant just played).*/
function mirrorAll(){
  for(const o of allOpts(SETUP)) if(o.mirror) (st as any)[o.mirror]=VALUES[o.id];
}
function ingestCheckout(rows: {name?: string, checkout?: string}[]){
  for(const p of rows){
    const s=p.checkout;
    if(s==='d16' || s==='d20' || s==='aggressive') st.PLAYER_CHECKOUT[normName(p.name||'')]=s;
  }
}

/** One answer of a segmented control: a radio in a radiogroup, filled when chosen.*/
function radio(label: string, attrs: string, on: boolean, title = ''): string {
  return '<button type="button" role="radio" aria-checked="'+on+'" '+attrs+(on?' class="on"':'')
    +(title?' title="'+title+'"':'')+'>'+label+'</button>';
}
// ── the four controls ────────────────────────────────────────────────────────────────────
function optHtml(o: Opt): string {
  const c=ctx(), v=VALUES[o.id];
  const note='<div class="su-note" id="setup-'+o.id+'-note">'+esc(o.note?o.note(c):'')+'</div>';
  const unit=o.unit?'<span class="su-unit">'+esc(o.unit)+'</span>':'';
  if(o.kind==='seg'){
    return '<div class="su-row"><span class="su-lbl">'+esc(o.label)+'</span>'
      +'<div class="su-seg" role="radiogroup" aria-label="'+esc(o.label)+'" data-opt="'+o.id+'"'+(o.wrap?' data-wrap="1"':'')+'>'
      +shownChoices(o, c).map(ch=>radio(esc(ch.label), 'data-v="'+esc(String(ch.v))+'"', String(ch.v)===String(v))).join('')
      +'</div>'+unit+'</div>'+note;
  }
  if(o.kind==='step'){
    return '<div class="su-row"><span class="su-lbl">'+esc(o.label)+'</span><div class="su-step">'
      +'<button type="button" id="setup-'+o.id+'-dec" data-step="'+o.id+'" data-d="-1" aria-label="'+esc(o.label)+': one fewer"'
      +(Number(v)<=o.min?' disabled':'')+'>−</button>'
      +'<span id="setup-'+o.id+'-val" role="status" aria-label="'+esc(o.label)+'">'+esc(String(v))+'</span>'
      +'<button type="button" id="setup-'+o.id+'-inc" data-step="'+o.id+'" data-d="1" aria-label="'+esc(o.label)+': one more"'
      +(Number(v)>=o.max?' disabled':'')+'>+</button>'
      +'</div>'+unit+'</div>'+note;
  }
  if(o.kind==='toggle'){
    const can=!o.enabled || o.enabled(c);       // locked = shown off, whatever was wished
    return '<label class="su-row su-toggle'+(can?'':' is-locked')+'"><span>'+esc(o.label)+'</span>'
      +'<input type="checkbox" role="switch" class="su-switch" id="setup-'+o.id+'" data-toggle="'+o.id+'"'
      +(v && can?' checked':'')+(can?'':' disabled')+'></label>'+note;
  }
  return '<label class="su-text"><span>'+esc(o.label)+'</span>'
    +'<input id="setup-'+o.id+'-in" data-text="'+o.id+'" inputmode="text" autocomplete="off" placeholder="'
    +esc(o.placeholder)+'" value="'+esc(String(v||''))+'"></label>'+note;
}
function setValue(id: string, raw: unknown){
  const o=allOpts(SETUP).find(x=>x.id===id); if(!o) return;
  VALUES[id]=coerce(o, raw);
  if(o.mirror) (st as any)[o.mirror]=VALUES[id];
}
function renderOpts(){
  Object.assign(VALUES, settle(SETUP, ctx()));   // a choice no longer offered falls back to its default
  const c=ctx();
  const vis=shown(allOpts(SETUP), c);
  $('setup-game').classList.toggle('hidden', !vis.length);
  const el=$('setup-game-opts'); el.innerHTML=vis.map(optHtml).join('');
  for(const b of el.querySelectorAll<HTMLElement>('.su-seg[data-opt]>button'))
    b.onclick=()=>{ setValue((b.parentElement as HTMLElement).dataset.opt!, b.dataset.v); renderSetup(); };
  for(const b of el.querySelectorAll<HTMLElement>('[data-step]'))
    b.onclick=()=>{ const id=b.dataset.step!; setValue(id, Number(VALUES[id])+Number(b.dataset.d)); renderOpts(); };
  for(const b of el.querySelectorAll<HTMLInputElement>('[data-toggle]'))
    b.onchange=()=>{ setValue(b.dataset.toggle!, b.checked); renderSetup(); };
  // text: keep the answer, do not redraw — a redraw would drop the caret on every key
  for(const b of el.querySelectorAll<HTMLInputElement>('[data-text]'))
    b.oninput=()=>setValue(b.dataset.text!, b.value);
}

// ── players ──────────────────────────────────────────────────────────────────────────────
const CHECKOUT_CHIPS: {id: 'd20'|'d16'|'aggressive', label: string}[] = [
  {id:'d20', label:'D20'}, {id:'d16', label:'D16'}, {id:'aggressive', label:'Aggressive'},
];
function checkoutRowHtml(name: string): string {
  const cur=checkoutStyle(name);
  return '<div class="su-row" data-cout="1"><span class="su-lbl">Checkout tips</span>'
    +'<div class="su-seg" role="radiogroup" aria-label="Checkout tips">'
    +CHECKOUT_CHIPS.map(c=>radio(c.label, 'data-cout-style="'+c.id+'"', cur===c.id)).join('')
    +'</div><button type="button" data-cout-help="1" class="su-q" title="checkout styles" aria-label="checkout styles">?</button></div>';
}
function wireCheckout(root: HTMLElement){
  for(const b of root.querySelectorAll<HTMLElement>('[data-cout-style]')){
    b.onclick=()=>pickCheckout(b.dataset.coutStyle as 'd20'|'d16'|'aggressive');
  }
  for(const b of root.querySelectorAll<HTMLElement>('[data-cout-help]')){
    b.onclick=()=>showHelp('checkout_style');
  }
}
/**
 * The player's ID button. The rest of the app calls this a Player ID (12 words, a QR code), not
 * an account — "Sign in" promised a session that does not exist. Not
 * linked opens two ways to get one (idPop). Linked: a quiet "ID ✓" that opens the
 * Player ID screen for this player.
*/
/** A live guest's card keeps its time left current.*/
function slotClock(s: IdStatus | undefined): string {
  return s?.guest && !s.locked ? guestClockAttrs(s.exp, '🔑 ') : '';
}
const signAria=(ok: boolean)=>ok ? 'This player has a Player ID — manage it' : 'Add a Player ID for this player';
function signHtml(name: string): string {
  const ok=isSignedIn(name), s=STATUS[name.trim().toLowerCase()];
  return '<button type="button" id="slot-id" class="slot-id su-sign'+(ok?' is-ok':'')
    +'" aria-label="'+signAria(ok)+'"'+slotClock(s)+'>'+esc(slotIdLabel(s))+'</button>';
}
/** Add ID → scan the code of an ID you already have, or create a new one in the user manager.*/
function toggleIdPop(){
  const nm=slotName();
  const named=validPlayer(nm);
  if(named && isSignedIn(nm)){ openPlayerIdFor(nm, refreshClaims); return; }
  const pop=$('idpop'); if(!pop) return;
  if(!pop.classList.contains('hidden')){ pop.classList.add('hidden'); return; }
  // a guest pass works without a name (the phone brings it); the rest need one
  pop.innerHTML=idPopHtml(isHostedSession(), named);
  pop.classList.remove('hidden');
  if(isHostedSession()) return;                 // the hosted page never asks for words or a key
  (pop.querySelector('[data-id-guest]') as HTMLElement).onclick=()=>{ pop.classList.add('hidden'); openGuest(); };
  if(!named){ say('Name this player first to scan or create an ID — a guest pass needs no name', true); return; }
  (pop.querySelector('[data-id-scan]') as HTMLElement).onclick=()=>{ pop.classList.add('hidden'); scanId(); };
  (pop.querySelector('[data-id-type]') as HTMLElement).onclick=()=>{ pop.classList.add('hidden'); openPlayerIdFor(slotName(), refreshClaims, 'claim-import'); };
  (pop.querySelector('[data-id-new]') as HTMLElement).onclick=()=>{ pop.classList.add('hidden'); openPlayerIdFor(slotName(), refreshClaims); };
}
const nameField=()=>$('slot-0') as HTMLInputElement|null;
/** Redraw the whole pane from the state. A name typed so far survives (read back first).
 *  `ask` = also ask the board who is signed in (false when the answer just arrived).*/
function renderSetup(ask=true){
  const box=$('setup-slots');
  const before=nameField();
  // A field someone is typing into stays the name field, even once the text is a valid name:
  // a redraw must not fold it into the compact row under the caret, nor take the caret away.
  const typing=!!before && document.activeElement===before;
  if(typing) EDITING=true;
  const name=before ? before.value : firstName();
  const compact=validPlayer(name) && !EDITING;
  const home=(($('name') as HTMLInputElement).value||'').trim().toLowerCase();
  const rows=playerRows(SETUP, ctx()), answers=seatAnswers(SETUP, ctx());
  box.innerHTML='<div class="su-player'+(compact?' is-compact':'')+'"><div class="su-pl-top">'
    +'<button type="button" id="slot-color" class="su-sw" style="background:'+accent(name, 0)
    +'" title="player color" aria-label="Player color"></button>'
    // compact: the name as text — the field stays in the page (hidden), it is what Start reads
    +(compact ? '<span class="su-who"><b>'+esc(name)+'</b>'
        +(name.trim().toLowerCase()===home ? '<span class="su-from">from home</span>' : '')+'</span>' : '')
    +'<input id="slot-0" class="su-name'+(compact?' hidden':'')+'" aria-label="Player name" placeholder="Player 1" value="'+esc(name)+'" autocomplete="off" autocorrect="off" autocapitalize="none" spellcheck="false">'
    +signHtml(name)
    +(compact ? '<button type="button" class="su-change" data-change="0" aria-label="Change player">Change</button>' : '')
    +'</div>'
    +'<div id="idpop" class="hidden su-idpop"></div>'
    +'<div id="cpop" class="hidden su-cpop"></div>'
    +seatOpts(SETUP, ctx()).map(o=>seatHtml(o, answers[o.id][0])).join('')
    +(rows.includes('checkout') ? checkoutRowHtml(name) : '')
    +'</div>';
  const field=nameField()!;
  if(typing){ field.focus(); const n=field.value.length; try{ field.setSelectionRange(n,n); }catch(e){ /* not a text field*/ } }
  $('setup-open-play').classList.toggle('hidden', !hooksOrThrow().canStartFromHere());
  $('slot-id').onclick=toggleIdPop;
  // Change: the card opens as the name field + roster chips, name selected
  const change=box.querySelector<HTMLElement>('[data-change]');
  if(change) change.onclick=()=>{
    EDITING=true; renderSetup(false);
    const f=nameField(); if(f){ f.focus(); f.select(); }
  };
  for(const b of box.querySelectorAll<HTMLElement>('[data-seat]>button'))
    b.onclick=()=>{ setSeat((b.parentElement as HTMLElement).dataset.seat!, b.dataset.v!); renderSetup(); };
  $('slot-color').onclick=toggleColorPop;
  wireCheckout(box);
  field.oninput=()=>{ renderRoster(); updateSwatch(); refreshCheckoutRow(); refreshSign(); queueClaims(); };
  // Focus selects what is there, so typing replaces the prefilled name instead of appending to it.
  field.onfocus=()=>field.select();
  renderRoster();
  renderOpts();
  paintTitle();
  if(ask) refreshClaims();
}
/** One of the player's own answers on the card: a row of buttons.*/
function seatHtml(o: SeatOpt, answer: string|number): string {
  return '<div class="su-row"><span class="su-lbl">'+esc(o.label)+'</span>'
    +'<div class="su-seg" role="radiogroup" aria-label="'+esc(o.label)+'" data-seat="'+o.id+'">'
    +o.choices.map(ch=>radio(esc(ch.label), 'data-v="'+esc(String(ch.v))+'"', ch.v===answer)).join('')+'</div></div>';
}
function setSeat(id: string, raw: string){
  const hit=SETUP.seat.find(x=>x.id===id)?.choices.find(ch=>String(ch.v)===raw);
  if(hit) SEATS[id]=[hit.v];
}
/** A guest pass: the visitor's phone signs it, the host says yes, the card gets the name.*/
function openGuest(renew?:string){
  // `renew`: a closed row tapped — its Renew code, bound to that row's Player ID
  openGuestPane((display)=>{
    const f=nameField(); if(f) f.value=display;
    EDITING=false;
    renderSetup(false);
    void refreshClaims();
  }, renew ? { renew } : {});
}

/**
 * The roster as tappable chips — the picker that always shows everyone.
 * (A datalist on the input filtered itself by the name already in the box, so a prefilled
 * field offered exactly the one name you wanted to change.)
*/
function renderRoster(){
  const box=$('setup-roster'); if(!box) return;
  box.innerHTML='';
  if(!ROSTER.length || !(EDITING || !validPlayer(slotName()))){ box.classList.add('hidden'); return; }
  box.classList.remove('hidden');
  const cur=slotName().toLowerCase();
  const head=document.createElement('div');
  head.textContent='Tap a name to change the player';
  box.appendChild(head);
  for(const p of ROSTER){
    const k=(p.name||'').toLowerCase();
    const b=document.createElement('button');
    b.type='button';
    // textContent, not innerHTML: a player name is user input and lands in the DOM verbatim.
    // an ended guest is never a local player — shown locked, and a tap opens a new pass
    const lockedGuest=closedName(p);   // an ended guest or any closed name
    if(k===cur) b.className='is-cur';
    if(lockedGuest){ b.classList.add('is-locked'); b.style.opacity='0.5'; b.appendChild(document.createTextNode('🔒 ')); }
    const pc=st.PLAYER_COLORS[k];
    if(pc){ const dot=document.createElement('i'); dot.style.background=pc; b.appendChild(dot); }
    b.appendChild(document.createTextNode(p.name));
    if(lockedGuest){ b.title=(p as any).guest ? 'guest pass ended — open a new one' : 'needs their Player ID — open a guest pass'; b.onclick=()=>openGuest(p.name); }
    else b.onclick=()=>{
      const f=nameField(); if(!f) return;
      f.value=p.name; EDITING=false;      // the picked player shows as the compact row
      renderSetup(false); refreshClaims();
    };
    box.appendChild(b);
  }
}

/** Point at the name that blocks the start: focus it and mark it until it is edited.*/
function flagName(){
  if(!EDITING){ EDITING=true; renderSetup(false); }   // the mark needs a visible field
  const f=nameField(); if(!f) return;
  f.setAttribute('aria-invalid','true'); f.focus();
  f.addEventListener('input', ()=>f.removeAttribute('aria-invalid'), { once: true });
}
function slotName(){ return (nameField()?.value||'').trim(); }

function updateSwatch(){
  const b=$('slot-color'); if(b) b.style.background=accent(slotName(), 0);
}
function refreshCheckoutRow(){
  const row=()=>$('setup-slots').querySelector<HTMLElement>('[data-cout]');
  const old=row(); if(!old) return;
  old.outerHTML=checkoutRowHtml(slotName());
  wireCheckout(row()!);
}
function refreshSign(){
  const b=$('slot-id'); if(!b) return;
  const ok=isSignedIn(slotName());
  const st=STATUS[slotName().toLowerCase()];
  b.classList.toggle('is-ok', ok); b.textContent = slotIdLabel(st);
  if(st?.guest && !st.locked && st.exp) markGuestClock(b, st.exp, '🔑 ');
  else { delete b.dataset.guestExp; delete b.dataset.guestPre; }
  b.setAttribute('aria-label', signAria(ok));
  if(ok) $('idpop').classList.add('hidden');
}
async function pickCheckout(style:'d20'|'d16'|'aggressive'){
  const nm=slotName();
  if(!validPlayer(nm)){ say('name this player first, then pick a checkout style', true); return; }
  try{
    const r=await boardFetch('/roster/checkout',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({player:nm,checkout:style})});
    if(!r.ok){ say('could not save that checkout style', true); return; }
    st.PLAYER_CHECKOUT[normName(nm)]=style;
    refreshCheckoutRow();
  }catch(e){ say('could not save that checkout style', true); }
}

function toggleColorPop(){
  const pop=$('cpop'); if(!pop) return;
  if(!pop.classList.contains('hidden')){ pop.classList.add('hidden'); return; }
  const nm=slotName();
  if(!validPlayer(nm)){ say('name this player first, then pick a color', true); return; }
  pop.classList.remove('hidden'); pop.innerHTML='';
  for(const c of PICKER_COLORS){
    const b=document.createElement('button');
    b.type='button'; b.className='su-swatch'+(accent(nm,0)===c?' on':'');
    b.setAttribute('aria-label','color '+c+(accent(nm,0)===c?' (current)':''));
    b.style.background=c;
    b.onclick=()=>pickColor(nm, c);
    pop.appendChild(b);
  }
  const custom=document.createElement('input');   // native wheel for anything custom
  custom.type='color'; custom.value=accent(nm,0);
  custom.className='su-swatch'; custom.setAttribute('aria-label','any other color'); custom.title='any other color';
  custom.onchange=()=>pickColor(nm, custom.value);
  pop.appendChild(custom);
}

async function pickColor(nm:string, color:string){
  try{
    const r=await boardFetch('/roster/color',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({player:nm,color})});
    if(!r.ok){ say('could not save that color', true); return; }
    st.PLAYER_COLORS[normName(nm)]=color.toLowerCase();
    const pop=$('cpop'); if(pop) pop.classList.add('hidden');
    updateSwatch(); renderRoster();
  }catch(e){ say('could not save that color', true); }
}

// ── sign-in ──────────────────────────────────────────────────────────────────────────────
let claimsTimer: ReturnType<typeof setTimeout> | null = null
function queueClaims(){ if(claimsTimer) clearTimeout(claimsTimer); claimsTimer=setTimeout(refreshClaims, 350); }
/** Ask the board whether the named player is signed in, then repaint the ID button.*/
async function refreshClaims(){
  const n=slotName();
  if(n){
    try{ STATUS[n.toLowerCase()]=await (await boardFetch('/identity/status?player='+encodeURIComponent(n))).json() as IdStatus; }
    catch(e){ STATUS[n.toLowerCase()]={claimed:false}; }
  }
  refreshSign();
}

/**
 * POST /game/new + the success handling shared by the setup-pane submit button and the
 * 🔁 repeat button (start.ts). A code comment on the old single call site warned the two
 * must never drift apart — this is that: one function, two callers.
 *
 * On success, persists {mode, players, cfg} to localStorage under dt_last_game so 🔁 can
 * replay this exact game later without re-opening the picker.
*/
/** After a start, an empty /status still in flight is the abandon→new gap, not a restart.*/
const START_GRACE_MS = 2500;
export async function startGame(mode: string, players: string[], cfg: any,
                                opts: { keepDefault?: boolean; keepLastGame?: boolean } = {}): Promise<boolean> {
  // The first player becomes this tablet's player — except on a rotated rematch, where the
  // order moved by itself and must not hand the tablet to someone else on every replay.
  // Play launches always pass keepDefault so Trainer's home player (dt_name) stays put.
  if(!opts.keepDefault){ ($('name') as HTMLInputElement).value=players[0]; localStorage.setItem('dt_name',players[0]); }
  // Every game names the tab it came from; Play has set 'play' already.
  cfg=withOrigin(cfg);
  st.MODE=mode;
  st.CURRENT_PLAYERS=new Set(players.map(p=>p.trim().toLowerCase()));   // leaderboard highlights all of them
  if(typeof refreshUserChip==='function') refreshUserChip();
  // A second tap while the first start is still checking the board started the game TWICE: the
  // first dart landed between them and was baked into the empty picture. One start at a time.
  if(st.STARTING) return false;
  // The start photographs the board and, if it is not clearly empty yet, looks again for a few seconds — say so.
  const ms=$('msg-start'); if(ms) ms.textContent='Checking the board — keep it clear…';
  st.STARTING=true;                               // abandon→new gap is not a restart
  st.START_UNTIL=performance.now()+START_GRACE_MS; // late in-flight /status must not reopen the picker
  let v, out;
  try{
    // A player who never said whether their games may leave the board is asked before the start.
    out=await startWithAnswers((can_ask)=>boardPost('/game/new', {mode, player: players[0], config: cfg, can_ask}));
    v=out && said(out);
  }finally{
    st.STARTING=false;
  }
  // Cancel on that question: no start was made, and the screen it was made from is still there.
  if(!out){ $('msg-start').textContent=''; return false; }
  hideScreen('setup-pane');
  hideScreen('play-opts-pane');
  // req() wrote the board's own reason to #msg (a 507 "frame storage is probably full", a 409
  // "online match in progress"…); the start pane used to guess "camera?" for every one of them.
  if(!v){ $('msg-start').textContent='could not start: '+($('msg').textContent||'no answer from the board'); return false; }
  // the game has the board: "Checking the board…" must not wait in the home bar for the next visit
  $('msg-start').textContent='';
  // Play launches pass keepLastGame so Trainer's "Play again" card (dt_last_game) is not clobbered.
  if(!opts.keepLastGame){
    localStorage.setItem('dt_last_game', JSON.stringify({mode, players, cfg}));
  }
  // Hide the picker BEFORE renderView: pollOnce early-outs while start is visible, so a long
  // /game/new (camera capture) left the tablet on the offline banner and — if MODE was still
  // the previous game's — a quiet period where held darts only reappeared after a full reload
  // (quick new game → "disconnected", throws still score on the worker).
  // Also hide Play / Tournaments homes — otherwise #play-root would sit under the board.
  $('start').style.display='none';
  const playRoot=$('play-root'); if(playRoot){ playRoot.classList.add('hidden'); playRoot.classList.remove('flex'); }
  const tourRoot=$('tournaments-root'); if(tourRoot){ tourRoot.classList.add('hidden'); tourRoot.classList.remove('flex'); }
  $('results').classList.add('hidden');
  clearDarts(); $('seg-hl').style.display='none';
  renderView(v); zoomReset();
  kickPoll();                                         // re-sync immediately; clear offline hysteresis
  const s = v.state || {};
  let msg = '';
  if (s.game === 'bulloff') {
    msg = (s.current_player||players[0])+' to throw at the bull';
  } else if (s.game === 'killer_claim') {
    msg = (s.current_player||players[0])+' — throw weak-handed to claim a number';
  } else if (players.length > 1) {
    msg = (s.current_player||players[0])+' to throw first — 3 darts, then pull';
  } else {
    msg = (st.AUTO? '' : (st.HAS_MODEL? 'throw → Detect → Save (tap to fix)' : 'throw 3 darts, tap each, Save'));
  }
  hooksOrThrow().renderStartMsg(v, msg);
  return true;
}

/** The player's ID is on the board. An ID this board knows goes under its own name, so
 *  the card takes the name the board answered with.*/
async function idLinked(nm: string, r: Response){
  const body: any = await r.json().catch(()=>({}));
  const to=String(body.player||nm);
  if(to.toLowerCase()!==nm.toLowerCase()){
    const f=nameField(); if(f) f.value=to;
  }
  say('✓ '+to+'’s Player ID is linked'); refreshClaims();
}

async function scanId(){
  const nm=slotName();
  if(!nm){ say('Name this player first, then scan', true); return; }
  // In the OCD Board app: its live scanner, the code's TEXT to the board
  if(liveScanAvailable()){
    const got=await scanLive();
    if(!got.ok){ const why=scanFailedText(got); if(why) say(why, true); return; }
    say('scanning…');
    try{
      const r=await adminFetch('/identity/scan-text',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({player:nm,text:got.text})});
      if(r.ok){ await idLinked(nm, r); return; }
      const body=await r.json().catch(()=>({}));
      if(body.code==='confirm_own_board'){ say(''); openKeyConfirmFor(nm, body, {words:got.text}, refreshClaims); return; }
      if(body.code==='resident_approval'){ say(''); openResidentApprovalFor(nm, body, refreshClaims); return; }
      say(body.detail||'scan failed', true);
    }catch(err){ say('Network problem — try again', true); }
    return;
  }
  // reuse the shipped scan file-input flow, bound to this player's name
  // No `capture`: a wall-mounted tablet's rear camera faces the wall — let the system offer both.
  const inp=document.createElement('input'); inp.type='file'; inp.accept='image/*';
  inp.onchange=async(e)=>{
    const file=(e.target as HTMLInputElement).files&&(e.target as HTMLInputElement).files[0]; if(!file)return;
    say('scanning…');
    try{
      const b64=await photoToJpegBase64(file);
      const r=await adminFetch('/identity/scan',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({player:nm,image_b64:b64})});
      if(r.ok){ await idLinked(nm, r); return; }
      const body=await r.json().catch(()=>({}));
      // A key on a board with no ID yet: the same confirmation step the Player ID screen has.
      if(body.code==='confirm_own_board'){ say(''); openKeyConfirmFor(nm, body, {image_b64:b64}, refreshClaims); return; }
      // someone lives here: the words wait for a resident's tap
      if(body.code==='resident_approval'){ say(''); openResidentApprovalFor(nm, body, refreshClaims); return; }
      say(body.detail||'scan failed', true);
    }catch(err){ say('could not read that photo', true); }
  };
  inp.click();
}

export function init(): void {
  // Only hide: Cancel would bring the result back that setup was opened from (app/pane_nav).
  $('setup-to-play').onclick=()=>{ hideScreen('setup-pane'); hooksOrThrow().openPlay(); };
  // Any new answer retires the last message — it described the screen before that tap.
  // Capture phase: this runs BEFORE the control's own handler, which may then say something new.
  for(const ev of ['click','input'] as const)
    // …except an error, which a TAP does not wipe: it stays until typing answers it
    // ("Name this player first" goes once a name is typed) or the next message replaces it.
    $('setup-body').addEventListener(ev, ()=>{
      const m=$('setup-msg');
      if(m.textContent && (ev==='input' || !m.classList.contains('is-err'))) say(''); }, true);
  $('setup-cancel').onclick=()=>{ hideScreen('setup-pane'); };

  $('setup-start').onclick=async()=>{
    const name=slotName();
    if(!validPlayer(name)){ say('Player 1 needs a real name (3+ letters, not "player")', true); flagName(); return; }
    const built=SETUP.build(SETUP_MODE, [name], ctx());
    if('error' in built){ say(built.error, true); return; }
    // remember what this tablet chose (an emptied text answer forgets it)
    for(const o of allOpts(SETUP)) if(o.persist && !OPENED.keepStored){
      try{
        const v=String(VALUES[o.id]??'').trim();
        if(v) localStorage.setItem(o.persist, v); else localStorage.removeItem(o.persist);
      }catch(e){ /* storage blocked: the choice still applies to this game*/ }
    }
    await startGame(built.mode, [name], built.cfg);
  };
}
