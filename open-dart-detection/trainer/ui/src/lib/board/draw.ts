// @ts-nocheck — verbatim-moved board code.
// Its 23 errors are all setAttribute(name, <number>), which is valid JS: the DOM
// coerces. Annotating them would mean editing code that was deliberately moved
// unchanged to preserve the measured SM-T510 jank fixes. Drop this pragma when the
// file is intentionally typed — not before.
/** Board drawing — segments, highlights, markers.*/
import { $ } from '../dom'
import { st } from '../state'
import { SECTOR_ORDER, localScore, fmtScore } from '../score'
import { bd, NS } from './owned'
import { ang, P, wedge } from './geometry'
import { invalidateBake } from './raster'
import { themeColor } from '../theme'

/** Filled by draw() — sector number text nodes for highlightTarget.*/
export const numNodes: Record<string | number, SVGTextElement> = {}

/** Wired from main: setVisitTotal lives in app/visit, above lib. Unbound = a loud Error.*/
let _hooks: { setVisitTotal: (s: string) => void } | null = null
export function wireDrawHooks(h: { setVisitTotal: (s: string) => void }): void {
  _hooks = h
}
function _setVisitTotal(s: string): void {
  if (!_hooks) throw new Error('draw hooks not bound (main.ts wireDrawHooks)')
  _hooks.setVisitTotal(s)
}

export function drawSegments(){            // tinted segments + colored D/T rings + region labels (for the zoom)
  // fill-opacity, not element opacity. On some tablets Vector mode drew a line
  // across the board while these shapes used element opacity.
  // They are fill-only, so the pixels are the same. Do not pass the alpha through
  // themeColor(): it drops alpha on the hex board tokens.
  const segs=$('segs');
  const OB=st.G.outer_bull_mm,TI=st.G.triple_inner_mm,TO=st.G.triple_outer_mm,DI=st.G.double_inner_mm,DO=st.G.double_outer_mm;
  const ob=document.createElementNS(NS,'circle');   // 25-ring: solid green
  ob.setAttribute('r',OB);ob.setAttribute('cx',0);ob.setAttribute('cy',0);
  ob.setAttribute('fill',themeColor('board-bed-green'));ob.setAttribute('fill-opacity','0.3');segs.appendChild(ob);
  const ib=document.createElementNS(NS,'circle');   // inner bull: solid red
  ib.setAttribute('r',st.G.inner_bull_mm);ib.setAttribute('cx',0);ib.setAttribute('cy',0);
  ib.setAttribute('fill',themeColor('board-bed-red'));ib.setAttribute('fill-opacity','0.4');segs.appendChild(ib);
  for(let i=0;i<20;i++){
    const ac=ang(i), n=SECTOR_ORDER[i], alt=(i%2===0);
    if(!alt){const w=document.createElementNS(NS,'path'); w.setAttribute('d',wedge(OB,DO,ac));  // 19-family beds are the LIGHT ones (20's are dark)
      w.setAttribute('fill',themeColor('board-bed-light')); w.setAttribute('fill-opacity','0.14'); segs.appendChild(w);}
    for(const [r1,r2] of [[DI,DO],[TI,TO]]){               // double + triple rings, subtle red/green
      const rw=document.createElementNS(NS,'path'); rw.setAttribute('d',wedge(r1,r2,ac));
      rw.setAttribute('fill',alt?themeColor('board-bed-red'):themeColor('board-bed-green')); rw.setAttribute('fill-opacity','0.25'); segs.appendChild(rw);}
    for(const [r,txt] of [[(DI+DO)/2,'D'+n],[(TO+DI)/2,''+n],[(TI+TO)/2,'T'+n],[(OB+TI)/2,''+n]]){
      const [lx,ly]=P(r,ac); const t=document.createElementNS(NS,'text');
      t.setAttribute('x',lx);t.setAttribute('y',ly);t.setAttribute('fill',themeColor('board-label'));t.setAttribute('fill-opacity','0.4');
      t.setAttribute('font-size','5');t.setAttribute('text-anchor','middle');t.setAttribute('dominant-baseline','middle');
      t.textContent=txt; segs.appendChild(t);}
  }
}

export function draw(){
  drawSegments();
  const rings=$('rings'), wires=$('wires'), nums=$('numbers');
  for(const r of [st.G.double_outer_mm,st.G.double_inner_mm,st.G.triple_outer_mm,st.G.triple_inner_mm,st.G.outer_bull_mm,st.G.inner_bull_mm]){
    const c=document.createElementNS(NS,'circle');
    c.setAttribute('r',r);c.setAttribute('cx',0);c.setAttribute('cy',0);
    c.setAttribute('fill','none');c.setAttribute('stroke',themeColor('board-wire'));c.setAttribute('stroke-width','0.8');
    rings.appendChild(c);
  }
  for(let i=0;i<20;i++){
    const a=(90-18*i-9)*Math.PI/180;
    const [x,y]=P(st.G.double_outer_mm,a);
    const [bx,by]=P(st.G.outer_bull_mm,a);               // wires stop at the 25-ring (real boards do)
    const l=document.createElementNS(NS,'line');
    l.setAttribute('x1',bx);l.setAttribute('y1',by);l.setAttribute('x2',x);l.setAttribute('y2',y);
    l.setAttribute('stroke',themeColor('board-wire'));l.setAttribute('stroke-width','0.5');wires.appendChild(l);
    const [nx,ny]=P(188,ang(i));
    const t=document.createElementNS(NS,'text');
    t.setAttribute('x',nx);t.setAttribute('y',ny);t.setAttribute('fill',themeColor('board-num'));
    t.setAttribute('class','board-num');t.setAttribute('font-size','13');t.setAttribute('text-anchor','middle');t.textContent=SECTOR_ORDER[i];
    nums.appendChild(t); numNodes[SECTOR_ORDER[i]]=t;
  }
  // The static groups were just rebuilt (new geometry / calibration), so any baked bitmap of them
  // is stale. Re-bake HERE rather than at each call site — draw() is the one thing that changes it.
  invalidateBake();
}


