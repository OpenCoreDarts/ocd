/**
 * The start screen: the mode picker, the "board not empty?" start message, the
 * stale-tab version watch, and the boot sequence that fills all of it in.
 *
 * Moved VERBATIM out of main.ts. boot() is the old trailing IIFE with its `(async
 * =>{ ... })` wrapper traded for a named export; main.ts calls it in the same
 * place, last, after the poller is running.
 *
 * 0.9.25: mid-game New game asks before abandoning; after a service restart the
 * start screen offers Resume from stats.db when an active free-play run remains.
*/

import { $ } from '../lib/dom'
import { hideScreen, showScreen } from '../app/panes'
import { boardJson, req } from '../lib/api'
import type { GameView } from '../lib/types'
import { st } from '../lib/state'
import { setPerfEnabled } from '../lib/perf'
import { setCropPerf } from '../app/dart_crop_strip'
import { draw, zoomReset } from '../lib/board'
import { loadColors } from '../lib/colors'
import { validPlayer, refreshUserChip, setPlayerChangeHook } from './users'
import { hostedPlayer, hostedRoomHref, isHostedSession } from '../lib/online/hosted_player'
import { isOnlineBound } from '../lib/online/online'
import { newGameAction } from '../lib/online/online_session'
import { showSetup, startGame } from './setup'
import { type BoardView, type GameOwner, type Repeat, gameToRepeat, isOnlineRun, nextRematch, ownerFromView, satOut, shownGame, shuffleRematch, withoutPlayers } from '../lib/rematch'
import { MODE_DESC, winText } from '../lib/labels'
import { cardNames } from '../lib/pair_cards'
import { showHelp } from './help'
import { kickPoll } from '../app/poll'
import { clearDarts } from '../app/visit'
import { renderView } from '../app/render'
import { reloadIfStale, peekBoardVersion } from '../lib/stale_tab'
import { noteClock, paintClockLine } from '../lib/clock_line'
import { homeModel, type RecentResponse } from '../lib/home_model'
import { activeSession, endSession, homeSessionView, loadSession, nextBlock, saveSession, sessionOffered, startSession, touch } from '../lib/practice_session'
import { renderHome } from './home'
import { adminFetch } from '../lib/admin_fetch'
import { photoHint, photoHosted, photoRow, type PhotoView } from '../lib/photo_pref'
import { setCalibratedHook } from './calibrate'
import { forgetTournamentMatch, resumeTournamentMatch } from './tournaments'
import { getLaunchedFromView, getView, hideHomes, onViewShown, showHome, type OcdView } from '../app/views'
import { handleGamePlayers } from '../app/game_players'
import { joinOffered, openJoin } from './join'
import { loadPlayLast, refreshPlay, rematchFromPlay } from './play'
import type { LastGame } from '../lib/rematch'
import { throwersLine } from '../lib/tournament_formats'
import { abandonStep, Latest } from '../lib/board_prompts'

const DESC = MODE_DESC;

export function renderStartMsg(v, fallback){
  // /game/new's soft "board not empty?" warning takes priority over the normal
  // start hint — single call site so the two /game/new sites can't drift apart.
  if(v.warning){
    $('msg').textContent = v.warning;
    $('msg').classList.add('text-accent-text');
    return;
  }
  $('msg').classList.remove('text-accent-text');
  $('msg').textContent = fallback;
}
// --- abandon confirm (mid-game New game / Repeat) -------------------------------------------
type AbandonThen = () => void | Promise<void>
let _abandonThen: AbandonThen | null = null

function hideAbandon(){
  if(!$('abandon-pane')) return
  hideScreen('abandon-pane')
  _abandonThen=null
}

/** `won`: somebody has won already and the others are playing for the places behind; '' otherwise.*/
function showAbandon(detail: string, then: AbandonThen, tournament=false, won=''){
  const p=$('abandon-pane'); if(!p){ void then(); return }
  $('abandon-what')?.classList.toggle('hidden', tournament || !!won)
  $('abandon-what-tournament')?.classList.toggle('hidden', !tournament)
  $('abandon-what-won')?.classList.toggle('hidden', !won)
  const w=$('abandon-won'); if(w) w.textContent=won
  const y=$('abandon-yes'); if(y) y.textContent=won ? 'End game & continue' : 'Abandon & continue'
  $('abandon-see')?.classList.toggle('hidden', !won)
  const d=$('abandon-detail')
  if(d) d.textContent=detail||''
  $('abandon-join')?.classList.toggle('hidden', tournament || !joinOffered())
  _abandonThen=then
  showScreen('abandon-pane')
}

