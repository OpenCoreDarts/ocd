/**
 * Throw actions — every button that talks to the server about darts:
 * Detect, Save/Confirm-visit, Darts-pulled/Reset-round, and the review
 * verbs (add, correct, bounce-out, phantom).
 *
 * Every action ends in app/render's renderView(v); render never imports this
 * module, so the import is direct (no hook bag). init() wires the six visit
 * buttons; main.ts calls it once.
*/

import { $ } from '../lib/dom'
import { req, boardPost, usable, boardErrorText } from '../lib/api'
import { bounceTap, choiceOpen, missedOffered, missedRefused, choicePrompt, MISSED_REFUSED_MSG } from '../lib/bounce_choice'
import { st, clearSelection } from '../lib/state'
import { fmtScore, localScore, isLabelOnly, LABEL_ONLY_NOTICE } from '../lib/score'
import { addFullMsg, afterCommitMsg } from '../lib/turn_view'
import {
  bd, placeMarker, svgPoint,
  cancelCrosshairEdit, isPendingDirty, beginAutoCrosshair, beginCrosshairEdit, commitCrosshairIfDirty, cancelCrosshairRaf,
  zoomToDart, zoomReset, holdZoom,
} from '../lib/board'
import { isXhair } from '../lib/prefs'
import { CLEAR_CHECKING, clearVisitLine } from '../lib/board_prompts'
import {
  clearDarts, pushDart, setCurrentDart, setVisitTotal, visitLine,
  renderHeld, renderReviewHint, syncBounce, shortAskOpen, syncShortAsk,
} from './visit'
import { renderView, announce, setReady, legToast } from './render'
import { handleSitOut } from './visits_sheet'
import { handleGamePlayers } from './game_players'
import { sitOutMsg } from '../lib/skip_player'
import { shortVisit, shortVisitAsk } from '../lib/short_visit'
import { cardNames } from '../lib/pair_cards'
import type { ContactMm, GameView } from '../lib/types'

/**
 * A single-dart reply (/detect, /correct, /throw): the full game view plus the dart it
 * just decided. Every other action replies with the plain GameView (req's default).
*/
type DartReply = GameView & {
  sector?: number | null
  bounce?: boolean
  /** /detect: a dart was detected and HELD (batch).*/
  event?: boolean
  /** /detect: a dart was detected and COMMITTED (auto/model).*/
  committed?: boolean
  contact_mm?: ContactMm
  /** /detect without auto: the model's proposal, to Save or tap.*/
  proposal?: { contact_mm?: ContactMm } | null
  /** /detect online, not this board's turn (bridge).*/
  waiting_turn?: boolean
  pending_early?: number
  parked?: boolean
  /** /detect: peak 0 and an early dart already flushed into this visit; nothing new to hold.*/
  already_held?: boolean
}

/** Status line when Detect now finds nothing new to hold or commit.*/
export function detectNowIdleMsg(alreadyHeld?: boolean): string {
  return alreadyHeld
    ? 'early dart already held — tap board if a dart is missing'
    : 'no dart — tap where it landed'
}

