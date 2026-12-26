/**
 * The single /poll interval. /poll is a DESTRUCTIVE READ — two pollers make
 * browsers eat each other's darts (fixed by rev in 0.3.60). Do not add another.
*/
import { $ } from '../lib/dom'
import { req, markContact, provesContact } from '../lib/api'
import { st } from '../lib/state'
import type { GameView, PollResponse } from '../lib/types'
import { syncLowGlobalBanner } from './contact'
import { reportShown } from './shown'
import { announce, renderView, setReady, showDisputedPrompt } from './render'
import { reloadIfStale } from '../lib/stale_tab'
import { fmtScore } from '../lib/score'
import { boardFetch, isRelay } from '../lib/transport'
import { pollFloorMs } from '../lib/poll_cadence'
import type { CallEvent } from '../lib/caller_queue'
import { armCallerUnlock, onCall } from './caller_audio'
import { visitForSlots } from '../lib/visit_slots'
import { reassertOnlineTurn } from './online_turn'
import {
  bd, isPendingDirty, isDragBlocking, noteFmPoll,
  cancelCrosshairEdit, commitCrosshairIfDirty, cancelCrosshairRaf,
  zoomReset, beginAutoCrosshair, zoomToDart,
} from '../lib/board'
import { renderReviewHint, clearDarts, pushDart, setVisitTotal, oppZoomHolding } from './visit'
import { isXhair } from '../lib/prefs'
import { shouldSkipGamePoll } from './views'
import { shareBoardEvent } from '../lib/ui_extensions'
import { holdPoll } from '../lib/poll_path'

/** True while a crosshair edit is open AND its pending position has actually moved — the exact
 * predicate commitCrosshairIfDirty uses to decide whether there is anything to save. Sent to
 * the server as `?dirty=1` on every tick (the takeout-commit gate) so /poll can defer an
 * about-to-execute takeout instead of flushing/uploading the visit out from under an unsaved
 * correction (routes/detect.py's pending_takeout).*/
/** A /poll reply that carries a takeout, a held visit or a dart IS the full _game_view
 *  envelope (routes/detect.py); only the lean quiet tick is partial.*/
const fullView = (d: PollResponse): GameView => d as GameView

// This page's word on its open correction (lib/poll_path): another open page must not end the hold.
const hold = holdPoll()

const isXhDirty = (): boolean => !!(bd.XH && isPendingDirty(bd.XH))

let timer: number | null = null
let nudgeSrc: EventSource | null = null
let pollInFlight = false
let pollPending = false

export function startPolling(): void {
  if (timer !== null) {
    throw new Error('startPolling called twice — /poll is a destructive read')
  }
  // Fallback cadence only — the doorbell below (LAN) and board.tick (hosted) are
  // what actually make a dart appear. Read once, here: main.ts starts the core
  // AFTER relayBoot has swapped the transport, so isRelay() is already settled.
  // See lib/poll_cadence for why the two builds do not share a number.
  timer = window.setInterval(() => { void serialPoll() }, pollFloorMs(isRelay()))
  startEventNudge()
}

/** SSE doorbell (0.9.6): the server pushes on /events the instant a dart is decided,
 * so any event fires an immediate poll instead of waiting out the 400ms tick. /poll
 * stays the ONLY source of truth for the board (and the only destructive read).
 * A `call` on this stream is played; everything else is only a wake-up.
 * EventSource auto-reconnects; if it can't exist at all, the interval above keeps
 * the tablet working exactly as before.*/
function startEventNudge(): void {
  if (nudgeSrc !== null) return
  // Hosted build: the hub has no /events route — this would 404 forever with EventSource's
  // automatic retry loop, from every tab. board.tick (relay_boot) + the 5s safety re-read
  // already do this doorbell's job there; the hosted poll floor (2s since) still
  // carries regardless.
  if (isRelay()) return
  // After the relay return: the hosted build never opens the unlock listener.
  armCallerUnlock()
  try {
    nudgeSrc = new EventSource('/events')  // lan-only: isRelay() returns above. not-a-board-path: guarded by isRelay() above — only ever constructed on the LAN build, where '/events' is the board's own origin
    nudgeSrc.onmessage = (msg) => {
      void serialPoll()
      const envelope = parseEnvelope(msg)
      if (!envelope) return
      deliverCall(envelope)
      // Add-ons hear the same stream: one /events subscriber per tab, not two.
      shareBoardEvent(envelope)
    }
  } catch {
    nudgeSrc = null                       // ancient WebView: polling carries on
  }
}