/** Somebody has won and the others stop playing for the places: the game ends with its result, which
 *  opens as after any other game.*/
async function endAndSeeResults(){
  hideAbandon()
  _abandonAsk.next()                               // no older ask may re-open the question
  const v = await req<GameView>('/game/settle', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'})
  if(!v){ const s = await req<GameView>('/status'); if(s) renderView(s); return }
  renderView(v)
  const { openSummary } = await import('./summary')     // it starts games through this file
  openSummary()
}

/** If a game is RUNNING on the board, ask before abandoning; otherwise run `then` immediately.

 * Decided from a fresh /status, never from the tab's cached st.MODE: a tab idle
 * for an hour asked to abandon a Gotcha the board had released 80 minutes
 * earlier, and asked again on the next tap. Three cases (lib/board_prompts abandonStep):
 * - running (a game, not over) → ask, exactly as before;
 * - finished → soft-release with reason=post_game (server clears memory, keeps
 * finished rows), no question;
 * - no game on the board → forget the stale mode and run `then`, no question.
 * Offline, the last view decides — a known running game is still asked about, never wiped blind.
 * Only the newest call may act: a slow /status that answers after a newer tap already started a
 * game must not lay the abandon screen over it (the flash, same evening).
*/
const _abandonAsk = new Latest()
export function confirmAbandonIfPlaying(then: AbandonThen, detail?: string): void {
  const mine = _abandonAsk.next()
  const startMark = st.START_UNTIL          // moves when a game start begins (setup.startGame)
  void (async()=>{
    let fresh: GameView | null = null
    let asked = false
    try{
      const out = await boardJson<GameView>('/status')
      if(out.ok && out.body){ fresh = out.body; asked = true }
    }catch(_e){ fresh = null }
    if(!_abandonAsk.current(mine)) return            // a newer tap owns the decision
    // a start that is in flight, or that began while this ask waited, owns the screen: this ask's
    // /status was read before it. (A New game tapped AFTER a start landed is a fresh ask and is
    // decided normally — it is not dropped just for being soon after.)
    const starting = st.STARTING || st.START_UNTIL !== startMark
    const step = abandonStep(asked ? fresh : null,
                             st.VIEW ?? (st.MODE ? { mode: st.MODE, state: {} } : null), starting)
    if(step==='drop') return
    if(fresh){
      if(fresh.rev!==undefined) st.REV = fresh.rev
      if(fresh.mode!=null) st.MODE = fresh.mode
      // Keep VIEW roughly in step so the abandon detail string stays sensible.
      if(fresh.state) st.VIEW = fresh
    }
    if(step==='run'){
      if(asked){ st.MODE=null; st.VIEW=null; clearDarts() }   // the board has no game: forget ours
      await then()
      return
    }
    if(step==='release'){
      await req('/game/abandon',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({reason:'post_game'})})
      st.MODE=null
      clearDarts()
      await then()
      return
    }
    const v = st.VIEW
    const who = (v && v.state)
      ? (cardNames(v.state).join(' vs ') || st.MODE)
      : st.MODE
    // a tournament match is paused by this, not lost: the board keeps it in its bracket
    const tour = !!(v && v.tournament)
    const now = (st.BATCH && v?.preview_state) || v?.state      // the winning dart may still be in the board
    const won = now?.playing_for ? winText(now) : ''
    showAbandon(detail || ('Current: ' + who), async()=>{
      _abandonAsk.next()                             // Yes was tapped: no older ask may re-open it
      await req('/game/abandon',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({reason:'new_game'})})
      st.MODE=null
      clearDarts()
      if(tour) forgetTournamentMatch()
      await then()
    }, tour, won)
  })()
}

/** Which start screen the game in this view belongs to. Null: no game in it, or none may start from
 *  this page — the caller keeps to the view it was started from.*/
export function gameOwner(v: BoardView | null | undefined): GameOwner | null {
  return ownerFromView(v, getLaunchedFromView(), canStartFromHere())
}

/** Back to a start screen. `left`: the view of the game being left, read before it was ended — its
 *  owner decides which screen (a reload or the Resume card forgets where it was started).*/
