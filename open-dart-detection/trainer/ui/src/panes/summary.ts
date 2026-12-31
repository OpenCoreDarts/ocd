/**
 * Post-game recap / summary modal: spinner -> /stats/run -> hero + board + model
 * cards, with a fallback that never leaves the spinner up.
 *
 * Moved VERBATIM out of main.ts, RECAP_RING_COL with it (its only reader).
 *
 * NOTE: summaryStats(mode, st) takes a parameter named `st` that SHADOWS the
 * imported app-state bag inside that one function. That is how it has always
 * been; it is left exactly as it was rather than renamed, because a rename is
 * how a verbatim move stops being verbatim.
*/

import { BACKUP_LABEL, needsBackup } from '../lib/board_id'
import { matchGridHtml } from '../lib/match_grid'
import { ratingLine, ratingSettled } from '../lib/rating_line'
import { $, esc } from '../lib/dom'
import { hideScreen, showScreen } from '../app/panes'
import { boardJson, req, usable } from '../lib/api'
import { st } from '../lib/state'
import { SECTOR_ORDER } from '../lib/score'
import { heroUnderHtml, matchFinishHtml, matchLegTableShown } from '../lib/finish_read'
import { gamesLabel, ordinal, playedLabel, rankFigure, recapHeading } from '../lib/labels'
import { shareFallback, shareFileName } from '../lib/share_name'
import { captureScreen } from './feedback'
import { hostedPlayer, hostedRoomHref, isHostedSession } from '../lib/online/hosted_player'
import { onlineScoresheetHref, onlineStandingsHref } from '../lib/turn_view'
import { NS, ang, P } from '../lib/board'
import { RING_COL } from './palette'
import { showLeaderboard } from './leaderboard'
import { showSetup } from './setup'
import { sessionLine } from '../lib/session_line'
import { drillOffer, offerDrill } from '../lib/drill_offer'
import { pressureView } from '../lib/pressure_line'
import { activeSession, endSession, loadSession, recapSessionView, recordCompletion, saveSession, sessionOffered, touch } from '../lib/practice_session'
import { resultTargets } from '../lib/result_targets'
import { boardCardCells } from '../lib/board_card'
import { applyDiagnosis, carryDiagnosis, diagnosisPending, diagnosisUrl, diagnosisView, recapUrl } from '../lib/recap_diagnosis'
import { showStatsAt } from './stats'
import { isOnlineBound } from '../lib/online/online'
import { themeColor } from '../lib/theme'
import { accentIn, inkFor } from '../lib/colors'
import { getLaunchedFromView } from '../app/views'
import { type LastGame, type Repeat, canShuffle, isOnlineRun, isThatGame, peopleOf, satOut, satOutSay, shownGame, sidesIn, soleWinner, winnersStep, withoutPlayers } from '../lib/rematch'
import { hadHandicap, loadPlayLast, rememberStep, returnToPlayHome } from './play'
import { canStartFromHere, confirmAbandonIfPlaying, gameOwner, repeatOf, showStartPicker, startAgain } from './start'
import { setIconLabel } from '../lib/icons'
import { openPlayerIdFor } from './users'
import { askOpen } from './sharing'
import { type Open, type Sending, answeredLine, globalAnsweredLine, globalWaitingLine, waitingLine } from '../lib/sharing'
import { saveIdNudgeNames, seatNotSaved } from '../lib/play_lineup'
import { NUDGE_HEAD, NUDGE_LATER, NUDGE_SAVE, type NudgeSeat, strongNudge } from '../lib/id_nudge'
import type { IdStatus } from '../lib/player_status'
import { isPairGame, pairCards } from '../lib/pair_cards'
import { teamWinLabel } from '../lib/play_teams'

// RING_COL from panes/palette (import at top)
// Recap palette: identical EXCEPT double — red is reserved for "missed double" there.
// Getters (not a spread): a spread would evaluate RING_COL's getters at module
// load, before stylesheets are guaranteed applied — lazily mirrors palette.ts.
const RECAP_RING_COL: Record<string,string> = {
  get triple(){ return RING_COL.triple },  get double(){ return themeColor('board-dart') },
  get single(){ return RING_COL.single },  get bull(){ return RING_COL.bull },
  get '25'(){ return RING_COL['25'] },     get miss(){ return RING_COL.miss },
};

// --- post-game recap: spinner → /stats/run → hero/board/model; fallback on error ---
function summaryStats(mode, st){
  st=st||{}; const n=x=>(x==null?'':x);
  switch(mode){
    case 'x01': return n(st.darts)+' darts · '+n(st.three_dart_avg)+' 3-dart avg';
    case 'party501': return n(st.darts)+' darts · '+n(st.three_dart_avg)+' 3-dart avg';
    case 'count_up': return n(st.score)+' pts'+(st.rounds?' · '+(st.score/st.rounds).toFixed(1)+'/visit':'');
    case 'bermuda': return n(st.score)+(st.halved?' · halved '+st.halved+'×':'');
    case 'treble20': return n(st.score)+'/'+n(st.darts)+' trebles'+(st.hit_pct!=null?' ('+st.hit_pct+'%)':'');
    case 'treble20_until': return n(st.darts)+' darts for '+n(st.goal)+' trebles'+(st.hit_pct!=null?' ('+st.hit_pct+'%)':'');
    case 'around_the_clock': return n(st.darts_thrown)+' darts'+(st.variant==='doubles'?' · doubles':'');
    case 'around_the_world': return n(st.score)+' pts';
    case 'bobs_27': return n(st.score)+' · '+(st.busted?('BUST at '+(st.target==='Bull'?'Bull':'D'+st.target)):'survived');
    case 'shanghai': return n(st.score)+' pts'+(st.shanghai?' · SHANGHAI!':'');
    case 'hs3': return 'best visit '+n(st.score);
    case 'jdc': return n(st.score)+(st.tier?' · '+st.tier:'');
    case 'group_builder': return (st.score==='—'?'—':n(st.score)+' mm')+' spread';
    case 'checkout': return n(st.checkouts)+' checkouts'+(st.highest?' · best '+st.highest:'');
    case 'finishing50': return 'ended on '+n(st.score)+' · '+n(st.checkouts)+' checkouts'+(st.reason==='bogey'?' · bogey number':st.reason==='over_170'?' · over 170!':'');
    case 'checkout_routes': return n(st.score)+' pts'+(st.doubles_hit!=null?' · '+st.doubles_hit+' doubles':'')+(st.custom?' · custom routes':'')+(st.rounds&&st.rounds!==3?' · '+st.rounds+' round'+(st.rounds===1?'':'s'):'');
    case 'golf': {
      const strokes = st.score!=null ? st.score : st.total;
      return n(strokes)+' strokes'+(st.holes!=null?' · '+st.holes+' holes':'');
    }
    case 'beat_score': return (st.alive===false?'out':n(st.lives)+(st.lives===1?' life':' lives')+' left')
      +(st.best_visit?' · best visit '+st.best_visit:'');
    case 'scram': {
      const sc=Array.isArray(st.scores)?st.scores:null, si=st.side===1?1:0;
      return (sc?sc[si]+' – '+sc[1-si]:n(st.score)+' pts')+(st.target_label?' · '+st.target_label:'');
    }
    case 'pin_sniper': {
      const pts = st.score!=null ? st.score : st.points;
      const avg = st.avg_dist_mm;
      return n(pts)+' pts'+(avg!=null?' · avg '+avg+' mm':'');
    }
    default: return '';
  }
}
let RECAP=null, RECAP_PLAYER=null, RECAP_BOARD_READY=false;
let ELO_POLL=0;                 // generation token for the bounded Elo re-fetch
let ELO_STUCK=false;            // that window closed with no rating — say so, don't lie
let RECAP_LEG=null;        // null = whole match; else the leg number the board is filtered to

