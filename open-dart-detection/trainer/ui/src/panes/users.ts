/**
 * User manager (current-player chip + roster modal) and the player-ID claim
 * ceremony (create / import / scan / forget).
 *
 * Moved out of main.ts as one cluster: a roster row opens the ceremony, and the
 * ceremony sets the default player. No longer verbatim: its board reads go through
 * lib/api (boardJson / rosterPlayers), and new code here follows
 * "new code uses" rule.
 *
 * validPlayer() comes along because it defines what a player NAME is, and the
 * user manager is where names are made. main/setup import it back.
 *
 * The top-level `$(..)` wirings are gathered into init() in their original
 * relative order; the function declarations above are untouched.
*/
import { type IdStatus, guestLeft, idMark, rescanLine, rescanWhere } from '../lib/player_status'
import { markGuestClock } from '../lib/guest_clock'
import { $, esc } from '../lib/dom'
import { hideScreen, showScreen } from '../app/panes'
import { boardFetch } from '../lib/transport'
import { restoreFailureText } from '../lib/detached_copy.ts'
import { boardJson, rosterAnswer, rosterPlayers } from '../lib/api'
import { adminFetch } from '../lib/admin_fetch'
import { isHostedSession, mergeHostedPlayer } from '../lib/online/hosted_player'
import { HOSTED_ID_NOTE, closedSay, renameDone, shortNpub, switchAsk, switchDone } from '../lib/player_id'
import {
  addPlayerNudgeHtml,
  appendGroupedRows,
  fillColorPopover,
  paintStatsOffBadge,
  rememberColor,
} from '../lib/roster_ui'
import { st as appState } from '../lib/state'
import { accent, loadColors } from '../lib/colors'
import { forgetHouseholdSlot, householdSlot, openGuestPane } from './guest'
import { renewedLine } from '../lib/renew'
import { requestUnlock } from '../lib/guest_lock'
import { type Resident, TAP_YOUR_NAME, paintResidents } from '../lib/residents'
import { boardPinForNudge, refreshAdmins } from './admins'
import { WORDS_ASK, WORDS_HELP, WORDS_HOW, WORDS_YES, explainerHtml, wordsCheckDue } from '../lib/id_nudge'
import { liveScanAvailable, scanFailedText, scanLive } from '../lib/live_scan'
import { CLAIM_PARTS, claimView } from '../lib/claim_view'
import { keyHeld } from '../lib/archive_view'
import { clearArchive, mountArchive, openArchive } from 'virtual:archive-step'
import { MY_SETTINGS_NOTE, mySettingsView } from '../lib/my_settings'
import { type Sending, noGroupsWhy, settingsLine, stillSendsLine } from '../lib/sharing'
import { askAfterAdding, askGlobal, askSharing } from './sharing'
import { NEW_GROUP_SAY, passphraseWarning } from '../lib/groups'
import { ID_HOWTO, howtoStepFor, howtoStepsHtml } from '../lib/id_howto'
import { BACKUP_NOT_DONE, WORDS_GONE_LINE, backupWarn, freeAsk, freeDone, needsBackup, onlyHereLine, openBoardPinNudge, removeFromListAsk } from '../lib/board_id'


// A player is a NAME, not a placeholder: 3+ characters, and the reserved default "player" is
// dead — anonymous rows can never be claimed by an identity, pollute
// leaderboards, and split one human's history.
export function validPlayer(n){ n=(n||'').trim(); return n.length>=3 && n.toLowerCase()!=='player'; }
const NAME_RULE='names need 3+ letters ("player" is reserved)';

// --- player ID: claim ceremony (create/import), restore prompt ---
function claimShow(section){
  $('claim-import-msg').textContent='';   // a stale error must never greet a new ceremony
  hideKeyConfirm();
  $('claim-approve-msg').textContent='';
  for(const s of ['claim-init','claim-words','claim-import','claim-approve','claim-archive-step'])
    $(s).classList.toggle('hidden', s!==section);
  $('claim-steps').classList.toggle('hidden', section==='claim-init');
  // ✕ is the start's way out only: on the words, the import, a resident's tap and the
  // archive it is not offered, so Escape and the back key (which press it) can not close them away
  $('claim-close').classList.toggle('hidden', section!=='claim-init');
  showScreen('claim-pane');
}
/** Something on the screen went through (a Remove, a linked ID, Restore, an answer to the paper
 *  question): ✕ then redraws the Players list it closes back to. ✕ is the one way out,
 *  so this is kept as a flag, not a label.*/
let CLAIM_ACTED=false;
function claimDone(){ CLAIM_ACTED=true; }
function claimHide(){
  const acted=CLAIM_ACTED;
  CLAIM_ACTED=false;
  // the words must not linger in the DOM after the ceremony
  $('claim-wordlist').innerHTML=''; $('claim-qr').innerHTML=''; ($('claim-phrase') as HTMLInputElement).value='';
  clearArchive();
  ($('claim-scan-file') as HTMLInputElement).value='';   // drop any picked photo so a re-open can't reuse a stale File
  endImportNew();
  hideKeyConfirm();
  $('claim-restore-msg').textContent='';
  ($('claim-more') as HTMLDetailsElement).open=false;
  hideScreen('claim-pane');
  // Something was done here (a Remove: the rows, the scan-once line), so the Players
  // list this screen was opened from is redrawn. It comes back in pane_nav's observer turn,
  // after this returns — hence the next tick, and only when it is showing again.
  if(acted) setTimeout(refreshUserManager, 0);
  const f=afterClaim; afterClaim=null; if(f) f();
}
/** Show exactly the parts of the start step that belong to this state (lib/claim_view).*/
function applyClaimView(st: IdStatus | null){
  const v=claimView(st);
  for(const id of CLAIM_PARTS) $(id).classList.toggle('hidden', !v.show.has(id));
  HOWTO_FIT=st ? howtoStepFor(v.state) : 0;
  return v;
}
/** The Player ID how-to: one small card over the screen, all five steps; on the Player ID
 *  screen the step that fits the player's state is marked and scrolled to (lib/id_howto). Its ✕ is the
 *  way out, and Escape / back press it (it is a registered screen above the one it was opened on).*/
let HOWTO_FIT=0;
function openHowto(fit: number){
  $('howto-steps').innerHTML=howtoStepsHtml(fit);
  showScreen('howto-pane');
  const on=$('howto-steps').querySelector('[data-fit]');
  if(on) on.scrollIntoView({block:'nearest'});
}
/** The start of the Player ID screen: whose ID it is, the short ID with Copy, one main
 *  card, "On this board", and "More" with "Restore history from central". Restore
 *  is a button here, never a prompt after an import. What shows is lib/claim_view's answer.*/
