/**
 * Game setup: the pane between picking a mode and /game/new.
 *
 * ONE renderer for every game mode.
 * What a mode asks is data in lib/setup_schema — players, per-player answers and rows, options
 * from four control kinds, and how the answers become the config. This file never names a mode:
 * it draws the Players card, the Game and Match cards from that data, and the Start bar. Play's
 * options sheet (panes/play) draws the same data; the two keep their own memory.
 *
 * Starting a game hands control back to the core loop (app/render, app/visit — plain
 * imports). renderStartMsg arrives through bindSetupHooks(): it lives in panes/start, which
 * imports this module.
*/

import { type IdStatus, closedName, signedIn, slotIdLabel, staysOffGlobal } from '../lib/player_status'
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
  setupFor, allOpts, initialValues, shown, playerRows, coerce, presetValues, presetSeats, openAs,
  seatOpts, seatAnswers, seatChoices, settle, shownChoices,
} from '../lib/setup_schema'
import type { ModeSetup, Opt, SeatOpt, SeatValues, Values, Ctx } from '../lib/setup_schema'
import { withOrigin } from '../lib/play_lineup'
export { parseRoutes } from '../lib/setup_schema'

export type SetupHooks = {
  renderStartMsg: (v: any, fallback: string) => void
}
let hooks: SetupHooks | null = null
export function bindSetupHooks(h: SetupHooks): void { hooks = h }
function renderStartMsg(v: any, fallback: string): void {
  if (!hooks) throw new Error('panes/setup: bindSetupHooks() was not called')
  hooks.renderStartMsg(v, fallback)
}

// ── the pane's state: which mode, how many, the answers ──────────────────────────────────
let SETUP_MODE = ''
let SETUP: ModeSetup = setupFor('')
let SETUP_N = 1
let VALUES: Values = {}
let SEATS: SeatValues = {}                // per-player answers (a handicap's starts, a Killer number)
let ACTIVE_SLOT = 0
/** Slots shown as the name field + roster chips. Every other slot with a name is the compact
 *  row "colour · name · from home · ID · Change" (home rework): the home
 *  already picked the player, so setup shows it instead of asking again.*/
const EDITING = new Set<number>()
let ROSTER: any[] = []
/** name (lower-case) -> signed in on this board. Filled by refreshClaims().*/
// Each named player's ID status on this board.
// signedIn() is the one rule: what unlocks Ranked and paints the slot (lib/player_status).
const STATUS: Record<string, IdStatus> = {}
const isSignedIn=(n:string)=>signedIn(STATUS[(n||'').trim().toLowerCase()])
let RANKED_OK = false
let LAST_RANKABLE = ''
/** Every player named and signed in on this board — what Ranked depends on.*/
function allSignedIn(): boolean {
  for(let i=0;i<SETUP_N;i++){ const n=slotName(i).toLowerCase(); if(!n || !isSignedIn(n)) return false; }
  return true;
}
/** The first named player who said no to sending or to Global: no ranked match with them.*/
function offGlobal(): string | undefined {
  return [...Array(SETUP_N).keys()].map(slotName).find(n=>staysOffGlobal(STATUS[n.toLowerCase()]));
}
/** What Ranked depends on, as one value to compare. '' = nobody is signed in yet.*/
const rankable = (): string => allSignedIn() ? 'signed in/'+(offGlobal()||'') : '';
const ctx = (): Ctx => ({ n: SETUP_N, values: VALUES, signedIn: allSignedIn(), offGlobal: offGlobal(), seats: SEATS })
const stored = (k: string): string | null => { try { return localStorage.getItem(k) } catch (e) { return null } }

/** How the result screen's practice button opens setup.*/
export type SetupOpts = {
  /** Slot 0 opens on this player, not on the tablet's home player. Spelled as the roster
   *  spells the name (stats keys are lower case, a typed name may not be).*/
  player?: string
  /** The screen setup is opened from. It goes away in the turn setup comes up, which is what
   *  makes Cancel, Escape and the back key return to it (app/pane_nav).*/
  from?: string
  /** Start does not overwrite what this tablet remembers for the mode's options.*/
  keepStored?: boolean
}
let OPENED: SetupOpts = {}
/** The name slot 0 opens on.*/
const firstName = (): string => (OPENED.player || ($('name') as HTMLInputElement).value || '').trim()