function showSummaryFallback(reason){
  // Never leave the spinner up (dispute-UI T5 class of bug).
  $('summary-spinner').classList.add('hidden');
  $('summary-recap').classList.add('hidden');
  const fb=$('summary-fallback'); fb.classList.remove('hidden');
  const v=st.LAST_VIEW; if(!v||!v.state){ fb.innerHTML='<p class="text-ink-muted">stats unavailable</p>'; return; }
  const s=pairCards(v.state), mode=s.game;
  let html='';
  if(Array.isArray(s.teams) && s.teams.length===2){
    const win=teamWinLabel(s.teams, s.winner_team, s.winner);
    html='<div class="rounded-theme px-3 py-3 bg-surface-2 text-left">'
      +'<div class="text-base font-bold">🏆 '+esc(win)+' wins</div>'
      +'<div class="text-sm text-ink-muted mt-1">'
      +esc((s.teams[0]||[]).join(' + '))+' vs '+esc((s.teams[1]||[]).join(' + '))
      +(Array.isArray(s.legs)?' · legs '+(s.legs||[]).join('–'):'')
      +'</div></div>'
      +(s.players||[]).map((p: string)=>'<div class="flex justify-between rounded-theme px-3 py-2 bg-surface-2 mt-1"><span>'+esc(p)+'</span></div>').join('');
  } else if(s.game==='match501'){
    const lg=s.legs||[0,0];
    html=(s.players||[]).map((p,i)=>'<div class="flex justify-between rounded-theme px-3 py-2 bg-surface-2"><span>'+esc(p)+'</span><span class="font-bold">'+esc(lg[i])+' legs</span></div>').join('');
  } else if(s.multiplayer){
    const pod=s.standings||[];
    html=pod.map(r=>{
      const ps=(s.per_player||[])[(s.players||[]).indexOf(r.player)]||{};
      return '<div class="rounded-theme px-3 py-2 bg-surface-2 text-left"><div class="flex justify-between"><span class="font-bold">#'+esc(r.rank)+' '+esc(r.player)+'</span><span class="font-bold">'+esc(rankFigure(r))+'</span></div><div class="text-xs text-ink-muted">'+esc(summaryStats(mode,ps))+'</div></div>';
    }).join('');
  } else {
    html='<div class="rounded-theme px-3 py-3 bg-surface-2"><div class="sum-fig">'+figHtml((s.score!=null)?s.score:'')+'</div><div class="text-sm text-ink-muted">'+esc(summaryStats(mode,s))+'</div></div>';
  }
  // Online match: this board has no per-dart recap for it (see onlineScoresheetHref) — "stats
  // unavailable" read as broken. Send the player to the full scoresheet instead.
  const sheet=onlineScoresheetHref(v.run_id || s.run_id, isHostedSession());
  if(sheet){
    html+='<a href="'+esc(sheet)+'" target="'+(isHostedSession()?'_self':'_blank')+'" rel="noopener" '
      +'class="block mt-3 rounded-theme px-3 py-3 bg-surface-3 border-2 border-accent font-bold no-underline">'
      +'Full scoresheet on ocdarts.com →</a>';
  } else if(reason) html+='<p class="text-xs text-ink-faint mt-2">'+esc(reason)+'</p>';
  fb.innerHTML=html;
}
function setSummaryTitle(s){
  const h=recapHeading(st.MODE, s);
  $('summary-title').textContent=h.title;
  const modeEl=$('summary-mode');
  if(modeEl) modeEl.textContent=h.sub;
  // A new result starts without the last one's session line: the recap paints its own,
  // and a spinner or the fallback must not show the previous game's.
  const ses=$('summary-session');
  if(ses){ ses.textContent=''; ses.classList.add('hidden'); }
}
function pickDefaultPlayer(body, s){
  const keys=(body.players||[]).map(p=>p.name);
  if(!keys.length) return null;
  // Online, each board's results open on ITS OWN player — Bob's screen defaulted to Ann's
  // card and "your usual". The board's player is its seat name; hosted, the signed-in
  // ocdarts.com name says the same.
  const v=st.LAST_VIEW;
  const online=isOnlineRun((v && v.run_id) || (s && s.run_id));
  if(online){
    const me=String((isHostedSession() && hostedPlayer()) || (v && v.player) || '').trim().toLowerCase();
    if(me && keys.indexOf(me)>=0) return me;
  }
  const won=winnersPeople(s).map(n=>n.toLowerCase());
  return keys.find(k=>won.includes(k)) ?? keys[0];
}
/** Who won, by person: a pair is both of them, whoever threw the last dart first.*/
function winnersPeople(s): string[] {
  if(!s) return [];
  const side=Array.isArray(s.teams) && s.winner_team!=null ? s.teams[s.winner_team] : null;
  const people=side ? [...side] : String(s.winner||'').split(' + ');
  return people.map(n=>String(n).trim()).filter(Boolean);
}
/** Each person's place, in a game of three or more on this board. A pair shares one.*/
function placesOf(s): Record<string,number> {
  const out: Record<string,number>={};
  if(!s || !s.multiplayer || !Array.isArray(s.standings) || s.standings.length<3) return out;
  const pairs: string[][]|null=isPairGame(s) ? s.teams : null;
  for(const r of s.standings){
    const people=pairs?.find(p=>p.join(' + ')===r.player) || [r.player];
    for(const n of people) out[String(n).trim().toLowerCase()]=Number(r.rank);
  }
  return out;
}
function ensureRecapBoard(){
  const host=$('recap-board-host');
  if(RECAP_BOARD_READY && host.querySelector('svg')) return host.querySelector('svg');
  host.innerHTML='';
  const s=document.createElementNS(NS,'svg');
  s.setAttribute('viewBox','-200 -200 400 400');
  s.setAttribute('class','w-full h-full');
  s.style.display='block';
  // Real board radii (same geometry as live play when G is loaded; else standard defaults).
  const g=st.G||{double_outer_mm:170,double_inner_mm:162,triple_outer_mm:107,triple_inner_mm:99,
              outer_bull_mm:15.9,inner_bull_mm:6.35};
  const rings=document.createElementNS(NS,'g');
  const bg=document.createElementNS(NS,'circle');
  bg.setAttribute('r',g.double_outer_mm as any); bg.setAttribute('fill',themeColor('board-bg')); bg.setAttribute('stroke',themeColor('board-wire'));
  rings.appendChild(bg);
  for(const r of [g.double_inner_mm,g.triple_outer_mm,g.triple_inner_mm,g.outer_bull_mm,g.inner_bull_mm]){
    const c=document.createElementNS(NS,'circle');
    c.setAttribute('r',r as any); c.setAttribute('fill','none'); c.setAttribute('stroke',themeColor('board-wire'));
    c.setAttribute('stroke-width','0.8'); rings.appendChild(c);
  }
  for(let i=0;i<20;i++){
    const a=ang(i)-9*Math.PI/180;                      // the wire between sector i and i+1
    const [x,y]=P(g.double_outer_mm,a), [bx,by]=P(g.outer_bull_mm,a);
    const l=document.createElementNS(NS,'line');
    l.setAttribute('x1',bx as any); l.setAttribute('y1',by as any); l.setAttribute('x2',x as any); l.setAttribute('y2',y as any);
    l.setAttribute('stroke',themeColor('board-wire-faint')); l.setAttribute('stroke-width','0.5'); rings.appendChild(l);
  }
  for(let i=0;i<20;i++){
    const ac=ang(i);
    const [nx,ny]=P(188,ac);
    const t=document.createElementNS(NS,'text');
    t.setAttribute('x',nx as any); t.setAttribute('y',ny as any); t.setAttribute('fill',themeColor('board-num'));
    t.setAttribute('class','board-num'); t.setAttribute('font-size','13'); t.setAttribute('text-anchor','middle'); t.textContent=SECTOR_ORDER[i] as any;
    rings.appendChild(t);
  }
  s.appendChild(rings);
  const dots=document.createElementNS(NS,'g'); dots.setAttribute('id','recap-dots'); s.appendChild(dots);
  host.appendChild(s);
  RECAP_BOARD_READY=true;
  return s;
}
function paintRecapDots(coords){
  // Tabs MUST only repaint this layer — never re-clone the board SVG (jank hunt).
  const svgEl=ensureRecapBoard();
  const g=svgEl.querySelector('#recap-dots');
  while(g.firstChild) g.removeChild(g.firstChild);
  for(const p of (coords||[])){
    const c=document.createElementNS(NS,'circle');
    c.setAttribute('cx', p.x as any);
    c.setAttribute('cy', -p.y as any);
    c.setAttribute('r', (p.missed_double ? 4.5 : 2.8) as any);
    // NOT the my-stats RING_COL: there double is the same red as the missed-double
    // marker (board-dart-hot), which made a WINNING checkout render as a small red
    // dot. In the recap red means exactly one thing: a missed double.
    c.setAttribute('fill', p.missed_double ? themeColor('board-dart-hot') : (RECAP_RING_COL[p.ring]||themeColor('ring-single')));
    c.setAttribute('opacity','0.85');
    if(p.missed_double){ c.setAttribute('stroke',themeColor('board-missed-stroke')); c.setAttribute('stroke-width','1'); }
    g.appendChild(c);
  }
  const leg=$('recap-board-legend');
  if(leg) leg.innerHTML='<span style="color:'+themeColor('ring-triple')+'">●</span> triple · <span style="color:'+themeColor('board-dart')+'">●</span> double · <span style="color:'+themeColor('ring-single')+'">●</span> single · <span style="color:'+themeColor('ring-bull')+'">●</span> bull · <span style="color:'+themeColor('ring-miss')+'">●</span> miss · <span class="text-danger-text">●</span> missed double';
}
/** A measured number as a figure ('s one exception: digits only, set as large as its
 *  box allows); anything with words stays in the scale's title size.*/