async function paintClaimInit(nm: string){
  const who=(nm||'').trim();
  const pane=$('claim-pane') as HTMLElement;
  pane.dataset.loading='1';
  $('claim-who').textContent=who; $('claim-who-sep').classList.toggle('hidden', !who);
  // nothing of the last player's screen may show while the board answers for this one
  applyClaimView(null);
  $('claim-household').classList.add('hidden');
  $('claim-restore-msg').textContent='';
  $('claim-free-msg').textContent='';
  $('claim-switch-say').classList.add('hidden');
  ($('claim-more') as HTMLDetailsElement).open=false;
  const out=await boardJson('/identity/status?player='+encodeURIComponent(who));
  const st=(out.ok && out.body) ? out.body as IdStatus & { grant_id?: string } : null;
  CLAIM_ST=st || { claimed: false };
  const v=applyClaimView(st);
  // the hosted page has no archive row and no field for it 
  if(isHostedSession()) $('claim-archive').classList.add('hidden');
  delete pane.dataset.loading;
  // no way in without the board's answer: its own sentence (a rig without player IDs says why), or this
  if(!st){ $('claim-restore-msg').textContent=String(out.detail || 'The board did not answer. Close this and try again.'); return; }
  if(v.show.has('claim-mine')) paintMine(who, st);
  if(v.show.has('claim-rename-box')) paintRename(who);
  if(v.show.has('claim-still')) paintStill(who, st);
  if(v.state==='closed'){
    // the one closed state: the name is a Player ID's that has no proof here now. It
    // plays again with that ID: a guest pass, or the 12 words typed here — never a new ID.
    $('claim-closed-say').textContent=closedSay(who);
    $('claim-closed-guest').onclick=()=>{
      hideScreen('claim-pane');
      // the renewal of this closed row (/): bound to its Player ID
      openGuestPane((display) => {
        setDefaultPlayer(display); refreshUserManager();
        $('user-msg').textContent = renewedLine(display);
      }, { renew: who });
    };
    $('claim-free').onclick=()=>{ void freeName(who); };
    return;
  }
  // a guest's screen: the pass and ending it — never create, import or restore.
  // Someone who lives here with a household pass sees the same: their pass, and leaving.
  const household=v.state==='household';
  if(st.resident || household) void paintHousehold(who, st.npub || '');
  if(v.state==='guest' || v.state==='ended_guest' || household){
    $('claim-guest-kind').textContent = household ? 'Lives here' : 'Guest pass';
    const until=$('claim-guest-until');
    until.textContent = household ? 'household pass' : (st.locked ? 'ended' : guestLeft(st.exp));
    if(!household && !st.locked && st.exp) markGuestClock(until, st.exp, '');
    else { delete until.dataset.guestExp; delete until.dataset.guestPre; }
    ($('claim-guest-end') as HTMLButtonElement).disabled=!st.grant_id;
    // an ended guest whose phone is lost: Free this name, the same rule as a closed name
    $('claim-guest-free').onclick=v.state==='ended_guest' ? ()=>{ void freeName(who); } : null;
    $('claim-guest-end').onclick=async()=>{
      const slot=household ? householdSlot(st.grant_id || '') : null;
      const body=slot ? {grant_id: st.grant_id, nonce: slot.nonce, host_key: slot.host_key}
                      : {grant_id: st.grant_id};
      const r=await boardJson('/guest/end', {method:'POST', headers:{'Content-Type':'application/json'},
                                             body:JSON.stringify(body)});
      if(r.ok){ if(household && st.grant_id) forgetHouseholdSlot(st.grant_id); claimDone(); await paintClaimInit(who); }
      else $('claim-restore-msg').textContent=String(r.detail || 'could not remove — try again');
    };
    return;
  }
  if(st.claimed && st.npub){
    // "ID ✓" and, quiet beside it, the ID's short form — never the whole key on the screen
    // (the short form makes the ID "real"); Copy copies the whole key
    $('claim-npub').textContent='ID ✓'; ($('claim-npub') as HTMLElement).dataset.full=st.npub;
    $('claim-npub-short').textContent=shortNpub(st.npub);
    $('claim-npub-copy').textContent='Copy';
    paintWordsCheck(who, st);
    await paintBackup(who, st);
  }
}
/** The no of a player whose name plays no more here: it stops what still waits.*/
function paintStill(who: string, st: IdStatus){
  $('claim-still-say').textContent=stillSendsLine(who, st.sending);
  $('claim-still-stop').onclick=async()=>{
    const [err, said]=await stopSending(who);
    if(!err){ claimDone(); await paintClaimInit(who); }
    $('claim-restore-msg').textContent=said;
  };
}
async function stopSending(who: string): Promise<[string | null, string]> {
  const err=await rosterPost('/roster/sharing', who, [], {yes: false});
  return [err, err ? ('Not saved: '+err) : ('Stopped. No more games of '+who+' are sent.')];
}
/** The same for players who were taken off the list: no row leads to their screen any more.*/
function paintLeft(names: string[], sending: Sending | undefined){
  const box=$('user-left');
  box.classList.toggle('hidden', !names.length);
  box.replaceChildren(...names.map(who=>{
    const card=document.createElement('section');
    card.className='su-card cl-card';
    const say=document.createElement('p');
    say.className='text-sm';
    say.textContent=stillSendsLine(who, sending);
    const stop=document.createElement('button');
    stop.type='button';
    stop.className='cl-secondary';
    stop.textContent=$('claim-still-stop').textContent;
    stop.onclick=async()=>{
      const [err, said]=await stopSending(who);
      if(!err) refreshUserManager();
      $('user-msg').textContent=said;
    };
    card.append(say, stop);
    return card;
  }));
}
/** "My settings": this player's own checkout, correction style, colour,
 *  Stats and Global, stored on their row (open: personal settings need no PIN). A change is sent
 *  at once and the maps the game reads (colours, checkout, correction) are refreshed.*/
function paintMine(who: string, ids: IdStatus){
  const hasId=!!ids.claimed || ((!!ids.guest || !!ids.household) && !ids.locked);
  const onPass=!ids.claimed && (!!ids.guest || !!ids.household) && !ids.locked;
  const v=mySettingsView(ids.settings, {has_id: hasId, on_pass: onPass, sharing: ids.sharing, global: ids.global});
  $('ms-note').textContent=MY_SETTINGS_NOTE;
  const goes=settingsLine(ids.sharing, ids.sending);
  $('ms-sharing').classList.toggle('hidden', !goes);
  $('ms-sharing-say').textContent=goes ? goes.text : '';
  $('ms-sharing-go').textContent=goes ? goes.action : '';
  $('ms-sharing-go').onclick=async()=>{
    if(await askSharing([who], ids.sending || {})!=='answered') return;
    claimDone(); await paintClaimInit(who);
  };
  $('ms-msg').textContent='';
  const ck=$('ms-checkout') as HTMLSelectElement, style=$('ms-style') as HTMLSelectElement,
        cf=$('ms-confirm') as HTMLSelectElement;
  ck.value=v.checkout; style.value=v.style; cf.value=v.confirm;
  // "As this tablet" names the tablet's style, so the choice reads as what will happen
  (style.options[0] as HTMLOptionElement).textContent='As this tablet ('+(appState.CORR_TABLET.style==='crosshair' ? 'Crosshair' : 'Tap')+')';
  cf.disabled=v.confirmDisabled || v.style==='';
  cf.classList.toggle('opacity-40', cf.disabled);
  const say=(err: string | null, ok: string)=>{ $('ms-msg').textContent=err ? ('Not saved: '+err) : ok; };
  const after=async(err: string | null, ok: string)=>{ say(err, ok); claimDone(); await loadColors(); };
  ck.onchange=async()=>{ await after(await rosterPost('/roster/checkout', who, [], {checkout: ck.value}), 'Checkout saved.'); };
  const sendCorr=async()=>{
    const body=style.value ? {style: style.value, confirm: style.value==='tap' ? 'timeout' : cf.value}
                           : {style: null, confirm: null};
    cf.disabled=style.value!=='crosshair'; cf.classList.toggle('opacity-40', cf.disabled);
    await after(await rosterPost('/roster/correction', who, [], body), 'Correction saved.');
  };
  style.onchange=sendCorr; cf.onchange=sendCorr;
  const sw=$('ms-color') as HTMLButtonElement, pop=$('ms-color-pop');
  const color=ids.settings?.color || accent(who, 0);
  sw.style.background=color;
  pop.classList.add('hidden');
  sw.onclick=(ev)=>{
    ev.stopPropagation();
    if(!pop.classList.contains('hidden')){ pop.classList.add('hidden'); return; }
    fillColorPopover(pop, color, async(c)=>{
      pop.classList.add('hidden'); sw.style.background=c;
      await after(await rosterPost('/roster/color', who, [], {color: c}), 'Colour saved.');
    });
    pop.classList.remove('hidden');
  };
  const stats=$('ms-stats') as HTMLButtonElement, glob=$('ms-global') as HTMLButtonElement;
  stats.textContent=v.statsLabel; stats.setAttribute('aria-pressed', v.statsOn ? 'true' : 'false');
  stats.classList.toggle('line-through', !v.statsOn);
  stats.classList.toggle('bg-surface-3', v.statsOn); stats.classList.toggle('bg-surface-1', !v.statsOn);
  stats.onclick=async()=>{
    const err=await rosterPost('/roster/stats', who, [], {enabled: !v.statsOn});
    claimDone(); if(!err) await paintClaimInit(who);
    say(err, statsSwitchNote(who, !v.statsOn));      // after the repaint, which clears the line
  };
  glob.textContent=v.globalLabel; glob.title=v.globalTitle;
  glob.setAttribute('aria-pressed', v.globalOn ? 'true' : 'false');
  glob.classList.toggle('line-through', !v.globalOn);
  glob.classList.toggle('bg-surface-3', v.globalOn); glob.classList.toggle('bg-surface-1', !v.globalOn);
  glob.disabled=v.globalMuted; glob.classList.toggle('roster-pill-muted', v.globalMuted);
  glob.onclick=async()=>{
    if(v.globalMuted) return;
    const got=await switchGlobal(who, !v.globalOn, v.globalAsks, ids.sending);
    if(!got) return;
    claimDone(); if(!got.err) await paintClaimInit(who);
    say(got.err, globalSwitchNote(who, got.shown));
  };
  paintMyGroups(who, noGroupsWhy(hasId, ids.sharing), ids.settings?.groups || []);
}
/** My groups: the groups this player's ID belongs to, joined and left here, open.
 *  A NEW group is offered six words; a short typed passphrase is warned about, never refused.*/