type Envelope = { type?: unknown, ts?: unknown, data?: unknown }

/** One /events message, parsed once. A bad payload is null and must not throw.*/
export function parseEnvelope(msg: MessageEvent): Envelope | null {
  try {
    const envelope = JSON.parse(String(msg.data))
    return envelope && typeof envelope === 'object' ? envelope as Envelope : null
  } catch {
    return null
  }
}

/** A call envelope is {type:'call', ts, data:phrase}. ts is the envelope's, not
 * a field inside data. Anything else (bus_reset, a bad payload) must not throw.*/
function deliverCall(envelope: Envelope): void {
  const data = envelope.data
  if (envelope.type !== 'call' || !data || typeof data !== 'object' || Array.isArray(data)) return
  onCall({ ...(data as CallEvent), ts: envelope.ts as number })
}

/** Both the interval and the doorbell funnel through ONE in-flight latch: a burst of
 * events (batch commit emits several back-to-back) coalesces into at most one queued
 * follow-up poll, and two /poll requests can never race each other from this tab.*/
async function serialPoll(): Promise<void> {
  if (pollInFlight) { pollPending = true; return }
  pollInFlight = true
  try {
    await pollOnce()
  } finally {
    pollInFlight = false
    if (pollPending) { pollPending = false; void serialPoll() }
  }
}

/** Kick an immediate poll (e.g. after /game/new) so the tablet does not sit on a stale
 *  offline banner or miss the first settle of the new game while waiting for the 400ms tick.*/
export function kickPoll(): void {
  void serialPoll()
}