export async function showSetup(mode, preset?: Record<string, unknown>, opts: SetupOpts = {}){
  OPENED=opts;
  // An unranked legged 501 was set up on the x01 tile, and reopens there.
  const played=(preset && Array.isArray(preset.players)) ? preset.players.length : 0;
  if(preset){ const o=openAs(mode, preset); mode=o.mode; preset=o.preset; }
  SETUP_MODE=mode; SETUP=setupFor(mode);
  SETUP_N=played ? Math.max(SETUP.players.min, Math.min(SETUP.players.max, played)) : SETUP.players.def; ACTIVE_SLOT=0; SEATS=presetSeats(SETUP, preset); RANKED_OK=false; LAST_RANKABLE=''; EDITING.clear();
  // Slot 0 re-seeds from the home's player: names left in the DOM from the previous setup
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
    if(_r.length){ ROSTER=mergeHostedPlayer(_r); ingestCheckout(ROSTER); renderSetupSlots(); } }, 1500); }
  ROSTER=mergeHostedPlayer(ROSTER);
  if(opts.player){
    const k=opts.player.trim().toLowerCase();
    const hit=ROSTER.find(p=>String(p.name||'').trim().toLowerCase()===k);
    if(hit) OPENED={ ...opts, player: String(hit.name) };
  }
  renderSetupSlots();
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
  for(const [card, box, opts] of [['setup-game','setup-game-opts',SETUP.game], ['setup-match','setup-match-opts',SETUP.match]] as const){
    const vis=shown(opts as Opt[], c);
    $(card).classList.toggle('hidden', !vis.length);
    const el=$(box); el.innerHTML=vis.map(optHtml).join('');
    for(const b of el.querySelectorAll<HTMLElement>('.su-seg[data-opt]>button'))
      b.onclick=()=>{ setValue((b.parentElement as HTMLElement).dataset.opt!, b.dataset.v); renderSetupSlots(); };
    for(const b of el.querySelectorAll<HTMLElement>('[data-step]'))
      b.onclick=()=>{ const id=b.dataset.step!; setValue(id, Number(VALUES[id])+Number(b.dataset.d)); renderOpts(); };
    for(const b of el.querySelectorAll<HTMLInputElement>('[data-toggle]'))
      b.onchange=()=>{ setValue(b.dataset.toggle!, b.checked); renderSetupSlots(); };
    // text: keep the answer, do not redraw — a redraw would drop the caret on every key
    for(const b of el.querySelectorAll<HTMLInputElement>('[data-text]'))
      b.oninput=()=>setValue(b.dataset.text!, b.value);
  }
  refreshRankState();
}

