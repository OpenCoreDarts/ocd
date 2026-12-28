/**
 * Leaderboards: SMART FILTER layout — scope tabs, time row, games rail,
 * tag chips, and the Elo ladder.
 *
 * Moved VERBATIM out of main.ts. when() comes along because the leaderboard is
 * its only caller, and LB_SCOPE with it. Module-boundary edits:
 *   - LABELS / BOARD_LABELS moved to lib/labels (main and this pane both need them)
 *   - st.SETUP_START / st.SETUP_CLOCK_VARIANT / st.SETUP_CRICKET_VARIANT -> st.*, so the
 *     `typeof` guards keep reading the setup pane's last choice across the split
 *   - LB_GROUP_ID was already st.LB_GROUP_ID (settings writes it, this reads it)
*/

import { $, esc } from '../lib/dom'
import { hideScreen, showScreen } from '../app/panes'
import { boardErrorText, boardJson, req, usable } from '../lib/api'
import { st } from '../lib/state'
import { LABELS, BOARD_LABELS } from '../lib/labels'
import { lbMetric } from '../lib/lb_metric'
import { BIG_SCORES_MODE, bigScoresCell, bigScoresNote, hasPhotos, isBigScoresBoard } from '../lib/lb_big.ts'
import { openBigPhotos } from './big_photos'
import { isX01DartsBoard, x01AvgCells, X01_AVG_HEAD, recentFirst, tsMs, inWindow } from '../lib/lb_x01'
import { isMine, whoHtml } from '../lib/lb_me'
import { openSettings } from './settings'
import { openPlayerIdFor } from './users'
import { type GroupChoice, groupPickerShown, pickGroup } from '../lib/groups'
import { isHostedSession } from '../lib/online/hosted_player'
import { NO_STATS_SERVER, ladderEmptyText } from '../lib/detached_copy.ts'

let LB_SCOPE='board';     // dt_lb_scope / dt_lb_time are read by loadLbPrefs() on first open
const MS_PER_MIN = 60000, MIN_PER_HOUR = 60, MIN_PER_DAY = 1440, MIN_PER_WEEK = 10080;
function when(ts){
  // When a score was recorded — relative for anything recent,
  // an absolute date once it's older than a week. lib/lb_x01.tsMs reads every form a row time comes in.
  const t=tsMs(ts);
  if(!t) return '';
  const mins=(Date.now()-t)/MS_PER_MIN;
  if(mins < 1)    return 'just now';
  if(mins < MIN_PER_HOUR) return Math.round(mins)+'m ago';
  if(mins < MIN_PER_DAY)  return Math.round(mins/MIN_PER_HOUR)+'h ago';
  if(mins < MIN_PER_WEEK) return Math.round(mins/MIN_PER_DAY)+'d ago';
  return new Date(t).toLocaleDateString();
}

export function hideLeaderboard(){ hideScreen('lb-pane'); }
// ---- Leaderboards: SMART FILTER layout -------------------
// One content column (46em cap): scope tabs / time row anchored full-width of the COLUMN,
// games rail left, tag chips as the table's header strip, the table is the only scroller.
// Chip categories are independent axes (start ≠ out ≠ view). Your best row shows its TRUE rank
// below the top-10, plus a "your recent" strip. Elo lives under x01 + double-out, all-time.
const LBF={fam:'x01', start:501, out:'do', xview:'runs',
         clockv:'any', cricketv:'score',
         time:'all'};