export async function reviewCorrect(idx,c){
  const v=await req('/review/correct',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({idx, contact_mm:c})});
  if(v){ renderView(v);
    if(isLabelOnly(c.x, c.y, st.G)) legToast(LABEL_ONLY_NOTICE);
    if(bd.XH || st.SEL !== idx){
      // A NEWER crosshair edit opened (or is opening) during our round-trip — the slot-switch
      // flow: correct dart A, tap dart B before A's idle threshold, move B. st.SEL moved to B at TAP time, so this catches a fast response too — B's edit
      // object only exists after its 260ms zoom wait, and by then renderView above has already
      // synced st.REV, so its own rev snapshot is fresh. Everything below this guard belongs to
      // the SINGLE-edit flow and kills the open one: zoomToDart(A) yanks the view B's fixed
      // screen anchor is measured against, and the holdZoom deselect handler nulls SEL under B
      // so B's commit cancels on the SEL guard. Worse, a slow response left B's revAtStart
      // PRE-commit, so B's idle-commit read our own rev bump as "the world changed" and
      // cancelled. Hand an already-open edit the post-commit rev and get out of its way —
      // third-party rev changes (a new throw, a takeout) still cancel edits via their own paths.
      if(bd.XH) bd.XH.revAtStart = st.REV;
      return;
    }
    $('msg').textContent='moved dart '+(idx+1)+(v.held&&v.held[idx]?(' → '+fmtScore(v.held[idx])):'')
                        +' — tap again to nudge it';
    zoomToDart(c.x,c.y);                     // stay zoomed ON the dart, and stay SELECTED: while the
                                             // zoom is alive another tap simply moves it again. That
                                             // is the whole fix — a near-miss no longer costs you the
                                             // zoom, the selection, and two more taps.
    bd._zoomOutHandler = ()=>{ clearSelection();   // out-of-band deselect: the user moved on
      const hd=(v.held||[]); renderHeld(hd); renderReviewHint(hd); setVisitTotal(visitLine(hd));
      syncBounce(hd);      // deselect must DISARM the Bounce/Phantom labels too — an armed
      zoomReset(); };      // "Remove dart 1" outliving the selection is a lying button
    holdZoom(bd._zoomOutHandler); }
}
export async function correctLast(c, expectMm?){
  $('msg').textContent='correcting…';
  // expectMm: the edit's own anchor — /correct 409s if it no longer matches what
  // the server thinks "the last committed throw" currently is, instead of silently landing the
  // correction on whatever dart happens to be there now.
  const body = expectMm ? {contact_mm:c, expect_mm:expectMm} : {contact_mm:c};
  const v=await req<DartReply>('/correct',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body)});
  if(v){
    const a=announce(v.events||[]); renderView(v);
    // Crosshair strict path never moved the pin before POST; apply after server accepts.
    // (Tap path already set it optimistically — same coords, harmless.)
    if(st.AUTO) setCurrentDart(c.x, c.y);
    // announce() has already said something that MATTERS (🏁 game over, 💥 bust). Burying it under
    // "corrected to X" is how a leg won BY correcting the winning dart swallowed its own win —
    // reported from the board: a correction that won the leg did not show the win or a confirm.
    if(!a.gameover && !a.busted && !v.is_over)
      $('msg').textContent='✓ corrected to '+fmtScore({score:v.score,sector:v.sector,bounce:v.bounce})+' (no Save needed)';
    if(isLabelOnly(c.x, c.y, st.G)) legToast(LABEL_ONLY_NOTICE);   // the tap is kept, the position lesson is not
    zoomToDart(c.x,c.y);
    return true;
  }
  // req() already wrote the server's rejection detail (or a network-error line) to #msg — a
  // swallowed 409 must not read as a save (it's how takeout-commit's first cut shipped a
  // no-op that looked like success in testing). /status re-syncs the view either way.
  const s=await req('/status'); if(s)renderView(s);
  return false;
}
export async function detect(){
  $('msg').textContent='detecting…'; setReady('busy');
  const d=await req<DartReply>('/detect',{method:'POST'});
  if(!d){const s=await req('/status'); if(s)renderView(s); return;}
  if(d.waiting_turn){                                // online, not this board's turn (bridge)
    const n=Number(d.pending_early||0);
    $('msg').textContent = d.parked
      ? ('not your turn — '+n+' dart'+(n===1?'':'s')+' held, counted when your turn starts')
      : 'not your turn — nothing to detect yet';
    const s=await req('/status'); if(s) renderView(s);
    return;
  }
  if(st.BATCH && d.event && d.contact_mm){            // batch: dart detected + HELD (not committed)
    // Do NOT zoom in: nothing zooms back out afterwards, so the board stayed stuck on one dart
    // (reported). An auto-detected dart doesn't zoom either — the slot shows the score, and the
    // board shows every dart of the visit. Be consistent.
    renderView(d); zoomReset(); renderReviewHint(d.held||[]);
  } else if(d.committed && d.contact_mm){          // auto/model: dart committed
    if(bd.XH) cancelCrosshairEdit('new-throw');
    pushDart(d.contact_mm.x, d.contact_mm.y); const a=announce(d.events||[]); renderView(d);
    // A BUSTING dart still zooms: fixing a misread busting dart revives the visit, and you cannot
    // fix what you cannot see. Only the crosshair session and the msg line are bust-conditional.
    if(a.busted){
      setVisitTotal('💥 BUST');
      zoomToDart(d.contact_mm.x, d.contact_mm.y);
    } else if(st.AUTO && !st.BATCH && isXhair()){
      beginAutoCrosshair(d.contact_mm);           // crosshair: drag to adjust, idle/Confirm commits
    } else {
      zoomToDart(d.contact_mm.x, d.contact_mm.y);
      $('msg').textContent='🎯 dart '+fmtScore({score:d.score,sector:d.sector,bounce:d.bounce})+' — tap board to fix';
    }
  } else if(d.proposal && d.proposal.contact_mm){  // non-auto model: propose -> Save
    st.contact={x:d.proposal.contact_mm.x,y:d.proposal.contact_mm.y}; st.PROPOSED={x:st.contact.x,y:st.contact.y};
    placeMarker(st.contact.x, st.contact.y); zoomToDart(st.contact.x, st.contact.y);
    $('msg').textContent='model: '+fmtScore(localScore(st.contact.x,st.contact.y))+' — Save or tap';
  } else {
    $('msg').textContent=detectNowIdleMsg(d.already_held); const s=await req('/status'); if(s)renderView(s);
  }
}
/** The manual pull (POST /visit/new), with a correction still being dragged applied FIRST —
 *  the human is initiating the takeout, so nothing server-side has moved yet. ONE door for the
 *  Pull key and the 🖐 Pulled key: the latter skipped this, and in the bull-off it is the main
 *  key, so a dragged-but-unapplied correction was pulled away uncorrected.*/