// ── players ──────────────────────────────────────────────────────────────────────────────
const CHECKOUT_CHIPS: {id: 'd20'|'d16'|'aggressive', label: string}[] = [
  {id:'d20', label:'D20'}, {id:'d16', label:'D16'}, {id:'aggressive', label:'Aggressive'},
];
function checkoutRowHtml(i: number, name: string): string {
  const cur=checkoutStyle(name);
  return '<div class="su-row" data-cout="'+i+'"><span class="su-lbl">Checkout tips</span>'
    +'<div class="su-seg" role="radiogroup" aria-label="Checkout tips, player '+(i+1)+'">'
    +CHECKOUT_CHIPS.map(c=>radio(c.label, 'data-cout-slot="'+i+'" data-cout-style="'+c.id+'"', cur===c.id)).join('')
    +'</div><button type="button" data-cout-help="1" class="su-q" title="checkout styles" aria-label="checkout styles">?</button></div>';
}
function wireCheckout(root: HTMLElement){
  for(const b of root.querySelectorAll<HTMLElement>('[data-cout-style]')){
    b.onclick=()=>pickCheckout(+b.dataset.coutSlot!, b.dataset.coutStyle as 'd20'|'d16'|'aggressive');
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
/** A live guest's slot keeps its time left current.*/
function slotClock(s: IdStatus | undefined): string {
  return s?.guest && !s.locked ? guestClockAttrs(s.exp, '🔑 ') : '';
}
function signHtml(i: number, name: string): string {
  const ok=isSignedIn(name);
  return '<button type="button" data-slot="'+i+'" class="slot-id su-sign'+(ok?' is-ok':'')
    +'" aria-label="'+(ok?'Player '+(i+1)+' has a Player ID — manage it':'Add a Player ID for player '+(i+1))
    +'"'+slotClock(STATUS[name.trim().toLowerCase()])+'>'+esc(slotIdLabel(STATUS[name.trim().toLowerCase()]))+'</button>';
}
/** Add ID → scan the code of an ID you already have, or create a new one in the user manager.*/
function toggleIdPop(i:number){
  const nm=slotName(i);
  const named=validPlayer(nm);
  if(named && isSignedIn(nm)){ openPlayerIdFor(nm, refreshClaims); return; }
  const pop=$('idpop-'+i); if(!pop) return;
  if(!pop.classList.contains('hidden')){ pop.classList.add('hidden'); return; }
  // a guest pass works on an empty slot (the phone brings the name); the rest need one
  pop.innerHTML=idPopHtml(isHostedSession(), named);
  pop.classList.remove('hidden');
  if(isHostedSession()) return;                 // the hosted page never asks for words or a key
  (pop.querySelector('[data-id-guest]') as HTMLElement).onclick=()=>{ pop.classList.add('hidden'); guestInto(i); };
  if(!named){ say('Name this player first to scan or create an ID — a guest pass needs no name', true); return; }
  (pop.querySelector('[data-id-scan]') as HTMLElement).onclick=()=>{ pop.classList.add('hidden'); scanSlot(i); };
  (pop.querySelector('[data-id-type]') as HTMLElement).onclick=()=>{ pop.classList.add('hidden'); openPlayerIdFor(slotName(i), refreshClaims, 'claim-import'); };
  (pop.querySelector('[data-id-new]') as HTMLElement).onclick=()=>{ pop.classList.add('hidden'); openPlayerIdFor(slotName(i), refreshClaims); };
}
/** Redraw the whole pane from the state. Names typed so far survive (read back first).
 *  `ask` = also ask the board who is signed in (false when the answer just arrived).*/
function renderSetupSlots(ask=true){
  const box=$('setup-slots');
  const typed=[...box.querySelectorAll<HTMLInputElement>('input[id^="slot-"]')].map(x=>x.value);
  // a redraw while a name is being typed (sign-in state arriving) must not take the caret away
  const focused=(document.activeElement as HTMLElement|null)?.id||'';
  // A slot someone is typing into stays the name field, even once the text is a valid name —
  // a redraw must not fold it into the compact row under the caret.
  if(focused.startsWith('slot-')) EDITING.add(+focused.slice(5)||0);
  const had=typed.length>0;
  SETUP_N=Math.max(SETUP.players.min, Math.min(SETUP.players.max, SETUP_N));
  if(ACTIVE_SLOT>=SETUP_N) ACTIVE_SLOT=0;      // 3 players → 1 must not leave the chips aimed at a dead slot
  const rows=playerRows(SETUP, ctx());
  const seats=seatOpts(SETUP, ctx()), answers=seatAnswers(SETUP, ctx());
  // The chips aim at a slot that can take a name: a compact (picked) slot is not one when
  // another slot is still empty or open ("2 players" left them aimed at the
  // home player, and a tap replaced it unseen).
  const seed=(i:number)=> had ? (typed[i]||'') : (i===0 ? firstName() : '');
  const isOpen=(i:number)=> EDITING.has(i) || !validPlayer(seed(i));
  if(!isOpen(ACTIVE_SLOT)){
    const free=[...Array(SETUP_N).keys()].find(isOpen);
    if(free!==undefined) ACTIVE_SLOT=free;
  }
  let html='';
  for(let i=0;i<SETUP_N;i++){
    const def = seed(i);
    const compact=validPlayer(def) && !EDITING.has(i);
    const home=(((($('name') as HTMLInputElement).value)||'').trim()).toLowerCase();
    html+='<div class="su-player'+(i===ACTIVE_SLOT && SETUP_N>1?' is-active':'')+(compact?' is-compact':'')+'" data-pl="'+i+'"><div class="su-pl-top">'
      +'<button type="button" data-cslot="'+i+'" class="slot-color su-sw" style="background:'+accent(def, i)
      +'" title="player color" aria-label="Color of player '+(i+1)+'"></button>'
      // compact: the name as text — the field stays in the page (hidden), it is what Start reads
      +(compact ? '<span class="su-who"><b>'+esc(def)+'</b>'
          +(i===0 && def.trim().toLowerCase()===home ? '<span class="su-from">from home</span>' : '')+'</span>' : '')
      +'<input id="slot-'+i+'" class="su-name'+(compact?' hidden':'')+'" aria-label="Name of player '+(i+1)+'" placeholder="Player '+(i+1)+'" value="'+esc(def)+'" autocomplete="off" autocorrect="off" autocapitalize="none" spellcheck="false">'
      +signHtml(i, def)
      +(compact ? '<button type="button" class="su-change" data-change="'+i+'" aria-label="Change player '+(i+1)+'">Change</button>' : '')
      +'</div>'
      +'<div id="idpop-'+i+'" class="hidden su-idpop"></div>'
      +'<div id="cpop-'+i+'" class="hidden su-cpop"></div>';
    for(const o of seats) html+=seatHtml(o, i, answers[o.id]);
    if(rows.includes('checkout')) html+=checkoutRowHtml(i, def);
    html+='</div>';
  }
  box.innerHTML=html;
  if(focused.startsWith('slot-')){
    const f=$(focused) as HTMLInputElement|null;
    if(f){ f.focus(); const n=f.value.length; try{ f.setSelectionRange(n,n); }catch(e){ /* not a text field*/ } }
  }
  // how many: only the counts this mode allows, and no row at all when there is one
  $('setup-count-row').classList.toggle('hidden', SETUP.players.min===SETUP.players.max);
  for(const b of document.querySelectorAll<HTMLElement>('.setup-n')){
    const n=+b.dataset.n!;
    b.classList.toggle('on', n===SETUP_N); b.setAttribute('aria-checked', String(n===SETUP_N));
    b.classList.toggle('hidden', n<SETUP.players.min || n>SETUP.players.max);
  }
  for(const b of box.querySelectorAll<HTMLElement>('.slot-id')) b.onclick=()=>toggleIdPop(+b.dataset.slot!);
  // Change: this slot opens as the name field + roster chips, aimed at it, name selected
  for(const b of box.querySelectorAll<HTMLElement>('[data-change]')) b.onclick=()=>{
    const i=+b.dataset.change!; EDITING.add(i); ACTIVE_SLOT=i; renderSetupSlots(false);
    const f=$('slot-'+i) as HTMLInputElement|null; if(f){ f.focus(); f.select(); }
  };
  for(const b of box.querySelectorAll<HTMLElement>('[data-seat]>button')){
    const g=b.parentElement as HTMLElement;
    b.onclick=()=>{ setSeat(g.dataset.seat!, +g.dataset.i!, b.dataset.v!); renderSetupSlots(); };
  }
  for(const sel of box.querySelectorAll<HTMLSelectElement>('select[data-seat-pick]'))
    sel.onchange=()=>{ setSeat(sel.dataset.seatPick!, +sel.dataset.i!, sel.value); renderSetupSlots(); };
  for(const b of box.querySelectorAll<HTMLElement>('.slot-color'))
    b.onclick=()=>toggleColorPop(+b.dataset.cslot!);
  wireCheckout(box);
  for(const inp of box.querySelectorAll<HTMLInputElement>('input[id^="slot-"]')){
    const i=+inp.id.slice(5)||0;
    inp.oninput=()=>{ renderRoster(); updateSwatch(i); refreshCheckoutRow(i); refreshSign(i); queueClaims(); };
    // Focus aims the chips at THIS slot, and selects what is there so typing replaces the
    // prefilled name instead of appending to it.
    inp.onfocus=()=>{ ACTIVE_SLOT=i; inp.select(); markActive(); renderRoster(); };
  }
  renderRoster();
  renderOpts();
  paintTitle();
  if(ask) refreshClaims();
}
/** One per-player answer on a player card: a row of buttons, or a list for long choices.*/
function seatHtml(o: SeatOpt, i: number, answers: (string|number)[]): string {
  const cur=String(answers[i]), aria=esc(o.label)+', player '+(i+1);
  const choices=seatChoices(o, answers, i);
  if(o.kind==='pick'){
    return '<label class="su-row"><span class="su-lbl">'+esc(o.label)+'</span>'
      +'<select class="min-h-[44px] px-3 rounded-theme bg-surface-2 text-base font-bold" data-seat-pick="'+o.id+'" data-i="'+i+'" aria-label="'+aria+'">'
      +choices.map(ch=>'<option value="'+esc(String(ch.v))+'"'+(String(ch.v)===cur?' selected':'')+'>'+esc(ch.label)+'</option>').join('')
      +'</select></label>';
  }
  return '<div class="su-row"><span class="su-lbl">'+esc(o.label)+'</span>'
    +'<div class="su-seg" role="radiogroup" aria-label="'+aria+'" data-seat="'+o.id+'" data-i="'+i+'">'
    +choices.map(ch=>radio(esc(ch.label), 'data-v="'+esc(String(ch.v))+'"', String(ch.v)===cur)).join('')+'</div></div>';
}
/** Seat i's answer to one per-player option (kept as the whole row, so the defaults stay put).*/
function setSeat(id: string, i: number, raw: string){
  const o=SETUP.seat.find(x=>x.id===id); if(!o) return;
  const hit=o.choices.find(ch=>String(ch.v)===raw); if(!hit) return;
  const row=[...seatAnswers(SETUP, ctx())[id]]; row[i]=hit.v; SEATS[id]=row;
}
function markActive(){
  for(const el of document.querySelectorAll<HTMLElement>('#setup-slots .su-player'))
    el.classList.toggle('is-active', SETUP_N>1 && Number(el.dataset.pl)===ACTIVE_SLOT);
}
/**
 * The roster as tappable chips, filling ACTIVE_SLOT — the picker that always shows everyone.
 * (A datalist on the input filtered itself by the name already in the box, so a prefilled
 * slot offered exactly the one name you wanted to change..)
*/
/** A guest pass for slot i: the visitor's phone signs it, the host says yes, the slot gets the name.*/
function guestInto(i:number, renew?:string){
  // `renew`: a closed row tapped — its Renew code, bound to that row's Player ID
  openGuestPane((display)=>{
    const inp=$('slot-'+i) as HTMLInputElement|null;
    if(inp) inp.value=display;
    EDITING.delete(i);
    renderSetupSlots(false);
    void refreshClaims();
  }, renew ? { renew } : {});
}

function renderRoster(){
  const box=$('setup-roster'); if(!box) return;
  box.innerHTML='';
  const open=[...Array(SETUP_N).keys()].some(i=>EDITING.has(i) || !validPlayer(slotName(i)));
  if(!ROSTER.length || !open){ box.classList.add('hidden'); return; }
  box.classList.remove('hidden');
  const val=(i)=>slotName(i).toLowerCase();
  const cur=val(ACTIVE_SLOT);
  const taken=new Set<string>();
  for(let i=0;i<SETUP_N;i++) if(i!==ACTIVE_SLOT && val(i)) taken.add(val(i));
  const head=document.createElement('div');
  head.textContent = SETUP_N>1 ? 'Tap a name to fill player '+(ACTIVE_SLOT+1) : 'Tap a name to change the player';
  box.appendChild(head);
  for(const p of ROSTER){
    const k=(p.name||'').toLowerCase(), used=taken.has(k);
    const b=document.createElement('button');
    b.type='button';
    // textContent, not innerHTML: a player name is user input and lands in the DOM verbatim.
    // an ended guest is never a local player — shown locked, and a tap opens a new pass
    const lockedGuest=closedName(p);   // an ended guest or any closed name
    if(used){ b.className='is-used'; b.disabled=true; } else if(k===cur) b.className='is-cur';
    if(lockedGuest){ b.classList.add('is-locked'); b.style.opacity='0.5'; b.appendChild(document.createTextNode('🔒 ')); }
    const pc=st.PLAYER_COLORS[k];
    if(pc){ const dot=document.createElement('i'); dot.style.background=pc; b.appendChild(dot); }
    b.appendChild(document.createTextNode(p.name));
    if(used) b.title='already player '+([...Array(SETUP_N).keys()].find(i=>val(i)===k)+1);
    else if(lockedGuest){ b.title=(p as any).guest ? 'guest pass ended — open a new one' : 'needs their Player ID — open a guest pass'; b.onclick=()=>guestInto(ACTIVE_SLOT, p.name); }
    else b.onclick=()=>{
      const inp=$('slot-'+ACTIVE_SLOT) as HTMLInputElement; if(!inp) return;
      inp.value=p.name; EDITING.delete(ACTIVE_SLOT);
      // the picked player shows as the compact row; the next empty slot gets the chips
      const nextEmpty=[...Array(SETUP_N).keys()].find(i=>i!==ACTIVE_SLOT && !validPlayer(slotName(i)));
      if(nextEmpty!==undefined) ACTIVE_SLOT=nextEmpty;
      renderSetupSlots(false); refreshClaims();
    };
    box.appendChild(b);
  }
}

/** Point at the name that blocks the start: focus it and mark it until it is edited.*/
function flagName(i:number){
  if(!EDITING.has(i)){ EDITING.add(i); renderSetupSlots(false); }   // the mark needs a visible field
  const inp=$('slot-'+i) as HTMLInputElement|null; if(!inp) return;
  inp.setAttribute('aria-invalid','true'); inp.focus();
  inp.addEventListener('input', ()=>inp.removeAttribute('aria-invalid'), { once: true });
}
function slotName(i:number){ return ((($('slot-'+i) as HTMLInputElement)||{value:''}).value||'').trim(); }

function updateSwatch(i:number){
  const b=document.querySelector<HTMLElement>('.slot-color[data-cslot="'+i+'"]');
  if(b) b.style.background=accent(slotName(i), i);
}
function refreshCheckoutRow(i:number){
  const wrap=document.querySelector<HTMLElement>('[data-cout="'+i+'"]');
  if(!wrap || !wrap.parentElement) return;
  wrap.outerHTML=checkoutRowHtml(i, slotName(i));
  const next=document.querySelector<HTMLElement>('[data-cout="'+i+'"]');
  if(next) wireCheckout(next);
}
function refreshSign(i:number){
  const b=document.querySelector<HTMLElement>('.slot-id[data-slot="'+i+'"]');
  if(!b) return;
  const ok=isSignedIn(slotName(i));
  const st=STATUS[slotName(i).toLowerCase()];
  b.classList.toggle('is-ok', ok); b.textContent = slotIdLabel(st);
  if(st?.guest && !st.locked && st.exp) markGuestClock(b, st.exp, '🔑 ');
  else { delete b.dataset.guestExp; delete b.dataset.guestPre; }
  b.setAttribute('aria-label', ok?'Player '+(i+1)+' has a Player ID — manage it':'Add a Player ID for player '+(i+1));
  if(ok){ const pop=$('idpop-'+i); if(pop) pop.classList.add('hidden'); }
}
async function pickCheckout(i:number, style:'d20'|'d16'|'aggressive'){
  const nm=slotName(i);
  if(!validPlayer(nm)){ say('name this player first, then pick a checkout style', true); return; }
  try{
    const r=await boardFetch('/roster/checkout',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({player:nm,checkout:style})});
    if(!r.ok){ say('could not save that checkout style', true); return; }
    st.PLAYER_CHECKOUT[normName(nm)]=style;
    refreshCheckoutRow(i);
  }catch(e){ say('could not save that checkout style', true); }
}

function toggleColorPop(i:number){
  const pop=$('cpop-'+i); if(!pop) return;
  if(!pop.classList.contains('hidden')){ pop.classList.add('hidden'); return; }
  const nm=slotName(i);
  if(!validPlayer(nm)){ say('name this player first, then pick a color', true); return; }
  pop.classList.remove('hidden'); pop.innerHTML='';
  for(const c of PICKER_COLORS){
    const b=document.createElement('button');
    b.type='button'; b.className='su-swatch'+(accent(nm,i)===c?' on':'');
    b.setAttribute('aria-label','color '+c+(accent(nm,i)===c?' (current)':''));
    b.style.background=c;
    b.onclick=()=>pickColor(i, nm, c);
    pop.appendChild(b);
  }
  const custom=document.createElement('input');   // native wheel for anything custom
  custom.type='color'; custom.value=accent(nm,i);
  custom.className='su-swatch'; custom.setAttribute('aria-label','any other color'); custom.title='any other color';
  custom.onchange=()=>pickColor(i, nm, custom.value);
  pop.appendChild(custom);
}

async function pickColor(i:number, nm:string, color:string){
  try{
    const r=await boardFetch('/roster/color',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({player:nm,color})});
    if(!r.ok){ say('could not save that color', true); return; }
    st.PLAYER_COLORS[normName(nm)]=color.toLowerCase();
    const pop=$('cpop-'+i); if(pop) pop.classList.add('hidden');
    updateSwatch(i); renderRoster();
  }catch(e){ say('could not save that color', true); }
}

