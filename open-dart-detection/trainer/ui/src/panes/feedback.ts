/**
 * "Something's wrong" feedback: the screen as it was AT THE MOMENT it went
 * wrong, plus a JSON snapshot of what the UI was showing.
 *
 * Moved VERBATIM out of main.ts. Two module-boundary edits:
 *   LAST_CALIB -> st.LAST_CALIB and orientK -> st.orientK. Both are written by
 *   panes that still live in main (calibrate / orient) and read by clientState()
 *   here, so they belong on the shared bag rather than crossing back as imports.
*/

import { picStats } from '../lib/online/pic_stats'
import { $ } from '../lib/dom'
import { hideScreen, showScreen } from '../app/panes'
import { getView, homeOpen } from '../app/views'
import { boardJson, req } from '../lib/api'
import { st } from '../lib/state'
import { themeColor } from '../lib/theme'
import { boardFetch } from '../lib/transport'
import { camerasFeedbackSnap, captureCamerasEvidence } from './cameras'
import { isHostedSession } from '../lib/online/hosted_player'
import { finishLink } from '../lib/feedback_reports'
import { discardVoice, init as initVoice, resetVoice, voiceForReport, voiceSent } from './voice'
import { openReports } from './reports'

// ocdarts.com's board page reaches this board through a relay that refuses /feedback on
// purpose (a report carries rig health) and caps a request at
// 15 KiB, less than one screenshot. The page used to say "it will retry when the rig
// is back online", which was never going to happen.
export const HOSTED_FEEDBACK_NOTE =
  'Sent through ocdarts.com to your board, which forwards it like a report from the tablet — '
  + 'with its rig id, never your account.'
// A board whose hosted plugin is too old cannot take the relay (the hub answers
// 409 bridge_too_old); the old advice is the fallback for exactly that board.
export const HOSTED_FEEDBACK_OLD_BRIDGE =
  'This board is too old to take feedback from the hosted page — update the board, '
  + 'or send from the tablet at the board.'

/** The hub route that relays a report to the seated board (hosted pages only).*/
export function hostedFeedbackHref(pathname: string = location.pathname): string {
  const id = pathname.split('/').filter(Boolean).pop() || ''
  return '/api/matches/' + encodeURIComponent(id) + '/feedback'
}

// --- feedback: "something's wrong", with the screen they were actually looking at ----------------
// The screenshot is taken BEFORE the dialog opens — a picture of the feedback form is worthless; the
// point is the board and the scores AT THE MOMENT it went wrong.

// No screenshot library: clone the live DOM, inline the computed styles, and rasterize through
// an SVG foreignObject. If any of that fails we still send the BOARD, which is the half that
// matters, and the state JSON regardless.
// Every computed property that DIFFERS is copied, not a hand-kept list: the list lagged the layout
// (the score panel's grid areas, the dart marks' SVG fill/stroke), so a shared game-over picture
// had a blank panel.

// Copying EVERY property of EVERY element froze the tablet for 15 s.
// The SM-T510 game screen is ~1,400 elements x ~600 properties = 18.7 MB of inline style; the
// style copy alone took 13.9 s of one main-thread task and the 23.5 MB SVG another 3 s to decode
// (measured on the tablet, Chrome 158 = its WebView). Three cuts, together ~2 s and ~2 MB:
//   1. an element with display:none is dropped from the clone with everything under it (the
//      hidden panes are most of the DOM; they never draw);
//   2. a property is written only when its value differs from the browser default for that tag —
//      read once per tag from a BLANK iframe (a sandbox inside this document inherits the page's
//      own font and colour, which then looked like defaults and were dropped: serif text);
//   3. ...or differs from the parent's value: an inherited property set back to its default under
//      a parent that changed it (black text in a white-text box) must still be written.
// Widths are always written: `border-style:solid` with a 0 width matches the default width (0
// without a style), so it was dropped, and the clone then drew a medium 3 px border round every
// element that has one.
const _ALWAYS=/^(border-(top|right|bottom|left)-width|outline-width|column-rule-width)$/;
type _Defaults = { get(el: Element): Record<string, string> }
function _defaults(): { d: _Defaults; done: () => void }{
  const fr=document.createElement('iframe');
  fr.setAttribute('aria-hidden','true');
  fr.style.cssText='position:absolute;width:0;height:0;border:0;visibility:hidden';
  document.body.appendChild(fr);
  const fd=fr.contentDocument!, fw=fr.contentWindow!;
  fd.open(); fd.write('<!DOCTYPE html><html><body></body></html>'); fd.close();
  const cache=new Map<string, Record<string, string>>();
  const SVG='http://www.w3.org/2000/svg';
  return {
    d:{ get(el){
      const ns=el.namespaceURI||'http://www.w3.org/1999/xhtml', key=ns+'|'+el.localName;
      let out=cache.get(key);
      if(!out){
        const inSvg=ns===SVG && el.localName!=='svg';
        const host=inSvg ? fd.body.appendChild(fd.createElementNS(SVG,'svg')) : fd.body;
        const e=host.appendChild(fd.createElementNS(ns,el.localName));
        const cs=fw.getComputedStyle(e); out={};
        for(let i=0;i<cs.length;i++) out[cs[i]]=cs.getPropertyValue(cs[i]);
        e.remove(); if(inSvg) host.remove();
        cache.set(key,out);
      }
      return out;
    } },
    done(){ fr.remove(); },
  };
}
/** Copy the live styles onto the clone; drop what never draws; collect the rasters to inline as
 *  [live, clone] pairs (read off the walk itself, so a dropped subtree cannot shift a pairing).*/