async function manualPull(){
  if(bd.XH){
    cancelCrosshairRaf();
    if(!(await commitCrosshairIfDirty())) cancelCrosshairEdit('visit');
  }
  return req('/visit/new',{method:'POST'});
}

export async function save(){
  if(st.DISPUTED){                                      // slot is "🖐 Pulled — re-sync" right now
    // The dispute's one true exit: /visit/new re-anchors from a fresh snapshot (human authority,
    // unconditional — routes/game.py). ✓ Confirm can commit darts but can NEVER heal a stale
    // anchor, which is how the wedge ate five thrown darts. In the bull-off the same
    // key is the pull that confirms the dart: say that, not "throw".
    const bull = !!st.BULL_PULL;
    $('msg').textContent = bull ? 'sending your pull…' : 're-syncing board…';
    const v=await manualPull();
    if(v){ renderView(v); if(!bull) $('msg').textContent='board re-synced — throw when ready'; }
    return;
  }
  if(st.RESUMABLE){                                     // slot is "↩ Revert pull" right now
    const v=await req('/visit/resume',{method:'POST'});
    if(v){ renderView(v); $('msg').textContent='visit restored — keep throwing'; }
    return;
  }
  // Auto crosshair button-confirm: #save is temporarily "Confirm" while dirty.
  if(st.AUTO && !st.BATCH && isXhair() && st.CORR.confirm==='button'
     && bd.XH && bd.XH.idx==='auto' && isPendingDirty(bd.XH)){
    await commitCrosshairIfDirty();
    return;
  }
  if(st.BATCH){                                         // commit the whole reviewed visit
    // Footgun: slot says "Confirm" while #save says "✓ Confirm visit". A dirty pending is
    // server-side unapplied — block visit commit until the dart is confirmed or cancelled.
    if(bd.XH && isPendingDirty(bd.XH)){
      $('msg').textContent = (st.CORR.confirm==='button')
        ? 'pending correction — press Confirm on the dart slot (or cancel), then Confirm visit'
        : 'pending correction — hold still to confirm (or cancel), then Confirm visit';
      return;
    }
    const n=shortVisit(st.VIEW);
    if(n){                                              // the row asks before the turn passes early
      st.SHORT_ASK=n; st.SHORT_AT=Date.now();
      syncShortAsk(); $('msg').textContent=shortVisitAsk(n, st.VIEW).ask;
      return;
    }
    await commitVisit();
    return;
  }
  if(!st.contact){$('msg').textContent= st.HAS_MODEL?'press Detect (or tap the dart) first':'tap where the dart landed first';return;}
  $('msg').textContent='saving…'; setReady('busy');
  const v=await req<DartReply>('/throw',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({confirmed_mm:st.contact, proposed_mm:st.PROPOSED, source: st.HAS_MODEL?'model':'manual'})});
  if(!v){ /* restore via status*/ const s=await req('/status'); if(s)renderView(s); return; }
  st.contact=null; st.PROPOSED=null; clearDarts(); $('seg-hl').style.display='none'; setVisitTotal('');
  const a=announce(v.events||[]);
  renderView(v); zoomReset();
  if(a.busted) setVisitTotal('💥 BUST');
  else if(!v.is_over && !(v.throw_in_visit>=3)) $('msg').textContent='saved '+fmtScore({score:v.score,sector:v.sector,bounce:v.bounce});
}
async function commitVisit(){
  if(bd.XH) cancelCrosshairEdit('visit-commit');
  $('msg').textContent='committing visit…'; setReady('busy');
  const v=await req('/visit/commit',{method:'POST'});
  if(v){ clearDarts(); $('seg-hl').style.display='none';
         const a=announce(v.events||[]);            // bust / game_over from the batched darts
         renderView(v); zoomReset();
         // Do not clobber a live dispute prompt (renderView just painted it) or a game-over
         // line. Empty commit can leave disputed true; the amber re-sync copy wins.
         if(!a.gameover && !a.busted && !v.disputed)
           $('msg').textContent=afterCommitMsg(v); }   // online: names who throws next
}
/** "Pass the turn" stands where Confirm stood: the second tap of a double tap is no answer.*/
const SECOND_TAP_MS = 400;
async function passTurn(){
  if(!shortAskOpen() || Date.now()-st.SHORT_AT<SECOND_TAP_MS) return;
  st.SHORT_ASK=0; syncShortAsk();
  await commitVisit();
}
function keepThrowing(){
  st.SHORT_ASK=0; syncShortAsk();
  renderReviewHint((st.VIEW && st.VIEW.held) || []);
}
export const onVisitBtn = async()=>{
  if(st.BATCH){                                        // discard held darts, restart THIS thrower at dart 1
    if(bd.XH) cancelCrosshairEdit('visit');             // the whole visit is being thrown away anyway
    // The clean-board check can take seconds (four looks, 4.5 s with darts
    // still in): say so, keep the key from a second tap, then say what it found.
    if(st.CLEARING) return;
    const btn=$('visit') as HTMLButtonElement;
    st.CLEARING=true; btn.disabled=true;
    $('msg').textContent=CLEAR_CHECKING; setReady('busy');
    let v: GameView | null = null;
    try{ v=await req('/review/clear',{method:'POST'}); }
    finally{ st.CLEARING=false; btn.disabled=false; }
    if(v){st.HELD_HITS=[];st.contact=null;st.PROPOSED=null;clearDarts();$('seg-hl').style.display='none';
          renderView(v);zoomReset();
          $('msg').textContent=clearVisitLine(v) || '';
          st.SAID_UNTIL=Date.now()+SAID_HOLD_MS;}
    return;
  }
  // Manual Pull: commit a pending crosshair edit BEFORE posting /visit/new — this is the human
  // INITIATING the takeout, so unlike the auto-detected case (routes/detect.py's dirty=1/
  // pending_takeout defer) nothing server-side has moved yet; a plain client-side ordering fix
  // is safe and sufficient here, no race to close.
  $('msg').textContent='capturing empty board…';setReady('busy');const v=await manualPull();if(v){st.contact=null;st.PROPOSED=null;clearDarts();$('seg-hl').style.display='none';setVisitTotal('');$('msg').textContent= st.HAS_MODEL?'new visit — throw, then Detect':'new visit — throw';renderView(v);zoomReset();}};