let _lbPrefsLoaded=false;
function loadLbPrefs(){
  // At first open, not at module evaluation: storage can throw (private mode, blocked site
  // data) and an import-time throw would take the whole UI down with it.
  if(_lbPrefsLoaded) return; _lbPrefsLoaded=true;
  try{ LB_SCOPE=localStorage.getItem('dt_lb_scope')||'board'; }catch(e){ /* storage blocked (private mode, site data off): the in-memory default stands*/ }
  try{ LBF.time=localStorage.getItem('dt_lb_time')||'all'; }catch(e){ /* storage blocked (private mode, site data off): the in-memory default stands*/ }
}
function savePref(k, v){ try{ localStorage.setItem(k, v); }catch(e){ /* storage blocked: the choice still applies to this page, it just is not remembered*/ } }
let LB_FROM_GAME=false;   // LB_GROUP_ID → st.LB_GROUP_ID (shared with panes/settings)
// The Group tab's choices: the selected player's groups, the
// board's own, and (not on a club board) the game's other players'. The last one viewed is kept.
let LB_GROUPS: GroupChoice[]=[];
function lastGroup(): string { try{ return localStorage.getItem('dt_lb_group')||''; }catch(e){ return ''; } }
function selectedPlayer(): string { return (($('name') as HTMLInputElement).value||'').trim(); }
async function loadGroupChoices(){
  const players=[...st.CURRENT_PLAYERS].join(',');
  const d=await req<{ groups?: GroupChoice[], default?: string | null }>('/leaderboard/groups?player='
    +encodeURIComponent(selectedPlayer())+'&players='+encodeURIComponent(players));
  if(!d) return;                       // the board did not answer: keep what the tab shows
  LB_GROUPS=d.groups||[];
  const h=pickGroup({groups: LB_GROUPS, default: d.default}, lastGroup());
  const g=LB_GROUPS.find(x=>x.hash===h);
  st.LB_GROUP_ID=h; st.LB_GROUP_NAME=g ? g.name : '';
}
function paintGroupPicker(){
  const box=$('lb-groups');
  const show=LB_SCOPE==='group' && groupPickerShown(LB_GROUPS);
  box.classList.toggle('hidden', !show);
  box.innerHTML='';
  if(!show) return;
  for(const g of LB_GROUPS){
    const b=_lbBtn(esc(g.name), g.hash===st.LB_GROUP_ID, ()=>{
      st.LB_GROUP_ID=g.hash; st.LB_GROUP_NAME=g.name; savePref('dt_lb_group', g.hash); lbGo();
    });
    b.setAttribute('role','tab');
    b.dataset.group=g.hash;
    if(g.board) b.title='this board\u2019s group: every game here counts for it';
    box.appendChild(b);
  }
}
/** The ⚙ on the Group tab: the selected player's Player ID screen, where their groups are joined and
 *  left. The hosted page has no Player ID screen: there it opens Settings as before.*/
function openGroupGear(){
  const who=selectedPlayer();
  if(isHostedSession() || !who){
    hideLeaderboard(); openSettings();
    setTimeout(()=>{const g=$('settings-groups'); if(g) g.scrollIntoView({block:'center'});},50);
    return;
  }
  void openPlayerIdFor(who, ()=>{ lbGo(); });
}
const LB_FAMS=['x01','around_the_clock','cricket','count_up','around_the_world','bobs_27','shanghai','shanghai_hit','hs3','treble20','treble20_until','group_builder','jdc','checkout','finishing50','checkout_routes','bermuda'];
// shanghai_hit is its OWN family, not a view of shanghai: an instant win truncates the game, so
// its points can never compare with a played-out total. Points rank one board, darts the other.
const LB_FAM_LABEL={x01:'X01',around_the_clock:'Clock',cricket:'Cricket',checkout_routes:'Routes',treble20_until:'T20 until',group_builder:'Group Builder',
  // the two read "Shanghai" and "Shanghai!" side by side — say what each one ranks
  shanghai:'Shanghai · points',shanghai_hit:'Shanghai! · fewest darts'};