async function pollOnce(): Promise<void> {
            // hands-free: auto-commit a motion-triggered throw
  // Poll whenever the game UI is on screen. Requiring AUTO && MODE silenced the
  // poller after 🔁: an in-flight tick in the abandon→new gap cleared MODE, and
  // every later tick no-op'd while the worker kept scoring.
  // Trainer start picker only — Play / Tournaments homes must NOT skip (they hide
  // #start; treating them like the picker would block polling differently).
  if(shouldSkipGamePoll()) {
    markContact();
    return;
  }
  if (isDragBlocking()) {
    // Skip the network tick mid-gesture (jank). Still refresh LAST_CONTACT_TS so a long
    // crosshair drag (>3s) does not flash the offline banner.
    markContact();
    return;
  }
  noteFmPoll();                // a poll executing while the drag meter runs = leakage
  // Takeout-commit gate 1 (spec): tell the server a crosshair edit is open+dirty right now, so a
  // takeout this tick would otherwise execute gets deferred instead of flushing/uploading the
  // visit out from under an unsaved correction — see the save_first branch below.
  // While a crosshair edit is open (even before moved), stamp dirty so the server knows — and
  // markContact always runs on success so the offline banner tracks real network failure only.
  const dirty = isXhDirty();
  let d: PollResponse|undefined;
  try{
    const r=await boardFetch(hold.path(dirty));
    if(r.ok) hold.answered();
    if(provesContact(r)) markContact();   // a hosted 502/504 is the tunnel, not the board
    d=await r.json();
  }catch(e){ return; }
  if(d) syncLowGlobalBanner(d);
  // The DISPUTED verdict's response is LEAN — {event:false, rev, motion,
  // disputed:true} — with no `state` key at all, so none of the branches below (which all key off
  // d.takeout/d.held/d.event) ever call renderView() for it, and renderView()'s own disputed check
  // (showDisputedPrompt, driven by a FULL _game_view() response) never sees this moment. React here,
  // directly off the raw poll result, before any of those shape-specific branches run.
  if(d && d.disputed){
    showDisputedPrompt(true, !!d.anchor_suspect, false, !!d.dispute_unanswered);
  }
  // Since 0.7.50 EVERY /poll response carries `disputed` (routes/detect.py), not just the tick the
  // DISPUTED verdict fired on — so the branch above re-asserts the prompt within one 400ms tick of
  // anything clobbering it. It needs to: the prompt is not a widget, it is a string in #msg, and
  // ~49 other call sites write that element. The field case was actions.ts's
  // '✓ visit committed — pull the darts', written the line AFTER renderView() had just put the
  // prompt up, over a dispute that stayed live server-side for another two minutes.
  
  // Still NO else-if clearing branch here. Clearing is
  // renderView()'s job, off a FULL envelope's showDisputedPrompt(!!v.disputed) — every genuine
  // resolution (Pull, commit, executed takeout) returns one. A clearing branch here would have to
  // treat "key absent" as false, and that is exactly what cleared the prompt ~400ms after it
  // appeared on rigs/routes that omit the key.
  
  // Rev-gap resync on ANY poll response (was trapped under the batch/held branch only).
  // When the worker scores while this tab lagged, quiet ticks carry a new rev with no event —
  // re-sync from /status so the display catches up. Do NOT zoomReset while a crosshair edit is
  // open — that undoes the intentional zoom-to-dart (0.7.58 field regression).
  if(d && d.rev!==undefined && d.rev!==st.REV){
    // Hosted /poll is the status view — do not wait a second /status hop.
    // LAN quiet ticks are lean (no `state`/`held`); those still catch up via /status.
    const s: PollResponse | null = (d.state!=null && d.held!==undefined) ? d : await req<PollResponse>('/status');
    if(s){
      reloadIfStale(s.version)
      // The worker discarded the decide_once envelope — status.events carries announceables.
      // The stash re-serves the SAME events on every rev-gap resync
      // (its job — a tablet that missed the envelope still gets its toast), so each stash
      // generation must be announced exactly once. Leg 2's leg_complete replayed as a purple
      // toast on every dart of leg 3 until this gate.
      if(s.events && s.events.length
         && (s.events_rev===undefined || s.events_rev!==st.EVENTS_REV_SEEN)){
        if(s.events_rev!==undefined) st.EVENTS_REV_SEEN=s.events_rev;
        announce(s.events);
      }
      if(s.bounce_candidate) flagBounce(s);
      renderView(fullView(s));
      // A brief opponent zoom owns the board for 1.2 s; a rev-gap tick must not yank it out.
      if(!bd.XH && !oppZoomHolding()) zoomReset();
      renderReviewHint(visitForSlots(s));
    }
    return;
  }

  if(d && d.save_first){
    // The server just deferred an about-to-execute takeout because we sent dirty=1 a moment ago
    // (routes/detect.py's pending_takeout — the takeout-commit gate). Give the pending edit
    // its shot at /correct right now, while the server still has the throw intact (that is the
    // entire point of the defer — a takeout would otherwise flush/upload the visit's throws,
    // including this one, before the correction ever lands). Nothing else to do here: bd.XH is
    // cleared synchronously inside commitCrosshairIfDirty, before the network round-trip even
    // starts, so the NEXT tick goes out with dirty=0 and the server executes the takeout for
    // real — see the (plain, unconditional) `d.takeout` branch below.
    if (bd.XH) {
      cancelCrosshairRaf();
      await commitCrosshairIfDirty();
    }
    return;
  }
  if(d && d.takeout){                 // board cleared -> auto new visit (loud confirmation)
    // By the time a takeout's own envelope reaches us, save_first (above) already had its shot
    // on an earlier tick — an edit still open here is genuinely stale (the server executed
    // anyway, e.g. the _MAX_SAVE_FIRST_DEFERS cap), so cancel is correct, not a loss.
    if (bd.XH) cancelCrosshairEdit('takeout');
    clearDarts(); $('seg-hl').style.display='none'; setVisitTotal('');
    const a=announce(d.events||[]);   // batch auto-commit on pull can carry bust/game_over events
    renderView(fullView(d)); zoomReset();
    if(a.gameover || d.is_over) return;             // announce() drives the results flow
    setReady('pulled');               // via setReady, NOT a hand-rolled className: doing it by hand
                                      // re-applied col-span-2 and the bar stretched across both
                                      // columns, shoving the status message out of its row.
    // The pull STARTS A NEW VISIT, so the visit-total field now describes an empty visit — pinning
    // "BUST" there left it stuck on screen through the next visit (nothing re-renders while the
    // board is empty). The bust is news about the visit just ended: it goes in the message.
    // Left already says THROW 1 — don't repeat it. A bust IS news, so it gets the field.
    st.HOLD_MSG = '';                 // a pull ends a held line (a resumed match: darts pulled)
    $('msg').textContent = a.busted ? '💥 BUST — that visit didn’t count. Throw dart 1.' : st.STATUS_LINE;
    // Online: after MY pull it is the opponent's turn — "THROW 1" is not mine to read.
    reassertOnlineTurn();
    return;
  }
  if(st.BATCH){                                        // batch: a held dart landed — render the visit, await review
    if(d && d.bounce_candidate) flagBounce(d);   // big impact, no board change: a bounce-out
    // held present = "a dart just landed" envelope (or full status catch-up). Never zoomReset
    // while a crosshair edit is open — that snaps the drag visual back to the original bed
    // while pending still holds the dragged mm (saved correctly on timeout). 0.7.58 field.
    if(d && d.held!==undefined){
      const n = (d.held || []).length;
      // Hosted /poll always carries `held` (the status view). Quiet ticks must not
      // zoomReset — that undoes a crosshair zoom within one 400ms (0.7.58).
      if (n === st.HELD_N && !d.bounce_candidate) return;
      const grew = n > st.HELD_N;
      renderView(fullView(d));              // reports a new dart painted (render's visit row)
      if (grew && !bd.XH) zoomReset();
      renderReviewHint(visitForSlots(d));
      return;
    }
    // A missed dart is recovered by comparing revisions is the rev-gap resync at the top of this
    // function: the rev-gap resync at the top already covers every response, so a gap never gets here.
    return;
  }
  if(!(d && d.event && d.contact_mm)) return;
  // Deliberately NOT a commit-if-dirty here (unlike takeout, above): an open crosshair edit at
  // this point is ALWAYS for a PREVIOUS dart — this dart already committed server-side before
  // this envelope was even generated, so /correct's "revise the last committed throw" would
  // silently misattribute the older dart's dragged position onto this NEW dart instead of
  // saving it against the dart it was actually for. Losing the pending edit (cancel) is the
  // correct outcome here, not a bug to fix; see /correct's expect_mm guard for the belt-and-
  // suspenders version of this same reasoning server-side.
  if (bd.XH) cancelCrosshairEdit('new-throw');
  pushDart(d.contact_mm.x, d.contact_mm.y);
  const a=announce(d.events||[]); renderView(fullView(d));
  reportShown(d.held ? d.held.length : null, d.rev ?? null);
  // A BUSTING dart still zooms in — see detect(): a misread busting dart is fixable, but only if
  // you can see it. Bust only suppresses the crosshair session and the "tap to fix" line.
  if(a.busted){
    setVisitTotal('💥 BUST');                       // keep the bust loud; don't overwrite
    zoomToDart(d.contact_mm.x, d.contact_mm.y);
  } else if(isXhair()){
    beginAutoCrosshair(d.contact_mm);               // drag to adjust; timeout / Confirm commits
  } else {
    zoomToDart(d.contact_mm.x, d.contact_mm.y);     // zoom into the just-detected dart
    if(!d.is_over){
      const hit = (d.held && d.held.length) ? d.held[d.held.length-1] : {score:d.score};
      $('msg').textContent='✓ dart '+fmtScore(hit)+' recorded — tap the board to fix';
    }
  }

}

/**
 * A bounce-out candidate (big impact, no board change). ARMED 0.7.17: the IGNORE path
 * RECORDS it (`auto_bounce`). The THROW-path advisory (0.7.66) only hints — it
 * pre-selects the held dart so one 💥 tap confirms. Never auto-void a real dart.
*/
function flagBounce(x: any): void {
  st.BOUNCE_TS=Date.now();
  if(!x.auto_bounce && x.held && x.held.length){
    st.SEL = (x.held_idx!=null) ? x.held_idx : (x.held.length-1);
  }
  $('msg').textContent = x.auto_bounce
    ? '💥 BOUNCE-OUT recorded (0 points) — wrong? tap its slot and 👻 Phantom'
    : '💥 that looked like a BOUNCE-OUT — press 💥 Bounce to record it';
  $('bounce').classList.add('ring-2','ring-accent-text');
  setTimeout(()=>$('bounce').classList.remove('ring-2','ring-accent-text'), 20000);
}