function _inline(src: Element, dst: Element, defs: _Defaults, parent: CSSStyleDeclaration | null,
                 rasters: [Element, Element][]): void{
  const cs=getComputedStyle(src);
  if(cs.display==='none'){ dst.remove(); return; }
  const base=defs.get(src); let css='';
  for(let i=0;i<cs.length;i++){
    const k=cs[i];
    if(k.startsWith('transition') || k.startsWith('animation')) continue;   // motion means nothing in a still
    const v=cs.getPropertyValue(k);
    if(!v) continue;
    if(v!==base[k] || _ALWAYS.test(k) || (parent && parent.getPropertyValue(k)!==v)) css+=k+':'+v+';';
  }
  dst.setAttribute('style',css);
  const tag=src.localName;
  if(tag==='img' || tag==='image') rasters.push([src,dst]);
  const s=Array.from(src.children), d=Array.from(dst.children);
  for(let i=0;i<s.length && i<d.length;i++) _inline(s[i],d[i],defs,cs,rasters);
}
const _XLINK='http://www.w3.org/1999/xlink';
const _FETCH_TIMEOUT_MS=1200;   // per element — see the bounded-time invariant below
// the board raster (#board-baked, an SVG <image> whose href is a blob: object URL —
// see lib/board/raster.ts bakeBoard()) serialises fine as TEXT, but does not RENDER once copied
// into the detached SVG document _rasterize() builds below. The precise mechanism: an SVG decoded
// via <img>/new Image() runs in the spec's restricted "image" processing mode, which forbids that
// SVG from loading ANY external subresource it references — this is not a blob:-URL scoping quirk
// and not blob:-specific either; a same-origin absolute path (the calibration overlay <img>s) is
// disallowed there exactly the same way. Either way the browser paints its broken-image glyph —
// which is exactly the giant placeholder a 's screenshot showed, with the SVG
// target-wedge overlay (pure vector shapes, no external resource, unaffected by this restriction)
// drawn correctly on top of it.

// Fix: fetch the resource from the LIVE document — where the restricted mode does not apply and a
// blob: URL / same-origin path both resolve normally — and rewrite the CLONE's href/src to the
// resulting data: URI before serialising. Never the live DOM. The href is read off the LIVE
// element at fetch time: a re-bake during the capture revokes the old blob: URL (a later capture came back with the glyph again), and the live element already holds the new one.

// Only rendered rasters reach this list: _inline drops every display:none subtree (hideCalib()
// hides #calib-pane by class, so #calib-body's camera-overlay <img>s used to be fetched and
// inlined at full resolution for a pane nobody could see).