function figHtml(v: unknown): string {
  const t=String(v);
  return /^[\d\s.,:%+\-–—·/()×]+$/.test(t) ? '<span class="fig">'+esc(t)+'</span>' : '<span class="sum-word">'+esc(t)+'</span>';
}
function heroValHtml(h): string {
  if(!h||h.value==null||h.value==='') return figHtml('—');
  return figHtml(h.value)+(h.unit?' <span class="sum-word">'+esc(h.unit)+'</span>':'');
}
function renderRecapPlayer(){
  if(!RECAP||!RECAP_PLAYER) return;
  const blk=RECAP.by_player[RECAP_PLAYER]; if(!blk) return;
  const h=blk.hero||{}, car=blk.career||{};
  let delta='';
  if(car.delta!=null){
    const better = h.lower_better ? (car.delta<0) : (car.delta>0);
    const sign = car.delta>0?'+':'';
    delta='<div class="text-xs '+(better?'text-ok-text':'text-danger-text')+'">'+(better?'▲':'▼')+' '+sign+esc(car.delta)+(car.n_games?(' · '+esc(gamesLabel(car.n_games))):'')+'</div>';
  } else if(car.n_games===0){
    delta='<div class="text-xs text-ink-faint">no career yet</div>';
  }
  $('summary-hero').innerHTML=
    '<div class="rounded-theme px-3 py-3 bg-surface-2 border border-line/40"><div class="sum-label">This game</div>'
    +'<div class="sum-fig text-ok-text">'+heroValHtml(h)+'</div>'
    +heroUnderHtml(h, { matchTable: matchLegTableShown(RECAP) })+'</div>'
    +'<div class="rounded-theme px-3 py-3 bg-surface-2 border border-line/40"><div class="sum-label">Your usual</div>'
    +'<div class="sum-fig">'+figHtml(car.value!=null?car.value:'—')+'</div>'
    +delta+'</div>';
  $('summary-companions').innerHTML=(blk.companions||[]).map(c=>{
    // A companion may carry `lines` instead of value/sub — Clock's Hardest 3, World's Best 3.
    // Up to three ranked rows ("17 · 11"), then the label, which IS the unit.
    const lines = Array.isArray(c.lines) ? c.lines : null;
    const body = (lines && lines.length)
      ? lines.map(l=>'<div class="text-sm font-bold leading-tight">'+esc(l)+'</div>').join('')
      : '<div class="text-base font-bold">'+esc(c.value!=null?c.value:'—')+'</div>';
    return '<div class="rounded-theme px-2.5 py-2 bg-surface-1 border border-line/40">'
      +body
      +'<div class="text-xs text-ink-muted">'+esc(c.label)+'</div>'
      +(!lines&&c.sub?'<div class="text-xs text-ink-faint">'+esc(c.sub)+'</div>':'')
      +'</div>';
  }).join('');
  // The one diagnosis line: the weakest double, a route played against the
  // board's, or where the scoring darts sit against the player's treble. The server owns every
  // word and its evidence rule; no field means no line.
  // The session line after the subtitle: this player's own darts, the board's words.
  const ses=$('summary-session'), sesText=sessionLine(blk.session, isHostedSession());
  if(ses){ ses.textContent=sesText; ses.classList.toggle('hidden', !sesText); }
  paintDiagnosis(blk);
  // A Pressure game's stake: met in the ok colour, missed in warn with the forfeit — the
  // weakest double's practice, offered by the same rule and the same setup screen as above.
  const pv=pressureView(blk.pressure, isOnlineBound(), isHostedSession());
  const pl=$('summary-pressure');
  pl.textContent=pv ? pv.text : '';
  pl.className='mb-3 px-3 py-2 rounded-theme text-sm font-semibold text-left '+(pv ? pv.cls : 'hidden');
  const fb=$('summary-forfeit'), ff=pv && pv.forfeit;
  fb.textContent=ff ? ff.label : '';
  fb.classList.toggle('hidden', !ff);
  fb.onclick=ff ? ()=>{
    void showSetup(ff.mode, ff.config, { player: RECAP_PLAYER, keepStored: true, from: 'summary-pane' });
  } : null;
  // This drill's weakest targets: the board's rows and figures, and one way on to the
  // Stats page's Targets card for this drill. Stats takes this screen's place in the same turn,
  // so its ✕, Escape and the back key return here.
  const tg2=resultTargets(blk.targets, isOnlineBound(), isHostedSession());
  $('summary-targets').classList.toggle('hidden', !tg2);
  $('summary-targets-rows').innerHTML=tg2 ? tg2.html : '';
  $('summary-targets-all').onclick=tg2 ? ()=>{
    const who=RECAP_PLAYER;
    hideScreen('summary-pane');
    void showStatsAt(who, tg2.key, 'targets');
  } : null;
  // Its weakest double's practice: the drill, the board's words, the
  // same setup screen and the same rule for where it may be offered. Bull and singles: none.
  const td=tg2 ? offerDrill(blk.targets && blk.targets.drill, isOnlineBound(), isHostedSession()) : null;
  const tdb=$('summary-targets-drill');
  tdb.textContent=td ? td.label : '';
  tdb.classList.toggle('hidden', !td);
  tdb.onclick=td ? ()=>{
    void showSetup(td.mode, td.config, { player: RECAP_PLAYER, keepStored: true, from: 'summary-pane' });
  } : null;
  // The card is about the BOARD, not a model: the share of darts it got
  // right first time (the field the player kept; a dart it missed counts against it), what the
  // second look changed where this board serves it, and the player's newest darts here. The model
  // version is small print, for a bug report.
  const m=blk.model||{}, tg=m.this_game||{}, ya=m.usual||m.your_acceptance||{};
  // Online, the opponent's darts never met this board: no version, no throws. A card of dashes
  // there read as "different model?" — it is simply not this board's.
  const noModel = !m.version && !(tg.throws||0) && !(tg.darts||0) && !(ya.throws||0) && !(ya.darts||0);
  $('summary-model').classList.toggle('hidden', noModel);
  // right first time, the darts the board missed counted: lib/board_card
  const cc = boardCardCells(tg, ya);
  const sl = tg.second_look;
  const cell = (big, small) => '<div><div class="text-base font-bold text-tournament-contrast">'+esc(big)
    +'</div><div class="text-xs text-ink-muted">'+esc(small)+'</div></div>';
  $('summary-model').innerHTML=
    '<div class="rounded-theme px-3 py-3 border border-tournament-soft" style="background:linear-gradient(135deg,rgb(var(--c-surface-1)),rgb(var(--c-tournament-soft)))">'
    +'<div class="flex justify-between text-xs text-tournament-text mb-2"><span>🎯 Board</span><span>this game</span></div>'
    +'<div class="grid '+(sl?'grid-cols-4':'grid-cols-3')+' gap-2 text-center">'
    +cell(cc.game.big, cc.game.small)
    // how many darts the player moved by hand; the field count says how many
    // of those were a wrong score and not only a dot out of place, and how many the board missed
    +cell(cc.corrected.big, cc.corrected.small)
    +(sl?cell(String(sl.changed||0), 'changed by the second look'):'')
    // Named by what it counts, like the cells beside it — never "usual": the hero above already
    // says "Your usual" about the player's score.
    +cell(cc.usual.big, cc.usual.small)
    +'</div>'
    +(m.version?'<div class="mt-2 text-xs text-ink-faint text-right">model '+esc(m.version)+'</div>':'')
    +'</div>';
  if(blk.coords===undefined){ renderLegFilter([]); loadRecapCoords(RECAP_PLAYER); return; }
  renderLegFilter(blk.coords||[]);
}
/** The diagnosis line and its practice button. While the board still works on the
 *  line (the result came first) its place shows a quiet "…" and no button.*/