// ── sign-in and the ranked requirement ───────────────────────────────────────────────────
let claimsTimer: ReturnType<typeof setTimeout> | null = null
function queueClaims(){ if(claimsTimer) clearTimeout(claimsTimer); claimsTimer=setTimeout(refreshClaims, 350); }
/** Ask the board which of the named players are signed in; repaint the buttons and the ranked line.*/
async function refreshClaims(){
  const names=[...Array(SETUP_N).keys()].map(slotName).filter(Boolean);
  await Promise.all(names.map(async n=>{
    try{ STATUS[n.toLowerCase()]=await (await boardFetch('/identity/status?player='+encodeURIComponent(n))).json() as IdStatus; }
    catch(e){ STATUS[n.toLowerCase()]={claimed:false}; }}));
  for(let i=0;i<SETUP_N;i++) refreshSign(i);
  // sign-in and the answer about Global decide what Ranked can be, and with it which rows and options show
  const now=rankable();
  if(now!==LAST_RANKABLE){ LAST_RANKABLE=now; renderSetupSlots(false); }
  else refreshRankState();
}
/**
 * Ranked is a REQUIREMENT, not a preference: no silent FRIENDLY
 * downgrade — an unsigned player blocks the start (gate in the setup-start handler). This
 * line says, before the tap, whether the match will start and who is missing.
*/
function refreshRankState(){
  const box=$('setup-rank-state');
  if(!SETUP.ranked(ctx())){ box.classList.add('hidden'); RANKED_OK=false; return; }
  const names=[...Array(SETUP_N).keys()].map(slotName);
  const missing=names.map((n,i)=>(!n || !isSignedIn(n)) ? (n||'Player '+(i+1)) : '').filter(Boolean);
  RANKED_OK = names.length===2 && !missing.length;
  box.classList.remove('hidden'); box.classList.toggle('is-ok', RANKED_OK);
  box.innerHTML = RANKED_OK
    ? 'Both players have a Player ID — this match counts for the Elo ranking.'
    : '<b>'+esc(missing.join(' and '))+(missing.length>1?' have':' has')+' no Player ID yet.</b> '
      +'A ranked match needs one for both players — tap “Add ID” next to the name.';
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
  renderStartMsg(v, msg);
  return true;
}