// INVARIANT: captureScreen() must always settle in bounded time. Before this fix the capture made
// zero network calls; a per-element fetch that never settles (rig gone dark mid-capture) would
// otherwise leave Promise.all — and so openFb() — pending forever: clicking Feedback would do
// nothing, with no error and no way out. Every fetch below carries its own AbortController with a
// _FETCH_TIMEOUT_MS deadline, cleared on settle; a timeout lands in the same catch as any other
// fetch failure, so the worst case is still "that one element keeps its original (unrenderable)
// href, same broken-image outcome as pre-fix" — never a hang.
async function _inlineRasters(rasters: [Element, Element][]){
  await Promise.all(rasters.map(async([liveEl,el])=>{
    const isSvgImage=el.localName==='image';    // SVG <image href>, not HTML <img src>
    const attr=(e: Element)=>isSvgImage ? (e.getAttribute('href')||e.getAttributeNS(_XLINK,'href')) : e.getAttribute('src');
    const href=attr(liveEl)||attr(el);
    if(!href || href.indexOf('data:')===0) return;
    const ctrl=new AbortController();
    const deadline=setTimeout(()=>ctrl.abort(),_FETCH_TIMEOUT_MS);
    try{
      const res = href.startsWith('/')
        ? await boardFetch(href, { signal: ctrl.signal })
        : await fetch(href, { signal: ctrl.signal });  // not-a-board-path: blob:/http: URL taken from the live DOM
      const blob=await res.blob();
      const dataUrl=await new Promise<string>((resolve,reject)=>{
        const fr=new FileReader();
        fr.onload=()=>resolve(String(fr.result));
        fr.onerror=()=>reject(fr.error);
        fr.readAsDataURL(blob);
      });
      if(isSvgImage){ el.setAttribute('href',dataUrl); el.setAttributeNS(_XLINK,'href',dataUrl); }
      else el.setAttribute('src',dataUrl);
    }catch(e){ /* fetch failure OR the deadline abort() above — either way leave the clone's
                  original href, same broken-image outcome as pre-fix for THAT element only*/ }
    finally{ clearTimeout(deadline); }
  }));
}
/** A file as a data: URL, or null when it does not arrive in time (see the invariant above).*/
async function _dataUrl(url: string): Promise<string | null>{
  const ctrl=new AbortController();
  const deadline=setTimeout(()=>ctrl.abort(),_FETCH_TIMEOUT_MS);
  try{
    const res=await fetch(url, { signal: ctrl.signal });  // not-a-board-path: a font file of this page, from its own stylesheet
    if(!res.ok) return null;
    const blob=await res.blob();
    return await new Promise<string>((resolve,reject)=>{
      const fr=new FileReader();
      fr.onload=()=>resolve(String(fr.result));
      fr.onerror=()=>reject(fr.error);
      fr.readAsDataURL(blob);
    });
  }catch(e){ return null; }
  finally{ clearTimeout(deadline); }
}
let _FACES: string | null=null;
/** The page's font faces with their files inside. The picture is a document of its own that may
 *  load nothing (see above), so without them every score falls back to a system font, and a line
 *  that fits in the page's face is cut short. A face whose file is missing is left out.*/