function paintDiagnosis(blk){
  const dz=$('summary-diagnosis'), dv=diagnosisView(blk);
  dz.textContent=dv.text;
  dz.classList.toggle('hidden', !dv.text);
  dz.setAttribute('aria-busy', dv.pending ? 'true' : 'false');
  // The practice button under it: the drill is the board's choice, an existing mode with
  // its own setup. Not on the hosted page (games there start from the room; its way on after a
  // game is Back to room) and not while an online match holds the board.
  const drill=dv.pending ? null : drillOffer(blk.diagnosis, isOnlineBound(), isHostedSession()), offer=!!drill;
  const db=$('summary-drill');
  db.textContent=offer ? drill.label : '';
  db.classList.toggle('hidden', !offer);
  // Setup takes this screen's place when it comes up, so its Cancel returns here.
  db.onclick=offer ? ()=>{
    void showSetup(drill.mode, drill.config,
      { player: RECAP_PLAYER, keepStored: true, from: 'summary-pane' });
  } : null;
}
/** The diagnosis lines, asked for after the result. A failed call is no line: the
 *  placeholder goes and nothing else is said.*/
async function loadRecapDiagnosis(body){
  // boardJson, not req: req writes a failure into the status line, and a missing line is no error.
  const out=await boardJson<{ by_player?: Record<string, any> }>(diagnosisUrl(String(body.run_id)));
  applyDiagnosis(body, usable(out) ? out.body! : null);
  if(RECAP && RECAP!==body) carryDiagnosis(body, RECAP);   // the rating poll copied the result
  if(!RECAP || RECAP.run_id!==body.run_id || !RECAP_PLAYER) return;   // a newer game took over
  const blk=RECAP.by_player[RECAP_PLAYER];
  if(blk) paintDiagnosis(blk);
}
/** One player's board dots, fetched on demand (hosted: `part=stats` left them out). Compact
 *  rows [x, y, ring, missed_double, leg] become the dicts paintRecapDots always read.*/
async function loadRecapCoords(player){
  const body=RECAP; if(!body||!player) return;
  const blk=body.by_player[player]; if(!blk||blk.coords!==undefined) return;
  blk.coords=null;                                   // in flight: a second tab switch does not refetch
  let out=null;
  try{ out=await req<{ fields?: string[]; coords?: any[][] }>('/stats/run/'+encodeURIComponent(body.run_id)
         +'?part=coords&player='+encodeURIComponent(player)); }catch(e){ out=null; }
  if(RECAP!==body) return;                           // a newer game's recap took over meanwhile
  const f=(out&&out.fields)||['x','y','ring','missed_double','leg'];
  blk.coords=((out&&out.coords)||[]).map(row=>{ const o: any={}; f.forEach((k,i)=>{ o[k]=row[i]; }); return o; });
  if(RECAP_PLAYER===player) renderLegFilter(blk.coords);
}
/**
 * Board darts, filterable per leg (the recap board should show a
 * single leg as well as the whole match). Solo games have no `leg` on any coord — the
 * chip row stays hidden and the board behaves exactly as it always did.
*/
function renderLegFilter(coords){
  const box=$('recap-legs');
  const legs: number[]=[...new Set((coords||[]).map(c=>c.leg).filter(x=>x!=null))]
    .map(Number).sort((a,b)=>a-b);
  if(!box || legs.length<2){                       // 0 or 1 leg: nothing to choose between
    if(box){ box.classList.add('hidden'); box.innerHTML=''; }
    RECAP_LEG=null; paintRecapDots(coords); return;
  }
  if(RECAP_LEG!=null && legs.indexOf(RECAP_LEG)<0) RECAP_LEG=null;   // player didn't throw there
  box.classList.remove('hidden'); box.innerHTML='';
  const mk=(label, leg)=>{
    const b=document.createElement('button');
    const on=(RECAP_LEG===leg);
    b.setAttribute('aria-pressed', String(on));
    b.className='px-2.5 py-1 rounded-theme text-xs font-semibold '+(on?'bg-accent text-accent-contrast':'bg-surface-2 text-ink-muted');
    b.textContent=label;
    b.onclick=()=>{ RECAP_LEG=leg; renderLegFilter(coords); };
    box.appendChild(b);
  };
  mk('whole match', null);
  for(const l of legs) mk('leg '+l, l);
  paintRecapDots(RECAP_LEG==null ? coords : coords.filter(c=>c.leg===RECAP_LEG));
}
function renderRecap(){
  const body=RECAP; if(!body) return;
  const tabs=$('summary-tabs'); tabs.innerHTML='';
  const plist=body.players||[];
  const place=st.LAST_VIEW?.run_id===body.run_id || !st.LAST_VIEW?.run_id ? placesOf(st.LAST_VIEW?.state) : {};
  // the places read from the left; `i` stays the seat
  const order=plist.map((_p,i)=>i).sort((a,b)=>(place[plist[a].name]||0)-(place[plist[b].name]||0)||a-b);
  const statsOff=Array.isArray(body.stats_off) ? body.stats_off as boolean[] : null;
  const tracked=body.tracked;
  if(plist.length>1){
    for(const i of order){
      const p=plist[i];
      const b=document.createElement('button');
      const blk=body.by_player[p.name]||{};
      const on=p.name===RECAP_PLAYER;
      b.setAttribute('aria-pressed', String(on));
      b.className='px-3 py-1.5 rounded-theme text-sm font-semibold '+(on?'bg-accent text-accent-contrast':'bg-surface-2 text-ink-muted');
      const label=(place[p.name] ? ordinal(place[p.name])+' ' : '')+(p.display||p.name)+(blk.hero&&blk.hero.value!=null?(' · '+blk.hero.value):'');
      b.textContent=label;
      if(seatNotSaved(i, tracked, statsOff)){
        const pill=document.createElement('span');
        pill.className='play-not-saved';
        pill.textContent='not saved to stats';
        b.appendChild(document.createTextNode(' '));
        b.appendChild(pill);
      }
      b.onclick=()=>{ RECAP_PLAYER=p.name; renderRecap(); };  // re-style tabs; paintRecapDots only
      tabs.appendChild(b);
    }
  }
  renderRecapPlayer();
  // Current player: quiet pill on the "This game" card.
  paintNotSavedOnHero(body);
}