function paintMyGroups(who: string, why: string, groups: Array<{ hash: string; name: string }>){
  $('ms-grp-noid').textContent=why;
  $('ms-grp-noid').classList.toggle('hidden', !why);
  $('ms-grp-form').classList.toggle('hidden', !!why);
  const ul=$('ms-grp-list'); ul.innerHTML='';
  for(const g of groups){
    const li=document.createElement('li');
    li.className='flex items-center gap-2 text-sm bg-surface-2/60 rounded-theme px-3 py-2';
    li.dataset.group=g.hash;
    const name=document.createElement('span'); name.className='font-bold truncate flex-1'; name.textContent=g.name;
    const x=document.createElement('button'); x.type='button';
    x.className='text-ink-faint active:text-danger-text text-sm shrink-0'; x.textContent='leave';
    x.onclick=async()=>{
      const r=await boardJson('/roster/groups/remove', {method:'POST', headers:{'Content-Type':'application/json'},
                                                         body:JSON.stringify({player: who, hash: g.hash})});
      claimDone(); if(r.ok) await paintClaimInit(who);
      $('ms-msg').textContent=r.ok ? ('Left «'+g.name+'».') : ('Not saved: '+String(r.detail || 'HTTP '+r.status));
    };
    li.appendChild(name); li.appendChild(x); ul.appendChild(li);
  }
  const pass=$('ms-grp-pass') as HTMLInputElement, label=$('ms-grp-name') as HTMLInputElement, warn=$('ms-grp-warn');
  pass.value=''; label.value=''; warn.classList.add('hidden');
  pass.oninput=()=>{ const w=passphraseWarning(pass.value); warn.textContent=w; warn.classList.toggle('hidden', !w); };
  ($('ms-grp-new') as HTMLButtonElement).onclick=async()=>{
    const r=await boardJson<{ words?: string | null }>('/groups/passphrase');
    const words=r.ok && r.body ? r.body.words : null;
    if(words){ pass.value=words; warn.classList.add('hidden'); $('ms-msg').textContent=NEW_GROUP_SAY; }
    else $('ms-msg').textContent='Type a passphrase of six words or more.';
    pass.focus();
  };
  ($('ms-grp-join') as HTMLButtonElement).onclick=async()=>{
    const p=pass.value.trim();
    if(!p){ $('ms-msg').textContent='Type the group\u2019s passphrase.'; return; }
    const r=await boardJson<{ groups?: Array<{ hash: string; name: string }> }>('/roster/groups', {method:'POST',
      headers:{'Content-Type':'application/json'}, body:JSON.stringify({player: who, passphrase: p, name: label.value.trim()})});
    if(!r.ok){ $('ms-msg').textContent='Not saved: '+String(r.detail || 'HTTP '+r.status); return; }
    claimDone(); await paintClaimInit(who);
    $('ms-msg').textContent='Joined. Your games here count for the group from now on.';
  };
}
/** A key the board made when the player was added: it lives only on this board until its
 *  12 words are written down. "Show my 12 words" shows them; "I wrote them down" says so to the board,
 *  and the board stops showing them.*/
function paintPinLine(id: string, hasPin: boolean | null): void {
  const el = $(id)
  if (!el) return
  const line = openBoardPinNudge(hasPin)
  el.textContent = line
  el.classList.toggle('hidden', !line)
}
async function paintBackup(who: string, st: IdStatus){
  if(st.made_here && st.backed_up) $('claim-key-not-words').textContent=WORDS_GONE_LINE;
  else if(st.made_here) $('claim-key-not-words').textContent='This board made this Player ID. Its 12 words are your backup everywhere else.';
  else $('claim-key-not-words').textContent='This board stores your key, not your 12 words. Keep your paper backup.';
  if(!needsBackup(st)){ paintPinLine('claim-pin-nudge', null); return; }
  $('claim-backup-say').textContent=onlyHereLine(who);
  $('claim-backup-show').onclick=()=>{ void showBackupWords(who); };
  paintPinLine('claim-pin-nudge', await boardPinForNudge());
}
/** Show my 12 words: the board answers a one-time display token — after a
 *  resident's tap where someone lives — and the token shows the words ONCE, on this screen only. The
 *  token stays with this screen for "I wrote them down", which no other screen can send.*/
async function showBackupWords(who: string){
  const ask=(approver?: string)=>boardJson<{ token?: string, residents?: Resident[], code?: string, detail?: string }>(
    '/identity/backup', {method:'POST', headers:{'Content-Type':'application/json'},
                         body:JSON.stringify(approver ? {player: who, approver} : {player: who})});
  const show=async(token: string)=>{
    const s=await boardJson('/identity/backup/show', {method:'POST', headers:{'Content-Type':'application/json'},
                                                       body:JSON.stringify({token})});
    if(!s.ok){ claimShow('claim-init'); $('claim-restore-msg').textContent=String(s.detail || 'could not show the words — try again'); return; }
    BACKUP_TOKEN=token;
    BACKUP_SCREEN = s.body && typeof s.body.screen === 'string' ? s.body.screen : null;
    showWords(s.body, who);
  };
  const r=await ask();
  if(r.ok && r.body && r.body.token){ await show(r.body.token); return; }
  const body: any = r.body || {};
  if(r.status===403 && body.code==='not_a_resident' && Array.isArray(body.residents)){
    claimShow('claim-approve');
    $('claim-approve-say').textContent=TAP_YOUR_NAME;
    $('claim-approve-key').classList.add('hidden');
    paintResidents($('claim-approve-list'), body.residents as Resident[], async (res) => {
      const t=await ask(res.npub);
      if(t.ok && t.body && t.body.token){ await show(t.body.token); return; }
      $('claim-approve-msg').textContent=String(t.detail || 'could not show the words — try again');
    });
    return;
  }
  $('claim-restore-msg').textContent=String(r.detail || 'could not show the words — try again');
}
/** "Free this name": asked first; where someone lives, one of them taps their name.*/
async function freeName(who: string){
  if(!confirm(freeAsk(who))) return;
  const send=(approver?: string)=>boardJson<{ npub?: string | null, residents?: Resident[], code?: string, detail?: string }>(
    '/identity/free', {method:'POST', headers:{'Content-Type':'application/json'},
                       body:JSON.stringify(approver ? {player: who, approver} : {player: who})});
  const done=async()=>{
    claimShow('claim-init'); claimDone();
    await paintClaimInit(who);
    $('claim-restore-msg').textContent=freeDone(who);
  };
  const r=await send();
  if(r.ok){ await done(); return; }
  const body: any = r.body || {};
  if(r.status===403 && body.code==='not_a_resident' && Array.isArray(body.residents)){
    claimShow('claim-approve');
    $('claim-approve-say').textContent=TAP_YOUR_NAME;
    $('claim-approve-key').classList.add('hidden');
    paintResidents($('claim-approve-list'), body.residents as Resident[], async (res) => {
      const t=await send(res.npub);
      if(t.ok){ await done(); return; }
      $('claim-approve-msg').textContent=String(t.detail || 'could not free the name — try again');
    });
    return;
  }
  $('claim-free-msg').textContent=String(r.detail || 'could not free the name — try again');
}
/** "Change my name": an alias, not a migration — the old name and its games stay the
 *  player's. The form opens in place; the board answers in the line under it.*/