/** How long "dart added → …" stays readable before the review hint may take the line back.*/
const SAID_HOLD_MS = 4000;
export async function reviewAdd(c){
  // A dart the cameras never saw (or a bounce-out, recorded as a MISS outside the rings).
  // idx = the slot you selected, so a dart 2 recovered AFTER dart 3 was detected lands in slot 2
  // instead of at the end. Appending unconditionally is what swapped a visit's darts 2 and 3.
  // Captured BEFORE the await: a slot picked while the request is in flight must not
  // decide which dart the confirmation names.
  const at = st.SEL;                   // an INSERT lands at the slot, not at the end of the visit
  const v=await req('/review/add',{method:'POST',headers:{'Content-Type':'application/json'},
                                   body:JSON.stringify({contact_mm:c, idx:at})});
  if(v){ clearSelection(); renderView(v); zoomReset();
         const h = v.held || [], added = (at!=null && h[at]) ? h[at] : h[h.length-1];
         $('msg').textContent='dart added → '+(added?fmtScore(added):'?');
         st.SAID_UNTIL=Date.now()+SAID_HOLD_MS; }
}
// Bounce-out: the dart hit the board and fell out. It scored nothing, but it WAS thrown — so it has
// to go on the card, or the visit is a dart short and every average built on it is a lie. Recorded
// as a MISS (a contact outside the rings) against the dart YOU picked, so it lands in the right slot
// of the visit rather than always at the end.
// A PHANTOM: the detector invented a dart nobody threw. It must be REMOVED, not scored — and the
// removal is the most valuable thing the player can give us. It is a labelled negative ("no dart
// here"), and the model's own confidence for it is the number that tells us where to set the gate
// that would have rejected it. Guessing that threshold instead would start throwing away REAL darts.
export async function phantomDart(){
  if(st.SEL==null){
    syncBounce((st.VIEW&&st.VIEW.held)||[]);   // self-heal: if a stale ARMED label led here, disarm it
    $('msg').textContent='which dart is the phantom? tap its slot, then press Phantom';
    return; }
  if(st.SEL >= st.HELD_N){                          // an empty slot cannot be a phantom
    $('msg').textContent='that slot is empty — nothing to remove';
    return; }
  if(bd.XH) cancelCrosshairEdit('bounce-or-phantom');
  const v=await req('/review/remove',{method:'POST',headers:{'Content-Type':'application/json'},
                                      body:JSON.stringify({idx:st.SEL, reason:'phantom'})});
  if(v){ clearSelection(); renderView(v); zoomReset();
         $('msg').textContent='👻 phantom removed — thanks, that tells us a lot'; }
}
export function missingDart(){
  // A dart the app never saw. Pick the slot the missing dart BELONGS IN — by throw order — then
  // tap where it landed. It is INSERTED there and everything after shifts down.
  
  //  The slot is usually NOT empty, and an earlier version wrongly demanded that it was. Throw
  // three in quick succession and miss the second: darts 1 and 3 get scored into slots 1 and 2, so
  // the EMPTY slot is 3 while the dart belongs at 2 — a filled slot holding what is really dart 3.
  // Refusing filled slots made the button useless in exactly the case it exists for. Any slot is valid; only the throw order matters.
  // FIRST — before asking for a slot — the darts ✓ Confirm already committed count too: never ask to aim a dart the board refuses
  const full = addFullMsg({ heldN: st.HELD_N, committed: (st.VIEW && st.VIEW.throw_in_visit) || 0,
                            cap: (st.VIEW && st.VIEW.visit_cap) || 3 }, st.VIEW);
  if(full){ $('msg').textContent = full; return; }
  if(st.SEL==null){
    $('msg').textContent='which dart was missed? tap that slot (1st, 2nd or 3rd), then ➕ Dart';
    return; }
  // Arming ➕ Dart supersedes any pending drag on this slot: selecting a FILLED slot auto-begins a
  // crosshair edit, and if the user drags it dirty BEFORE pressing ➕ Dart, that live session is
  // still armed to commit on its own (idle timeout, or the slot's own Confirm-button shortcut in
  // selectDart) — either route runs reviewCorrect and silently MOVES the existing dart to the
  // dragged spot instead of inserting, the same overwrite via a different trigger.
  // Cancel here, not commit: a commit would null st.SEL before the tap dispatcher's reviewAdd()
  // reads it for idx, and the drag being discarded is on the very slot the user just declared
  // needs an INSERT — nothing it described survives past this arm regardless.
  if(bd.XH) cancelCrosshairEdit('add-dart-armed');
  st.ADD_ARMED = true;                 // the tap dispatcher would otherwise MOVE a filled slot's dart
  if(st.BATCH && isXhair()){
    // Crosshair style: aim the new dart with the reticle like every other placement — a bare finger
    // tap covers the spot it is placing. The edit runs as an empty slot, so its
    // commit is reviewAdd at st.SEL: an insert, never a move of the dart already in the slot.
    beginCrosshairEdit((st.VIEW && st.VIEW.held) || [], st.SEL, true);
    $('msg').textContent='drag dart '+(st.SEL+1)+' to where it landed'
                       + (st.SEL < st.HELD_N ? ' — the darts after it shift down' : '');
    return;
  }
  $('msg').textContent='tap the board where dart '+(st.SEL+1)+' landed'
                     + (st.SEL < st.HELD_N ? ' — the darts after it shift down' : '');
}
function bounceInput(){
  return { sel: st.SEL, heldN: st.HELD_N, missedOk: missedOffered(st.VIEW, st.MISSED_REFUSED) };
}
export async function bounceOut(){
  const tap = bounceTap(bounceInput());
  if(tap==='pick'){                              // it has to land in the RIGHT slot of the visit
    syncBounce((st.VIEW&&st.VIEW.held)||[]);   // self-heal a stale ARMED label
    $('msg').textContent='which dart bounced? tap its slot, then press Bounce-out';
    return; }
  if(bd.XH) cancelCrosshairEdit('bounce-or-phantom');
  if(tap==='choose'){
    // An EMPTY slot: adding a dart asks which it was. Hit the
    // board and fell out = a bounce-out (BO, a detection matter); missed the board = a plain MISS
    // no camera could have seen. Turning a dart on the card into a bounce stays one tap.
    st.BOUNCE_CHOICE = st.SEL;
    syncBounce((st.VIEW&&st.VIEW.held)||[]);
    $('msg').textContent = choicePrompt(st.SEL!+1);
    return; }
  await postBounce();
}
/** The choice's "Hit the board, fell out": today's bounce-out of an empty slot.*/
export async function bounceHit(){
  if(!choiceOpen(st.BOUNCE_CHOICE, bounceInput())){ closeBounceChoice(); return; }
  st.BOUNCE_CHOICE = null;
  await postBounce();
}
/** The choice's "Missed the board": POST /review/missed, a plain MISS (M), no position, outside
 *  detection's count. A board or bridge that does not know the route says so — nothing is
 *  recorded in its place (a bounce-out would be stamped against detection), and from then on
 *  💥 offers the bounce-out alone.*/