export function showStartPicker(msg?: string, left?: BoardView | null){
  // Route through views.showHome. Never paint #start directly.
  showHome(msg, gameOwner(left))
  const v = getView()
  if (v === 'play') {
    void refreshPlay()
    return
  }
  if (v === 'tournaments') return
  // Resume first, then the Trainer home: a game just finished is now this player's newest
  // (the home was one game behind for the whole page session).
  void refreshResumable().then(()=>refreshHome())
}

// --- the home (lib/home_model + panes/home) ---------------------------
let _calibrated=true;
let _recent: RecentResponse | null = null;
let _recentFor = '';       // the player _recent belongs to
let _homeSeq = 0;          // newest refreshHome wins; an older answer is dropped

function lastGameStored(): LastGame | null {
  try{
    const raw=localStorage.getItem('dt_last_game');
    const g=raw ? JSON.parse(raw) : null;
    return g && g.mode && Array.isArray(g.players) && g.players.length ? g : null;
  }catch(e){ return null; }
}

/** Repaint the home from what is already known (no request).*/
function paintHome(): void {
  const named=(($('name') as HTMLInputElement).value||'').trim();
  const player=validPlayer(named) ? named : '';
  const v=homeModel({
    games: st.GAMES_LIST || [], player, recent: _recentFor===player.toLowerCase() ? _recent : null,
    resumable: _resumable ? { label: _resumable.label || (_resumable.mode + ' · ' + (_resumable.players||[]).join(' vs ')) } : null,
    lastGame: lastGameStored(), calibrated: _calibrated, now: Date.now(),
  });
  // While this player's games are still on their way, the quick slot stays invisible: the
  // first-run card would flash for a returning player. A resumable game shows at once.
  const loading=!!player && _recentFor!==player.toLowerCase() && !_resumable;
  const quick=$('home-quick'); if(quick) quick.style.visibility = loading ? 'hidden' : '';
  renderHome(v, {
    play: (m, cfg)=>showSetup(m, cfg),
    again: (g)=>confirmAbandonIfPlaying(()=>startAgain({ game: g, launch: 'trainer' })),
    help: (m)=>showHelp(m),
    // The practice tile's key only where New game opens the picker.
    practise: newGameAction(isOnlineBound(), isHostedSession())==='start-picker'
      ? (m, cfg)=>{ void showSetup(m, cfg, { player, keepStored: true }); } : undefined,
    session: homeSession(player, v.practice ? v.practice.plan : null),
  }, DESC);
}

/** The 3-block session on the practice tile: offered where a game may start,
 * for the player on the chip. Each block opens its setup as the practice key does.*/
function homeSession(player: string, plan: import('../lib/practice_session').SessionBlock[] | null){
  if(!player || !sessionOffered(isOnlineBound(), isHostedSession())) return undefined;
  const now=Date.now();
  const s=activeSession(loadSession(), player, now);
  const open=(b: { mode: string; config: Record<string, unknown> } | null)=>{
    if(b) void showSetup(b.mode, b.config, { player, keepStored: true });
  };
  return {
    view: homeSessionView(plan, s),
    start: ()=>{ if(!plan) return; const n=startSession(player, plan, Date.now()); saveSession(n); open(nextBlock(n)); },
    resume: ()=>{ if(!s) return; const t=touch(s, Date.now()); saveSession(t); open(nextBlock(t)); },
    end: ()=>{ endSession(); paintHome(); },
  };
}

/** Ask the board for this player's recent games, then repaint. A failure keeps the home
 *  usable: the groups still render, there is just no "last time".*/
/** A new game may start from this page: it is not an online match and not the hosted page.*/
export function canStartFromHere(): boolean {
  return newGameAction(isOnlineBound(), isHostedSession())==='start-picker';
}

/** The stored game that is the one in this view, to start it again from here. Null: this tablet did
 *  not start it (the API or another tablet did), it was an online or a tournament match, or no game
 *  may start from this page.*/
export function repeatOf(v: BoardView | null | undefined): Repeat | null {
  if(!canStartFromHere() || isOnlineRun(v?.run_id)) return null;
  return gameToRepeat({ trainer: lastGameStored(), play: loadPlayLast() }, shownGame(v), gameOwner(v));
}

/** Start that game again: mode, players and setup. With several unranked players the next player
 *  starts it, or all of them are shuffled (lib/rematch).*/
