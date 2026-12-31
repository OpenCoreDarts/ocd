/**
 * The core-loop coordinator: one /poll or action response in, the whole screen
 * out. renderView() is what every other module hands its response to — the visit
 * slots, the scoreboard (paintOpening/paintCricket/paintMultiplayer/paint501), the
 * objective bar, the status line (statusDetail), the drift warning, the semaphore,
 * the resumable/revert slot. Field bugs have lived here: change it with a browser
 * test (trainer/tests/ui), not by eye.
 *
 * Two pane callbacks arrive through bindRenderHooks (the tournament strip and the
 * Resume offer): panes/start and panes/tournaments import this module, so importing
 * them back would make app/ and panes/ import each other. Everything else lives below
 * it (app/visit, lib/board), so plain imports are enough.
 *
 * The inline onclick="" targets it generates — calibrate(), openOrient(), and
 * openCameras() — resolve in GLOBAL scope, not module scope. They are exposed
 * on window by panes/calibrate, panes/orient, and panes/cameras respectively, and
 * trainer/tests/ui/test_invariants.py::test_every_inline_onclick_target_is_reachable
 * is the guard. Do not "clean up" those attributes into addEventListener without
 * reading that test first.
*/

import { disputePrompt, DISPUTE_PROMPTS, reviewVerbsOffered } from '../lib/board_prompts'
import { isSittingOut, playersKeyShown, skipPlayerShown, undoSkipShown } from '../lib/skip_player'
import { visitText } from '@ocd/matchview'
import { $, esc } from '../lib/dom'
import { timed } from '../lib/perf'
import { themeColor } from '../lib/theme'
import { setGlow } from '../lib/glow'
import { lookupPhase, PHASE } from '@ocd/matchview'
import { syncVisitsSheet } from './visits_sheet'
import { syncGamePlayers } from './game_players'
import { st, clearSelection } from '../lib/state'
import { catchUpMsg, placeLabel, playedLabel, rankFigure, winText, wonLegs } from '../lib/labels'
import { accentIn, inkFor, hairline, dimmed, translucent } from '../lib/colors'
import { cardPaint, turnRing } from '../lib/turn_ring'
import { pairCards, pairHtml } from '../lib/pair_cards'
import { paintTeamsX01Html, paintTeamsCricketHtml } from '../lib/play_teams'
import type { CalibrationInfo, Chalk, GameView } from '../lib/types'
import { successMoment, SUCCESS_MS } from '../lib/success_moment'
import { paintOnlineMatch, syncOnlineChrome } from '../lib/online/online'
import { yourWaySlots } from '../lib/online/your_way'
import {
  bd, targetLabel, highlightTarget, setPinMark,
  cancelCrosshairEdit, updateAutoConfirmButton, zoomReset,
} from '../lib/board'
import {
    clearDarts, renderHeld, renderSlots, setVisitTotal, visitLine, visitPoints, syncBounce,
  sizeSlotText, syncOppPinFx, syncShortAsk,
} from './visit'
import { countedLead, unopenedDarts, savedForSlots, visitDartCount, visitForSlots, visitIsLocal } from '../lib/visit_slots'
import { noteDartsOnScreen } from './shown'
import { syncLowGlobalBanner } from './contact'
import { syncOnlineTurn } from './online_turn'
import { syncScreenOn } from '../lib/wake_lock'
import { doubleInLine, first9Label, matchPart, playerRoundLabel, seatRound, statusLine } from '../lib/leg_round.ts'
import { scoreboardTone, scoreboardToneClass } from '../lib/score_tone'
import { cardTarget } from '../lib/card_target.ts'
import { bullAwaitsMyPull, closedVisitMsg, pullKeyAwaited, pullMsg, throwerRemaining } from '../lib/turn_view'
import { bullPullKeyDue } from '../lib/online/bull_pull_key.ts'
let bullKeyTimer: ReturnType<typeof setTimeout> | null = null
import { openingLines } from '../lib/opening_view'
import { cameraNotice, severeNotice, type CameraNotice, type SevereNotice } from '../lib/camera_notice'
import { multiDartNotice } from '../lib/multi_dart_notice'
import { CLOCK_LINE, noteClock } from '../lib/clock_line'
import { boardCameraLine } from '../lib/board_camera'
import { cameraStandbyLine } from '../lib/camera_standby'
import { paintDetectionPause } from './detection_pause'
import { cameraNoticeDismissed, datasetHintDismissed, severeHiddenFor } from '../lib/camera_notice_store'
import { showHome } from './views'
import type { BoardView, GameOwner } from '../lib/rematch'
import { setIconLabel, setPlainLabel } from '../lib/icons'

/** The two upward calls renderView makes into panes. main binds them before the core starts.*/
export type RenderHooks = {
  /** panes/tournaments: paint the match strip, return to the bracket when a tournament game ends.*/
  tournamentView: (v: GameView) => void
  /** panes/start: offer Resume from stats.db after the board restarted under a running game.*/
  refreshResumable: () => Promise<void>
  /** panes/start: which start screen the game in this view belongs to.*/
  gameOwner: (v: BoardView | null) => GameOwner | null
}
let hooks: RenderHooks | null = null
export function bindRenderHooks(h: RenderHooks): void { hooks = h }
function hooksOrThrow(): RenderHooks {
  if (!hooks) throw new Error('render hooks not bound (main.ts bindRenderHooks)')
  return hooks
}

function numericScore(v){
  // The score box is digits (or a symbol like —): words ("6 pt", "remaining") truncate on
  // the tablet. BULL is 50.
  if(v==null || v==='—') return '—';
  if(v==='BULL' || v==='Bull') return '50';
  const s=String(v);
  const m=s.match(/-?\d+(?:\.\d+)?/);
  return m ? m[0] : s;
}

/** Paint Checkout / Finishing 50 remainder ink from scoreboard.tone.
 * `#objective #gscore` sets ink-bright at ID specificity, so the utility class alone cannot
 * recolour the big number; themeColor keeps the paint on tokens without a hex. */
function paintScoreTone(el: HTMLElement, sb: { tone?: string | null } | null | undefined) {
  const tone = scoreboardTone(sb);
  el.classList.toggle('text-ok-text', tone === 'ok');
  el.classList.toggle('text-danger-text', tone === 'danger');
  if (tone === 'ok') el.style.color = themeColor('ok-text');
  else if (tone === 'danger') el.style.color = themeColor('danger-text');
  else el.style.color = '';
}

export function showDisputedPrompt(on,suspect=false,bull=false,unanswered=false){
  // The ONE place that shows/hides the dispute prompt (amber) — shared by renderView()
  // (full-state responses; disputed is already false there almost every time a real
  // commit/takeout/hold clears it first) and pollOnce() (the LEAN {event:false,...,disputed:true}
  // response the DISPUTED verdict returns with no `state` at all — renderView never sees THAT one).
  // Single string/style literals so the two call sites can't drift apart.
  
  // It ALSO owns the save-slot repurpose (the revert-pull pattern: no injected buttons). Batch
  // mode has no standalone Pull button, and ✓ Confirm visit commits darts but can never rewrite
  // the anchor — so while a dispute is live the slot becomes the pull action (save() routes to
  // /visit/new — human authority, unconditional re-anchor).
  // anchor_suspect: the dispute is WEDGED (_ANCHOR_STALE_READS DISPUTED answers in a row — a
  // camera likely nudged under the drift gate; the board can never read empty vs this anchor).
  const PULL_LABEL = '🖐 Pulled — re-sync';
  // The bull-off's pull is its confirm (throw → dart in → pulled). Same key,
  // same route (/visit/new), its own words: nothing is disputed, the board just has no OK step.
  // The words live in lib/board_prompts: plain, and once the board's 60 s re-read
  // went unanswered (`unanswered`), the way out said outright.
  st.DISPUTED = !!on;
  st.BULL_PULL = !!(on && bull);
  if(on && st.SHORT_ASK) syncShortAsk();      // the slot is the pull's now
  const sv=$('save');
  if(on){
    // Idempotent: poll re-asserts every ~400ms; rewriting the same string still dirties the
    // layout on some tablets (jank). Only touch #msg when the copy would actually change.
    const want = disputePrompt({bull, suspect, unanswered});
    // Clear visit's "checking the board…" owns the line while its request runs
    if(!st.CLEARING && $('msg').textContent !== want) $('msg').textContent = want;
    $('msg').classList.add('text-accent-text');
    if(sv && sv.textContent!==PULL_LABEL){
      sv.textContent=PULL_LABEL;
      setLook(sv, SAVE_LOOKS, 'resync');
      sv.classList.remove('hidden');            // reachable even where auto-mode hides #save
    }
  } else {
    $('msg').classList.remove('text-accent-text');
    // only clear the text we ourselves put there — a genuine message showing (bust, score...)
    // must not get clobbered just because the dispute happens to be resolving at the same time.
    const m = $('msg').textContent;
    if(DISPUTE_PROMPTS.includes(m)) $('msg').textContent = '';
    if(sv && sv.textContent===PULL_LABEL){      // guarded restore, as the revert-pull slot does
      setLook(sv, SAVE_LOOKS, 'confirm');
      sv.textContent = st.BATCH ? '✓ Confirm visit' : 'Save throw';
    }
  }
}

export function setReady(state,dart?){
  // Left cell (#ready) is the SHORT verb from PHASE. The sentence lives in #msg
  // and is contextual — do not put it in the table.
  const p = lookupPhase(state) || PHASE.idle;
  const txt = (state==='ready' && dart!=null && dart!=='') ? (p.verb+' '+dart) : p.verb;
  const hex = themeColor(p.token);
  $('status-bar').style.borderColor=hex;                    // the shared outline = the state
  $('ready').innerHTML='<span style="width:9px;height:9px;border-radius:50%;flex:none;background:'+hex
              +';box-shadow:0 0 0 4px '+hex+'33"></span><span class="ready-txt">'+esc(txt)+'</span>';
  setGlow(state);                     // LED-parity edge vignette rides the same phase
}

// Named-span wrapper: the browser's longtask attribution reports "unknown" for every block, so a
// long freeze cannot be pinned on anything without it. renderView is the prime suspect and says so
// itself. Costs one bool check when DT_PERF is off.
// The success moment: the board's own verdict pulses the big score, once per
// event — `preview_success` in batch review, the stamped event of an auto-commit (announce() arms
// it). The solo box (#objective, a stable node) gets the class; on the card views ONE card gets it
// (lib/success_moment.successCard: the winner's once the game is over, else the thrower's). A
// card is re-created by every repaint, so the repaint re-marks it with the time already run as a
// negative delay: the pulse continues, it never starts again. Nothing is laid over the board and
// nothing takes a tap.
const success = successMoment();
let successTimer: ReturnType<typeof setTimeout> | undefined;
/** announce(): committed events arm the moment; the renderView that follows decides whether it
 *  fires (an auto-commit seen live — lib/success_moment).*/