function paintNotSavedOnHero(body: any): void {
  const hero=$('summary-hero');
  if(!hero || !RECAP_PLAYER) return;
  const existing=hero.querySelector('.play-not-saved');
  if(existing) existing.remove();
  const plist=body.players||[];
  const idx=plist.findIndex((p: any) => p.name===RECAP_PLAYER);
  const i=idx>=0 ? idx : 0;
  if(!seatNotSaved(i, body.tracked, Array.isArray(body.stats_off) ? body.stats_off : null)) return;
  const first=hero.firstElementChild;
  if(!first) return;
  const pill=document.createElement('div');
  pill.className='play-not-saved mt-1';
  pill.textContent='not saved to stats';
  first.appendChild(pill);
}

/** The game on this result is Play's. Where no game may start from this page (an online match, the
 *  hosted page) nobody owns it: the view it was started from decides, as it always did.*/
function resultIsPlays(): boolean {
  return (gameOwner(st.LAST_VIEW) || getLaunchedFromView())==='play';
}
/** The stored game that is the one on this result.*/
const resultAgain=(): Repeat | null => repeatOf(st.LAST_VIEW);

/** Whoever left the game of this result and was brought back into the next one here.*/
let BACK={ run: '', names: [] as string[] };

/** The next game from this result: without the players who left. `game` is null when only one is
 *  left to play it. `sat` and `gone` are names on cards, `people` the persons who are gone.*/
function nextFromResult(): { launch: Repeat['launch'], game: LastGame | null, sat: string[], gone: string[], people: string[], playing: number } | null {
  const again=resultAgain();
  if(!again) return null;
  const run=String(st.LAST_VIEW?.run_id || '');
  if(BACK.run!==run) BACK={ run, names: [] };
  const sat=satOut(st.LAST_VIEW), gone=sat.filter(n=>!BACK.names.includes(n));
  return { launch: again.launch, game: withoutPlayers(again.game, gone), sat, gone,
    people: peopleOf(again.game, gone), playing: sidesIn(again.game)-gone.length };
}

/** Whoever left, with a key each that puts them in the next game and out of it again. The keys stay
 *  where they are, so a tap on the wrong name is taken back by the same tap.*/
function paintSatOut(sat: string[], gone: string[], playing: number): void {
  $('summary-sat-out').classList.toggle('hidden', !sat.length);
  $('summary-sat-out-say').textContent=satOutSay(sat, playing, isPairGame(st.LAST_VIEW?.state));
  const box=$('summary-sat-out-keys');
  if(box.dataset.for!==JSON.stringify(sat)){
    box.dataset.for=JSON.stringify(sat);
    box.replaceChildren(...sat.map(name=>{
      const key=document.createElement('button'), words=document.createElement('span'), state=document.createElement('span');
      key.type='button'; key.className='sum-key sum-toggle'; state.className='key-state';
      words.append(name+' · ', state);              // a player name is user input: text, never markup
      key.append(words);
      key.onclick=()=>{
        BACK.names=BACK.names.includes(name) ? BACK.names.filter(n=>n!==name) : [...BACK.names, name];
        paintPlayLoop();
      };
      return key;
    }));
  }
  sat.forEach((name, i)=>{
    const key=box.children[i], isIn=!gone.includes(name);
    key.setAttribute('aria-pressed', String(isIn));
    key.querySelector('.key-state')!.textContent=isIn ? 'in' : 'out';
  });
}

/** Handicap: one tap and the winner starts the next game a step higher; the same tap takes it back.
 *  Not after a shared win, and only where Play's own stored game is the one on this result.*/
function paintStep(): void {
  const winner=soleWinner(st.LAST_VIEW?.state), took=loadPlayLast()?.up?.name;
  // the result was corrected and somebody else won: the step is not the first one's any more
  if(took && st.LAST_VIEW?.is_over && took.toLowerCase()!==winner.toLowerCase()
     && isThatGame(loadPlayLast(), shownGame(st.LAST_VIEW))) rememberStep(took, false);
  const last=loadPlayLast();
  const step=winner && resultAgain() && isThatGame(last, shownGame(st.LAST_VIEW)) && hadHandicap(last)
    ? winnersStep(last, winner) : null;
  $('summary-step').classList.toggle('hidden', !step);
  if(!step) return;
  const key=$('summary-step-key');
  $('summary-step-say').textContent=winner+' starts on '+step.to+' next time';
  key.setAttribute('aria-pressed', String(step.on));
  key.querySelector('.key-state')!.textContent=step.on ? 'yes' : 'no';
  key.onclick=()=>{ rememberStep(winner, !step.on); paintStep(); };
}

/** The result's keys for the next game. The Save ID line is paintIdNudges' (one card at most).*/
function paintPlayLoop(): void {
  // Pick another game is the way back to the game's start screen, wherever a game may start here.
  const actions=$('summary-play-actions');
  if(actions) actions.classList.toggle('hidden', !(resultIsPlays() || canStartFromHere()));
  // a tournament goes on in its table, not with another game: that key is the filled one then
  const cup=gameOwner(st.LAST_VIEW)==='tournaments', pick=$('summary-play-pick');
  setIconLabel(pick, cup ? 'trophy' : 'book', cup ? 'Back to the tournament' : 'Pick another game');
  pick.classList.toggle('sum-go', cup);
  // ▶ Play again, the results screen's one filled key, and Shuffle start the game on this result
  // or are not offered. Play again lets the next player start, which is all the shuffle two have.
  const next=nextFromResult();
  $('summary-play-again').classList.toggle('hidden', !next?.game);
  $('summary-play-shuffle').classList.toggle('hidden', !(next?.game && canShuffle(next.game)));
  paintSatOut(next?.sat || [], next?.gone || [], next?.playing || 0);
  paintStep();
}

/** Players of this board who never answered one of the two questions, named by the board. An online
 *  match starts without them, so its result asks; also on the hosted page.*/
function paintUnanswered(body: any): void {
  const names=(key: string)=>(Array.isArray(body[key]) ? body[key] : []) as string[];
  const sending=(body.sending || {}) as Sending;
  const open=(): Open=>({ players: names('unanswered'), global: names('unanswered_global'), sending });
  const told: string[]=[];
  const paint=()=>{
    const { players, global }=open();
    const ask=players.length ? waitingLine(players, sending) : global.length ? globalWaitingLine(global) : '';
    $('summary-sharing').classList.toggle('hidden', !ask && !told.length);
    $('summary-sharing-say').textContent=[...told, ...(ask ? [ask] : [])].join(' ');
    $('summary-sharing-go').classList.toggle('hidden', !ask);
  };
  paint();
  $('summary-sharing-go').onclick=async()=>{
    const got=await askOpen(open(), ({name, about}, yes)=>{
      const key=about==='sending' ? 'unanswered' : 'unanswered_global';
      told.push(about==='sending' ? answeredLine(name, yes, sending) : globalAnsweredLine(name, yes));
      body[key]=names(key).filter(n=>n!==name);
    });
    if(RECAP!==body) return;                 // a newer result took over
    if(got==='refused') body.unanswered=body.unanswered_global=[];  // this page may not pass the answer on: do not offer it
    paint();
  };
}

/** The result's Player ID nudge — ONE card at most: after a strong game (a 180,
 *  a 100+ checkout, a personal best — the board's own `strong`), the player without an ID is asked
 *  "Keep this one". Otherwise, after a Play game, the older Save ID line for whoever has no ID.
 *  Never on the hosted page. "Not now" is kept on the board for a week.*/