function paintRename(who: string){
  $('claim-rename-box').classList.remove('hidden');
  $('claim-rename-form').classList.add('hidden');
  $('claim-rename-msg').textContent='';
  const field=$('claim-rename-name') as HTMLInputElement;
  field.value='';
  $('claim-rename').onclick=()=>{ $('claim-rename-form').classList.remove('hidden'); field.value=who; field.focus(); };
  $('claim-rename-go').onclick=async()=>{
    const to=(field.value||'').trim();
    // the same name typed again closes the form; a change of capitals is a change (it sticks)
    if(!to || to===who){ $('claim-rename-form').classList.add('hidden'); return; }
    const r=await boardJson<{ player?: string, detail?: string }>('/identity/rename', {method:'POST',
      headers:{'Content-Type':'application/json'}, body:JSON.stringify({player: who, new_name: to})});
    if(!r.ok){ $('claim-rename-msg').textContent=String((r.body && r.body.detail) || 'could not change the name'); return; }
    const now=String((r.body && r.body.player) || to);
    const cur=(($('name') as HTMLInputElement).value||'').trim();
    if(cur.toLowerCase()===who.toLowerCase()) setDefaultPlayer(now);
    claimDone();
    await paintClaimInit(now);
    $('claim-rename-msg').textContent=renameDone(who, now);
  };
}
/** "Do you still have your 12 words on paper?" — once per player whose key is on this board.
 *  Either answer is kept on the board; "Show me how" also says how.*/
function paintWordsCheck(who: string, st: IdStatus){
  const box=$('claim-words-check');
  if(!wordsCheckDue(st)) return;
  $('claim-words-btns').classList.remove('hidden');
  $('claim-words-how').classList.add('hidden');
  box.classList.remove('hidden');
  const answer=(a: string)=>boardJson('/identity/nudge', {method:'POST', headers:{'Content-Type':'application/json'},
                                                         body:JSON.stringify({player: who, answer: a})});
  $('claim-words-yes').onclick=()=>{ box.classList.add('hidden'); claimDone(); void answer('words_yes'); };
  $('claim-words-help').onclick=()=>{
    $('claim-words-btns').classList.add('hidden');
    $('claim-words-how').classList.remove('hidden');
    claimDone();
    void answer('words_help');
  };
}
type PassRow = { grant_id: string, display: string, npub: string, permanent?: boolean, locked?: boolean,
                 aside?: string | null, ended_ts?: number | null }
/** Everyone who lives here with a household pass, each with Remove — on any resident's Player ID
 *  screen. Any resident removes a member; a member's own row is their own Remove.
 *  Below them, each person whose pass is set aside as another board's, as
 *  "<name> — needs to scan once" with Remove: someone who moved out with a lost phone would
 *  otherwise stay counted forever.*/
async function paintHousehold(who: string, selfNpub: string){
  const out=await boardJson<{ guests: PassRow[] }>('/guest/list');
  const all=(out.ok && out.body && out.body.guests) || [];
  const members=all.filter(g => g.permanent && !g.locked && g.npub!==selfNpub);
  // one row per person, as the Players line counts them (the newest pass names them)
  const aside=new Map<string, PassRow>();
  for(const g of all) if(g.permanent && g.aside==='other_board' && g.ended_ts==null) aside.set(g.npub, g);
  const box=$('claim-household-list'); box.innerHTML='';
  $('claim-household').classList.toggle('hidden', !members.length && !aside.size);
  for(const m of members){
    const row=document.createElement('div');
    row.className='cl-member';
    row.dataset.grant=m.grant_id;
    row.innerHTML='<span class="flex-1">'+esc(m.display)+' <span class="text-xs text-ink-muted">'+esc(shortNpub(m.npub))+'</span></span>';
    const b=document.createElement('button');
    b.type='button'; b.className='cl-mini cl-danger'; b.textContent='Remove';
    b.onclick=async()=>{
      if(!confirm('Remove '+m.display+' from this board?\n\nTheir household pass ends now. Their phone keeps their ID.')) return;
      const slot=householdSlot(m.grant_id);
      const body=slot ? {grant_id: m.grant_id, nonce: slot.nonce, host_key: slot.host_key}
                      : {grant_id: m.grant_id};
      const r=await boardJson('/guest/end', {method:'POST', headers:{'Content-Type':'application/json'},
                                             body:JSON.stringify(body)});
      if(r.ok){ forgetHouseholdSlot(m.grant_id); claimDone(); await paintHousehold(who, selfNpub); }
      else $('claim-restore-msg').textContent=String(r.detail || 'could not remove '+m.display+' — try again');
    };
    row.appendChild(b); box.appendChild(row);
  }
  for(const m of aside.values()){
    const row=document.createElement('div');
    row.className='cl-member';
    row.dataset.grant=m.grant_id;
    row.innerHTML='<span class="flex-1">'+esc(m.display)+' — needs to scan once</span>';
    const b=document.createElement('button');
    b.type='button'; b.className='cl-mini cl-danger'; b.textContent='Remove';
    b.onclick=async()=>{
      if(!confirm('Remove '+m.display+' from this board?\n\nNobody asks them to scan any more. Their games stay under the name.')) return;
      const r=await boardJson('/guest/end', {method:'POST', headers:{'Content-Type':'application/json'},
                                             body:JSON.stringify({grant_id: m.grant_id, approver: selfNpub})});
      if(r.ok){ claimDone(); await paintHousehold(who, selfNpub); }
      else $('claim-restore-msg').textContent=String(r.detail || 'could not remove '+m.display+' — try again');
    };
    row.appendChild(b); box.appendChild(row);
  }
}

// --- a new permanent ID on a board where someone lives: a resident's tap ---
/** The board parked the words or a new ID until someone who lives here taps their name.*/
function showResidentApproval(player: string, body: any, kind: 'import' | 'new'){
  claimShow('claim-approve');
  $('claim-approve-say').textContent=TAP_YOUR_NAME;
  $('claim-approve-key').classList.toggle('hidden', !body.npub);
  $('claim-approve-npub').textContent=shortNpub(String(body.npub||''));
  paintResidents($('claim-approve-list'), (body.residents||[]) as Resident[], async (r) => {
    const out=await boardJson('/identity/approve', {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({pending_id: body.pending_id, approver: r.npub})});
    if(!out.ok){
      $('claim-approve-msg').textContent = out.status===404 ? 'That took too long — start again.'
        : String(out.detail || 'could not approve — try again');
      return;
    }
    if(kind==='new'){ showWords(out.body); return; }
    // an ID this board knows goes under its own name, as handleImportReply does: the
    // board parked the words for that name, and its answer names it
    const to=String((out.body as { player?: string } | null)?.player || player);
    if(!IMPORT_NEW && to.toLowerCase()!==player.toLowerCase()) setDefaultPlayer(to);
    await _importDone(to);
  });
}
/** Open the claim pane on the resident's tap from game setup, then return there on close.*/
export function openResidentApprovalFor(player: string, body: any, onClose: ()=>void){
  const inp=$('name') as HTMLInputElement; const prev=inp.value;
  inp.value=player;
  afterClaim=()=>{ inp.value=prev; onClose(); };
  showResidentApproval(player, body, 'import');
}
/** The 12 words of a new ID, shown once — or of a key this board made, for its backup (`backupFor`).
 * "I wrote them down" then tells the board, which stops showing them. */