export function armSuccessMoment(events){ success.arm(events); }
function clearSuccessCards(){
  for(const el of Array.from(document.querySelectorAll<HTMLElement>('#match-board .pcard.success-moment'))){
    el.classList.remove('success-moment');
    const sc = el.querySelector<HTMLElement>('.pcard-score'); if(sc) sc.style.animationDelay = '';
  }
}
function syncSuccessMoment(v: GameView, before){
  if(!success.onView(v, before, performance.now())) return;
  clearSuccessCards();
  const o = document.getElementById('objective');
  if(o){ o.classList.remove('success-moment'); void o.offsetWidth; o.classList.add('success-moment'); }
  clearTimeout(successTimer);
  successTimer = setTimeout(() => { if(o) o.classList.remove('success-moment'); clearSuccessCards(); }, SUCCESS_MS);
}
/** More cards than fit: the thrower's card comes into view when the turn moves, and with it the next
 *  player's where both fit. In between the list
 *  stays where a hand left it; a turned tablet counts as a new turn.*/
let turnCardShown = '';
function showTurnCard(): void {
  const list = $('match-board');
  const cards = Array.from(list.querySelectorAll<HTMLElement>('.pcards[data-many] > .pcard'));
  const i = cards.findIndex((c) => c.classList.contains('is-turn'));
  if (i >= 0 && !list.clientHeight) return;      // not on screen yet: the next paint shows it
  const next = cards.find((c) => !!c.querySelector('.sc-next'));
  const key = i < 0 ? '' : [i, cards.length, list.clientWidth, list.clientHeight].join('/');
  if (key === turnCardShown) return;
  turnCardShown = key;
  if (i < 0) return;
  const ring = parseFloat(getComputedStyle(list).paddingTop) || 0;   // the turn ring lies outside the card, in this much room
  const view = list.getBoundingClientRect(), card = cards[i].getBoundingClientRect();
  let { top, bottom } = card;
  const after = next?.getBoundingClientRect();
  if (after && Math.max(bottom, after.bottom) - Math.min(top, after.top) + 2 * ring <= view.height) {
    top = Math.min(top, after.top); bottom = Math.max(bottom, after.bottom);      // both fit: show who is next too
  }
  const over = bottom + ring - view.bottom, under = view.top - (top - ring);
  if (over > 0) list.scrollTop += Math.ceil(over);
  else if (under > 0) list.scrollTop -= Math.ceil(under);
}

/** After #match-board is painted: mark the lit card, joining the pulse where it already is.*/
function paintSuccessCard(){
  const a = success.active(performance.now());
  if(!a || a.card === null) return;
  const el = document.querySelectorAll<HTMLElement>('#match-board .pcards > .pcard')[a.card];
  if(!el || el.classList.contains('success-moment')) return;      // the same node: still running
  const sc = el.querySelector<HTMLElement>('.pcard-score');
  if(sc) sc.style.animationDelay = (-Math.round(a.elapsed)) + 'ms';
  el.classList.add('success-moment');
}