export async function missedBoard(){
  if(!choiceOpen(st.BOUNCE_CHOICE, bounceInput())){ closeBounceChoice(); return; }
  const n = st.SEL!+1;
  st.BOUNCE_CHOICE = null;
  const out = await boardPost('/review/missed', {idx: null});
  if(!usable(out)){
    if(missedRefused(out.status)){ st.MISSED_REFUSED = true; $('msg').textContent = MISSED_REFUSED_MSG; }
    else $('msg').textContent = boardErrorText(out);
    syncBounce((st.VIEW&&st.VIEW.held)||[]);
    return; }
  clearSelection(); renderView(out.body as GameView); zoomReset();
  $('msg').textContent='dart '+n+' missed the board — M, counted, no score';
}
export function closeBounceChoice(){
  const was = st.BOUNCE_CHOICE != null;
  st.BOUNCE_CHOICE = null;
  syncBounce((st.VIEW&&st.VIEW.held)||[]);
  if(was) $('msg').textContent='nothing added — tap the board, ➕ Dart or 💥 for this slot';
}
async function postBounce(){
  if(st.SEL==null) return;
  st.BOUNCE_TS=0; $('bounce').classList.remove('ring-2','ring-accent-text');
  const n=st.SEL+1;
  // A detected dart at that slot means the detection was RIGHT and the dart then fell out -> it
  // stays on the card at 0 points with NO position (the old fabricated {200,0} entered training
  // as a fake point). If no dart was thrown AT ALL that is a PHANTOM: use the Phantom button.
  const v = await req('/review/bounce',{method:'POST',headers:{'Content-Type':'application/json'},
                                        body:JSON.stringify({idx:(st.SEL<st.HELD_N)?st.SEL:null})});
  if(v){ clearSelection(); renderView(v); zoomReset();
         $('msg').textContent='💥 dart '+n+' bounced out — stays on the card, no score'; }
}