let BACKUP_FOR: string | null = null;
/** The one-time display token that showed this screen a board-made ID's words.*/
let BACKUP_TOKEN: string | null = null;
/** The secret show returned with those words. done deletes the board's copy only with it. */
let BACKUP_SCREEN: string | null = null;
let CLAIM_ST: IdStatus = { claimed: false };
function showWords(d: any, backupFor: string | null = null){
  BACKUP_FOR=backupFor;
  $('claim-words-warn').textContent = backupFor
    ? 'These words ARE your Player ID: anyone who has them is you. Don\u2019t screenshot; write. When they are on paper, tap I wrote them down.'
    : 'Shown ONCE. These words ARE your player ID — anyone who has them is you. Don\u2019t screenshot; write.';
  $('claim-wordlist').innerHTML=String(d.words||'').split(' ').map(w=>'<li>'+esc(w)+'</li>').join('');
  $('claim-copy').textContent='📋 Copy words';
  if(d.qr_png){const im=document.createElement('img'); im.src=d.qr_png;
    im.alt='QR of your 12 words'; im.className='mx-auto w-48 h-48'; $('claim-qr').appendChild(im);}
  else if(d.qr_svg)$('claim-qr').innerHTML=d.qr_svg;
  claimShow('claim-words');
  paintPinLine('claim-words-pin', null);
  void boardPinForNudge().then((hasPin) => paintPinLine('claim-words-pin', hasPin));
}
/** The hosted page never opens the Player ID screen.*/
function hostedRefuses(): boolean {
  if(!isHostedSession()) return false;
  alert(HOSTED_ID_NOTE);
  return true;
}
/** Players' "Type my 12 words": the words step for a name
 *  with no ID made first. The name is held here, never in #name, until the board took the ID — a name
 *  left behind as the current player would get a board-made ID at the next game start (the throwaway
 *  key this button is for). `name` is '' when nothing was typed: the step asks for it.*/
let IMPORT_NEW: { name: string } | null = null
function endImportNew(){
  IMPORT_NEW=null;
  $('claim-import-name-row').classList.add('hidden');
  ($('claim-import-name') as HTMLInputElement).value='';
}
/** Whose ID the words step puts on: #name, or the new player's name (asked for in the step).*/
function importName(): string | null {
  if(!IMPORT_NEW) return (($('name') as HTMLInputElement).value||'').trim();
  const nm=IMPORT_NEW.name || (($('claim-import-name') as HTMLInputElement).value||'').trim();
  if(!validPlayer(nm)){ $('claim-import-msg').textContent=NAME_RULE; return null; }
  return nm;
}
function openImportNew(typed: string){
  if(hostedRefuses()) return;
  if(typed && !validPlayer(typed)){ $('user-msg').textContent=NAME_RULE; return; }
  hideScreen('user-pane');
  claimShow('claim-import');
  IMPORT_NEW={ name: typed };
  $('claim-who').textContent=typed; $('claim-who-sep').classList.toggle('hidden', !typed);
  $('claim-import-name-row').classList.toggle('hidden', !!typed);
  ($(typed ? 'claim-phrase' : 'claim-import-name') as HTMLElement).focus();
}
async function openClaimFor(nm, section='claim-init'){
  if(hostedRefuses()) return;
  endImportNew();
  setDefaultPlayer(nm);
  claimShow(section);
  await paintClaimInit(nm);
}
/**
 * The same Player ID screen, opened from game setup for ONE named player ("Create a new ID",
 * "Type my 12 words", or managing a linked one). The ceremony reads its player from #name, so
 * that is borrowed for the visit and handed back on close — it must not make player 2 this
 * tablet's default. The player is put on the roster first: an ID belongs to a listed name.
*/
let afterClaim: (()=>void)|null = null
export async function openPlayerIdFor(nm: string, onClose: ()=>void, section='claim-init'){
  if(hostedRefuses()) return;
  const who=(nm||'').trim(); const inp=$('name') as HTMLInputElement; const prev=inp.value;
  endImportNew();
  await rosterPost('/roster', who);
  inp.value=who;
  afterClaim=()=>{ inp.value=prev; onClose(); };
  claimShow(section);
  await paintClaimInit(who);
  if(section==='claim-import') ($('claim-phrase') as HTMLElement).focus();
}

// --- a raw key on a board with no ID yet: the notice, then the tick ---
// The pending resend lives only here, only until the pane closes: the typed text or the photo.
let pendingKey: { player: string, words?: string, image_b64?: string } | null = null
function hideKeyConfirm(){
  pendingKey=null;
  $('claim-confirm').classList.add('hidden');
  ($('claim-confirm-tick') as HTMLInputElement).checked=false;
  ($('claim-confirm-go') as HTMLButtonElement).disabled=true;
}
/** Show the board's notice for a raw key and wait for the tick. Also used by game setup's scan.*/
export function showKeyConfirm(player: string, body: any, resend: { words?: string, image_b64?: string }){
  claimShow('claim-import');
  pendingKey={player, ...resend};
  $('claim-confirm-notice').textContent=String(body.notice||body.detail||'');
  $('claim-confirm-npub').textContent=shortNpub(String(body.npub||''));
  $('claim-confirm').classList.remove('hidden');
}
/** Open the claim pane on the confirmation step from game setup, then return there on close.*/
export function openKeyConfirmFor(player: string, body: any, resend: { words?: string, image_b64?: string }, onClose: ()=>void){
  const inp=$('name') as HTMLInputElement; const prev=inp.value;
  inp.value=player;
  afterClaim=()=>{ inp.value=prev; onClose(); };
  showKeyConfirm(player, body, resend);
  void paintClaimInit(player);    // "back" from here shows THIS player, not the last one painted
}
/** One reader for every import/scan answer: done, the key step, or the board's own sentence.*/
async function handleImportReply(r: Response, nm: string, resend: { words?: string, image_b64?: string }){
  if(r.ok){
    // an ID this board knows goes under its own name, whatever name it was typed for
    let body: any = {}; try{ body=await r.clone().json(); }catch(e){ /* no body: the typed name*/ }
    const to=String(body.player||nm);
    if(to.toLowerCase()!==nm.toLowerCase()) setDefaultPlayer(to);
    await _importDone(to); return;
  }
  let body: any = {}; try{ body=await r.json(); }catch(e){ /* non-JSON error body: generic line below*/ }
  if(body.code==='confirm_own_board'){ showKeyConfirm(nm, body, resend); return; }
  if(body.code==='resident_approval'){ showResidentApproval(nm, body, 'import'); return; }
  hideKeyConfirm();
  $('claim-import-msg').textContent=String(body.detail||'could not use that — try again');
}
// --- user manager: current-player chip + roster modal ---
export function setDefaultPlayer(name){
  const nm=(name||'').trim();
  ($('name') as HTMLInputElement).value=nm; if(nm) localStorage.setItem('dt_name',nm);
  refreshUserChip();
}
let onPlayerChange: (() => void) | null = null;
/** The home repaints for the picked player (panes/start registers it; no import cycle).*/
export function setPlayerChangeHook(fn: (() => void) | null): void { onPlayerChange = fn; }
export function refreshUserChip(){
  const nm=(($('name') as HTMLInputElement).value||'').trim();
  const el=$('user-chip-name'); if(el) el.textContent = nm || 'pick a player';
  void paintChipMark(nm);
  void paintChipStats(nm);
  if(onPlayerChange) onPlayerChange();
}
let chipAsk=0
/** 🔑✓ for a resident with a key, 🔑 5h 12m for a guest; a later pick wins.*/
async function paintChipMark(nm: string){
  const mark=$('user-chip-mark'); if(!mark) return;
  const mine=++chipAsk;
  mark.textContent='';
  if(!nm) return;
  const out=await boardJson('/identity/status?player='+encodeURIComponent(nm));
  if(mine!==chipAsk) return;
  const ids=out.ok ? out.body as IdStatus : null;
  const m=idMark(ids);
  mark.textContent = m ? ' '+m : '';
  if(ids?.guest && !ids.locked && ids.exp) markGuestClock(mark, ids.exp, ' 🔑 ');
  else { delete mark.dataset.guestExp; delete mark.dataset.guestPre; }
}
let chipStatsAsk=0
/** Amber "Stats off" when the active Trainer player has no_stats.*/
async function paintChipStats(nm: string){
  const badge=$('user-chip-stats');
  const mine=++chipStatsAsk;
  if(!nm){ paintStatsOffBadge(badge, false); return; }
  const players=await rosterPlayers();
  if(mine!==chipStatsAsk) return;
  const key=nm.toLowerCase();
  const row=(players||[]).find(p => (p.name||'').toLowerCase()===key);
  paintStatsOffBadge(badge, !!(row && row.no_stats));
}
/** POST {player} to a roster/identity route. Returns null on success (or on a status listed in
 *  `fine`), else a short reason for the user — these used to be try{}catch(e){} with no r.ok
 *  check, so a failed add said "✓ ready" and a failed remove left the key on the board.*/