export function renderView(v: GameView|null|undefined){
  return timed('renderView', () => {
    _renderView(v);
    // The board re-learned its empty picture by itself (knocked number ring, moved light): say so, once.
    if(v && v.notice && v.notice.id !== st.NOTICE_SEEN){
      st.NOTICE_SEEN = v.notice.id;
      legToast((v.notice.kind === 'anchor_suspect' ? '⚠ ' : '🔄 ') + v.notice.text);
    }
    // Online 501: the turn line, the waiting seat's locked controls, and the leg-win
    // announcement. AFTER the frozen chain on purpose — whatever it wrote for a
    // thrower is replaced for the player who is not throwing (app/online_turn).
    // A game being played keeps the tablet awake, a finished one for a few minutes more;
    // an idle board may sleep (lib/wake_lock).
    syncScreenOn(v);
    paintHomeCameras(v);
    paintBoardCamera(v);
    const turn = syncOnlineTurn(v);
    if(turn.legNote) legToast(turn.legNote);
    if(turn.msgFreed) fillStatusDetail();      // the wait ended: the normal line takes over
    // while detection is paused that is the one thing the status cell says (after the turn line)
    paintDetectionPause(v, setReady);
  });
}
/**  on the start screen: "Cameras off · tap to wake" (or starting / did not start).*/
function paintHomeCameras(v: GameView|null|undefined){
  const b=document.getElementById('home-cameras');
  if(!b || !v) return;
  const line=cameraStandbyLine(v);
  b.classList.toggle('hidden', !line);
  b.textContent=line ? line.text : '';
  (b as HTMLButtonElement).disabled=!line || !line.wake;
  b.onclick=line && line.wake ? ()=>window.wakeCameras?.() : null;
}
/** "Board camera" in the side column, and only while the webcam is publishing. */
function paintBoardCamera(v: GameView|null|undefined){
  const line=boardCameraLine(v);
  if(line===null) return;                       // a lean tick did not say: leave the line
  const b=document.getElementById('board-camera');
  if(!b) return;
  b.classList.toggle('hidden', line==='');
  b.textContent=line;
}
function _renderView(v: GameView|null|undefined){
  if(!v) return;
  syncLowGlobalBanner(v);
  // Online binding is on every full envelope (and may appear without local free-play state).
  syncOnlineChrome(v.online);
  paintOnlineMatch(v);
  if(!v.state){
    // /game/new is in flight, or a late tick from that gap just landed. Empty
    // state is the abandon→new hole, not a restart.
    if(st.STARTING || performance.now()<st.START_UNTIL){
      hooksOrThrow().tournamentView(v);
      return;
    }
    syncGamePlayers(v, null);
    if(st.MODE){                 // server has no game but we think one is on (server restarted):
      st.MODE=null; st.PLAN=[]; st.PLAN_KIND=null; clearDarts(); $('seg-hl').style.display='none';   // resync instead of wedging on 'busy'
      // Do not re-open the free-play start picker while bound to a hub match.
      // Route through showHome, to the start screen the lost game belongs to.
      if(!(v.online && v.online.bound)){
        showHome('⚠ board restarted — resume below if your game is still open',
          hooksOrThrow().gameOwner(st.VIEW));
      }
      setReady('idle');
      void hooksOrThrow().refreshResumable();   // offer Resume from stats.db
    }
    hooksOrThrow().tournamentView(v);     // still clear/update the tournament strip
    return;
  }
  st.MODE = v.mode || (v.state && v.state.game) || st.MODE;
  st.BATCH = !!v.batch;
  // The plan is the CURRENT thrower's checkout. Online, on the waiting board that is the
  // opponent's route — the slots show MY way at their score instead (your_way), never theirs.
  const waitingOnline = !!(v.online && v.online.bound && v.online.is_my_turn===false);
  const mine = waitingOnline
    ? yourWaySlots(v.online && v.online.your_way, !!(v.state && v.state.game === 'bulloff'))
    : null;
  st.PLAN = mine ? mine.route : (waitingOnline ? [] : (v.plan||[]));
  st.PLAN_KIND = mine ? mine.kind : (waitingOnline ? null : (v.plan_kind || null));
  { const sb0 = (st.BATCH && v.preview_scoreboard) ? v.preview_scoreboard : v.scoreboard;
    st.EMPTY_NOTE = (sb0 && sb0.empty_note) || ''; }
  const before = st.VIEW && st.VIEW.state;               // the state before these darts ('s thrower)
  // what the status cell said on its own until now: a game that ends on a pull or a skip replaces it
  const saidBefore = [st.STATUS_LINE, catchUpMsg((st.BATCH && st.VIEW && st.VIEW.preview_state) || before),
    st.VIEW ? statusDetail(st.VIEW).text : ''];
  st.VIEW = v;                                         // cancel/slots/msg need a live held snapshot
  syncVisit(v);
  syncSuccessMoment(v, before);
  // the in-review running total; a Party 501 in pairs as its cards show it, one per pair
  const s = pairCards((st.BATCH && v.preview_state) ? v.preview_state : v.state);
  // MultiPlayer.state() puts multiplayer/per_player/standings on THIS object (v.state)
  const mp = !!(s && s.multiplayer);
  const isCricket = !!(s && s.game==='cricket');
  const isTtt = !!(s && s.game==='tictactoe');
  const isPin = !!(s && s.game==='pin_sniper');
  const isBeat = !!(s && s.game==='beat_score');
  const isScram = !!(s && s.game==='scram');
  const isOpening = !!(s && (s.opening_phase || s.game==='bulloff' || s.game==='killer_claim'));
  const isTeams = !!(s && Array.isArray(s.teams) && s.teams.length === 2);
  // Bound online 501: #match-ui-root is the scoreboard. Do not paint a second one.
  const onlineBound = !!(v.online && v.online.bound);
  $('match-board').classList.toggle('hidden', onlineBound || !(mp || s.game==='match501' || isCricket || isTtt || isOpening || isPin));
  // WHICH scoreboard the panel carries, and for how many — stated once, as attributes, so the
  // stylesheet can lay the panel out per mode without guessing from .hidden classes (has()).
  // On #game-shell, not the panel: the BOARD column reads it too (it gives up height to a
  // scoreboard in portrait), and a selector cannot reach it from #controls.
  // Opening phases reuse data-board="bulloff" geometry (zero CSS duplication).
  const ctl = $('game-shell');
  ctl.dataset.board = onlineBound ? 'online' : isOpening ? 'bulloff' : isTtt ? 'tictactoe'
    : isCricket ? 'cricket'
    : (mp || isPin || s.game==='match501') ? 'cards' : 'none';
  // 2v2 Teams paint two cards (1v1 typography); otherwise the real seat count (Party 501
  // has no 4-player cap and the card layout reads data-n for its many-player grid).
  ctl.dataset.players = String(Math.max(1,
    isTeams ? 2 : (Array.isArray(s.players) ? s.players.length : 1)));
  // Hidden via CLASS, not style. The dart slots take its cell: custom.css reads data-board
  // (set just below) — the two conditions are the same, keep them so.
  $('objective').classList.toggle('hidden', onlineBound || mp || s.game==='match501' || isCricket || isTtt || isOpening || isPin);
  // Bound online 501: #match-ui-root (lib/online) is the scoreboard — nothing to paint here.
  const board = onlineBound ? null
    : isOpening ? paintOpening(v)
    : isPin ? paintPinSniper(s, v)
    : isBeat ? paintBeatScore(s)
    : isScram ? paintScram(s)
    : isTtt ? paintTicTacToe(s, v)
    : isCricket ? paintCricket(s, v)
    : (isTeams && (mp || s.game==='match501')) ? paintTeamsX01(s, v)
    : mp ? paintMultiplayer(s, v)
    : s.game==='match501' ? paint501(s, v)
    : null;
  if(board!=null){ $('match-board').innerHTML = board; paintSuccessCard(); requestAnimationFrame(showTurnCard); }   // next frame: the panel has its height
  // Closest to the Pin: theme-token crosshair at target_mm; cleared when leaving the mode.
  setPinMark(isPin && s.target_mm ? s.target_mm : null);
  // The scorer's chalkboard: committed visits only (v.chalk never carries the held darts), for
  // one or two players — three columns do not fit the panel. Whether it has ROOM is the
  // stylesheet's call (its tier), not decided here.
  { const el = $('chalk'), html = paintChalk(v.chalk);
    if(el.dataset.html !== html){ el.innerHTML = html; el.dataset.html = html; }
    el.classList.toggle('hidden', !html); }
  // A tapped score card's visits sheet: placed over the screen, never in it.
  syncVisitsSheet(v, s);
  syncGamePlayers(v, s);
  // THE OBJECTIVE BAR — one bar, every game. A target game's objective is the thing to hit next
  // (Around the Clock: "7"); a scoring game's is the number you're playing down (501). Showing a
  // score to someone whose whole job right now is "hit the 7" buries the only thing they need.
  const tgt = (st.BATCH && v.preview_target!==undefined) ? v.preview_target : v.target;
  const tlab = targetLabel(tgt, v.target_ring);
  // The GAME decides what its score field says (trainer/games/*.scoreboard()). The UI renders it and
  // knows nothing about any mode — so adding a game never touches the frontend, and no game can
  // silently end up with no score on screen.
  const sb = (st.BATCH && v.preview_scoreboard) ? v.preview_scoreboard : v.scoreboard;
  // `value` is string|number by contract (501 sends a number, "—" and Group Builder's mm a
  // string); textContent's IDL setter stringifies either. The cast is the DOM boundary, not a
  // claim about the value — do NOT "fix" it with String(), that is a runtime edit for nothing.
  if(sb){
    $('gscore').textContent = numericScore(sb.value);
  } else {                                       // pre-0.3.67 server: fall back to the raw state
    $('gscore').textContent = (s.score!==undefined && s.score!==null)
      ? numericScore(s.score) : (tlab || '—');
  }
  { const el = $('gscore'); if (el) paintScoreTone(el, sb); }
  // Third row is the 3-dart average. Ø is the symbol (no "avg" word: it truncates).
  const avg = (s && s.three_dart_avg!=null && (s.darts || s.darts_thrown))
    ? s.three_dart_avg : null;
  // No average to show? The game may have a short info line for that row instead — Checkout's
  // "out 42" (the number, not only the route), Treble-until's dart count.
  const waits = doubleInLine(s && s.needs_double_in, !!(s && s.is_over));
  const info = waits || ((avg==null || avg==='') ? ((sb && sb.info) || '') : ('Ø'+avg));
  $('ginfo').textContent = info;
  // who is at the oche — the score box leads the panel now, so it says whose score it is
  const who = (s && (s.display_current_player || s.current_player)) || v.player || '';
  if($('obj-name').textContent !== who) $('obj-name').textContent = who;
  $('ginfo').classList.toggle('hidden', !info);
  // The round in the score box, from the PREVIEW state like the dart count.
  const f9Box = $('gfirst9');
  if (f9Box) { const f = waits ? '' : first9Label(s && s.first9); f9Box.textContent = f; f9Box.classList.toggle('hidden', !f) }
  const rdBox = $('ground');
  if (rdBox) {
    const r = playerRoundLabel(s);
    rdBox.textContent = r;
    rdBox.classList.toggle('hidden', !r);
  }
  const dartBox=$('darts'); if(dartBox) sizeSlotText(dartBox);
  // "Rd 3 · 9 darts" — from the PREVIEW state, so darts already in the board are counted. Games
  // that track their own round (Count-Up, Shanghai) say so; the rest derive it from the dart count,
  // since a round IS three darts. Compact "Rd" so it stays readable in the status cell (the
  // score-field caption truncates it).
  let dt = (s.darts!==undefined && s.darts!==null) ? s.darts
         : ((s.darts_thrown!==undefined && s.darts_thrown!==null) ? s.darts_thrown : null);
  // A 2-player match (match501) reports darts PER PLAYER — an array, like `remaining` and `legs`;
  // arithmetic on it prints "round NaN". Show the player whose turn it is: the only round counter
  // that means anything to the thrower.
  if(Array.isArray(dt)) dt = (s.current!=null && dt[s.current]!=null) ? dt[s.current] : null;
  const rd = (s.round!==undefined && s.round!==null) ? s.round
           : (dt!=null ? Math.floor(dt/3)+1 : null);
  // The score cards carry the round (two-player, pass-the-board, one player): the bar says the darts only.
  st.STATUS_LINE = statusLine({ round: rd, rounds: s.rounds, darts: dt },
    !!(mp || s.game==='match501' || !$('objective').classList.contains('hidden')));
  // Tic-Tac-Toe draws no player card to ring, so the status cell — the one place the turn is said
  // — names the thrower there.
  if(isTtt && !s.is_over) st.STATUS_LINE = (s.display_current_player || s.current_player || '') + ' to throw';
  noteClock(v.clock_synced)
  { // the warning, inside the status cell; written on change only — #say is aria-live
    const d=$('drift'), html=statusWarning(v), two=multiDartNotice(v), rank=two && html.includes(esc(two)) ? 'first' : 'after';
    if(d.dataset.html!==html){ d.innerHTML=html; d.dataset.html=html; }
    if(d.dataset.rank!==rank) d.dataset.rank=rank; }
  st.HAS_MODEL=!!v.has_model; st.AUTO=!!v.auto;
  // a finished game takes no dart, so the cameras have nothing to look for
  $('detect').classList.toggle('hidden', !st.HAS_MODEL || !reviewVerbsOffered(v));
  $('save').classList.toggle('hidden', st.AUTO && !st.BATCH);   // batch: keep it as the Confirm-visit button
  { // Party 501's optional Skip player, and taking a skip back: only between visits.
    $('undo-skip').classList.toggle('hidden', !undoSkipShown(v, onlineBound, s));
    $('game-players').classList.toggle('hidden', !playersKeyShown(v, onlineBound, s));
    const sk = $('skip-player');
    if (sk) {
      const canSkip = skipPlayerShown(v, onlineBound, s);
      sk.classList.toggle('hidden', !canSkip);
      const who = (s && s.current_player) ? String(s.current_player) : '';
      sk.setAttribute('aria-label', who ? ('Skip ' + who + ' — next player throws') : 'Skip this player — next player throws');
    }
  }
  updateAutoConfirmButton();                      // auto crosshair dirty may re-show Save as Confirm
  const visit=$('visit');                         // hands-free: pulls auto-reset -> tuck the button as a tiny fallback
  if(st.BATCH){ setLook(visit, VISIT_LOOKS, 'clear');
             // Clears THIS thrower's held darts only — does not advance the player
             // (server: /review/clear → reset_visit_in_place, not new_visit).
             setPlainLabel(visit, 'Clear visit → dart 1'); }
  else if(st.AUTO){ setLook(visit, VISIT_LOOKS, 'reset');
            setPlainLabel(visit, '↺ reset board (only if it ever gets stuck)'); }
  else { setLook(visit, VISIT_LOOKS, 'pulled');
         setIconLabel(visit, 'check', 'Darts pulled', 'after'); }
  // batch: highlight the preview target. ATC advances mid-visit on hit (current_target);
  // ATW/Shanghai/Bermuda hold until the pull (display_target) — _preview picks the right one.
  highlightTarget(tgt, v.target_ring);
  // game_over often finishes on the DecisionWorker while this tab is only polling lean quiet
  // ticks (no `events` array), and a rev-gap /status catch-up never runs announce()'s game_over
  // path. Drive the button from is_over so "See results" still appears after a finishing dart
  // (or a locked-tablet finish).
  if(!v.is_over){
    $('results').classList.add('hidden');   // correcting a false game-over resumes play
    $('visit').classList.remove('hidden');
    const sh=$('share'); if(sh) sh.classList.add('hidden');
  }
  const detail = statusDetail(v);
  if(detail.phase==='over'){
    setReady('over');
    st.LAST_VIEW=v;                                    // pin for the summary modal
    // Same slot as Confirm/Clear — never a second row. Revert-pull repurposes the #save slot and
    // the block below UNHIDES it, so a full-width See results would push it onto a row of its own.
    // Predict that here — st.DISPUTED is not assigned until showDisputedPrompt()
    // further down, so read the same view fields it will — and let the two share the row.
    const pairWithRevert = !!v.resumable && !v.disputed;
    $('save').classList.toggle('hidden', !pairWithRevert);
    $('visit').classList.add('hidden');
    $('results').classList.remove('hidden');
    const sh=$('share'); if(sh) sh.classList.remove('hidden');
    const s0 = (st.BATCH && v.preview_state) ? v.preview_state : v.state;
    const played = playedLabel(v.mode || st.MODE, s0);
    if(!st.GAMEOVER_MSG){
      st.GAMEOVER_MSG = (s0 && s0.winner)
        ? ('🏆 '+winText(s0)+'!')
        : played;
    }
    // The OVER status is the screen they are looking at (full live board). Name
    // the mode here — not only after they open the recap overlay.
    // Phone width: the status cell is ~170px and clamps at 3 lines, which cuts the mode label
    // mid-word. The summary pane names the mode in full anyway.
    const narrow = window.innerWidth < 600;
    const want = (s0 && s0.winner)
      ? ('🏁 '+winText(s0)+(narrow?'':' · '+played)+' — See results')
      : ('🏁 '+played+' — See results');
    // several players on one board: the finishing dart's own line says a number, not who won
    if(s0 && s0.multiplayer && s0.winner && st.GAMEOVER_MSG.startsWith('GAME OVER')){
      const said = '🏁 '+st.GAMEOVER_MSG;
      st.GAMEOVER_MSG = winText(s0);
      if(($('msg').textContent||'').startsWith(said))
        $('msg').textContent = '🏁 '+st.GAMEOVER_MSG+' — check the last dart, then See results';
    }
    const cur = $('msg').textContent||'';
    const holdFinish = cur.includes('tap to fix') || cur.includes('check the last dart');
    if(cur!==want && !holdFinish && (cur==='' || saidBefore.includes(cur) || cur.includes('See results')
       || cur.includes('GAME OVER') || cur.includes('game over'))){
      $('msg').textContent=want;
    }
  }
  else if(detail.phase==='won'){                 // leg decided mid-visit -> stop throwing
    setReady('won');
    const said=$('msg').textContent||'';
    if(said!==detail.text && !said.includes('leg won') && !said.includes('See results')){
      $('msg').textContent=detail.text;
    }
  }
  // busted: the visit is dead from that dart on. Say so instead of inviting the next throw — but keep
  // review open: if the model MISREAD the busting dart, fixing it revives the visit (nothing is
  // committed until Confirm), and this render runs again with preview_busted cleared.
  else if(detail.phase==='bust'){
    setReady('bust');
    // The THROWER's remaining: after a bust `cur` — and so s.score — has already rotated to the
    // opponent, whose score is not the one this player stays on.
    const left=throwerRemaining(s);
    // a short instruction at the title size: what happened, what is left, what
    // to do. A misread dart is still fixed by tapping the board — the game's ? rules say so.
    $('msg').textContent='💥 Bust on dart '+(st.BUST_IDX+1)+' — stays '+(left!=null?left:'')+'. Pull your darts.';
  }
  else if(detail.phase==='review') setReady('review');
  else if(detail.phase==='pull'){
    setReady('visit');                                       // darts still on the board -> PULL
    if(st.BATCH && v.preview_visit_closed) $('msg').textContent = detail.text;
  }
  else { setReady('ready', st.BATCH ? (visitDartCount(v)+1) : ((v.throw_in_visit||0)+1)); }
  // disputed/resumable: shown when user has executed a takeout and it can be reversed.
  // `disputed`/`resumable` are top-level siblings of `state` in the server envelope (trainer/server.py
  // _game_view()), NOT fields on the per-game state dict `s` — read them off `v`.
  // BUST lives in the DEFAULT message line + the status line — never a third element.
  // The engine sets state.bust_banner on a bust and clears it on the next visit's first dart;
  // that is the part which SURVIVES the commit, so a bust mid-checkout is never silent. It is a
  // #msg line, not its own element: a separate banner in the #status-bar grid wrapped #msg onto
  // a second row and shoved the board down. Runs AFTER the chain above so the detailed in-review
  // text ("BUST on dart 2 ... tap the board to fix that dart") always wins, and only when #msg
  // has nothing else to say — overwriting the review hint would lose guidance, and the reverted
  // score is ALREADY in the score box ("99 💥 BUST"). So this line covers the post-commit window
  // alone: msg cleared, next visit not started.
  if(s && s.bust_banner!=null && !($('msg').textContent||'').trim()){
    setReady('bust');
    $('msg').textContent='💥 BUST — back to '+s.bust_banner+'. Pull the darts.';
  }
  // Dispute means do not throw: left must not stay THROW while #msg asks for a pull.
  if(v.disputed && !v.is_over) setReady('visit');
  // The bull-off has no OK: while this board's dart is in and not pulled, the slot is 🖐 Pulled
  // (lib/turn_view.ts bullAwaitsMyPull).
  // The key is a manual pull — it photographs the board as EMPTY, unchecked — so it waits until an
  // automatic pull would long have happened (lib/online/bull_pull_key.ts): a tap with the dart
  // still in would make the dart part of the empty board.
  // The same wait covers a pull that is OWED: a reverted visit confirmed on a board that does
  // not read empty (pull_owed) — its words are the dispute's, not the bull-off's.
  const bullWaits = bullAwaitsMyPull(v as Parameters<typeof bullAwaitsMyPull>[0]);
  const due = bullPullKeyDue(pullKeyAwaited(v as Parameters<typeof pullKeyAwaited>[0]),
                             st.BULL_WAIT_SINCE ?? null, Date.now());
  st.BULL_WAIT_SINCE = due.since;
  if(bullKeyTimer){ clearTimeout(bullKeyTimer); bullKeyTimer = null; }
  if(due.wakeInMs != null){
    const view = v;
    bullKeyTimer = setTimeout(() => { bullKeyTimer = null; if(st.BULL_WAIT_SINCE === due.since) renderView(view); },
                              due.wakeInMs + 50);
  }
  const bullPull = due.show;
  showDisputedPrompt(!!v.disputed || bullPull, !!v.anchor_suspect, bullPull && bullWaits && !v.disputed, !!v.dispute_unanswered);   // see pollOnce() for the lean-response case (Bug 2)
  fillStatusDetail();

  // revert-pull: after an executed takeout the fresh empty visit makes "✓ Confirm visit" useless —
  // repurpose THAT slot instead of adding a status-bar button (an injected button grows the
  // status field and shifts the whole button stack). save() routes the tap to /visit/resume
  // while this flag is up; a commit clears resumable server-side and the
  // guarded restore below puts the slot back without fighting the crosshair/auto relabels.
  const old=$('resume-visit'); if(old) old.remove();     // stale node from a pre-0.5.3 page
  st.RESUMABLE = !!v.resumable;
  const sv=$('save');
  if(st.RESUMABLE && !st.DISPUTED){   // a live dispute outranks revert-pull for the slot
    // A drawn icon, not the ↩ emoji. Relabels elsewhere write textContent, which leaves
    // setIconLabel's memo stale: forget it unless the key already reads Revert pull.
    if(sv.textContent!=='Revert pull'){ delete sv.dataset.iconLabel; setIconLabel(sv, 'undo', 'Revert pull'); }
    // Orange: not the accent fill of the Confirm it replaces
    setLook(sv, SAVE_LOOKS, 'revert');
    sv.classList.remove('hidden');                       // reachable even where auto-mode hides #save
  } else {
    // By the look, not the label: syncVisit may already have relabelled the slot.
    if(sv.dataset.look === 'revert') setLook(sv, SAVE_LOOKS, 'confirm');
    if(sv.textContent==='Revert pull'){ delete sv.dataset.iconLabel; sv.textContent = st.BATCH ? '✓ Confirm visit' : 'Save throw'; }
  }
  // Tournament match strip + return-to-bracket on match end (no-op when no tournament live).
  hooksOrThrow().tournamentView(v);
}
/** The visit row from one envelope: in batch review the held darts (slots, pins, total,
 *  bounce arm) and the crosshair/selection resets a server-side change forces; otherwise
 *  only the rev bookkeeping. Part of _renderView, split out for size only.*/