async function paintIdNudges(body: any): Promise<void> {
  $('summary-id-nudge').classList.add('hidden');
  const play=$('summary-play-nudge');
  if(play){ play.classList.add('hidden'); play.textContent=''; }
  if(isHostedSession() || (body.unanswered || []).length) return;     // one question at a time
  const plist=(body.players||[]) as Array<{ name: string, display?: string }>;
  const statsOff=Array.isArray(body.stats_off) ? body.stats_off as boolean[] : null;
  const seats: NudgeSeat[]=plist.map((p, i) => ({
    name: p.name, display: p.display || p.name,
    strong: (body.by_player[p.name] || {}).strong,
    statsOff: seatNotSaved(i, body.tracked, statsOff),
  }));
  const fromPlay=resultIsPlays();
  if(!fromPlay && !seats.some(s => s.strong && !s.statsOff)) return;   // nothing to ask: no request
  // Ask the board who has a Player ID, a pass, or said "Not now" (the recap carries no claim flag).
  const status: Record<string, IdStatus | null> = {};
  await Promise.all(plist.map(async (p) => {
    try{
      const out=await boardJson<IdStatus>('/identity/status?player='+encodeURIComponent(p.name));
      status[p.name]=out.ok ? (out.body || null) : null;
    }catch{ status[p.name]=null; }
  }));
  if(RECAP!==body) return;   // a newer summary took over
  const card=strongNudge(seats, status, RECAP_PLAYER, false);
  if(card){
    const box=$('summary-id-nudge');
    $('summary-id-nudge-why').textContent=card.why;
    $('summary-id-nudge-head').textContent=NUDGE_HEAD;
    const save=$('summary-id-nudge-save'), later=$('summary-id-nudge-later');
    save.textContent=NUDGE_SAVE; later.textContent=NUDGE_LATER;
    save.onclick=()=>{
      hideScreen('summary-pane');
      void openPlayerIdFor(card.name, ()=>{ void showSummary(); });
    };
    later.onclick=()=>{
      box.classList.add('hidden');
      void boardJson('/identity/nudge', {method:'POST', headers:{'Content-Type':'application/json'},
                                         body:JSON.stringify({player: card.name, answer: 'not_now'})});
    };
    box.classList.remove('hidden');
    return;
  }
  if(fromPlay) paintPlayNudge(body, status);
}

/** After a Play game: whoever has no Player ID yet (Stats on) gets the Save ID line.*/
function paintPlayNudge(body: any, status: Record<string, IdStatus | null>): void {
  const nudge=$('summary-play-nudge');
  if(!nudge) return;
  const players=(body.players||[]).map((p: any) => p.name).filter(Boolean) as string[];
  // Claimed OR live guest → no Save ID nudge (guest has a pass; claimed has an ID). "Not now" on
  // the strong-game card quiets this line too, for the same week.
  const claimed: Record<string, boolean> = {};
  for(const name of players){
    const s=status[name];
    // a board-made ID that is not backed up yet still needs this line: the backup
    claimed[name.toLowerCase()]=!!(s && (s.claimed || s.guest || s.household || s.nudge_snoozed) && !(needsBackup(s) && !s.nudge_snoozed));
  }
  const need=saveIdNudgeNames(players, body.stats_off, claimed);
  if(!need.length){
    nudge.classList.add('hidden'); nudge.textContent='';
    return;
  }
  nudge.classList.remove('hidden');
  nudge.innerHTML='';
  const who=need.length===1 ? need[0] : (need.slice(0,-1).join(', ')+' and '+need[need.length-1]);
  const line=document.createElement('span');
  // The old line said a player had no Player ID yet; every player
  // added gets an ID; what is left is writing its 12 words down
  line.textContent=who+': back up '+(need.length===1?'your':'each')
    +' Player ID (20 s): write down the 12 words, so the stats survive anything. ';
  nudge.appendChild(line);
  for(const name of need){
    const b=document.createElement('button');
    b.type='button';
    b.className='ml-1 px-2.5 py-1 rounded-theme bg-info-active text-info-contrast text-sm font-bold';
    b.textContent=BACKUP_LABEL+' for '+name;
    b.onclick=()=>{
      hideScreen('summary-pane');
      void openPlayerIdFor(name, ()=>{ void showSummary(); });
    };
    nudge.appendChild(b);
  }
}
function renderMatchReport(body){
  const m=body.match, s=(st.LAST_VIEW&&st.LAST_VIEW.state)||{};
  const P=m.players;
  const nm=(p)=>esc(p.display||p.name);           // the opponent's name comes from ocdarts.com
  const raw=(p)=>p.display||p.name;
  const colA=accentIn([raw(P[0]),raw(P[1])],0), colB=accentIn([raw(P[0]),raw(P[1])],1);
  const dur=m.duration_s!=null?(Math.floor(m.duration_s/60)+'m '+String(m.duration_s%60).padStart(2,'0')+'s'):'';
  const chip=(n,c)=>'<span class="inline-block px-2.5 py-0.5 rounded-theme font-bold text-sm" style="background:'+c+';color:'+inkFor(c)+'">'+n+'</span>';
  // dir: +1 = higher wins, -1 = lower wins (fastest leg). Ties bold neither.
  // Tuple-typed: without it `dir` widens to string|number and the `*dir` below is a type
  // error esbuild happily strips (built green, shipped broken-typed in 0.9.11).
  const rows: [string,string,number][]=[
    ['avg','3-dart avg',1],['first9','first 9',1],['checkout_pct','checkout %',1],
    ['high_finish','high finish',1],['fastest_leg','fastest leg',-1],
    ['n180','180s',1],['n140','140+',1],['n100','100+',1],['high_visit','high visit',1],
  ];
  const fmt=(p,k)=>{const v=p[k]; if(v==null) return '–';
    return esc(k==='checkout_pct' ? v+'% ('+p.checkouts+')' : String(v));};
  const grid='grid-template-columns:minmax(0,1fr) minmax(6.5rem,auto) minmax(0,1fr)';
  const teamWin = Array.isArray(s.teams) && s.teams.length===2
    ? teamWinLabel(s.teams, s.winner_team, s.winner)
    : '';
  const head='<div class="text-center text-base font-bold mb-2">🏆 '+esc(teamWin || s.winner || '')+' wins '
    +esc((m.legs||[]).join('–'))+(dur?' · '+dur:'')+' · '
    +(m.ranked?'<span class="px-1.5 rounded-theme bg-ok-soft text-ok-text text-xs">RANKED</span>'
              :'<span class="px-1.5 rounded-theme bg-accent-soft text-accent-text text-xs">FRIENDLY</span>')
    +(teamWin?' <span class="px-1.5 rounded-theme bg-surface-2 text-ink-muted text-xs">2v2</span>':'')
    +'</div>';
  if(P.length>2){                     // three or more: a column per player; never ranked
    const names=P.map(raw);
    const rawFmt=(p,k)=>{const v=p[k]; if(v==null) return '–'; return k==='checkout_pct' ? v+'% ('+p.checkouts+')' : String(v);};
    // the same columns as the comparison under it: the leg name, then one cell per player
    const wide='grid-template-columns:minmax(6.5rem,auto) repeat('+P.length+',minmax(0,1fr))';
    $('summary-match').innerHTML=head+matchFinishHtml(P,{columns:wide,label:'first'})+matchGridHtml(P, rows, rawFmt, (p,i)=>chip(nm(p), accentIn(names,i)));
    return;
  }
  // two players: the same columns as the comparison under it, leg name in the middle
  let html=head+matchFinishHtml(P,{columns:grid,label:'center'})
    +'<div class="mr-table">'
    +'<div class="mr-row mr-head grid items-center" style="'+grid+'"><div class="text-right pr-3">'+chip(nm(P[0]),colA)
    +'</div><div></div><div class="text-left pl-3">'+chip(nm(P[1]),colB)+'</div></div>';
  for(const [k,label,dir] of rows){
    const a=P[0][k], b=P[1][k];
    const cmp=(a==null||b==null||a===b)?0:((a>b?1:-1)*dir);
    html+='<div class="mr-row grid text-sm items-center" style="'+grid+'">'
      +'<div class="mr-val text-right pr-3'+(cmp>0?' font-bold text-ink-bright':'')+'">'+fmt(P[0],k)+'</div>'
      +'<div class="mr-lbl text-center text-xs text-ink-muted px-2">'+label+'</div>'
      +'<div class="mr-val text-left pl-3'+(cmp<0?' font-bold text-ink-bright':'')+'">'+fmt(P[1],k)+'</div></div>';
  }
  html+='<div class="mr-row grid text-xs text-ink-muted items-center" style="'+grid+'">'
    +'<div class="mr-val text-right pr-3">'+esc((P[0].leg_avgs||[]).join(' · '))+'</div>'
    +'<div class="mr-lbl text-center px-2">per leg</div>'
    +'<div class="mr-val text-left pl-3">'+esc((P[1].leg_avgs||[]).join(' · '))+'</div></div>';
  if(m.ranked){
    const e=(p)=>{const x=(m.elo||{})[p.name]; return x?(esc(x.before)+' → <b>'+esc(x.after)+'</b>'):'';};
    html+='<div class="mr-row grid text-sm items-center" style="'+grid+'">'
      +'<div class="mr-val text-right pr-3">'+e(P[0])+'</div><div class="mr-lbl text-center text-xs text-ink-muted px-2">Elo</div>'
      +'<div class="mr-val text-left pl-3">'+e(P[1])+'</div></div>';
  }
  html+='</div>';
  if(m.ranked){
    const line=ratingLine(m, ELO_STUCK);       // a rating not counted yet says so
    if(line) html+='<div class="text-center text-xs text-ink-muted mt-1" id="summary-rating">'+esc(line)+'</div>';
  }
  $('summary-match').innerHTML=html;   // own block — never the whole recap (regression fix)
}
async function showSummary(){
  const v=st.LAST_VIEW; if(!v||!v.state){ showLeaderboard(st.MODE, st.GAMEOVER_MSG); return; }
  const s=v.state;
  setSummaryTitle(s);
  paintBoardsButton(v.run_id || s.run_id);
  showScreen('summary-pane');
  rematchHooks.onSummary?.();
  $('summary-fallback').classList.add('hidden');
  $('summary-recap').classList.add('hidden');
  $('summary-spinner').classList.remove('hidden');
  RECAP=null; RECAP_PLAYER=null; RECAP_BOARD_READY=false;  // new game → may rebuild board once
  ELO_POLL++; ELO_STUCK=false;                             // retire any in-flight Elo poller
  RECAP_LEG=null;                                          // ...and the board starts whole-match
  const runId=v.run_id || s.run_id;
  if(!runId){ showSummaryFallback('no run id'); return; }
  let body=null;
  try{
    // Hosted (the hosted board page): the line to the board carries 15 KiB per reply and a
    // finished match's recap is 18 KB, half of it board dots — so the hosted result screen
    // showed legs only. Ask for the stats without dots; each player's
    // dots come separately when their tab is shown (loadRecapCoords).
    // The diagnosis line comes after: `diagnosis=later` (lib/recap_diagnosis).
    body=await req(recapUrl(runId, isHostedSession()));
  }catch(e){ showSummaryFallback('stats unavailable'); return; }
  if(!body || !body.by_player || !Object.keys(body.by_player).length){
    showSummaryFallback('stats unavailable'); return;
  }
  RECAP=body;
  RECAP_PLAYER=pickDefaultPlayer(body, s);
  $('summary-spinner').classList.add('hidden');
  $('summary-recap').classList.remove('hidden');
  // The match report sits in its own block above the per-player recap. The recap keeps
  // its tabs, hero, career, companions, model card and board; with the match table
  // shown, THIS GAME keeps the average only so each leg is listed once.
  const isMatch = !!(body.match && body.match.players && body.match.players.length>=2);
  $('summary-match').classList.toggle('hidden', !isMatch);
  if(isMatch) renderMatchReport(body);
  renderRecap();
  paintPracticeSession(body);
  paintPlayLoop();
  paintUnanswered(body);
  void paintIdNudges(body);
  if(isMatch && body.match.ranked && !ratingSettled(body.match)) pollElo(runId);
  if(diagnosisPending(body)) void loadRecapDiagnosis(body);
}