async function _fontFaces(): Promise<string>{
  if(_FACES!==null) return _FACES;
  let whole=true;
  const faces: Promise<string>[]=[];
  for(const sheet of Array.from(document.styleSheets)){
    let rules: CSSRule[]=[];
    try{ rules=Array.from(sheet.cssRules); }catch(e){ continue; }   // a sheet this page may not read
    for(const rule of rules){
      if(!(rule instanceof CSSFontFaceRule)) continue;
      const m=/url\(\s*["']?([^"')]+)["']?\s*\)/.exec(rule.style.getPropertyValue('src'));
      if(!m) continue;
      faces.push((async()=>{
        const data=m[1].startsWith('data:') ? m[1] : await _dataUrl(new URL(m[1], sheet.href||location.href).href);
        if(!data){ whole=false; return ''; }
        const d=['font-family','font-style','font-weight','unicode-range']
          .map(k=>[k,rule.style.getPropertyValue(k)]).filter(([,v])=>v).map(([k,v])=>k+':'+v+';').join('');
        return '@font-face{'+d+'src:url("'+data+'") format("woff2");}';
      })());
    }
  }
  const css=(await Promise.all(faces)).join('');
  if(whole) _FACES=css;                               // a file that failed is asked for again next time
  return css;
}
async function _rasterize(node: Element, w: number, h: number){
  const clone=node.cloneNode(true) as Element;
  const rasters: [Element, Element][]=[];
  const defs=_defaults();
  try{ _inline(node,clone,defs.d,node.parentElement ? getComputedStyle(node.parentElement) : null,rasters); }
  finally{ defs.done(); }
  const [faces]=await Promise.all([_fontFaces(), _inlineRasters(rasters)]);
  const html=new XMLSerializer().serializeToString(clone);
  const svg='<svg xmlns="http://www.w3.org/2000/svg" width="'+w+'" height="'+h+'">'
    +'<defs><style><![CDATA['+faces+']]></style></defs>'
    +'<foreignObject width="100%" height="100%">'
    +'<div xmlns="http://www.w3.org/1999/xhtml" style="width:'+w+'px;height:'+h+'px;background:'+themeColor('app')+'">'
    +html+'</div></foreignObject></svg>';
  const img=new Image();
  img.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(svg);
  await img.decode();
  const c=document.createElement('canvas'); c.width=w; c.height=h;
  const cx=c.getContext('2d')!; cx.fillStyle=themeColor('app'); cx.fillRect(0,0,w,h); cx.drawImage(img,0,0);
  return c.toDataURL('image/png').split(',')[1];      // base64, no data: prefix
}
export async function captureScreen(root?: HTMLElement | null){
  if(root){
    const r=root.getBoundingClientRect();
    try{
      return await _rasterize(root,
        Math.min(Math.max(1, Math.ceil(r.width)), 1600),
        Math.min(Math.max(1, Math.ceil(r.height)), 1600));
    }catch(e){ return null; }
  }
  // A modal is the thing they are complaining about — capture IT, at its own size. Rasterizing
  // document.body clamps to 900px wide, which silently cut cam2 out of every orientation report
  // (the modal's three 200px camera previews sit at x=480-1120 on a wide screen).
  
  // Cameras pane: the three feeds + results rarely fit in the tablet viewport (user scrolls).
  // A viewport raster would miss cam0/cam1 when they have scrolled to the landmark card —
  // captureCamerasEvidence() builds a labelled full stack + the last drift/verify numbers.
  const camPane=$('cameras-pane');
  if(camPane && !camPane.classList.contains('hidden')){
    try{
      const pack=await captureCamerasEvidence();
      if(pack) return pack;
    }catch(e){ /* composite failed (feeds not loaded yet): the pane raster below covers it*/ }
    // fall through to a pane raster if the composite failed (feeds not yet loaded)
  }
  for(const id of ['summary-pane','orient-pane','calib-pane','cameras-pane']){
    const p=$(id);
    if(p && !p.classList.contains('hidden')){
      const r=p.getBoundingClientRect();
      try{ return await _rasterize(p, Math.min(Math.ceil(r.width),1600), Math.min(Math.ceil(r.height),1400)); }
      catch(e){ /* this pane would not rasterize: try the next open one, then the screen*/ }
    }
  }
  // Do not clamp width: landscape on a tablet is ~1280–1920, and a 900px cap
  // cropped the right-hand menu out of every game-screen report.
  const w=Math.max(1, window.innerWidth||430), h=Math.min(window.innerHeight||900,1600);
  try{ return await _rasterize(document.body,w,h); }
  catch(e){
    try{ return await _rasterize(document.getElementById('board-svg')!.parentElement!,w,Math.min(h,w)); }
    catch(e2){ return null; }                          // no picture; the state JSON still goes
  }
}
function clientState(){
  // What the UI was SHOWING — so a report can be read without guessing what they saw.
  // Local snap (not `st`) — st is the app state bag from lib/state.ts.
  const snap: any={ready:$('ready').textContent, score:$('gscore').textContent, info:$('ginfo').textContent,
          visit_total:$('dart-score').textContent, msg:$('msg').textContent,
          warn:$('drift').textContent, mode:st.MODE, plan:st.PLAN, held_n:st.HELD_N, rev:st.REV,
          slots:[...document.querySelectorAll('#darts button')].map(b=>(b as HTMLElement).innerText.replace(/\n/g,' ')),
          url:location.href, screen:[window.innerWidth,window.innerHeight]};
  snap.pictures=picStats();   // what this page did with the opponent's pictures (lib/online/pic_stats)
  if(!$('calib-pane').classList.contains('hidden')) snap.calib=st.LAST_CALIB;
  if(!$('orient-pane').classList.contains('hidden')) snap.orient=Object.assign({},st.orientK);
  // Cameras viewer: full drift + landmark verify payloads (and per-feed mode). The screenshot
  // is a labelled stack of all three overlays; this JSON is the machine-readable twin.
  // Stats: which view the report is about (a player or the whole board, and the mode picked).
  if($('stats-pane') && !$('stats-pane').classList.contains('hidden')){
    const sel=$('stats-player-sel') as HTMLSelectElement|null;
    snap.stats={title:$('stats-title')?.textContent||'', player:sel?sel.value:'',
                mode:(document.querySelector('#stats-body select') as HTMLSelectElement|null)?.value||''};
  }
  if($('cameras-pane') && !$('cameras-pane').classList.contains('hidden')){
    snap.cameras=camerasFeedbackSnap();
  }
  if(onHome()) snap.home=getView();   // the score and mode above are then those of the last game
  return snap;
}
/** Is one of the start page's views the open screen? Its bottom bar shows there and nowhere else.*/
const onHome=()=>!!$('home-bar') && !$('home-bar').classList.contains('hidden');
let _SHOT=null, _STATE=null;   // LAST_CALIB → st.LAST_CALIB (written by the calibrate pane)
let _SAY='msg';                // the status line of the screen the report was opened from
/** Can a report leave this board at all? Only a plain "no" counts: an older board, or one that does
 *  not answer within a moment, gets the form, and Send still says what happened.*/