/**
 * The board tap dispatcher (wired as the pan layer's `place` hook): batch insert /
 * correct / add, the crosshair early-outs, auto tap-to-fix, manual tap-to-set.
*/
export function place(ev){
  if(st.BATCH && st.ADD_ARMED){
    if(st.SEL==null){
      // The arm outlived its slot: SEL got force-nulled OUT OF BAND (new dart landed, a rev-mismatch
      // cancel, Bounce/Phantom/Undo run against the armed slot, or a crosshair commit/idle-clean —
      // every such site goes through lib/state's clearSelection(), but this
      // stays as a second line of defence). Without it, this
      // very tap would call reviewAdd() with st.SEL still null, and /review/add APPENDS instead of
      // inserting — a phantom dart at the tap's coordinates (routes/review.py:108-111). Disarm and
      // fall through to ordinary tap handling instead.
      clearSelection();
    } else {
      // ➕ Dart armed: this tap PLACES the missed dart, in every correction style. The crosshair
      // early-outs below would swallow it (in crosshair style the armed
      // tap did nothing and the slot's crosshair edit then OVERWROTE the dart instead of
      // inserting). The live edit on the selected slot must be CANCELLED here, not committed: a
      // commit routes through commitCrosshairIfDirty(), which nulls st.SEL before this reviewAdd()
      // call would read it for idx — landing right back in the append-not-insert bug above. The
      // discarded pending drag was on the very slot we are about to insert at, so nothing it
      // described survives past this tap regardless of whether we save or discard it.
      if(isXhair()){
        // Crosshair style: the reticle places the new dart, a tap never does. A tap
        // with no live edit (a poll cancelled it) restarts the insert edit instead of dropping it.
        if(!bd.XH) beginCrosshairEdit((st.VIEW && st.VIEW.held) || [], st.SEL, true);
        return;
      }
      if(bd.XH) cancelCrosshairEdit('add-dart');
      const [ax,ay]=svgPoint(ev); st.ADD_ARMED=false;
      reviewAdd({x:Math.round(ax*10)/10, y:Math.round(ay*10)/10});
      return;
    }
  }
  if(isXhair()){
    if(bd.XH) return;      // v1: stray tap does not commit or jump pending
    // bd.XH is still null for the ~260ms zoom settle inside beginCrosshairEdit. Guarding on bd.XH ALONE
    // left that window falling through to the tap path below — so an eager tap right after picking
    // a slot moved the dart to the tap point, in the one mode that promises tap never places.
    if(st.BATCH) return;   // batch: the crosshair owns placement; tap does nothing
    // AUTO falls through to its own crosshair branch (tap = restart the edit on the last dart).
    // Manual (no AUTO/BATCH) has no crosshair session, so tap-to-set-contact stays as it was.
  }
  const [x,y]=svgPoint(ev); const c={x:Math.round(x*10)/10,y:Math.round(y*10)/10};
  if(st.BATCH){
    if(st.SEL==null) return;                        // nothing picked -> a stray tap must not move a dart
    // ➕ Dart armed: INSERT at this slot, even if it is filled. Miss the 2nd of three thrown fast
    // and darts 1+3 occupy slots 1+2 — the dart belongs at slot 2, a FILLED slot. Without the arm
    // this branch "corrected" that slot instead, which is how a visit ended up with 2 and 3 swapped.
    if(st.ADD_ARMED){ st.ADD_ARMED=false; reviewAdd(c); }
    else if(st.SEL < st.HELD_N) reviewCorrect(st.SEL,c);  // a real dart is in that slot -> move it
    else reviewAdd(c);                           // an EMPTY slot was picked -> put a dart there
    return; }
  if(st.AUTO){
    // Crosshair auto: re-enter edit on last dart (entry is after throw; tap restarts the session).
    // Manual tap-correct stays for CORR.style==='tap'.
    if(isXhair()){
      if(st.VISIT_DARTS.length) beginAutoCrosshair(st.VISIT_DARTS[st.VISIT_DARTS.length-1]);
      return;
    }
    setCurrentDart(x,y); correctLast(c);         // tap = fix the current (red) auto dart
  }
  else { placeMarker(x,y); st.contact=c; }              // manual: tap sets the st.contact, then Save
}