async function rosterPost(path: string, player: string, fine: number[] = [],
                          more: Record<string, unknown> = {}): Promise<string | null> {
  try{
    const r=await adminFetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({player, ...more})});
    if (r.ok) return null;
    // a cancelled PIN is never "fine": nobody approved it
    const code = r.status === 409 ? String(((await r.json().catch(() => null)) || {}).code || '') : '';
    if (code === 'admin_pin') return 'no PIN';
    return fine.includes(r.status) ? null : ('HTTP '+r.status);
  }catch(e){ return 'board not answering'; }
}

/** Global off is one tap. On is the player's own yes to a question (panes/sharing), except on a board
 *  that knows only the switch. null = Cancel, nothing changed.*/
async function switchGlobal(name: string, show: boolean, asks: boolean, sending?: Sending):
    Promise<{ err: string | null; shown: boolean } | null> {
  if(!show || !asks) return { err: await rosterPost('/roster/global', name, [], {show}), shown: show };
  let shown=false;
  const got=await askGlobal(name, sending || {}, (_q, yes)=>{ shown=yes; });
  if(got==='cancelled') return null;
  return { err: got==='refused' ? 'not from this page' : null, shown };
}
function globalSwitchNote(name: string, shown: boolean): string {
  return shown ? (name+'\u2019s new scores go on the Global board.')
    : (name+'\u2019s new scores stay off the Global board. Scores already there stay; this board and your groups list everything.');
}
function statsSwitchNote(name: string, enabled: boolean): string {
  return enabled ? (name+'\u2019s games are recorded in stats again')
    : (name+'\u2019s games stay off stats (and Global). Past games are unchanged.');
}

/** Redraw the list after a change — but only while the pane is still open. The board's answer
 *  can arrive after "close" was tapped; calling openUserManager() then put the pane back on
 *  top of whatever screen came next (0.10.6's browser tests in CI: the players list covering
 *  the mode tiles and the setup screen).*/
function refreshUserManager(){
  if(!$('user-pane').classList.contains('hidden')) openUserManager();
}
/** "N people need to scan once: this board has a new ID." — household passes restored from a
 *  board with another id are kept aside, not members. Here, beside 🏠 Lives here,
 *  because that is where the rescan starts and anyone sees it, a board without residents too.
 *  Under it, while someone lives here (a row with ID ✓), where someone who moved out is removed:
 *  that resident's Player ID screen. A line, not a button: with several
 *  residents a tap has no single screen to open, and the ID ✓ it names is in the list above.*/
async function paintRescan(hosted: boolean, anyResident: boolean){
  const line=$('user-rescan'), where=$('user-rescan-where');
  line.classList.add('hidden'); where.classList.add('hidden');
  if(hosted) return;
  const out=await boardJson<{ new_board_id?: number }>('/guest/list');
  const n=out.ok && out.body ? out.body.new_board_id : 0;
  const text=rescanLine(n), hint=rescanWhere(n, anyResident);
  line.textContent=text; where.textContent=hint;
  line.classList.toggle('hidden', !text);
  where.classList.toggle('hidden', !hint);
}
export async function openUserManager(){
  const box=$('user-list'); box.innerHTML='<div class="text-ink-faint text-center">loading…</div>';
  showScreen('user-pane');
  void refreshAdmins();      // the one-time owner line shows here too
  const answer=await rosterAnswer();
  paintLeft(answer?.still_sends || [], answer?.sending);
  const players=mergeHostedPlayer(answer?.players || [])
  const status=await Promise.all(players.map(async p=>{
    const out=await boardJson('/identity/status?player='+encodeURIComponent(p.name));
    return (out.ok && out.body) || {}; }));
  const cur=(($('name') as HTMLInputElement).value||'').trim().toLowerCase();
  const hosted=isHostedSession();
  box.classList.toggle('roster-grid-nosettings', hosted);   // the hosted page has no Settings column
  // someone who LIVES here (a board-made ID is not a resident): the board says so
  const anyResident=players.some((_p, i) => !!(status[i] as IdStatus).resident);
  void paintRescan(hosted, anyResident);
  box.innerHTML = players.length ? '' : '<div class="text-ink-faint text-center">no players yet — add one below</div>';
  if(!players.length) return;
  appendGroupedRows(box, players, status as Array<IdStatus | undefined>, (p, s, i) => ({
    current: p.name.toLowerCase() === cur,
    showGlobal: true,
    showRemove: true,
    showSettings: !hosted,
    hosted,
    slot: i,
    onPick: () => { setDefaultPlayer(p.name); hideScreen('user-pane'); },
    onColor: async (color) => {
      const err = await rosterPost('/roster/color', p.name, [], { color });
      if (err) { $('user-msg').textContent = 'could not save color for '+p.name+' ('+err+') — try again'; return; }
      rememberColor(p.name, color);
      refreshUserManager();
    },
    onStats: async (enabled) => {
      const err = await rosterPost('/roster/stats', p.name, [], { enabled });
      refreshUserManager();
      void paintChipStats((($('name') as HTMLInputElement).value || '').trim());
      $('user-msg').textContent = err
        ? ('could not change Stats for '+p.name+' ('+err+') — try again')
        : statsSwitchNote(p.name, enabled);
    },
    onGlobal: async (show) => {
      const got = await switchGlobal(p.name, show, !!p.global, s?.sending);
      if (!got) return;
      refreshUserManager();
      $('user-msg').textContent = got.err
        ? ('could not change Global for '+p.name+' ('+got.err+') — try again')
        : globalSwitchNote(p.name, got.shown);
    },
    onId: () => { hideScreen('user-pane'); openClaimFor(p.name); },
    onRenew: () => {
      // Renew is its own action: a code for THIS row's Player ID, the same row renewed
      hideScreen('user-pane');
      openGuestPane((display) => {
        setDefaultPlayer(display);
        refreshUserManager();
        $('user-msg').textContent = renewedLine(display);
        void openUserManager();
      }, { renew: p.name });
    },
    onDismissRescan: hosted ? undefined : () => {
      const id = (s as IdStatus | undefined)?.grant_id
      if (!id) return
      void boardFetch('/guest/rescan-dismiss', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ grant_id: id }),
      }).then(() => { refreshUserManager() })
    },
    onRemove: () => {
      requestUnlock('remove-key', () => { void removeResident(p.name, cur, s as IdStatus | undefined); });
    },
  }));
}

async function removeResident(name: string, cur: string, s?: IdStatus): Promise<void> {
  if (s && s.claimed && s.made_here) {
    // a board-made ID: the row goes, the ID stays here — adding the name brings it back
    if (!confirm(removeFromListAsk(name))) return;
    const gone = await rosterPost('/roster/remove', name);
    if (name.toLowerCase() === cur) setDefaultPlayer('');
    refreshUserManager();
    if (gone) $('user-msg').textContent = 'could not remove '+name+' ('+gone+') — try again';
    return;
  }
  if (!confirm('Remove '+name+' from this board?\n\nThe 12 words keep working everywhere; this deletes any key stored HERE and drops the name from the list. A name with a Player ID stays kept for that ID.')) return;
  // The dialog promises the key stored HERE is deleted — so a failed forget must stop the
  // removal and say so, not drop the name while the key quietly stays on the board.
  // 409 = no key here, 501 = this rig stores no keys: both mean nothing is left behind.
  const forgot = await rosterPost('/identity/forget', name, [409, 501]);
  if (forgot) {
    $('user-msg').textContent = 'could not delete '+name+'\u2019s key on this board ('+forgot+') — nothing removed, try again';
    return;
  }
  const removed = await rosterPost('/roster/remove', name);
  if (name.toLowerCase() === cur) setDefaultPlayer('');
  refreshUserManager();
  if (removed) $('user-msg').textContent = 'key deleted, but '+name+' is still listed ('+removed+') — try again';
}