/** The 3-block practice session on the result. A finished game of the block the
 *  session is on counts it (once per run, lib/practice_session); then the next block is the filled
 *  key, Play again stays beside it as the second choice, and End session is quiet. After the third:
 *  one ok card naming the three games, and Done. Plain facts — no advice about tiredness or stopping.
 *  Only where a game may start from here, and only for a player in this result.*/
function paintPracticeSession(body){
  const box=$('summary-practice'), card=$('summary-practice-done');
  const next=$('summary-practice-next') as HTMLButtonElement, end=$('summary-practice-end') as HTMLButtonElement;
  // One filled key per screen state: Play again, or — while a session's next
  // block is offered — that block, with Play again the quiet second choice.
  const again=$('summary-play-again');
  // the keys live in the floating bar, outside the box: each is hidden with it
  const hide=()=>{ box.classList.add('hidden'); next.classList.add('hidden'); end.classList.add('hidden'); again.classList.add('sum-go'); };
  hide();
  if(!sessionOffered(isOnlineBound(), isHostedSession())) return;
  let s=loadSession();
  const names=((body && body.players)||[]).map(p=>p.name);
  if(!s || !names.includes(s.player)) return;
  const now=Date.now();
  const started=Number(body.started_ts) ? Number(body.started_ts)*1000 : now;
  const moved=recordCompletion(s, String(body.run_id||''), String(body.mode||''), now, started);
  if(moved!==s){ s=moved; saveSession(s); }
  if(!activeSession(s, s.player, now)) return;
  const v=recapSessionView(s);
  if(!v) return;
  const who=(body.by_player && body.by_player[s.player] && body.by_player[s.player].display) || s.player;
  // the box holds only the finished session's card; the keys are in the bar
  if(v.kind==='next'){
    again.classList.remove('sum-go');
    card.classList.add('hidden');
    next.textContent=v.label;
    next.classList.remove('hidden');
    next.onclick=()=>{
      const t=touch(s!, Date.now()); saveSession(t);
      void showSetup(v.block.mode, v.block.config, { player: who, keepStored: true, from: 'summary-pane' });
    };
    end.textContent='End session';
  } else {
    card.textContent=v.line+' · '+v.done.join(' · ');
    card.classList.remove('hidden');
    box.classList.remove('hidden');
    next.classList.add('hidden');
    next.onclick=null;
    end.textContent='Done';
  }
  end.classList.remove('hidden');
  end.onclick=()=>{ endSession(); hide(); };
}

/** Re-fetch the recap until a ranked match's Elo arrives, then repaint just that block.
 *  Bounded (ELO_TRIES x ELO_EVERY_MS): the rating can legitimately never arrive — central
 *  down, outbox backed up — and a poller that runs forever on a pane the player left open
 *  is a battery leak on a tablet. Superseded by the next showSummary(), which re-stamps
 *  ELO_POLL, so a stale run's poller cannot repaint a newer one.*/
const ELO_TRIES=15, ELO_EVERY_MS=2000;
async function pollElo(runId){
  const token = ++ELO_POLL;
  for(let i=0;i<ELO_TRIES;i++){
    await new Promise(r=>setTimeout(r, ELO_EVERY_MS));
    if(ELO_POLL!==token) return;                       // another summary took over
    if($('summary-pane').classList.contains('hidden')) return;
    let body=null;
    try{ body=await req(recapUrl(runId, false)); }catch(e){ continue; }
    if(ELO_POLL!==token) return;
    if(!body || !body.match) continue;
    carryDiagnosis(RECAP, body);                        // keep a line already filled in
    RECAP=body;
    if(ratingSettled(body.match)){ renderMatchReport(body); return; }
  }
  if(ELO_POLL===token){ ELO_STUCK=true; if(RECAP) renderMatchReport(RECAP); }
}