/** ⏸ Pause detection / Resume: the board answers with its view.*/
async function pauseDetection(){
  const v=await req<GameView>('/detection/pause',
    {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
  if(v) renderView(v);
}
async function resumeDetection(){
  const v=await req<GameView>('/detection/resume',
    {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
  if(v) renderView(v);
}

/** Party 501's optional Skip player: pass the current player's turn to the next player. */
export async function skipPlayer(){
  const btn = $('skip-player') as HTMLButtonElement | null;
  if(btn) btn.disabled = true;
  try {
    const v = await req<any>('/game/skip',
      {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
    if(v){
      renderView(v);
      if(v.next) $('msg').textContent = 'Skipped ' + (v.skipped || 'player') + ' — ' + v.next + ' to throw';
    } else { const s = await req('/status'); if(s) renderView(s); }
  } finally { if(btn) btn.disabled = false; }
}

/** The turn that was just skipped is that player's again. */
async function undoSkip(){
  const btn = $('undo-skip') as HTMLButtonElement;
  btn.disabled = true;
  try {
    const v = await req<any>('/game/skip/undo',
      {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
    if(v){
      renderView(v);
      $('msg').textContent = 'Undid skip — ' + v.restored + ' to throw';
    } else { const s = await req('/status'); if(s) renderView(s); }
  } finally { btn.disabled = false; }
}

/** A player leaves the turn order for a while, or comes back. */
async function sitOut(seat: number, sitting: boolean){
  const before = st.VIEW && st.VIEW.state && st.VIEW.state.current_player;
  const v = await req<any>('/game/sit-out',
    {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({seat, sitting})});
  if(!v){ const s = await req('/status'); if(s) renderView(s); return; }
  renderView(v);
  const over = !!(v.state && v.state.is_over);
  $('msg').textContent = sitOutMsg(cardNames(v.state)[seat] || '', sitting, !over && v.next !== before ? v.next : null);
}

/** Visit controls, wired once — same point in script order as the inline script. */
export function init(): void {
$('pause-detection').onclick=()=>{ void pauseDetection(); };
$('resume-detection').onclick=()=>{ void resumeDetection(); };
$('detect').onclick=detect;
$('save').onclick=save;
$('short-pass').onclick=()=>{ void passTurn(); };
$('short-keep').onclick=keepThrowing;
$('skip-player').onclick=()=>{ void skipPlayer(); };
$('undo-skip').onclick=()=>{ void undoSkip(); };
handleSitOut((seat, sitting)=>{ void sitOut(seat, sitting); });
handleGamePlayers({ sitOut: (seat, sitting)=>{ void sitOut(seat, sitting); } });
$('visit').onclick=onVisitBtn;
$('bounce').onclick=bounceOut;
$('bounce-hit').onclick=bounceHit;
$('bounce-missed').onclick=missedBoard;
$('bounce-cancel').onclick=closeBounceChoice;
$('phantom').onclick=phantomDart;
$('missing').onclick=missingDart;
}