// shared by typed import AND scan-import: back to the Player ID screen, now showing the link.
// No restore prompt: restoring is a button there, so it is never done by accident.
async function _importDone(nm){
  ($('claim-phrase') as HTMLInputElement).value='';
  if(IMPORT_NEW){
    // Players' "Type my 12 words" went through: the row is on the board now, with its ID
    endImportNew();
    ($('user-add') as HTMLInputElement).value='';
    setDefaultPlayer(nm);
  }
  claimShow('claim-init');
  await paintClaimInit(nm);
  $('claim-restore-msg').textContent='Player ID linked ✓';
  claimDone();
}
import { photoToJpegBase64 } from '../lib/photo'
export { photoToJpegBase64 }

export function init(): void {
  $('claim-intro').innerHTML=explainerHtml();
  $('claim-words-ask').textContent=WORDS_ASK;
  $('claim-words-yes').textContent=WORDS_YES;
  $('claim-words-help').textContent=WORDS_HELP;
  $('claim-words-how').innerHTML=WORDS_HOW.map(l=>'<li>'+esc(l)+'</li>').join('');
  $('claim-close').onclick=claimHide;
  $('howto-title').textContent=ID_HOWTO.title;
  $('howto-close').onclick=()=>{ hideScreen('howto-pane'); };
  $('claim-howto').textContent=ID_HOWTO.link;
  $('claim-howto').onclick=()=>openHowto(HOWTO_FIT);
  $('user-howto').textContent=ID_HOWTO.link;
  $('user-howto').onclick=()=>openHowto(0);
  // the hosted page offers none of the Player ID ways in, so no how-to for them either
  $('claim-howto').classList.toggle('hidden', isHostedSession());
  $('user-howto').classList.toggle('hidden', isHostedSession());
  $('user-chip').onclick=openUserManager;
  $('user-close').onclick=()=>{ hideScreen('user-pane'); };
  $('user-add-go').onclick=async()=>{ const v=(($('user-add') as HTMLInputElement).value||'').trim();
    if(!validPlayer(v)){ $('user-msg').textContent=NAME_RULE; return; }
    ($('user-add') as HTMLInputElement).value=''; setDefaultPlayer(v);
    // PERSIST the player to the board's roster BEFORE refreshing the list. setDefaultPlayer only
    // sets the local current-name; without this POST the server never learns the player exists, so
    // openUserManager() re-fetches /roster and shows the OLD list — "it says added, list unchanged".
    const added=await boardJson('/roster',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({player:v})});
    refreshUserManager();
    // a name the board keeps for a Player ID (an old name: "belongs to <current>'s history") says so plainly
    if(!added.ok && added.status===409 && added.detail){ $('user-msg').textContent=String(added.detail); return; }
    if(!added.ok){ $('user-msg').textContent='could not add '+v+' to this board ('+(added.status ? 'HTTP '+added.status : 'board not answering')+') — try again'; return; }
    await askAfterAdding(added.body, v); refreshUserManager();      // the row shows what follows from the answer
    // Stay on the pane and point at Save ID: the 12-word identity makes the name portable.
    $('user-msg').innerHTML=addPlayerNudgeHtml(v, await boardPinForNudge()); };
  $('user-add').addEventListener('keydown',e=>{ if(e.key==='Enter')$('user-add-go').click(); });
  // an ID the player already has: the words step for the typed name, no board-made ID first
  const haveGo=$('user-add-have');
  haveGo.classList.toggle('hidden', isHostedSession());
  haveGo.onclick=()=>{ openImportNew((($('user-add') as HTMLInputElement).value||'').trim()); };
  // someone who lives here: the same code, a resident's tap instead of Add
  const householdGo=$('user-household-go');
  if(householdGo){
    householdGo.classList.toggle('hidden', isHostedSession());
    householdGo.onclick=()=>{
      if(isHostedSession()) return;
      openGuestPane((display)=>{
        setDefaultPlayer(display);
        void openUserManager();
        $('user-msg').textContent='✓ '+display+' lives here';
      }, { household: true });
    };
  }
  const guestGo=$('user-guest-go');
  if(guestGo){
    guestGo.classList.toggle('hidden', isHostedSession());
    guestGo.onclick=()=>{
      if(isHostedSession()) return;
      openGuestPane((display)=>{
        setDefaultPlayer(display);
        void openUserManager();
        $('user-msg').textContent='✓ guest '+display+' added';
      });
    };
  }
  $('claim-have').onclick=()=>claimShow('claim-import');
  // More → Personal archive. Opening it paints the step; it does not import.
  let archiveApproveCancel: (() => void) | null = null;
  mountArchive({
    show:(section: string)=>{ claimShow(section); },
    fetch:adminFetch,
    approve:(residents)=>new Promise((resolve)=>{
      archiveApproveCancel=()=>{ archiveApproveCancel=null; claimShow('claim-archive-step'); resolve(null); };
      claimShow('claim-approve');
      $('claim-approve-say').textContent=TAP_YOUR_NAME;
      $('claim-approve-key').classList.add('hidden');
      paintResidents($('claim-approve-list'), residents, (res)=>{
        archiveApproveCancel=null;
        claimShow('claim-archive-step');
        resolve(res.npub);
      });
    }),
  });
  $('claim-archive').onclick=()=>{
    if(isHostedSession()) return;
    openArchive({player:($('claim-who').textContent||'').trim(),
      keyHeld:keyHeld(claimView(CLAIM_ST).state), npub:CLAIM_ST.npub||''});
  };
  // More → Use a different ID: the same words box; the board says whether it takes them
  $('claim-other').onclick=()=>claimShow('claim-import');
  $('claim-confirm-tick').onchange=()=>{
    ($('claim-confirm-go') as HTMLButtonElement).disabled=!($('claim-confirm-tick') as HTMLInputElement).checked; };
  $('claim-confirm-go').onclick=async()=>{
    const p=pendingKey; if(!p) return;
    const go=$('claim-confirm-go') as HTMLButtonElement;
    if(go.disabled) return;
    go.disabled=true;                 // one request per tap: a double tap must not send the key twice
    const path=p.image_b64 ? '/identity/scan' : '/identity/import';
    const body=p.image_b64 ? {player:p.player, image_b64:p.image_b64, confirm_own_board:true}
                           : {player:p.player, words:p.words||'', confirm_own_board:true};
    try{
      const r=await adminFetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      await handleImportReply(r, p.player, p);
    }catch(e){ $('claim-import-msg').textContent='Network problem — try again'; }
    finally{ go.disabled=!($('claim-confirm-tick') as HTMLInputElement).checked; }
  };
  $('claim-npub-copy').onclick=async()=>{
    const full=($('claim-npub') as HTMLElement).dataset.full||'';
    let ok=false;
    try{ if(navigator.clipboard&&navigator.clipboard.writeText){ await navigator.clipboard.writeText(full); ok=true; } }
    catch(e){ /* plain-HTTP LAN: no clipboard API; fall back below*/ }
    if(!ok){ const ta=document.createElement('textarea'); ta.value=full; ta.style.position='fixed'; ta.style.opacity='0';
      document.body.appendChild(ta); ta.select(); try{ ok=document.execCommand('copy'); }catch(e){ /* ok stays false*/ } ta.remove(); }
    $('claim-npub-copy').textContent=ok?'✓ copied':'copy failed';
  };
  $('claim-restore').onclick=async()=>{
    const nm=(($('name') as HTMLInputElement).value||'').trim();
    $('claim-restore-msg').textContent='restoring…';
    // the answer is the status line at the top; Restore sits under More at the end: bring it into view
    $('claim-restore-msg').scrollIntoView({block:'nearest'});
    try{
      const rr=await boardFetch('/identity/restore',{method:'POST',
        headers:{'Content-Type':'application/json'},body:JSON.stringify({player:nm})});
      if(rr.ok){
        $('claim-restore-msg').textContent='History restored from central ✓';
        claimDone();
      }else{
        let detail: unknown;
        if(rr.status===409){
          const b=await rr.json().catch(()=>null);
          detail=b && typeof b==='object' ? (b as {detail?: unknown}).detail : undefined;
        }
        $('claim-restore-msg').textContent=restoreFailureText(rr.status, detail);
      }
    }catch(e){ $('claim-restore-msg').textContent=restoreFailureText(0, undefined); }
  };
  // from Players' "Type my 12 words" there is no Player ID screen to go back to: ← Back is
  // the screen's way out (✕, hidden on this step), back to Players with the words dropped (claimHide);
  // a resident's tap steps back to the words
  $('claim-import-back').onclick=()=>{ if(IMPORT_NEW) $('claim-close').click(); else claimShow('claim-init'); };
  $('claim-approve-back').onclick=()=>{
    if(archiveApproveCancel){ archiveApproveCancel(); return; }
    if(IMPORT_NEW){ claimShow('claim-import'); return; }
    claimShow('claim-init'); void paintClaimInit((($('name') as HTMLInputElement).value||'').trim()); };

  $('claim-new').onclick=async()=>{
    try{
      const nm=(($('name') as HTMLInputElement).value||'').trim();
      const post=(replace: boolean)=>adminFetch('/identity/new',{method:'POST',headers:{'Content-Type':'application/json'},
                                         body:JSON.stringify(replace ? {player:nm,replace:true} : {player:nm})});
      const why=async(r: Response)=>(r.ok ? {} : await r.clone().json().catch(()=>({})));
      let r=await post(false);
      let b: any=await why(r);
      // someone lives here: the new ID waits for a resident's tap
      if(b.code==='resident_approval'){ showResidentApproval(nm, b, 'new'); return; }
      if(r.status===409){
        if(!confirm('This player already has a key on this rig. Replace it? (Your old words keep working elsewhere.)'))return;
        r=await post(true);
        b=await why(r);
        if(b.code==='resident_approval'){ showResidentApproval(nm, b, 'new'); return; }
      }
      if(!r.ok){alert(b.code==='household_name' ? 'This player lives here with a household pass.' : 'could not create the ID');return;}
      showWords(await r.json());
    }catch(e){alert('Network problem — could not reach the rig. Try again.');return;}
  };
  $('claim-copy').onclick=async()=>{
    // read the words from the DOM at click time — they are retained in no JS variable
    const words=[...$('claim-wordlist').querySelectorAll('li')].map(li=>li.textContent).join(' ');
    if(!words)return;
    let ok=false;
    try{ if(navigator.clipboard&&navigator.clipboard.writeText){        // secure contexts only
      await navigator.clipboard.writeText(words); ok=true; } }catch(e){ /* denied: execCommand fallback below*/ }
    if(!ok){                                                            // plain-HTTP LAN fallback
      const ta=document.createElement('textarea'); ta.value=words;
      ta.style.position='fixed'; ta.style.opacity='0';
      document.body.appendChild(ta); ta.focus(); ta.select();
      try{ ok=document.execCommand('copy'); }catch(e){ /* ok stays false: the button says copy failed*/ }
      ta.remove();
    }
    $('claim-copy').textContent=ok?'✓ copied':'copy failed — write them down';
  };
  $('claim-done').onclick=async()=>{
    const who=BACKUP_FOR; BACKUP_FOR=null;
    const token=BACKUP_TOKEN; BACKUP_TOKEN=null;
    const screen=BACKUP_SCREEN; BACKUP_SCREEN=null;
    if(!who){ claimHide(); return; }
    // a board-made ID's backup: the board hears it is on paper now, from the screen that
    // was shown the words (its token and the secret show returned), and deletes its own copy
    $('claim-wordlist').innerHTML=''; $('claim-qr').innerHTML='';
    const r=await boardJson('/identity/backup/done', {method:'POST', headers:{'Content-Type':'application/json'},
                                                      body:JSON.stringify({player: who, token, screen})});
    claimShow('claim-init'); claimDone();
    await paintClaimInit(who);
    // refused (the showing ran out, the board restarted): nothing is marked, Show my 12 words is back
    // backed up: the card says it (Backed up ✓), so no second line above it
    if(!r.ok) $('claim-restore-msg').textContent=BACKUP_NOT_DONE;
  };
  // "Switch to a guest pass": the key leaves this board, the name and the games stay
  // bound to the same ID, and the player comes back with their Player ID app's guest pass.
  $('claim-switch').onclick=()=>{
    requestUnlock('remove-key', async () => {
      const nm=(($('name') as HTMLInputElement).value||'').trim();
      if(!confirm((needsBackup(CLAIM_ST) ? backupWarn(nm)+'\n\n' : '')+switchAsk(nm)))return;
      try{
        const r=await adminFetch('/identity/forget',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({player:nm, switch:true})});
        if(!r.ok){ alert('could not remove the key'); return; }
        claimDone();
        await paintClaimInit(nm);
        const say=$('claim-switch-say');
        say.textContent=switchDone(nm); say.classList.remove('hidden');
      }catch(e){alert('Network problem — try again');}
    });
  };
  $('claim-forget').onclick=()=>{
    requestUnlock('remove-key', async () => {
      const nm=(($('name') as HTMLInputElement).value||'').trim();
      if(!confirm((needsBackup(CLAIM_ST) ? backupWarn(nm)+'\n\n' : '')+'Remove your player ID from this board?\n\nYour 12 words keep working everywhere — this only deletes the key stored on THIS board. Your name and your stats stay here, kept for your ID.'))return;
      try{
        const r=await adminFetch('/identity/forget',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({player:nm})});
        if(r.ok) claimHide();
        else alert('could not remove the key');
      }catch(e){alert('Network problem — try again');}
    });
  };
  $('claim-import-go').onclick=async()=>{
    try{
      const nm=importName(); if(nm===null) return;
      const words=($('claim-phrase') as HTMLInputElement).value;
      const r=await adminFetch('/identity/import',{method:'POST',
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({player:nm,words})});
      await handleImportReply(r, nm, {words});
    }catch(e){$('claim-import-msg').textContent='Network problem — try again';return;}
  };
  // scan-to-import: photograph the QR, decode it on the board (never uploaded to anyone else)
  // In the OCD Board app: its live scanner, and the code's TEXT goes to the board;
  // in a browser the photo, as before.
  $('claim-scan').onclick=async()=>{
    if(!liveScanAvailable()){ $('claim-scan-file').click(); return; }
    const nm=importName(); if(nm===null) return;
    $('claim-import-msg').textContent='';
    const got=await scanLive();
    if(!got.ok){ $('claim-import-msg').textContent=scanFailedText(got); return; }
    try{
      const r=await adminFetch('/identity/scan-text',{method:'POST',
        headers:{'Content-Type':'application/json'},body:JSON.stringify({player:nm,text:got.text})});
      // a confirmation re-sends the code as typed words: the board reads both the same way
      await handleImportReply(r, nm, {words: got.text});
    }catch(err){ $('claim-import-msg').textContent='Network problem — try again'; }
  };
  $('claim-scan-file').onchange=async(e)=>{
    const file=(e.target as HTMLInputElement).files&&(e.target as HTMLInputElement).files[0];
    ($('claim-scan-file') as HTMLInputElement).value='';                       // allow re-selecting the same photo
    if(!file)return;
    const nm=importName(); if(nm===null) return;
    $('claim-import-msg').textContent='reading photo…';
    let image_b64;
    try{ image_b64=await photoToJpegBase64(file); }
    catch(err){ $('claim-import-msg').textContent='could not read that photo — try again or type the words'; return; }
    $('claim-import-msg').textContent='scanning…';
    try{
      const r=await adminFetch('/identity/scan',{method:'POST',
        headers:{'Content-Type':'application/json'},body:JSON.stringify({player:nm,image_b64})});
      $('claim-import-msg').textContent='';
      await handleImportReply(r, nm, {image_b64});
    }catch(err){ $('claim-import-msg').textContent='Network problem — try again'; }
  };
}