/** A slot's ID is on the board. An ID this board knows goes under its own name, so
 *  the slot takes the name the board answered with.*/
async function slotLinked(i: number, nm: string, r: Response){
  const body: any = await r.json().catch(()=>({}));
  const to=String(body.player||nm);
  if(to.toLowerCase()!==nm.toLowerCase()){
    const inp=$('slot-'+i) as HTMLInputElement|null; if(inp) inp.value=to;
  }
  say('✓ '+to+'’s Player ID is linked'); refreshClaims();
}

async function scanSlot(i){
  const nm=(($('slot-'+i) as HTMLInputElement).value||'').trim();
  if(!nm){ say('Name this player first, then scan', true); return; }
  // In the OCD Board app: its live scanner, the code's TEXT to the board
  if(liveScanAvailable()){
    const got=await scanLive();
    if(!got.ok){ const why=scanFailedText(got); if(why) say(why, true); return; }
    say('scanning…');
    try{
      const r=await adminFetch('/identity/scan-text',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({player:nm,text:got.text})});
      if(r.ok){ await slotLinked(i, nm, r); return; }
      const body=await r.json().catch(()=>({}));
      if(body.code==='confirm_own_board'){ say(''); openKeyConfirmFor(nm, body, {words:got.text}, refreshClaims); return; }
      if(body.code==='resident_approval'){ say(''); openResidentApprovalFor(nm, body, refreshClaims); return; }
      say(body.detail||'scan failed', true);
    }catch(err){ say('Network problem — try again', true); }
    return;
  }
  // reuse the shipped scan file-input flow, bound to THIS slot's name
  // No `capture`: a wall-mounted tablet's rear camera faces the wall — let the system offer both.
  const inp=document.createElement('input'); inp.type='file'; inp.accept='image/*';
  inp.onchange=async(e)=>{
    const file=(e.target as HTMLInputElement).files&&(e.target as HTMLInputElement).files[0]; if(!file)return;
    say('scanning…');
    try{
      const b64=await photoToJpegBase64(file);
      const r=await adminFetch('/identity/scan',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({player:nm,image_b64:b64})});
      if(r.ok){ await slotLinked(i, nm, r); return; }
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
  for(const b of document.querySelectorAll<HTMLElement>('.setup-n'))
    b.onclick=()=>{ SETUP_N=+b.dataset.n!; renderSetupSlots(); };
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
    const players: string[]=[]; const seen=new Set();
    for(let i=0;i<SETUP_N;i++){
      const v=slotName(i);
      if(!validPlayer(v)){ say('Player '+(i+1)+' needs a real name (3+ letters, not "player")', true); flagName(i); return; }
      const k=v.toLowerCase();
      if(seen.has(k)){ say('Two players can\u2019t share a name', true); flagName(i); return; }
      seen.add(k); players.push(v);
    }
    // Ranked is a REQUIREMENT: re-check sign-in NOW (the line above could be stale if Start is
    // tapped before the identity fetches resolve), then block with the how-to instead of
    // degrading. The server re-validates anyway (routes/game.py 409s) — this is the friendly layer.
    if(SETUP_N===2) await refreshClaims();      // a stale answer must not start the wrong kind of game
    if(SETUP.ranked(ctx())){
      if(!RANKED_OK){
        const canSwitch=shown(SETUP.match, ctx()).some(o=>o.id==='ranked');
        say('A ranked match needs a Player ID for both players — tap “Add ID” next to each name'
          +(canSwitch?' (or switch Ranked off)':''), true);
        return;
      }
    }
    const built=SETUP.build(SETUP_MODE, players, ctx());
    if('error' in built){ say(built.error, true); return; }
    // remember what this tablet chose (an emptied text answer forgets it)
    for(const o of allOpts(SETUP)) if(o.persist && !OPENED.keepStored){
      try{
        const v=String(VALUES[o.id]??'').trim();
        if(v) localStorage.setItem(o.persist, v); else localStorage.removeItem(o.persist);
      }catch(e){ /* storage blocked: the choice still applies to this game*/ }
    }
    await startGame(built.mode, players, built.cfg);
  };
}