export async function startAgain(r: Repeat, shuffle = false): Promise<void> {
  if(r.launch==='play') await rematchFromPlay(shuffle ? shuffleRematch(r.game) : nextRematch(r.game));
  else await startGame(r.game.mode, r.game.players, r.game.cfg);
}

export async function refreshHome(): Promise<void> {
  // The hosted page never shows the home, and /home/recent is not relayed there.
  if(isHostedSession()) return;
  const player=(($('name') as HTMLInputElement).value||'').trim();
  const seq=++_homeSeq;
  if(player.toLowerCase()!==_recentFor){ _recent=null; _recentFor=''; }   // never show the previous player's games
  if(!validPlayer(player)){ paintHome(); void paintFirstPhotos(); return; } // nobody picked: nothing to ask
  paintHome();
  void paintFirstPhotos();
  let got: RecentResponse | null = null;
  try{
    const out=await boardJson<RecentResponse>('/home/recent?player='+encodeURIComponent(player));
    got=out.ok && out.body ? out.body : null;
  }catch(e){ got=null; }
  // Two quick player picks, or a pick and a game start, can answer out of order.
  const now=(($('name') as HTMLInputElement).value||'').trim();
  if(seq!==_homeSeq || now.toLowerCase()!==player.toLowerCase()) return;
  _recent=got; _recentFor=player.toLowerCase();
  paintHome();
}

async function paintFirstPhotos(): Promise<void> {
  const row = $('home-photos-row');
  const hint = $('home-photos-hint');
  const none = $('home-photos-none');
  const note = $('home-photos-note');
  const msg = $('home-photos-msg');
  const box = $('home-photos') as HTMLInputElement | null;
  if (!row || !box) return;
  const hosted = photoHosted();
  if (!hosted.ask) {
    row.classList.add('hidden');
    if (hint) hint.classList.add('hidden');
    if (none) none.classList.add('hidden');
    if (note) note.classList.add('hidden');
    return;
  }
  const v = await req<PhotoView>('/settings/photos');
  if (!v) { row.classList.add('hidden'); return; }
  const shown = photoRow(v);
  row.classList.toggle('hidden', !shown.show);
  if (hint) {
    hint.classList.toggle('hidden', !shown.show);
    hint.textContent = photoHint(v.send_dart_photos !== false, v.global_without_photos);
  }
  if (note) {
    note.textContent = shown.show ? shown.line : '';
    note.classList.toggle('hidden', !shown.show || !shown.line);
  }
  if (none) none.classList.toggle('hidden', v.stats_server !== false);
  box.checked = v.send_dart_photos !== false;
  box.disabled = !!v.fixed;
  box.onchange = async () => {
    const was = !box.checked;
    if (hint) hint.textContent = photoHint(box.checked, v.global_without_photos);
    if (msg) msg.textContent = '';
    try {
      const r = await adminFetch('/settings/photos', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ send_dart_photos: box.checked }),
      });
      if (!r.ok) {
        box.checked = was;
        if (hint) hint.textContent = photoHint(box.checked, v.global_without_photos);
        if (msg) msg.textContent = 'Could not save the photo choice.';
        return;
      }
    } catch {
      box.checked = was;
      if (hint) hint.textContent = photoHint(box.checked, v.global_without_photos);
      if (msg) msg.textContent = 'Could not save the photo choice.';
      return;
    }
    void paintFirstPhotos();
  };
}

// --- post-restart resume card --------------------------------------------------------------
// ONE card (#resume-card) for both homes: it lives in Trainer's quick row and
// moves into Play's slot while Play is shown — same handlers, same label, same Discard.
let _resumable: any = null

function placeResumeCard(view: OcdView = getView()): void {
  const card=$('resume-card')
  const home=view==='play' ? $('play-resume-slot') : $('home-quick')
  if(!card || !home || card.parentElement===home) return
  home.insertBefore(card, home.firstChild)
}

/** The line under the card's home: Play has its own, Trainer the start screen's.*/
function resumeMsg(text: string): void {
  const m=$(getView()==='play' ? 'play-msg' : 'msg-start')
  if(m) m.textContent=text
}

function hideResumeCard(){
  const c=$('resume-card'); if(c) c.classList.add('hidden')
  _resumable=null
  paintHome()
}