export function targetLabel(target, ring){        // "D20" | "T20" | "7" | "50" | null (no target this game)
  if(target==null) return null;
  if(target==='Bull') return '50';
  return (ring==='double'?'D':ring==='triple'?'T':'')+target;
}

export function highlightTarget(target, ring){
  for(const n in numNodes)numNodes[n].setAttribute('fill',themeColor('board-num'));
  const tg=$('tgt'), tf=$('tgt-fill'); tg.style.display='none'; tf.style.display='none';
  if(target==null) return;
  if(target==='Bull'){                              // doubles -> just the red centre (50); else whole bull
    // Fill-only, left on element opacity with the other highlights. A line that
    // remains only while the target is the bull is this circle.
    tg.setAttribute('cx',0);tg.setAttribute('cy',0);
    tg.setAttribute('r', ring==='double' ? st.G.inner_bull_mm : st.G.outer_bull_mm);
    tg.setAttribute('fill',themeColor('accent-text'));tg.setAttribute('stroke','none');tg.setAttribute('opacity','0.4');
    tg.style.display=''; return;
  }
  if(target==='Double' || target==='Triple'){       // "any double/triple" (Bermuda) — the WHOLE ring
    const dbl = target==='Double';
    const r1 = dbl ? st.G.double_inner_mm : st.G.triple_inner_mm;
    const r2 = dbl ? st.G.double_outer_mm : st.G.triple_outer_mm;
    tg.setAttribute('cx',0); tg.setAttribute('cy',0);
    tg.setAttribute('r', (r1+r2)/2);                // an annulus, drawn as one thick stroked circle
    tg.setAttribute('fill','none');
    tg.setAttribute('stroke',themeColor('accent-text')); tg.setAttribute('stroke-width', r2-r1);
    tg.setAttribute('opacity','0.45');
    tg.style.display=''; return;
  }
  const node=numNodes[target];
  if(node) node.setAttribute('fill',themeColor('accent-text'));
  const i=SECTOR_ORDER.indexOf(target); if(i<0) return;
  let r1,r2;                                          // double ring / triple ring / whole segment
  if(ring==='double'){r1=st.G.double_inner_mm;r2=st.G.double_outer_mm;}
  else if(ring==='triple'){r1=st.G.triple_inner_mm;r2=st.G.triple_outer_mm;}
  else {r1=st.G.outer_bull_mm;r2=st.G.double_outer_mm;}
  tf.setAttribute('d', wedge(r1, r2, ang(i))); tf.style.display='';
}


let _hlKey = ''                               // last bed drawn into #seg-hl (skip same-bed rewrites)
export function highlightSeg(x,y){            // fill the BED under (x,y) — T20 vs S20 vs D20, bull vs 25
  const hl=$('seg-hl'), r=Math.hypot(x,y), G=st.G;   // (check the bed changes, not the label)
  if(r>G.double_outer_mm){hl.style.display='none';_hlKey='';return;}
  let a=Math.atan2(y,x)*180/Math.PI, idx=((Math.round((90-a)/18))%20+20)%20;
  let r1,r2;
  if(r<=G.inner_bull_mm){r1=0;r2=G.inner_bull_mm;idx=-1;}
  else if(r<=G.outer_bull_mm){r1=G.inner_bull_mm;r2=G.outer_bull_mm;idx=-1;}
  else if(r<=G.triple_inner_mm){r1=G.outer_bull_mm;r2=G.triple_inner_mm;}
  else if(r<=G.triple_outer_mm){r1=G.triple_inner_mm;r2=G.triple_outer_mm;}
  else if(r<=G.double_inner_mm){r1=G.triple_outer_mm;r2=G.double_inner_mm;}
  else {r1=G.double_inner_mm;r2=G.double_outer_mm;}
  const key=idx+'|'+r1;
  if(key===_hlKey && hl.style.display!=='none') return;   // per-drag-frame caller: write only on bed change
  _hlKey=key;
  let d;
  if(idx<0){                                  // bull / 25-ring: full circle, ring cut out by evenodd
    const c=(R)=>'M '+R+' 0 A '+R+' '+R+' 0 1 0 '+(-R)+' 0 A '+R+' '+R+' 0 1 0 '+R+' 0 Z ';
    d=c(r2)+(r1>0?c(r1):'');
  } else d=wedge(r1,r2,ang(idx));
  hl.setAttribute('d',d); hl.style.display='';
}


export function placeMarker(x,y){
  const m=$('marker'); m.style.display=''; m.setAttribute('cx',x); m.setAttribute('cy',-y);
  _setVisitTotal('🎯 '+fmtScore(localScore(x,y))); highlightSeg(x,y);
}

/** Closest to the Pin: show/hide the theme-token crosshair at board-mm (y up → SVG y down).*/
export function setPinMark(mm: { x: number; y: number } | null | undefined): void {
  const g = $('pin-mark')
  if (!g) return
  if (!mm || !Number.isFinite(mm.x) || !Number.isFinite(mm.y)) {
    g.style.display = 'none'
    return
  }
  g.setAttribute('transform', 'translate(' + mm.x + ' ' + (-mm.y) + ')')
  g.style.display = ''
}