let _theirsDrawn=false;      // without review: the opponent's darts are on the board and must be taken off again
function syncVisit(v: GameView): void {
  if(st.BATCH){
    const hd=visitForSlots(v);
    // A visit picked up part-way leads with the hub's counted dart(s). Slots show them; every
    // LOCAL index (SEL, HELD_N, review idx) stays local — `lead` is the offset.
    const lead=countedLead(hd);
    const localVisit=visitIsLocal(v);
    // Crosshair edit is pinned to the rev/held snapshot at begin. Any server-side held change
    // (other browser, bounce/phantom, new dart, reconcile) must cancel — not commit stale mm.
    if(bd.XH){
      if(v.rev !== undefined && v.rev !== bd.XH.revAtStart){
        cancelCrosshairEdit('held-rev');
        clearSelection(); zoomReset();      // out of band: the arm goes with the slot
      }
    }
    if(v.rev!==undefined) st.REV=v.rev;            // we are now in sync with the server
    // A NEW dart landed: drop any selection and pull the board back out. Otherwise a dart you tapped
    // stays selected and the board stays zoomed into it while you keep throwing — which is exactly
    // what "it doesn't zoom out any more" looked like.
    // (Also what happens when the detector belatedly finds the dart the user armed ➕ Dart for.)
    if(hd.length - lead > st.HELD_N && st.SEL!=null){
      clearSelection(); zoomReset();
      if(bd.XH) cancelCrosshairEdit('new-dart');
    }
    st.HELD_N = hd.length - lead;
    if(v.held_hits!==undefined) st.HELD_HITS=v.held_hits||[];
    st.BUST_IDX = (v.preview_bust_idx===undefined||v.preview_bust_idx===null)?null:v.preview_bust_idx;
    if(st.SEL!=null && st.SEL>=3) clearSelection();
    st.UNOPENED = localVisit ? unopenedDarts(hd, v.preview_unopened) : 0;
    if(!hd.length){ st.HELD_HITS=[]; st.BUST_IDX=null; }
    if(!localVisit) clearSelection();
    renderHeld(hd);
    syncOppPinFx(hd);
    renderSlots(hd, st.PLAN);                           // the visit at a glance + the suggested route
    // Every path that draws a dart comes through here: report each new one painted
    // (the opponent's, from the hub, marked relayed). Before this, only /poll's dart envelope did,
    // and a real board never sends one — its darts arrive through the rev-gap re-read of /status.
    noteDartsOnScreen(localVisit ? hd.length - lead : 0, localVisit ? 0 : hd.length,
                      v.rev ?? null, localVisit && hd.length ? (hd[hd.length - 1].source ?? null) : null);
    setVisitTotal(visitLine(hd));
    // the row's keys first, then syncBounce: while 💥's choice is open it hides
    // them again in favour of the choice's keys
    if($('bounce-hit').classList.contains('hidden')){
      // a game that is over takes no dart and has none to remove
      const offer = reviewVerbsOffered(v);
      $('bounce').classList.toggle('hidden', !offer);
      $('phantom').classList.toggle('hidden', !offer);
      $('missing').classList.toggle('hidden', !offer);
    }
    syncBounce(localVisit ? hd : []);
    $('save').textContent='✓ Confirm visit';
  } else {
    if(v.rev!==undefined){
      // Auto crosshair: rev move (other client / takeout / new throw race) invalidates pending.
      if(bd.XH && bd.XH.idx==='auto' && v.rev !== bd.XH.revAtStart){
        cancelCrosshairEdit('auto-rev');
      }
      st.REV=v.rev;                                    // non-batch: still track server rev
    }
    const own=savedForSlots(v);                        // each dart counted when it was saved
    const theirs=own.length ? [] : visitForSlots(v);   // the opponent's, from the match, as in review
    if(theirs.length || _theirsDrawn){
      renderHeld(theirs); syncOppPinFx(theirs); setVisitTotal(visitLine(theirs));
      _theirsDrawn=theirs.length>0;
    }
    renderSlots(own.length ? own : theirs, st.PLAN);
    if($('save').textContent.startsWith('✓')) $('save').textContent='Save throw';
  }
}

/** No dart of a visit stands: no game, the game is over, or the visit has not started. The
 * moved-camera notice never shows during a throw.*/
function betweenVisits(v: GameView): boolean {
  if (!v.state || v.is_over) return true
  return (st.BATCH ? visitDartCount(v) : (v.throw_in_visit || 0)) === 0
}

