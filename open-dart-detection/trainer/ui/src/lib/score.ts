/** Pure score display / point helpers. No DOM.*/
import { st } from './state.ts'
import type { BoardGeometry } from './types'

export interface Hit {
  score: string
  sector: number | null
  bounce?: boolean
}

export function fmtScore(h){
  // DISPLAY ONLY. Canonical score strings ("MISS","BULL","S20",...) never change — pts() and every
  // comparison keep working. A bounce shows as BO (a real dart that left, not a bad aim);
  // a miss keeps its sector as M11 so the player sees WHERE it went. The M is enough —
  // writing "Miss" next to a number that will be read anyway wastes the slot (v16).
  // Inner bull is 50 — do not write Bull (v16).
  if(h==null) return '';
  if(typeof h==='string'){
    if(h==='BOUNCE') return 'BO';
    if(h==='MISS') return 'M';
    if(h==='BULL' || h==='bull 50') return '50';
    if(h==='bull 25') return '25';
    return h;
  }
  if(h.bounce) return 'BO';
  if(h.score==='MISS') return (h.sector!=null && h.sector!=='') ? ('M'+h.sector) : 'M';
  if(h.score==='BULL') return '50';
  return h.score;
}
export function segmentPoints(s){ if(s==='BULL')return 50; if(s==='25')return 25; if(!s||s==='MISS')return 0;
  return ({S:1,D:2,T:3}[s[0]]||1)*(parseInt(s.slice(1),10)||0); }
export const SECTOR_ORDER = [20,1,18,4,13,6,10,15,2,17,3,19,7,16,8,11,14,9,12,5] as const

/** A tap beyond the model's input extent is kept for stats but recorded as a label only (MISS, no
 *  position lesson). False when the server has not said where that edge is (older servers).*/
export function isLabelOnly(x: number, y: number, G: BoardGeometry | null): boolean {
  const lim = G?.label_only_beyond_mm
  if(!lim) return false
  return Math.hypot(x, y) > lim
}

export const LABEL_ONLY_NOTICE = 'Outside the board only “miss” is recorded'

/** Score of a board-mm point under the ONE board geometry (st.G, from GET /board-geometry).
 *  null until that geometry has loaded — there is nothing to score against yet.*/
export function localScore(x,y){
  const G = st.G;
  if(!G) return null;
  const r=Math.hypot(x,y);
  if(r<=G.inner_bull_mm)return'BULL'; if(r<=G.outer_bull_mm)return'25';
  const a=Math.atan2(y,x)*180/Math.PI; const idx=((Math.round((90-a)/18))%20+20)%20; const s=SECTOR_ORDER[idx];
  if(r<=G.triple_inner_mm)return'S'+s; if(r<=G.triple_outer_mm)return'T'+s;
  if(r<=G.double_inner_mm)return'S'+s; if(r<=G.double_outer_mm)return'D'+s; return'MISS';
}