function lbFamFromMode(mode){
  if(!mode) return LBF.fam;
  if(mode==='match501'){LBF.xview='elo';LBF.out='do';return 'x01';}
  if(mode==='x01_finish'){LBF.xview='finish';return 'x01';}
  if(isBigScoresBoard(mode)){LBF.xview='big';return 'x01';}
  if(mode.startsWith('x01')){
    LBF.xview='runs';
    const m=mode.match(/^x01(?:_(\d+))?(_so)?$/);
    if(m){LBF.start=m[1]?+m[1]:(typeof st.SETUP_START!=='undefined'?st.SETUP_START:501); LBF.out=m[2]?'so':'do';}
    return 'x01';
  }
  if(mode==='bobs_27_reach') return 'bobs_27';
  if(mode==='cricket_noscore'){LBF.cricketv='noscore';return 'cricket';}
  if(mode==='around_the_clock'){LBF.clockv=(typeof st.SETUP_CLOCK_VARIANT!=='undefined'&&st.SETUP_CLOCK_VARIANT)||LBF.clockv;return 'around_the_clock';}
  if(mode==='cricket'){LBF.cricketv=(typeof st.SETUP_CRICKET_VARIANT!=='undefined'&&st.SETUP_CRICKET_VARIANT)||LBF.cricketv;return 'cricket';}
  return LB_FAMS.includes(mode)?mode:LBF.fam;
}
function lbMode(){
  if(LBF.fam==='x01'){
    if(LBF.xview==='finish') return 'x01_finish';
    if(LBF.xview==='big') return BIG_SCORES_MODE;
    if(LBF.xview==='elo') return 'match501';
    return (LBF.start===501&&LBF.out==='do')?'x01':('x01_'+LBF.start+(LBF.out==='so'?'_so':''));
  }
  if(LBF.fam==='bobs_27') return 'bobs_27_reach';   // reach-then-points; the old points board stays as history
  return LBF.fam;
}
function lbTag(){
  if(LBF.fam==='around_the_clock') return 'variant:'+LBF.clockv;
  if(LBF.fam==='cricket') return 'variant:'+LBF.cricketv;
  return '';
}
function lbTimeCut(){
  const n=new Date();
  if(LBF.time==='week'){const d=new Date(n); d.setDate(d.getDate()-((d.getDay()+6)%7)); d.setHours(0,0,0,0); return d.getTime()/1000;}
  if(LBF.time==='month') return new Date(n.getFullYear(),n.getMonth(),1).getTime()/1000;
  if(LBF.time==='year') return new Date(n.getFullYear(),0,1).getTime()/1000;
  return 0;
}
function _lbBtn(label,on,fn,cls?){const b=document.createElement('button');
  if(cls) b.className=cls;
  b.classList.toggle('on',!!on);
  b.innerHTML=label; b.onclick=fn; return b;}