/** The status line's warning HTML (#drift). Part of _renderView, split out for size only.*/
function statusWarning(v: GameView): string {
  // Status line: SILENT unless something is actually wrong. Ranked by how badly it's hurting you
  // right now — an unconfirmed orientation is mis-scoring every dart, a full disk only threatens to.
  // Partial<>: the `||{}` is the pre-0.3.x-server fallback, so every field below is read
  // defensively and must be allowed to be absent.
  const cal: Partial<CalibrationInfo> = v.calibration||{};
  let warn='', notice: CameraNotice | null = null, severe: SevereNotice | null = null, twoDarts: string | null = null;
  // a camera in the severe line is never said again by /, shown or hidden for the game.
  const severeCams=(cal.camera_fit && cal.camera_fit.severe) || [];
  const mildDismissed=(k: string)=>cameraNoticeDismissed(k) || severeCams.includes(Number(k.split(':').pop()));
  const camLine=cameraStandbyLine(v);
  // A rig with no calibration, or no model, is DEGRADED, and the Detect button is hidden on
  // !has_model — so without a line here it degrades silently. Say it, and what to do about it.
  if(v.central_rejected)                             // WORST case: playing fine, saving NOTHING
    warn='<span class="text-danger-text font-bold">🚫 central is REJECTING this rig — your throws stay '
        +'on this board and are NOT uploaded. '+esc(v.central_rejected)+'</span>';
  else if(v.stats_unsaved)                           // scoring fine, board stats saving NOTHING
    warn='<span class="text-danger-text font-bold">💾 stats are NOT being saved on this board — '
        +'restart the trainer to repair it. '+esc(v.stats_unsaved)+'</span>';
  else if(!cal.id && v.auto!==false)                 // never calibrated: nothing works until it is
    warn='<span onclick="calibrate()" class="text-danger-text font-bold underline cursor-pointer">'
        +'🎯 calibrate the board first — no dart detection until you do</span>';
  else if(cal.orientation_confirmed===false)         // scoring a WHOLE SECTOR off, right now
    warn='<span onclick="openOrient()" class="text-danger-text font-bold underline cursor-pointer">'
        +'find the 20: until then every score can be a field off</span>';
  else if(!v.has_model)                              // manual mode. Explain WHY the button is gone.
    warn='<span class="text-warn-text font-semibold">🤖 No model yet — tap each dart yourself</span>';
  // cameras starting, or one that did not start — nothing scores until they are on, so this
  // comes before every line about the darts. (Asleep is the start screen's line, never mid-game.)
  else if(camLine && v.camera_state!=='asleep')
    warn='<span'+(camLine.wake ? ' onclick="wakeCameras()"' : '')+' class="'
        +(camLine.tone==='danger' ? 'text-danger-text font-bold underline cursor-pointer' : 'text-warn-text font-semibold')
        +'">'+esc(camLine.text)+'</span>';
  // one detection of THIS visit very likely held two darts. About the darts in the board
  // now, so before everything that can wait for the pull. The board ends it (commit, or ➕ Dart).
  else if((twoDarts=multiDartNotice(v)))
    warn='<span class="text-warn-text font-semibold">'+esc(twoDarts)+'</span>';
  // Scoring runs without a camera (or its rings sit far off). Calm but it
  // does not go away by itself: ✕ hides it for THIS game only, the next game brings it back until the
  // camera fits again. Between visits only; a tap opens the Cameras pane at that camera.
  else if((severe=severeNotice(cal.camera_fit, betweenVisits(v), severeHiddenFor(v.run_id || '')))){
    // The line may wrap (two cameras); its last word and the ✕ stay together.
    const cut=severe.text.lastIndexOf(' '), open='<span onclick="openCameras('+severe.cam+')" class="underline cursor-pointer">';
    warn='<span class="text-warn-text font-semibold">'+open+esc(severe.text.slice(0, cut))+'</span> '
        +'<span class="whitespace-nowrap">'+open+esc(severe.text.slice(cut + 1))+'</span> <button type="button" '
        +'onclick="hideSevereCameraLine(\''+esc(severe.key)+'\')" aria-label="Hide for this game" '
        +'title="Hide for this game" class="hit-ext px-1 text-ink-muted">✕</button></span></span>';
  }
  // A camera moved (0.11.45): the board's per-round check, named by where the camera
  // sits, between visits only, dismissible. A tap LOOKS first (the Cameras pane draws the saved rings
  // on that camera), then Recalibrate. Replaces the startup drift reading's "N° off" line here.
  else if((notice=cameraNotice(cal.camera_fit, betweenVisits(v), mildDismissed)))
    warn='<span class="text-warn-text font-semibold"><span onclick="openCameras('+notice.cam+')" '
        +'class="underline cursor-pointer">'+esc(notice.text)+'</span> <button type="button" '
        +'onclick="dismissCameraNotice(\''+esc(notice.key)+'\')" aria-label="Dismiss" title="Dismiss" '
        +'class="hit-ext px-1 text-ink-muted">✕</button></span>';
  else if(v.free_gb!==undefined && v.free_gb!==null && v.free_gb<2)
    warn='<span class="text-warn-text font-semibold">⚠ disk nearly full ('+esc(v.free_gb)+'GB) — throws may stop saving</span>';
  else if(v.outbox_pending>50)                       // uploads wedged: data is piling up locally
    warn='<span class="text-ink-muted">↑ '+esc(v.outbox_pending)+' throws waiting to upload</span>';
  // the LAST line of all, it changes no score. Local-only this run; ✕ hides it for good on
  // this tablet (a board played offline on purpose must not be nagged at every start).
  else if(v.central_unconnected && !datasetHintDismissed())
    warn='<span class="text-warn-text">📡 not connected to the dataset. Games and stats work; '
        +'nothing is shared. Restart the trainer when the board is online. <button type="button" '
        +'onclick="dismissDatasetHint()" aria-label="Dismiss" title="Dismiss" '
        +'class="hit-ext px-1 text-ink-muted">✕</button></span>';
  // after every other warning, including. Absent (an older board) stays hidden.
  // Warning colour, not bold, and it blocks nothing.
  else if(v.clock_synced===false)
    warn='<span class="text-warn-text">'+esc(CLOCK_LINE)+'</span>';
  return warn;
}

type VisitPhase = 'over' | 'won' | 'bust' | 'review' | 'pull' | 'ready'

/**
 * Where the visit stands, and the plain sentence for it. ONE ranking, read by both the
 * semaphore chain in _renderView (which may say something more specific) and
 * fillStatusDetail (which fills #msg only when nothing else owns it).
 *  - review: a visit is not always three darts (a bull-off ROUND is two); counted hub
 *    darts count too.
 *  - pull: awaiting_pull = the GAME changed under standing darts (bull-off → match): the new
 *    game opens at dart 1, but the board is still full. Only the pull clears it.
*/
function statusDetail(v): { phase: VisitPhase; text: string } {
  if(v.is_over){
    const s0 = (st.BATCH && v.preview_state) ? v.preview_state : v.state;
    return { phase: 'over', text: '🏁 '+playedLabel(v.mode || st.MODE, s0)+' — See results' };
  }
  // An opening-phase round is not a leg and its review is not "all good? just pull": say who
  // throws / pulls, or that nobody claimed yet (lib/opening_view).
  const ps = v.preview_state;
  const opening = (st.BATCH && ps && (ps.opening_phase || ps.game==='bulloff' || ps.game==='killer_claim'))
    ? openingLines(v) : null;
  // 'review' for both: 'won' would light the LEG badge, and an opening phase is not a leg.
  if(opening && opening.status) return { phase: 'review', text: opening.status };
  const pinLive = v.state && v.state.game === 'pin_sniper' ? v.state : null;
  const pinStatus = (st.BATCH && pinLive) ? pinSniperPullStatus(v, pinLive) : '';
  if(pinStatus) return { phase: 'review', text: pinStatus };
  if(st.BATCH && v.preview_over){
    // one game of several players has no legs, and its last dart may be a miss: say who won
    const won = ps && ps.multiplayer && !ps.legs ? winText(ps) : '';
    return { phase: 'won', text: (won || 'leg won')+' — confirm visit to lock it' };
  }
  if(st.BATCH && v.preview_busted) return { phase: 'bust', text: 'this visit doesn’t count. Pull the darts.' };
  // a checkout before dart 3 (checkout family) or a leg won mid-visit: pull, never THROW
  const cuNow = catchUpMsg((st.BATCH && v.preview_state) ? v.preview_state : v.state);
  if(st.BATCH && v.preview_visit_closed) return { phase: 'pull', text: cuNow || closedVisitMsg(v.mode || st.MODE) };
  if(st.BATCH && visitDartCount(v)>=(v.visit_cap||3)){
    return { phase: 'review', text: 'all good? just pull. wrong? tap the dart' };
  }
  if(v.awaiting_pull || v.throw_in_visit>=(v.visit_cap||3)){
    // the catch-up line left the cards' footer: the cell says it here too
    return { phase: 'pull', text: cuNow || pullMsg(v) };   // online: the next throw is the opponent's
  }
  return { phase: 'ready', text: cuNow || st.STATUS_LINE || '' };
}

function fillStatusDetail(){
  // Right cell is the explanation. Only fill when nothing more specific already owns it.
  const el=$('msg');
  if(!el || (el.textContent||'').trim()) return;
  const v=st.VIEW;
  if(!v) return;
  const t = statusDetail(v).text;
  if(t) el.textContent=t;
}

// ── Scoreboards (#match-board). Each returns the board's HTML for one state `s`. ──────────
// Whose card / row is shown in the player's OWN colour (lib/colors accent); ink is picked by
// luminance so white and lime stay readable. The thrower gets the green ring.

/** Mid-batch / end-batch pull copy for Closest to the Pin.
 * Use the LIVE pre-apply state for batch_seats / remaining (held darts are not
 * committed yet) — same split as opening_view.midRoundPull.*/
function pinSniperPullStatus(v, live): string {
  const cap = (typeof v.visit_cap === 'number' && v.visit_cap > 0) ? v.visit_cap : 3
  const held = Array.isArray(v.held) ? v.held : []
  const standing = held.length > 0 && held.length + (v.throw_in_visit || 0) >= cap
  const over = !!(v.preview_state || live).is_over
  if (!standing || over) return ''
  const rem = typeof live.remaining_in_round === 'number' ? live.remaining_in_round : 0
  const batch = Array.isArray(live.batch_seats) ? live.batch_seats : []
  const after = Math.max(0, rem - (batch.length || cap))
  if (after > 0) {
    const players = live.players || []
    const order = Array.isArray(live.in_play) && live.in_play.length
      ? live.in_play
      : players.map((_: unknown, i: number) => i)
    const nextSeat = order.find((i: number) => !batch.includes(i))
    const next = (nextSeat != null ? players[nextSeat] : null) || live.current_player || 'next'
    const n = held.length || batch.length || cap
    return n + ' darts in the board — pull them, then ' + next + ' throws'
  }
  return 'pull the darts'
}

/** Closest to the Pin: pcards (points + mm) + round/pin header + mid-batch pull copy.*/
function paintPinSniper(s, v): string {
  const dc = (s.display_current !== undefined && s.display_current !== null) ? s.display_current : s.current
  const header = s.is_over
    ? ('🏆 ' + esc(s.winner || '') + ' wins')
    : ('🎯 Round ' + esc(s.round) + '/' + esc(s.rounds) + ' · Pin: ' + esc(s.target_label || '—'))
  const rail = (s.per_player || []).map((ps, i) => {
    const sb = ps.scoreboard || (ps.value != null ? { value: ps.value } : null)
    const val = (sb && sb.value != null) ? sb.value : (ps.points != null ? ps.points : (ps.score != null ? ps.score : ''))
    const active = i === dc && !s.is_over
    const ac = accentIn(s.players, i)
    const mm = (sb && sb.info) ? ('<div class="mp-avg sc-meta">' + esc(sb.info) + '</div>') : ''
    return '<div class="pcard sc-card' + (active ? ' is-turn' : ' is-waiting')
      + '" style="' + cardPaint(ac, inkFor(ac)) + '">'
      + '<div class="pcard-name sc-name truncate">' + esc(s.players[i]) + '</div>'
      + '<div class="pcard-score sc-score">' + esc(val) + '</div>'
      + mm + '</div>'
  }).join('')
  const pull = pinSniperPullStatus(v, (v.state && v.state.game === 'pin_sniper') ? v.state : s)
  const foot = s.is_over
    ? '<div class="mb-line text-center text-accent-text">🏆 '
      + (s.standings || []).map((r) => '#' + esc(r.rank) + ' ' + esc(r.player)
        + ' (' + esc(r.label || r.metric) + ')').join(' · ') + '</div>'
    : pull
      ? '<div class="mb-line mb-note text-center text-warn-text font-bold">' + esc(pull) + '</div>'
      : ''      // whose turn: the ring on the card and the status cell
  return '<div class="text-center text-lg mb-1">' + header + '</div>'
    + '<div class="pcards" data-n="' + Number((s.players || []).length) + '">' + rail + '</div>'
    + foot
}

/** Opening phase (Bull-Off / Killer claim): who is at the oche, claim chips when present,
 *  and — once the batch's darts stand — the pull. Copy from lib/opening_view.*/