async function canSend(): Promise<boolean>{
  if(isHostedSession()) return true;                   // that page reached the board through ocdarts.com
  const gone=new AbortController(), t=setTimeout(()=>gone.abort(), 1500);
  const out=await boardJson<{ connected?: boolean }>('/feedback/connected', { signal: gone.signal });
  clearTimeout(t);
  return !(out.ok && out.body && out.body.connected===false);
}
let _opening=false;
/** One at a time: a second tap while the board is asked would clear the first words typed and
 *  photograph this screen instead of the one the report is about.*/
async function openFb(){
  if(_opening) return;
  _opening=true;
  try{ await openForm(); } finally{ _opening=false; }
}
async function openForm(){
  if(!$('claim-pane').classList.contains('hidden')){
    alert('Finish the player-ID step first — no screenshots while your words are on screen.');
    return;                       // hard refusal: the ceremony must never be captured
  }
  $('fb-msg').textContent=''; ($('fb-text') as HTMLInputElement).value='';
  if(!await canSend()){ showPart('offline'); showScreen('fb-pane'); return; }
  showDone(null);
  void resetVoice();
  // Quick snap is for the tablet at the board: its words are added on a PC on the board's Wi-Fi.
  // A hosted page reaches the board through ocdarts.com, which never serves that page.
  const quickOk=!isHostedSession();
  $('fb-quick').classList.toggle('hidden', !quickOk);
  $('fb-quick-note').classList.toggle('hidden', !quickOk);
  _STATE=clientState();                                // capture BOTH before anything covers the screen
  // The thanks waits on the page under Calibrate, Cameras and Statistics: the start page or the game.
  _SAY=homeOpen() ? 'msg-start' : 'msg';
  $('fb-shot-note').textContent='(capturing…)';
  $('fb-preview').classList.add('hidden');
  _SHOT=await captureScreen();                         // <-- the screen as it is RIGHT NOW
  showScreen('fb-pane');
  if(isHostedSession()) $('fb-msg').textContent=HOSTED_FEEDBACK_NOTE;
  if(_SHOT){ $('fb-shot-note').textContent='';
             ($('fb-preview') as HTMLInputElement).src='data:image/png;base64,'+_SHOT;
             $('fb-preview').classList.remove('hidden'); }
  else { $('fb-shot-note').textContent='(not available)'; ($('fb-shot') as HTMLInputElement).checked=false; }
  $('fb-text').focus();
}
function hideFb(){ void discardVoice(); hideScreen('fb-pane'); }

/** The one card the screen shows. Only the form has something to send.*/
function showPart(part: 'form' | 'done' | 'offline'){
  $('fb-text').closest('.su-card')?.classList.toggle('hidden', part!=='form');
  for(const id of ['fb-send','fb-quick']) $(id).classList.toggle('hidden', part!=='form');
  $('fb-done').classList.toggle('hidden', part!=='done');
  $('fb-offline').classList.toggle('hidden', part!=='offline');
  $('fb-close').textContent=part==='done' ? 'Done' : 'Cancel';
}

/** After a quick snap the screen stays, showing the reference and where to finish it, and its
 *  way out reads Done. null puts the form back.*/
function showDone(ref: string | null){
  const done=ref!==null;
  showPart(done ? 'done' : 'form');
  if(done){
    $('fb-done-ref').textContent='#'+ref;
    const link=finishLink(location.origin);
    const a=$('fb-done-link') as HTMLAnchorElement;
    a.textContent=link; a.href=link;
    // On this tablet the link opens Your reports in place. Following it would change only the
    // hash, which the back-key handling reads as Back and closes this screen.
    a.onclick=e=>{ e.preventDefault(); void openReports(); };
  }
}