export async function refreshResumable(): Promise<void> {
  const card=$('resume-card')
  if(!card) return
  placeResumeCard()
  try{
    const out=await boardJson('/game/resumable')
    const d=out.ok ? out.body : null
    // A tournament's match resumes through its tournament, never as a free game: its result
    // belongs in the bracket. The board never offers it as `resumable`.
    const tour=d && d.tournament && typeof d.tournament==='object' ? d.tournament : null
    const t=d && !d.resumable && tour
    const r=d && (d.resumable || (t ? {
      tournament: t,
      label: 'Tournament ' + (t.name || '') + ' · ' + throwersLine(t.players),
    } : null))
    if(!r){ hideResumeCard(); return }
    _resumable=r
    const lab=$('resume-label')
    if(lab) lab.textContent=(r.label || (r.mode + ' · ' + (r.players||[]).join(' vs ')))
      // a free game and a paused tournament match: the card is the free game, say the other too
      + (!r.tournament && tour ? ' — tournament ' + (tour.name||'') + ' is paused too (Tournaments → Resume match)' : '')
    // a tournament match is voided from its tournament (⋯), not discarded from here
    const disc=$('resume-discard')
    if(disc) disc.classList.toggle('hidden', !!r.tournament)
    card.classList.remove('hidden')
    paintHome()
  }catch(_e){ hideResumeCard() }
}

async function doResume(){
  if(!_resumable) return
  if(_resumable.tournament){
    const tid=_resumable.tournament.tournament_id
    hideResumeCard()
    await resumeTournamentMatch(tid)
    return
  }
  resumeMsg('resuming…')
  const v=await req('/game/resume',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({run_id:_resumable.run_id})})
  if(!v || !v.state){
    resumeMsg('could not resume — pick a new game')
    hideResumeCard()
    return
  }
  st.MODE=v.mode
  hideResumeCard()
  resumeMsg('')
  $('start').style.display='none'
  hideHomes()   // resumed from Play: #play-root must not cover the board
  $('results').classList.add('hidden')
  clearDarts(); $('seg-hl').style.display='none'
  renderView(v); zoomReset()
  kickPoll()
  $('msg').textContent='\u25b6 game resumed — from last confirmed visit'
}

async function doDiscardResume(){
  if(!_resumable){ hideResumeCard(); return }
  await req('/game/abandon',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({run_id:_resumable.run_id, reason:'discard_resume'})})
  hideResumeCard()
  resumeMsg('previous game discarded')
}