function paintOpening(v): string {
  const s = (st.BATCH && v.preview_state) ? v.preview_state : v.state;
  const l = openingLines(st.BATCH ? v : { ...v, preview_state: null });
  const ac = accentIn(s.players, Math.max(0,(s.players||[]).indexOf(l.who)));
  const chip = l.who ? '<span class="rounded-theme px-2 py-0.5 font-bold" style="background:'
    +ac+';color:'+inkFor(ac)+'">'+esc(l.who)+'</span> ' : '';
  const faint = (t: string) => t ? '<div class="mb-line mb-note text-center text-ink-faint">'+esc(t)+'</div>' : '';
  const claims = Array.isArray(l.claims) && l.claims.length
    ? '<div class="opening-claims">' + l.claims.map((c) => {
        const col = accentIn(s.players, c.slot);
        return '<span class="opening-claim'+(c.throwing?' is-throwing':'')+'" style="background:'
          +col+';color:'+inkFor(col)+'">'+esc(c.name)+' · '+esc(c.detail)+'</span>';
      }).join('') + '</div>'
    : '';
  return '<div class="text-center text-lg">'+esc(l.header)+'</div>'
    +claims
    +'<div class="mb-line mb-note text-center '+(l.standing?'text-warn-text font-bold':'text-ink-muted')+'">'
    +chip+esc(l.main)+'</div>'
    +faint(l.darts)+faint(l.note || (l.darts ? '' : l.rule));
}

/**
 * Tic-Tac-Toe: 3×3 grid of board numbers. Each cell shows the number, cricket-style
 * marks for the side currently marking it, and the owner's colour once claimed.
 * `data-board="tictactoe"` on #game-shell drives layout in custom.css.
*/
function paintTicTacToe(s, _cv?: any): string {
  const grid: number[] = Array.isArray(s.grid) ? s.grid : []
  const owner: Array<number | null> = Array.isArray(s.owner) ? s.owner : []
  const marks: number[][] = Array.isArray(s.marks) ? s.marks : [[], []]
  const teams = Array.isArray(s.teams) && s.teams.length === 2 ? s.teams : null
  const sideOf = (seat: number) => teams ? seat % 2 : seat
  const dc = (s.display_current !== undefined && s.display_current !== null)
    ? s.display_current : s.current
  const activeSide = s.is_over ? null : sideOf(dc)
  const accentOf = (si: number) => {
    if (teams) return accentIn(teams[si] || [], 0)
    return accentIn(s.players || [], si)
  }
  const markGlyph = (n: number) => {
    if (n >= 3) return '<span class="ttt-x">✕</span>'
    if (n >= 2) return '✕'
    if (n >= 1) return '/'
    return ''
  }
  const cells = [0, 1, 2, 3, 4, 5, 6, 7, 8].map(i => {
    const num = grid[i] != null ? grid[i] : ''
    const own = owner[i]
    const claimed = own != null
    const m0 = (marks[0] && marks[0][i]) || 0
    const m1 = (marks[1] && marks[1][i]) || 0
    const progress = claimed ? 3 : Math.max(m0, m1)
    const who = claimed ? own : (m0 >= m1 && m0 > 0 ? 0 : m1 > 0 ? 1 : null)
    let style = ''
    if (claimed && who != null) {
      const ac = accentOf(who)
      style = 'background:' + ac + ';color:' + inkFor(ac)
    }
    return '<div class="ttt-cell' + (claimed ? ' is-claimed' : '')
      + (who === activeSide && !claimed ? ' is-marking' : '') + '"'
      + (style ? ' style="' + style + '"' : '') + '>'
      + '<div class="ttt-num">' + esc(num) + '</div>'
      + '<div class="ttt-marks">' + markGlyph(progress) + '</div>'
      + '</div>'
  }).join('')
  const foot = s.is_over
    ? (s.draw
      ? '<div class="mb-line text-center text-ink-muted">Draw</div>'
      : '<div class="mb-line text-center text-accent-text">🏆 ' + esc(s.winner || '') + ' wins</div>')
    // whose turn: the ring and the status cell; the marks are in the ? rules
    : ''
  return '<div class="ttt-grid">' + cells + '</div>' + foot
}

/** Which seat the panel shows as throwing: the DISPLAY thrower (cur rotates on the 3rd dart while
 *  the darts still stand), `current` from a rig that does not send it.*/
/** No dart thrown in the game yet: the one time a scoreboard names the game's format
 *  ("the game format is shown once, not every visit").*/
function noDartYet(s): boolean {
  if ((Array.isArray(s.legs) ? s.legs : []).some((x: unknown) => Number(x) > 0)) return false
  const d = s.darts ?? s.darts_thrown ?? s.per_team?.map((t: { darts?: number }) => t.darts)
  return (Array.isArray(d) ? d.reduce((x: number, y: unknown) => x + (Number(y) || 0), 0) : Number(d || 0)) === 0
}

function shownSeat(s): number {
  return (s.display_current !== undefined && s.display_current !== null) ? s.display_current : s.current
}

/**
 * Beat the Score (lives per card): one card per player with their lives — an eliminated player's
 * card dims and says OUT — under one line with the bar to beat and this visit's total so far.
 * The same .pcards component as every card game (custom.css); only `.is-out` is its own.
*/
function paintBeatScore(s): string {
  const P: string[] = s.players || []
  const lives: number[] = s.lives || []
  const alive: boolean[] = s.alive || []
  const dc = shownSeat(s)
  const cards = P.map((nm, i) => {
    const out = alive[i] === false
    const on = i === dc && !s.is_over && !out
    // out: the colour at 45 % on the BACKGROUND only, its ink judged on the blended shade (as
    // Cricket's waiting rows) — an opacity on the card would fade the ink below AA with it
    const ac0 = accentIn(P, i)
    const ac = out ? translucent(ac0, 0.45) : ac0
    const ink = inkFor(out ? dimmed(ac0, 0.45) : ac0)
    const holds = !s.is_over && s.bar_holder === i
    const meta = out ? 'out' : (lives[i] === 1 ? 'last life' : 'lives') + (holds ? ' · holds the bar' : '')
    return '<div class="pcard sc-card' + (on ? ' is-turn' : ' is-waiting') + (out ? ' is-out' : '')
      + '" style="' + cardPaint(ac, ink, ac0) + '">'
      + '<div class="pcard-name sc-name truncate">' + esc(nm) + '</div>'
      + '<div class="pcard-score sc-score">' + (out ? 'OUT' : esc(lives[i])) + '</div>'
      + '<div class="mp-avg sc-meta">' + esc(meta) + '</div></div>'
  }).join('')
  let line: string
  if (s.is_over) {
    const w = P.indexOf(s.winner)
    line = '<div class="mb-line text-center text-accent-text">🏆 ' + esc(s.winner || '') + ' wins'
      + (w >= 0 ? ' · ' + esc(lives[w]) + (lives[w] === 1 ? ' life' : ' lives') + ' left' : '') + '</div>'
  } else {
    const thrown = (s.dart_in_visit || 0) > 0
    const total = thrown ? s.visit_total : (s.last_visit_total != null ? s.last_visit_total : 0)
    line = '<div class="mb-line mb-note text-center"><b class="text-accent-text">'
      + (s.bar > 0 ? 'Beat ' + esc(s.bar) : 'Set the bar') + '</b>'
      + ' <span class="text-ink-muted">· visit ' + esc(total)
      + (s.last_result && !thrown ? ' · ' + esc(s.last_result) : '') + '</span></div>'
  }
  return '<div class="pcards" data-n="' + Number(P.length) + '">' + cards + '</div>' + line
}

/**
 * Scram (a row of sides): two side cards — score, BLOCKER or SCORER, the half; a 2v2 side's thrower
 * in bold in its name (the meta row cut off with a name in it) — and one row of the
 * targets, a closed one struck through. The row is one line for 7 targets and for 20 (custom.css
 * .scram-strip); at the end it carries the result instead.
*/
function paintScram(s): string {
  const teams = Array.isArray(s.teams) && s.teams.length === 2 ? s.teams as string[][] : null
  const P: string[] = s.players || []
  const scores: number[] = s.scores || [0, 0]
  const sideOf = (seat: number) => teams ? seat % 2 : seat
  const dc = shownSeat(s)
  const thrower = s.is_over ? null : (P[dc] || null)
  // a 2v2 side names both players, the one at the oche in bold (no extra width on the card)
  const label = (si: number) => teams
    ? (teams[si] || []).map(n => n === thrower ? '<b>' + esc(n) + '</b>' : esc(n)).join(' + ')
    : esc(P[si] || '')
  // a side's colour is its first thrower's in the WHOLE game (seat 0 = A1, seat 1 = B1): colours
  // computed per two-name team list can land on the same slot for both sides
  const accent = (si: number) => accentIn(P, si)
  const onSide = s.is_over ? null : sideOf(dc)
  const cards = [0, 1].map(si => {
    const ac = accent(si)
    const on = si === onSide
    const role = si === s.blocker_side ? 'Blocker' : 'Scorer'
    return '<div class="pcard sc-card' + (on ? ' is-turn' : ' is-waiting') + '" style="' + cardPaint(ac, inkFor(ac)) + '">'
      + '<div class="pcard-name sc-name truncate">' + label(si) + '</div>'
      + '<div class="pcard-score sc-score">' + esc(scores[si]) + '</div>'
      + '<div class="mp-avg sc-meta"><span class="sc-role">' + (s.is_over ? '' : role.toUpperCase())
      + '</span>' + (s.is_over ? '' : ' · half ' + esc(s.half)) + '</div></div>'
  }).join('')
  let row: string
  if (s.is_over) {
    row = '<div class="mb-line text-center text-accent-text">'
      + (s.draw ? 'Draw · ' : '🏆 ' + esc(s.winner || '') + ' wins · ')
      + esc(scores[0]) + ' – ' + esc(scores[1]) + '</div>'
  } else {
    const targets: Array<number | string> = s.targets || []
    const closed = new Set((s.closed || []).map(String))
    row = '<div class="scram-strip mb-line" data-n="' + targets.length + '" aria-label="open and closed numbers">'
      + targets.map(t => '<span class="scram-t' + (closed.has(String(t)) ? ' is-closed' : '') + '">'
        + (t === 'Bull' ? 'B' : esc(t)) + '</span>').join('') + '</div>'
  }
  return '<div class="pcards" data-n="2">' + cards + '</div>' + row
}