function lbRenderChrome(){
  const sc=$('lb-scope'); sc.innerHTML='';
  const scopes=[['board','Local'],['group','Group'],['global','Global']];
  for(const [k,lab] of scopes){
    let html=lab;
    // Prefer the local group label over a bare hash fragment — the hash is a
    // passphrase fingerprint, not something a player should read as their identity.
    if(k==='group'){
      const tag = st.LB_GROUP_NAME
        ? st.LB_GROUP_NAME
        : (st.LB_GROUP_ID ? ('#'+st.LB_GROUP_ID.slice(0,4)) : '');
      html = lab + ' <span class="lb-gear">' + (tag ? (esc(tag) + ' ') : '') + '⚙</span>';
    }
    const b=_lbBtn(html, LB_SCOPE===k, ()=>{LB_SCOPE=k;savePref('dt_lb_scope',k);lbGo();});
    if(k==='group'){
      // the gear opens the selected player's Player ID screen (their groups) without also
      // switching scope
      (b.querySelector('.lb-gear') as HTMLElement).onclick=(ev)=>{ev.stopPropagation();openGroupGear();};
    }
    sc.appendChild(b);
  }
  const tm=$('lb-time'); tm.innerHTML='';
  const elo=(LBF.fam==='x01'&&LBF.xview==='elo');
  for(const [k,lab] of [['all','All-time'],['year','Year'],['month','Month'],['week','Week']])
    tm.appendChild(_lbBtn(lab, !elo&&LBF.time===k,
      elo?()=>{}:()=>{LBF.time=k;savePref('dt_lb_time',k);lbGo();},
      elo?'off':''));
  const gm=$('lb-games'); gm.innerHTML='';
  for(const f of LB_FAMS)
    gm.appendChild(_lbBtn(LB_FAM_LABEL[f]||LABELS[f]||f, f===LBF.fam, ()=>{LBF.fam=f;lbGo();}));
  const tr=$('lb-tags'); tr.innerHTML='';
  if(LBF.fam==='x01'){
    for(const st of [170,301,501,701])
      tr.appendChild(_lbBtn(''+st, LBF.xview==='runs'&&LBF.start===st, ()=>{LBF.xview='runs';LBF.start=st;lbGo();}));
    tr.appendChild(_lbBtn('Double-out', LBF.xview==='runs'&&LBF.out==='do', ()=>{LBF.xview='runs';LBF.out='do';lbGo();}));
    tr.appendChild(_lbBtn('Straight-out', LBF.xview==='runs'&&LBF.out==='so', ()=>{LBF.xview='runs';LBF.out='so';lbGo();}));
    tr.appendChild(_lbBtn('🎯 Highest Finish', LBF.xview==='finish', ()=>{LBF.xview='finish';lbGo();}, 'lb-extra'));
    tr.appendChild(_lbBtn('180s', LBF.xview==='big', ()=>{LBF.xview='big';lbGo();}, 'lb-extra'));
    if(LBF.out==='do')     // Elo is defined on double-out play only
      tr.appendChild(_lbBtn('⚔ Elo', LBF.xview==='elo', ()=>{LBF.xview='elo';lbGo();}, 'lb-extra'));
  } else if(LBF.fam==='around_the_clock'){
    tr.appendChild(_lbBtn('All', LBF.clockv==='any', ()=>{LBF.clockv='any';lbGo();}));
    tr.appendChild(_lbBtn('Doubles', LBF.clockv==='doubles', ()=>{LBF.clockv='doubles';lbGo();}));
  } else if(LBF.fam==='cricket'){
    for(const [k,lab] of [['score','Score'],['noscore','No score'],['cutthroat','Cut-throat']])
      tr.appendChild(_lbBtn(lab, LBF.cricketv===k, ()=>{LBF.cricketv=k;lbGo();}));
  }
  const crumb=document.createElement('span'); crumb.className='lb-crumb';
  const m=lbMode();
  const timeLab={all:'All-time',year:'Year',month:'Month',week:'Week'}[LBF.time];
  crumb.textContent=(BOARD_LABELS[m]||LABELS[m]||m)
    +(LBF.fam==='around_the_clock'?(' · '+(LBF.clockv==='any'?'All':'Doubles')):'')
    +(LBF.fam==='cricket'?(' · '+({score:'Score',noscore:'No score',cutthroat:'Cut-throat'}[LBF.cricketv])):'')
    +(m==='match501'?'':' · '+timeLab);
  tr.appendChild(crumb);
}
let _lbSub='';
function lbGo(){ showLeaderboard(null, _lbSub); }
// `who` is HTML (callers esc() the name, then may append the reviewed badge); names on the
// Group/Global boards are free text submitted by OTHER rigs, so they must never arrive raw.
// `cols` (optional): extra number cells between the name and the value — the X01 averages.
function _lbCols(cols?: string[]){
  return (cols||[]).map(c=>'<span class="lb-col">'+esc(c)+'</span>').join('');
}
/** A row of the 180s board with a 180 opens the photos of its 180s.*/
function _bigTap(li: HTMLElement, e, keys: Record<string, string>){
  li.classList.add('lb-tap');
  li.setAttribute('role','button');
  li.tabIndex=0;
  const name=String(e.player||e.player_id||'');
  const open=()=>{ void openBigPhotos({name, player: String(e.player_id||e.player||''),
    playerKey: e.player_key || keys[name.trim().toLowerCase()] || undefined,
    scope: LB_SCOPE, group: LB_SCOPE==='group' ? (st.LB_GROUP_ID||undefined) : undefined,
    since: lbTimeCut() || undefined}); };
  li.onclick=open;
  li.onkeydown=(ev)=>{ if(ev.key==='Enter'||ev.key===' '){ ev.preventDefault(); open(); } };
}
function _lbRow(rank, who, when_, val, me, cols?: string[]){
  const li=document.createElement('li');
  li.className='lb-row'+(me?' lb-me':'');
  li.innerHTML='<span class="lb-rank">'+rank+'</span><span class="lb-who">'+who
    +'<small>'+when_+'</small></span>'+_lbCols(cols)+'<b>'+val+'</b>';
  return li;
}
/** The column titles over an X01 board: its averages, then what the board ranks by.*/
function _lbHead(cols: string[], valTitle: string){
  const li=document.createElement('li');
  li.className='lb-row lb-head';
  li.innerHTML='<span class="lb-rank"></span><span class="lb-who"></span>'+_lbCols(cols)+'<b>'+esc(valTitle)+'</b>';
  return li;
}
export async function showLeaderboard(mode, sub?){
  loadLbPrefs();
  if(mode){ LBF.fam=lbFamFromMode(mode); LB_FROM_GAME=!!sub; }
  _lbSub=sub||'';
  lbRenderChrome();
  $('lb-newgame').classList.toggle('hidden', !LB_FROM_GAME);
  showScreen('lb-pane');
  await loadGroupChoices();
  lbRenderChrome();
  paintGroupPicker();
  const ol=$('lb-list'); ol.innerHTML='<li class="lb-empty">loading…</li>';
  const m=lbMode();
  if(m==='match501'){                                   // Elo ladder: rating, not best runs
    const d=await req<{ entries?: any[], keys?: Record<string, string>, offline?: boolean }>('/elo'); ol.innerHTML=''; $('lb-sub').textContent=sub||'';
    const entries=(d&&d.entries)||[];
    const ekeys=(d&&d.keys)||{};
    if(!entries.length) ol.innerHTML='<li class="lb-empty">'+esc(ladderEmptyText(!!(d&&d.offline)))+'</li>';
    entries.forEach((e,i)=>{
      const hot=[...st.CURRENT_PLAYERS].some(n=>isMine(e, n, ekeys));
      ol.appendChild(_lbRow(i+1, whoHtml(e), when(e.ts),
        esc(e.rating)+' <small style="color:rgb(var(--c-ink-faint))">('+esc(e.wins)+'–'+esc(e.losses)+')</small>', hot));
    });
    return;
  }
  const tag=lbTag();
  const big=isBigScoresBoard(m);
  // The 180s count is windowed BY THE BOARD (it counts darts, a row has no single time).
  const grp=(LB_SCOPE==='group' && st.LB_GROUP_ID) ? ('&group='+encodeURIComponent(st.LB_GROUP_ID)) : '';
  const out=await boardJson('/leaderboard?mode='+encodeURIComponent(m)+'&scope='+encodeURIComponent(LB_SCOPE)
                    +(tag?('&tag='+encodeURIComponent(tag)):'')+(big?('&since='+lbTimeCut()):'')+grp+'&limit=500');
  const d=usable(out) ? out.body : null;
  if(!d) $('msg').textContent=boardErrorText(out);       // what req() said; the list says more below
  ol.innerHTML='';
  ol.classList.toggle('lb-cols', isX01DartsBoard(m));
  if(d&&d.group) st.LB_GROUP_ID=d.group;
  if(!d && LB_SCOPE==='group'){
    $('lb-sub').textContent='';
    // Only the server's own answer means "no group" (routes/social.py: 400 'no group joined
    // on this board'). A board that did not answer is not a board without a group.
    ol.innerHTML = out.status===400
      ? '<li class="lb-empty">no group yet — tap ⚙ on the Group tab to join one</li>'
      : '<li class="lb-empty">could not load the group board — '+esc(boardErrorText(out))+'</li>';
    return;
  }
  if(d&&d.offline){
    $('lb-sub').textContent=sub||'';
    ol.innerHTML='<li class="lb-empty">'+esc(NO_STATS_SERVER)+'</li>';
    return;
  }
  let entries=((d&&d.entries)||[]).filter(e=>(e.player||'').toLowerCase()!=='player')
                                   .map((e,i)=>({...e, rank:i+1}));
  const cut=lbTimeCut();
  if(cut && !big){ entries=inWindow(entries, cut); }
  const me=(($('name') as HTMLInputElement).value||'').trim().toLowerCase();
  // "you" by ID key when central filed the row under one (two players may share a name), else by name
  const keys: Record<string, string>=(d&&d.keys)||{};
  const mineAll=entries.filter(e=>isMine(e, me, keys));
  $('lb-sub').textContent = big ? bigScoresNote(LB_SCOPE) : (sub ? (sub+(mineAll.length?(' · 🏆 your best: '+lbMetric(m,mineAll[0].metric)):'')) : '');
  if(!entries.length){
    ol.innerHTML='<li class="lb-empty">no scores yet'+(cut?' in this window':'')+' — be the first!</li>';
    return;
  }
  const TOP=10;
  // The X01 boards rank by darts and show the leg's averages beside them.
  const avgs=isX01DartsBoard(m);
  const cols=(e)=>avgs ? x01AvgCells(e.details) : undefined;
  if(avgs) ol.appendChild(_lbHead(X01_AVG_HEAD, 'darts'));
  for(const e of entries.slice(0,TOP)){
    const li=_lbRow(e.rank, whoHtml(e)+(e.verified?' <span title="reviewed">✓</span>':''),
                          when(e.ts)+(e.pending?' · uploading':''), esc(big?bigScoresCell(e):lbMetric(m,e.metric)),
                          [...st.CURRENT_PLAYERS].some(n=>isMine(e, n, keys)), cols(e));
    if(big && hasPhotos(e)) _bigTap(li, e, keys);
    ol.appendChild(li);
  }
  const myBest=mineAll[0];
  if(myBest && myBest.rank>TOP){                        // your TRUE rank, even at #201
    ol.insertAdjacentHTML('beforeend','<li class="lb-gap">⋯</li>');
    const li=_lbRow(myBest.rank, whoHtml(myBest), when(myBest.ts), esc(big?bigScoresCell(myBest):lbMetric(m,myBest.metric)), true, cols(myBest));
    if(big && hasPhotos(myBest)) _bigTap(li, myBest, keys);
    ol.appendChild(li);
  }
  if(mineAll.length && !big){                           // your recent runs on THIS board (a count has no runs)
    const recent=recentFirst<(typeof mineAll)[number]>(mineAll,3);
    ol.insertAdjacentHTML('beforeend',
      '<li class="lb-rhead">your recent — this board</li>'
      +recent.map(e=>'<li class="lb-rrow"><span>'+esc(big?bigScoresCell(e):lbMetric(m,e.metric))
        +'<small style="opacity:.5;margin-left:8px">'+when(e.ts)+'</small>'
        +(avgs?'<small style="opacity:.7;margin-left:12px">'+X01_AVG_HEAD.map((h,i)=>esc(h)+' '+esc(cols(e)![i])).join(' · ')+'</small>':'')
        +'</span>'
        +'<span>#'+e.rank+'</span></li>').join(''));
  }
}

export function init(): void {
  $('lb').onclick=()=>showLeaderboard(st.MODE);
  $('lb-close').onclick=hideLeaderboard;
  $('lb-newgame').onclick=()=>{
    // Same abandon gate as in-game New game (0.9.25).
    const left=st.MODE ? st.VIEW : null;      // opened from a start screen, no game is being left
    import('./start').then(m=>{
      m.confirmAbandonIfPlaying(()=>{
        hideLeaderboard()
        m.showStartPicker('', left)
      })
    })
  };
  $('show-lb').onclick=()=>showLeaderboard('count_up');
}