export function init(): void {
  $('fb').onclick=openFb;
  $('home-fb').onclick=openFb;                             // the start page: something is wrong before a game runs
  $('calib-fb').onclick=openFb;
  $('orient-fb').onclick=openFb;
  const cfb=$('cam-fb'); if(cfb) cfb.onclick=openFb;       // cameras pane — drift/verify + all feeds
  const sfb=$('summary-fb'); if(sfb) sfb.onclick=openFb;
  const tfb=$('stats-fb'); if(tfb) tfb.onclick=openFb;     // stats: report a confusing figure where it is 
  const lfb=$('lb-fb'); if(lfb) lfb.onclick=openFb;        // leaderboards (there was none)   // report a bad stat from the game-over recap
  $('fb-close').onclick=hideFb;
  $('fb-send').onclick=()=>submit(false);
  $('fb-quick').onclick=()=>submit(true);
  initVoice();
}

/** The board has no server for reports: say so, and name the public page that takes them. The text
 *  stays in the box, to copy. */
function showNoServer(url: string | undefined): void{
  const msg=$('fb-msg');
  msg.textContent='This board is not connected to a server, so the report stays here.';
  if(!url || !url.startsWith('https://')) return;
  const a=document.createElement('a');
  a.href=url; a.target='_blank'; a.rel='noopener noreferrer'; a.className='underline';
  a.textContent=url.slice('https://'.length);
  msg.append(' You can post it at ', a, '.');
}

async function submit(quick: boolean): Promise<void>{
    const text=($('fb-text') as HTMLInputElement).value.trim();
    const voice=await voiceForReport();
    if(!text && !quick && !voice.audio_b64 && !voice.board_mic){ $('fb-msg').textContent='say what went wrong, even one line — or send a Quick snap'; return; }
    $('fb-msg').textContent='sending…'; ($('fb-send') as HTMLInputElement).disabled=true;
    ($('fb-quick') as HTMLButtonElement).disabled=true;
    const body: any={text, quick, ...voice, player:(($('name') as HTMLInputElement).value||'').trim()||undefined, client:_STATE};
    if(($('fb-shot') as HTMLInputElement).checked && _SHOT) body.screenshot_b64=_SHOT;
    let v: { ok?: boolean; no_central?: boolean; report_url?: string; held?: string; code?: string; detail?: string; ref?: string } | null;
    if(isHostedSession()){
      // ocdarts.com: the hub relays the report to the seated board (hub route
      // /api/matches/<id>/feedback), stripped of the account — the tunnel refuses /feedback.
      try{
        const r=await fetch(hostedFeedbackHref(),{method:'POST',credentials:'same-origin',  // not-a-board-path: dart-room hub relay, same-origin, not the board
          headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
        v=await r.json().catch(()=>null);
        if(r.status===409 && v && v.code==='bridge_too_old'){ ($('fb-send') as HTMLInputElement).disabled=false; ($('fb-quick') as HTMLButtonElement).disabled=false; $('fb-msg').textContent=HOSTED_FEEDBACK_OLD_BRIDGE; return; }
        if(r.status===403 && v && v.code==='at_board'){ ($('fb-send') as HTMLInputElement).disabled=false; ($('fb-quick') as HTMLButtonElement).disabled=false; $('fb-msg').textContent=String(v.detail || 'Send feedback from the tablet at the board while a PIN is set.'); return; }
        if(!r.ok && !(v && v.ok)) v=null;
      }catch{ v=null; }
    }else{
      v=await req<{ ok?: boolean; no_central?: boolean; report_url?: string; held?: string; ref?: string }>('/feedback',{method:'POST',headers:{'Content-Type':'application/json'},
                                     body:JSON.stringify(body)});
    }
    ($('fb-send') as HTMLInputElement).disabled=false;
    ($('fb-quick') as HTMLButtonElement).disabled=false;
    const tag=v && v.ref ? ' (#'+v.ref+')' : '';
    if(v && v.ok) voiceSent();
    if(v && v.ok && quick && v.ref){
      $('fb-msg').textContent=v.held ? 'Saved on this board; it goes out once ocdarts.com accepts this board again.' : '';
      showDone(v.ref);
    }
    else if(v && v.ok && v.held){ hideFb(); $(_SAY).textContent='✓ thanks — saved on this board'+tag+'. It goes out once ocdarts.com accepts this board again (see the red line on the scoreboard).'; }
    else if(v && v.ok){ hideFb(); $(_SAY).textContent='✓ thanks — feedback sent'+tag; }
    else if(v && v.no_central) showNoServer(v.report_url);
    else $('fb-msg').textContent=isHostedSession()
      ? 'could not reach your board through ocdarts.com — try again, or send from the tablet at the board'
      : 'could not send — it will retry when the rig is back online';
}