/**
 * Cricket: ONE table, header and player rows sharing its columns (custom.css .cr). Marks use
 * the sport's notation — 1 = /, 2 = ✕, 3 = ✕ ringed, 0 = nothing (a placeholder dot made 0
 * and 1 indistinguishable). The thrower's row is ringed (tr.cr-on); the others' colours sit at
 * 45% alpha on the BACKGROUND only — a brightness filter would cost the marks' legibility.
*/
function paintCricket(s, cv?: any): string {
  const rawTgts=(s.targets||['20','19','18','17','16','15','BULL']);
  const revealed=Array.isArray(s.revealed) ? s.revealed : null;
  const hideCols=s.targets_mode==='hidden';
  const tgts=rawTgts.map((t,j)=>{
    if(hideCols && revealed && !revealed[j]) return '?';
    return t==='BULL'?'50':t;
  });
  const vlab={score:'score',noscore:'no-score',cutthroat:'cut-throat'}[s.variant||'score']||s.variant;
  const markCell=(n:number,cl:boolean)=>{
    if(cl||n>=3) return '<span class="cr-x">✕</span>';
    if(n>=2) return '✕';
    if(n>=1) return '/';
    return '';
  };
  if (Array.isArray(s.teams) && s.teams.length === 2 && Array.isArray(s.per_team)) {
    return paintTeamsCricket(s, markCell);
  }
  // DISPLAY player, not `current`: `cur` rotates on the 3rd dart while the darts still stand.
  // Falls back to `current` for a rig serving pre-0.9.19 state.
  const dc = (s.display_current!==undefined && s.display_current!==null) ? s.display_current : s.current;
  const head='<thead><tr><th class="cr-name"></th>'
    +tgts.map(t=>'<th>'+esc(t)+'</th>').join('')
    +'<th class="cr-pts"></th></tr></thead>';
  const rows=(s.per_player||[]).map((ps,i)=>{
    const active=i===dc && !s.is_over;
    const marks=ps.marks||[]; const closed=ps.closed||[];
    const pts = (s.variant==='noscore') ? ((ps.closed_count||0)+'/7')
                                        : (ps.points!=null?ps.points:0);
    const ac0=accentIn(s.players, i);
    const solid=active||s.is_over;
    const judge=solid?ac0:dimmed(ac0,0.45);      // ink/hairline judged on the blended shade
    const hl=hairline(judge);
    const base='background:'+(solid?ac0:translucent(ac0,0.45))+';color:'+inkFor(judge)+';';
    const nm=esc(s.players[i]||'');
    const ring=active?turnRing(ac0):'';
    return '<tr'+(active?' class="cr-on"':'')+(ring?' style="--turn-c:'+ring+'"':'')+tapAttrs(cv, i, s.players[i]||'')+'>'
      +'<td class="cr-name" style="'+base+'">'+(active?'<b>'+nm+'</b>':nm)+'</td>'
      +tgts.map((_t,j)=>{
        const hid=hideCols && revealed && !revealed[j];
        const cellBase=base+(hid?'opacity:0.4;':'')+'border-right:1px solid '+hl+';';
        return '<td class="cr-m" style="'+cellBase+'">'
          +(hid?'':markCell(marks[j]||0, !!closed[j]))+'</td>';
      }).join('')
      +'<td class="cr-pts" style="'+base+'">'+esc(pts)+'</td></tr>';
  }).join('');
  const table='<div class="cr-wrap"><table class="cr">'+head+'<tbody>'+rows+'</tbody></table></div>';
  const foot=s.is_over
    ? ('<div class="mb-line text-center text-accent-text">🏆 '+esc(s.winner||'')+' wins · '+esc(vlab)
        +(s.variant!=='noscore'?' · '+esc((s.per_player||[]).map(p=>p.points).join('–')):'')+'</div>')
    // the format once, before the first dart; whose turn is the status cell's and the ring's, the
    // marks are in the ? rules
    : (noDartYet(s) ? '<div class="mb-line mb-note text-center text-ink-muted">'+esc(vlab)+' cricket</div>' : '');
  return table+foot;
}

/** A score card that opens its player's visits sheet when tapped: only when the
 *  board sent this player's column (x01 and Cricket). app/visits_sheet.ts handles the tap.*/
function tapAttrs(v, i: number, name: string): string {
  const c = v && v.chalk
  if(!c || !Array.isArray(c.cols) || !c.cols[i]) return ''
  return ' data-vs-seat="'+i+'" role="button" tabindex="0" aria-label="'+esc(name)+': show the visits of this leg"'
}

function paintChalk(c: Chalk|null|undefined): string {
  if(!c || c.kind==='cricket' || !Array.isArray(c.cols) || c.cols.length<1 || c.cols.length>2) return '';
  // The visits only: what is left is the card's, said once. The leg's start number was a "left" too. A leg with no visit yet: no board.
  if(!c.cols.some(col=>Array.isArray(col.rows) && col.rows.length)) return '';
  const solo = c.cols.length===1;
  return '<div class="ch-cols" data-n="'+c.cols.length+'">'+c.cols.map(col=>{
    const last = col.rows.length-1;
    const rows = col.rows.map((r,i)=>'<div class="ch-row'+(i<last?' is-old':'')+(r[2]?' is-bust':'')
      +'"><span>'+(r[2]?'bust':Number(r[0]))+'</span></div>');
    return '<div class="ch-col"><div class="ch-head"><span class="truncate">'
      +(solo?'visits':esc(col.name))+'</span></div><div class="ch-rows">'
      +rows.join('')+'</div></div>';
  }).join('')+'</div>';
}

/** Team accent = colour of that side's first named player (A1 / B1).*/
function teamAccents(teams: string[][]): [string, string] {
  const firsts = teams.map(pair => pair[0])            // in one list, so the two never share a colour
  return [accentIn(firsts, 0), accentIn(firsts, 1)]
}

/** 2v2 X01 / match501 — two large team scorecards (oche clarity).*/
function paintTeamsX01(s, v): string {
  const teams = s.teams as string[][]
  const accents = teamAccents(teams)
  const dc = (s.display_current_team != null) ? s.display_current_team
    : (s.current_team != null ? s.current_team : null)
  const dname = s.display_current_player || s.current_player || null
  const vp = st.BATCH ? visitPoints((v && v.held) || []) : 0
  const chalkSeats: [number | null, number | null] = [
    (v && v.chalk && v.chalk.cols && v.chalk.cols[0]) ? 0 : null,
    (v && v.chalk && v.chalk.cols && v.chalk.cols[1]) ? 1 : null,
  ]
  return paintTeamsX01Html({
    teams,
    remaining: s.remaining || ((s.per_team || []).map((t: any) => t.score)),
    legs: s.legs,
    legsToWin: s.legs_to_win,
    displayTeam: s.is_over ? null : dc,
    displayPlayer: s.is_over ? null : dname,
    isOver: !!s.is_over,
    winnerTeam: s.winner_team,
    winner: s.winner,
    visitPts: vp,
    accents,
    inks: [inkFor(accents[0]), inkFor(accents[1])],
    chalkSeats,
    ranked: !!s.ranked,
    fresh: noDartYet(s),
  })
}

function paintTeamsCricket(s, markCell: (n: number, cl: boolean) => string): string {
  const teams = s.teams as string[][]
  const accents = teamAccents(teams)
  const revealed = Array.isArray(s.revealed) ? s.revealed : null
  const hideCols = s.targets_mode === 'hidden'
  const tgts = (s.targets || ['20', '19', '18', '17', '16', '15', 'BULL'])
    .map((t: string, j: number) => {
      if (hideCols && revealed && !revealed[j]) return '?'
      return t === 'BULL' ? '50' : t
    })
  // Prefer the DISPLAY thrower's side (batch: cur may already have rotated).
  let displayTeam: number | null = null
  if (!s.is_over) {
    if (s.display_current_team != null) displayTeam = s.display_current_team
    else {
      const di = (s.display_current !== undefined && s.display_current !== null)
        ? s.display_current : s.current
      const ps = Array.isArray(s.per_player) ? s.per_player[di] : null
      if (ps && ps.team != null) displayTeam = ps.team
      else if (s.current_team != null) displayTeam = s.current_team
    }
  }
  return paintTeamsCricketHtml({
    teams,
    targets: tgts,
    perTeam: s.per_team || [],
    variant: s.variant || 'score',
    displayTeam,
    displayPlayer: s.is_over ? null : (s.display_current_player || s.current_player || null),
    isOver: !!s.is_over,
    winnerTeam: s.winner_team,
    winner: s.winner,
    accents,
    inks: [inkFor(accents[0]), inkFor(accents[1])],
    hairlines: [hairline(accents[0]), hairline(accents[1])],
    markCell,
    fresh: noDartYet(s),
  })
}

/** The name on a card. A pair has both names there, always in the same order: the one who throws in
 *  full ink, the partner fainter and the first to be shortened.*/
function cardName(s, i: number, active: boolean): string {
  const pair: string[] | undefined = s.pairs?.[i]
  return pair ? pairHtml(pair, active ? s.current_player : null) : esc(s.players[i])
}

/** N-player games (MultiPlayer.state()): one colour card per player, podium when over.*/
function paintMultiplayer(s, v): string {
  if (Array.isArray(s.teams) && s.teams.length === 2) return paintTeamsX01(s, v)
  // this visit so far, on the thrower's card — the match card's badge 
  const vp = st.BATCH ? visitPoints((v && v.held) || []) : 0
  const dc=(s.display_current!==undefined && s.display_current!==null) ? s.display_current : s.current;
  // how many cards: the stylesheet lays them out (2 = the thrower's card is the wide one,
  // 3+ = a list in landscape, a row in portrait) — no inline grid, no utility sizes
  const many = Array.isArray(s.players) && s.players.length > 4;
  const rail=s.per_player.map((ps,i)=>{
    const sb=ps.scoreboard || (ps.value!=null?{value:ps.value}:null);
    const val=(sb&&sb.value!=null)?sb.value:(ps.score!=null?ps.score:'');
    const active=i===dc && !s.is_over;
    const soBadge = (ps.out==='straight')
      ? ' <span class="text-xs opacity-70" title="straight-out">SO</span>' : '';
    const ac=accentIn(s.color_names || s.players, i);
    // name, round and average each a row, as on the two-player and online cards
    const rank = (s.standings || []).find((r) => r.player === s.players[i])?.rank;
    // whoever has their place already waits with it instead of a round
    const placed = !!s.playing_for && !!ps.is_over && rank < s.playing_for.place;
    const rdTxt = s.is_over ? '' : placed ? placeLabel(rank) : playerRoundLabel(ps);
    const hasAvg = ps.three_dart_avg!=null && !!(ps.darts||ps.darts_thrown);
    // no average: the game's info line takes that row, as in the one-player box —
    // Checkout 121's "out 43 · 2 made", Finishing 50's ladder number
    // The number this player is on, on every card: Around the Clock moves each
    // player on their own hits, and the board highlights only the thrower's number. It leads the
    // round's row ("on 14 · Rd 6"), so no card grows a row: four cards in portrait stay clear of
    // the dart slots.
    const tgtTxt = rdTxt ? cardTarget(ps) : null;
    const waits = doubleInLine(ps.needs_double_in, !!s.is_over);
    const away = !s.is_over && isSittingOut(s, i);
    const meta = away ? ['sitting out'] : [
      rdTxt && (tgtTxt != null ? '<span class="sc-target">'+esc(tgtTxt)+'</span> · ' : '')+esc(rdTxt),
      waits || (hasAvg ? 'Ø'+esc(ps.three_dart_avg) : esc((sb && sb.info) || '')),
      waits ? '' : esc(first9Label(ps.first9)),
    ].filter(Boolean);
    // five cards and more share one row for all of it, so two rows of cards fit under the board
    const avg = (many ? [meta.join(' · ')].filter(Boolean) : meta)
      .map((row) => '<div class="mp-avg sc-meta">'+row+'</div>').join('');
    return '<div class="pcard sc-card'+(active?' is-turn':' is-waiting')+(away?' is-away':'')
      +'" style="'+cardPaint(ac, inkFor(ac))+'"'+tapAttrs(v, i, s.players[i]||'')+'>'
      +'<div class="pcard-name sc-name truncate">'+cardName(s, i, active)+soBadge+'</div>'
      +'<div class="pcard-score sc-score'+(scoreboardToneClass(sb) ? ' '+scoreboardToneClass(sb) : '')+'">'+esc(val)+'</div>'
      +((active && vp>0)?'<div class="sc-visit">'+visitText(vp)+'</div>':'')
      +((many && i===s.up_next)?'<div class="sc-next">next</div>':'')+avg+'</div>';
  }).join('');
  const foot = s.is_over
    ? '<div class="mb-line text-center text-accent-text">🏆 '
        +s.standings.map(r=>'#'+esc(r.rank)+' '+esc(r.player)+' ('+esc(rankFigure(r))+')').join(' · ')+'</div>'
    : '';     // the catch-up line and whose turn are the status cell's
  return '<div class="pcards" data-n="'+Number(s.players.length)+'"'+(many?' data-many="1"':'')+(s.pairs?' data-pairs="1"':'')+'>'+rail+'</div>'+foot;
}