/** The trailing boot IIFE, verbatim; main.ts calls it last, exactly where it sat.*/
export async function boot(){
  st.G=await req('/board-geometry'); if(st.G) draw();
  // Server-first user chip: /status.player wins over localStorage.
  // Local name is bootStatus (not st) — st is the app state bag from lib/state.ts.
  let bootStatus=null;
  try{
    const out=await boardJson<GameView>('/status');
    bootStatus=out.ok ? out.body : null;
    const hosted=hostedPlayer();
    if(validPlayer(hosted)){ ($('name') as HTMLInputElement).value=hosted; localStorage.setItem('dt_name',hosted); }
    else if(bootStatus && bootStatus.player && validPlayer(bootStatus.player)){ ($('name') as HTMLInputElement).value=bootStatus.player; localStorage.setItem('dt_name',bootStatus.player); }
    else { const name=localStorage.getItem('dt_name'); if(validPlayer(name))($('name') as HTMLInputElement).value=name; }
  }catch(e){
    const hosted=hostedPlayer();
    if(validPlayer(hosted)){ ($('name') as HTMLInputElement).value=hosted; localStorage.setItem('dt_name',hosted); }
    else { const name=localStorage.getItem('dt_name'); if(validPlayer(name))($('name') as HTMLInputElement).value=name; }
  }
  refreshUserChip();
  // Not awaited: the cards show slot defaults meanwhile. A running game is drawn again with the picked colours.
  void loadColors().then(()=>{ if(st.VIEW) renderView(st.VIEW); });
  const g=await req<{ modes?: string[] }>('/games');
  const modes=(g && Array.isArray(g.modes) && g.modes.length) ? g.modes : ['count_up'];
  st.GAMES_LIST=modes;
  // A board started to be played by tapping needs no calibration.
  _calibrated=!!(bootStatus && ((bootStatus.calibration && bootStatus.calibration.id) || bootStatus.auto===false));
  setCalibratedHook(()=>{ _calibrated=true; if($('start').style.display!=='none') paintHome(); });
  // Only while the home is on screen: startGame refreshes the chip too, and a /home/recent at
  // the moment a game starts is wasted work on the Pi — showStartPicker refreshes on the way back.
  setPlayerChangeHook(()=>{ if($('start').style.display!=='none') void refreshHome() });
  // RESUME: reuse the status fetch above (server keeps the game across reloads)
  if(bootStatus) reloadIfStale(bootStatus.version);               // set the version baseline at load
  if(bootStatus) noteClock(bootStatus.clock_synced)
  // Client perf telemetry follows the SERVER's DT_PERF switch — one place to turn it on, and the
  // observer stays completely dormant otherwise (see lib/perf.ts). Read from the boot status that
  // was already fetched above rather than costing another request.
  if(bootStatus) setPerfEnabled(!!bootStatus.perf);
  if(bootStatus) setCropPerf(!!bootStatus.perf);
  if(bootStatus && bootStatus.state){
    st.MODE=bootStatus.mode; $('start').style.display='none';
    // ocd-view may still be 'play' from a prior session — hide Play/Tournaments so
    // a fixed inset-0 #play-root cannot cover the resumed live board.
    hideHomes();
    renderView(bootStatus); zoomReset();
    // renderView already names the mode on OVER. A generic "game over" here
    // clobbered that: the OVER screen still said only 🏁 game over.
    // Hosted /board just started this match — "resumed" is LAN restart copy.
    // Bound online: the turn line already says where the match stands, and this line would
    // overwrite the waiting player's status (or the thrower's bust line) on every reload.
    if(!bootStatus.is_over && !isHostedSession() && !(bootStatus.online && bootStatus.online.bound))
      $('msg').textContent = '\u25b6 game resumed';
  } else if (isHostedSession()) {
    // Pi has not installed the hub match yet. Keep the wait overlay; do not
    // paint the LAN picker / resume card under it.
    $('start').style.display='none'
  } else {
    // No live process game — offer stats.db resume after a service restart. Resume is known
    // BEFORE the home paints, so Play again never shows in its place for a round trip (a tap
    // there would abandon the resumable run.
    await refreshResumable()
    await refreshHome()
    paintClockLine()
  }
}

export function init(): void {
setInterval(()=>{ void peekBoardVersion(); }, 3000);

$('newgame').onclick=()=>{
  const act = newGameAction(isOnlineBound(), isHostedSession())
  if(act==='end-match'){ $('online-end')?.click(); return }
  if(act==='room'){ location.href = hostedRoomHref(); return }
  const left=st.VIEW                       // before the ask: ending the game forgets it
  confirmAbandonIfPlaying(()=>{ showStartPicker('', left); })
};
// 🔁 repeat: the game on the board once more, one tap, no picker — with several unranked players the
// starting order moves up by one. This tablet did not start it: the picker, like New game. A
// tournament match: back to its tournament, like New game. After a finished game it starts without
// the players who left, as long as two are still there.
$('repeatgame').onclick=()=>{
  const left=st.VIEW, again=repeatOf(left);          // before the ask: ending the game forgets it
  const game=again && (withoutPlayers(again.game, satOut(left)) || again.game);
  confirmAbandonIfPlaying(()=>again && game ? startAgain({ ...again, game })
    : showStartPicker(gameOwner(left)==='tournaments' ? '' : 'no previous game — pick one', left));
};

const ay=$('abandon-yes'), an=$('abandon-no')
if(ay) ay.onclick=async()=>{
  const fn=_abandonThen; hideAbandon(); if(fn) await fn()
}
if(an) an.onclick=()=>hideAbandon()
$('abandon-join-go').onclick=()=>{ hideAbandon(); void openJoin() }
const as=$('abandon-see'); if(as) as.onclick=()=>{ void endAndSeeResults() }
handleGamePlayers({ seeResults: ()=>{ void endAndSeeResults() } })

// Play shows the same card: place it with the view and ask the board again (Trainer asks in
// showStartPicker). The hosted page has no home and never asks.
onViewShown((v)=>{
  placeResumeCard(v)
  if(v==='play' && !isHostedSession() && !st.MODE) void refreshResumable()
})

const rg=$('resume-go'), rd=$('resume-discard')
if(rg) rg.onclick=()=>{ void doResume() }
if(rd) rd.onclick=()=>{ void doDiscardResume() }
}