function recapShareText(){
  const title=($('summary-title').textContent||'').trim();
  const mode=($('summary-mode').textContent||'').trim()
    || playedLabel(st.MODE, st.LAST_VIEW && st.LAST_VIEW.state);
  if(title && title!=='Game over' && title!==mode) return title+'\n'+mode;
  return mode || title || 'Game over';
}
function slugShareName(){
  const state=st.LAST_VIEW && st.LAST_VIEW.state;
  const mode=$('summary-mode').textContent||playedLabel(st.MODE, state)||'game';
  // The recap's own player list when it is loaded; the live game's otherwise (share from OVER).
  const players: string[]=RECAP && RECAP.players && RECAP.players.length
    ? RECAP.players.map(p=>p.name)
    : ((state && state.players) || []);
  return shareFileName(mode, players, new Date());
}
function downloadFile(file: File){
  const a=document.createElement('a');
  a.href=URL.createObjectURL(file);
  a.download=file.name;
  a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href), 2000);
}
function androidShareText(title: string, text: string): boolean {
  // The rig is HTTP on a LAN IP — navigator.share needs a secure context.
  // Android intent URLs still open the system share sheet from a tap.
  if(!/Android/i.test(navigator.userAgent||'')) return false;
  try{
    location.href='intent:#Intent;action=android.intent.action.SEND;type=text/plain;S.android.intent.extra.SUBJECT='
      +encodeURIComponent(title)+';S.android.intent.extra.TEXT='+encodeURIComponent(text)+';end';
    return true;
  }catch(e){ return false; }
}
async function shareRecap(btn?: HTMLElement | null){
  const recapOpen=!!$('summary-pane') && !$('summary-pane').classList.contains('hidden');
  const b=btn || (recapOpen ? $('summary-share') : $('share'));
  if(!b) return;
  const orig=b.textContent;
  b.setAttribute('disabled','true');
  try{
    const text=recapShareText();
    const title=text.split('\n')[0] || 'Game over';
    // Recap overlay is stats; the OVER status is the live full board — capture that
    // unless they are sharing from the recap itself.
    const root=recapOpen ? $('summary-pane') : $('game-shell');
    let file: File|null=null;
    try{
      const b64=await captureScreen(root);
      if(b64){
        const bin=Uint8Array.from(atob(b64), c=>c.charCodeAt(0));
        file=new File([bin], slugShareName(), {type:'image/png'});
      }
    }catch(e){ /* no screenshot: the share still goes out as text*/ }
    const nav=navigator as Navigator & { canShare?: (d: ShareData)=>boolean };
    if(nav.share){
      const data: ShareData={title, text};
      if(file && nav.canShare && nav.canShare({files:[file]})) data.files=[file];
      try{
        await nav.share(data);
        return;
      }catch(e){
        const name=(e && (e as Error).name) || '';
        if(name==='AbortError') return;
      }
    }
    // No share sheet for the picture here: save it, and send the text only when there is none.
    const plan=shareFallback({ hasFile: !!file, android: /Android/i.test(navigator.userAgent||''),
      clipboard: !!(navigator.clipboard && navigator.clipboard.writeText) });
    let label=plan.label;
    if(plan.save && file) downloadFile(file);
    if(plan.then==='intent'){ if(!androidShareText(title, text)) label='couldn\u2019t share'; }
    else if(plan.then==='copy'){
      try{ await navigator.clipboard.writeText(text); }catch(e){ label='couldn\u2019t share'; }
    }
    if(label) b.textContent=label;
    setTimeout(()=>{ if(b.textContent!==orig) b.textContent=orig; }, plan.save ? 3000 : 1800);
  }finally{
    b.removeAttribute('disabled');
  }
}

export type RematchHooks = {
  onSummary?: () => void
  onLeave?: () => void | Promise<void>
}

let rematchHooks: RematchHooks = {}

/** Installed by the hosted page. The LAN build leaves this empty, so the rematch
 *  keys stay hidden and Back to room just leaves.*/
export function setRematchHooks(hooks: RematchHooks | null): void {
  rematchHooks = hooks || {}
}

/** Open the game-over summary if it is not already open. An incoming offer has
 *  to land on a screen that has Accept, which lives on this pane.*/
/** Open the result screen. With `onlyIfOver` (an incoming rematch offer) it never falls back to
 *  the leaderboard: false when this page has not drawn game over yet, so the caller can retry.*/
export function openSummary(opts: { onlyIfOver?: boolean } = {}): boolean {
  const pane = $('summary-pane')
  if (pane && !pane.classList.contains('hidden')) return true
  if (opts.onlyIfOver && !st.LAST_VIEW?.state) return false
  const results = $('results')
  if (results) results.classList.add('hidden')
  void showSummary()
  return true
}

// After an online match the button is the room's Standings on ocdarts.com;
// after any other game it is this board's Leaderboards. '' = Leaderboards.
let standingsHref = '';
function paintBoardsButton(runId: unknown): void {
  standingsHref = onlineStandingsHref(runId, isHostedSession());
  setIconLabel($('summary-lb'), 'chart', standingsHref ? 'Standings' : 'Leaderboards');
}
function openStandings(): void {
  if (!isHostedSession()) { window.open(standingsHref, '_blank', 'noopener'); return }
  // Hosted: the same way out as Back to room, landing on the room's Standings.
  const href = standingsHref
  const go = () => { location.href = href }
  const leave = rematchHooks.onLeave
  if (!leave) { go(); return }
  Promise.resolve(leave()).then(go, go)
}

export function init(): void {
  $('summary-lb').onclick=()=>{
    if (standingsHref) { openStandings(); return }
    hideScreen('summary-pane'); showLeaderboard(st.MODE, st.GAMEOVER_MSG);
  };
  $('summary-close').onclick=()=>{ hideScreen('summary-pane'); };
  // Hosted: a finished online match ends in the room it came from.
  const room=$('summary-room');
  if(room){
    room.classList.toggle('hidden', !isHostedSession());
    room.onclick=()=>{
      const leave = rematchHooks.onLeave
      const go = () => { location.href = hostedRoomHref() }
      if (!leave) { go(); return }
      Promise.resolve(leave()).then(go, go)
    };
  }
  $('results').onclick=()=>{$('results').classList.add('hidden'); showSummary();};
  const onShare=(ev: Event)=>{ void shareRecap(ev.currentTarget as HTMLElement); };
  const s1=$('summary-share'); if(s1) s1.onclick=onShare;
  const s2=$('share'); if(s2) s2.onclick=onShare;

  // The next game from this result. Read before the ask: ending the game forgets it.
  const startFromResult=(shuffle: boolean)=>{
    const next=nextFromResult();
    if(!next?.game) return;
    const again={ launch: next.launch, game: next.game };
    confirmAbandonIfPlaying(async()=>{
      hideScreen('summary-pane');
      await startAgain(again, shuffle);
    });
  };
  const again=$('summary-play-again');
  if(again) again.onclick=()=>startFromResult(false);
  $('summary-play-shuffle').onclick=()=>startFromResult(true);
  const pick=$('summary-play-pick');
  if(pick) pick.onclick=()=>{
    const left=st.LAST_VIEW, toPlay=resultIsPlays(), gone=nextFromResult()?.people;
    confirmAbandonIfPlaying(()=>{
      if(toPlay){ returnToPlayHome(gone); return; }
      hideScreen('summary-pane');
      showStartPicker('', left);
    });
  };
}