/**
 * Two-player 501 match. DISPLAY player, not `current` (cur rotates on the 3rd dart while the
 * darts still stand). The thrower's card carries the visit total in brackets — the number
 * they announce. Once over, Ø is the LAST LEG's, so it says so.
*/
/** The whole match in brackets, a little dimmer.*/
function mSpan(m: unknown): string {
  const t = matchPart(m)
  return t ? '<span class="sc-match">'+esc(t)+'</span>' : ''
}

/** First 9: this leg from dart nine, the whole match in brackets once a leg has been won.*/
function f9Row(leg: unknown, match: unknown): string {
  const l = first9Label(leg), m = matchPart(match)
  if (!l && !m) return ''
  return '<div class="mp-avg sc-meta">'+esc(l || 'F9')+mSpan(match)+'</div>'
}

function paint501(s, v): string {
  if (Array.isArray(s.teams) && s.teams.length === 2) return paintTeamsX01(s, v)
  // Any number of players: one card each; two players render exactly as before.
  const P: string[] = s.players || [], R = s.remaining || [], L: number[] = s.legs || [];
  const n = P.length;
  const legSum = L.reduce((x: number, y: number) => x + (Number(y) || 0), 0);
  const dc = (s.display_current!==undefined && s.display_current!==null) ? s.display_current : s.current;
  const dname = s.display_current_player || s.current_player || '';
  const vp = st.BATCH ? visitPoints((v.held||[])) : 0;
  const avgs = s.three_dart_avg || [];
  const thrown = Array.isArray(s.darts) ? s.darts : [];
  // Who threw first in this leg: a dot before that name for the whole leg, the way a TV darts
  // scoreboard marks it (and tennis its server) — no word, "just who
  // started". The turn ring says who throws NOW; after the first visit that no longer tells you.
  const brk = (!s.is_over && Number.isInteger(v.leg_starter) && v.leg_starter>=0 && v.leg_starter<n) ? v.leg_starter : -1;
  // The round on both cards for the whole leg. Each card its OWN player's round when the board says it (`seat_rounds`);
  // the shared one otherwise.
  const cardMeta=(avg,nDart,i)=>{
    const rd = seatRound(s, i);
    const waits = doubleInLine((s.needs_double_in||[])[i], !!s.is_over);
    if (waits) avg = null;                       // it would only say 0; the match's own stays
    // name, round and average each a row, as on the online card
    return ((!s.is_over && rd!=null) ? '<div class="mp-avg sc-meta">Rd '+rd+'</div>' : '')
      + (waits ? '<div class="mp-avg sc-meta">'+waits+'</div>' : '')
      // Ø: this leg once it has a dart; the whole match in brackets from leg 2 — even before a dart
      + (((avg!=null && nDart) || matchPart((s.match_avg||[])[i]))
          ? '<div class="mp-avg sc-meta">Ø'+((avg!=null && nDart)?esc(avg):'')+mSpan((s.match_avg||[])[i])+(s.is_over?' · last leg':'')+'</div>' : '')
      + f9Row(waits ? null : (s.first9||[])[i], (s.match_first9||[])[i]);
  };
  // legs in brackets before the score once a leg is won, as on the online card
  const anyLeg=legSum>0;
  const card=(nm,rem,on,ac,avg,nDart,i)=>'<div class="pcard sc-card'+(on?' is-turn':' is-waiting')
    +'" style="'+cardPaint(ac, inkFor(ac))
    +'"'+tapAttrs(v, i, nm)+'><div class="pcard-name sc-name truncate">'
    +(i===brk?'<span class="pcard-first" title="threw first in this leg" aria-label="threw first in this leg"></span>':'')
    +esc(nm)+'</div>'+(anyLeg?'<div class="sc-legs">('+esc(L[i])+')</div>':'')
    +'<div class="pcard-score sc-score">'+esc(rem)+'</div>'
    // the visit so far, top right behind the number — the online card's badge 
    +((on && vp>0)?'<div class="sc-visit">'+visitText(vp)+'</div>':'')
    +cardMeta(avg, nDart, i)
    +'</div>';
  const rk = s.ranked
    ? '<span class="px-1.5 rounded-theme bg-ok-soft text-ok-text text-xs">RANKED</span> '
    : '<span class="px-1.5 rounded-theme bg-accent-soft text-accent-text text-xs">FRIENDLY</span> ';
  // the format once, before the first dart of the match; whose turn is the ring's and the status
  // cell's 
  const foot = s.is_over ? rk + '🏆 '+esc(s.winner)+' wins '+L.map((x)=>esc(x)).join('–')+'!'
    : noDartYet(s) ? rk + 'first to '+esc(s.legs_to_win) : '';
  // Who won the bull, until the match starts scoring — the bull-off panel is gone by then.
  const fresh = legSum===0 && !(s.darts||[]).reduce((x: number, y: number) => x + (Number(y) || 0), 0);
  // Online (hub bull_result): both darts next to the winner — the reveal of a bull-off that
  // was thrown at the same time on two boards.
  const br = v.bull_result
  const shown = (br && Array.isArray(s.players) && s.players.length === 2)
    ? ' — '+esc(s.players[0])+' '+esc(br.darts?.['0'] ?? br.darts?.[0] ?? '—')+' · '+esc(s.players[1])+' '+esc(br.darts?.['1'] ?? br.darts?.[1] ?? '—')
    : ''
  const start = (fresh && v.starter_reason)
    ? '<div class="mb-line mb-note text-center text-ink-faint">🎯 '
      +esc(v.starter_by||dname)+' won the bull'+shown+'</div>'
    : '';
  return '<div class="pcards" data-n="'+n+'">'+P.map((nm,i)=>card(nm,R[i],dc===i,accentIn(P,i),avgs[i],thrown[i],i)).join('')+'</div>'
    +(foot ? '<div class="mb-line mb-note text-center text-accent-text">'+foot+'</div>' : '')+start;
}

/**
 * The Clear / Darts-pulled button has three looks. They are swapped as CLASS SETS — never by
 * assigning className: that wiped every class the markup or another painter had put on the
 * button (its size class, .hidden), so no stylesheet could rely on one.
*/
const VISIT_LOOKS = {
  // Clear is the rare, destructive one: outlined, never a filled twin of Confirm
  clear:  ['bg-transparent', 'active:bg-danger-soft', 'border-2', 'border-danger', 'text-danger-text', 'font-semibold'],
  reset:  ['bg-surface-2', 'active:bg-surface-3', 'opacity-60'],
  // neutral with a coloured edge (one filled primary per screen); when it IS
  // the primary — nothing in #action-main — custom.css fills it with the accent
  pulled: ['bg-surface-2', 'active:bg-surface-3', 'text-ink-bright', 'border-2', 'border-info', 'font-bold'],
};
/** The primary slot (#save). Confirm / Save is the board's one filled brand button (accent); the
 *  two asks that take its place — the dispute's "Pulled — re-sync" and "↩ Revert pull", never both —
 *  are orange (warn). Every look carries its fill's own ink: white on the bright teal accent of
 *  dart-room was 1.9:1 on "Pulled — re-sync".*/
const SAVE_LOOKS = {
  confirm: ['bg-accent', 'active:bg-accent-active', 'text-accent-contrast'],
  resync:  ['bg-warn', 'active:bg-warn-active', 'text-warn-contrast'],
  revert:  ['bg-warn', 'active:bg-warn-active', 'text-warn-contrast'],
};
function setLook(el: HTMLElement, looks: Record<string, string[]>, name: string){
  if(el.dataset.look === name) return;
  for(const k in looks) if(k !== name) el.classList.remove(...looks[k]);
  el.classList.add(...looks[name]);
  el.dataset.look = name;
}

export function announce(events){
  let busted=false, gameover=false;
  armSuccessMoment(events);           // an auto-commit's stamped verdict; the next render fires it
  for(const e of events){
    if(e.type==='game_over'){
      gameover=true;
      let m='GAME OVER · '+ (e.payload.metric!==undefined?e.payload.metric:'');
      // "(Elo updated)" only where a rating moved: a friendly / unranked match has none.
      const ranked=!!(st.VIEW && st.VIEW.state && st.VIEW.state.ranked);
      if(e.payload.winner) m='🏆 '+e.payload.winner+' wins '+(e.payload.legs?wonLegs(e.payload.legs):'')+'!'+(ranked?' (Elo updated)':'');
      if(e.payload.shanghai) m='🎉 SHANGHAI! '+e.payload.score+' — instant win in '+e.payload.darts+' darts';
      if(e.payload.busted) m='💥 BUST · '+e.payload.score;
      st.GAMEOVER_MSG=m;                              // don't jump to results — let the user see/fix
      // Online the finishing visit is already committed on ocdarts.com and its slots are
      // empty — "check the last dart (tap to fix)" would point at nothing.
      const onlineOver=!!(st.VIEW && st.VIEW.online && st.VIEW.online.bound);
      $('msg').textContent='🏁 '+m+(onlineOver ? ' — See results' : ' — check the last dart (tap to fix), then See results');
      $('results').classList.remove('hidden');     // the last throw stays on the board (zoomed)
    } else if(e.type==='bust'){
      busted=true;
      const left=(e.payload.score!==undefined?e.payload.score:e.payload.remaining);
      $('msg').textContent='💥 Bust — stays '+left+'. Pull your darts.';
      setVisitTotal('💥 BUST');        // loud, in the big score slot
    }
    else if(e.type==='target_change'){ $('msg').textContent='→ next: '+(e.payload.target==='Bull'?'50':e.payload.target); }
    else if(e.type==='leg_complete' && !(st.VIEW && st.VIEW.online && st.VIEW.online.bound)){
      // Online, the leg toast comes from app/online_turn — it names who starts the next leg and
      // fires on BOTH boards (the waiting board never sees this event: its darts are replayed).
      // a leg was won (match not over yet) — announce it loudly; a legs-count bump alone was too quiet.
      const L=e.payload.legs||[], legNo=L.reduce((a,b)=>a+b,0);
      legToast('🎉 Leg '+legNo+' won by '+e.payload.winner+(L.length?'  ·  legs '+L.join('–'):''));
    }
  }
  return {busted, gameover};                        // callers must not overwrite a bust with "recorded"
}

// A brief, prominent banner for leg wins — independent of #msg, so it never fights the status line.
export function legToast(txt){
  let t: any = $('leg-toast');
  if(!t){ t=document.createElement('div'); t.id='leg-toast';
    t.className='fixed top-4 left-1/2 -translate-x-1/2 z-40 px-6 py-3 rounded-theme bg-tournament text-tournament-contrast text-lg font-bold shadow-xl text-center';
    document.body.appendChild(t); }
  t.textContent=txt; t.style.display='';
  clearTimeout(t._h); t._h=setTimeout(()=>{ t.style.display='none'; }, 5000);
}
