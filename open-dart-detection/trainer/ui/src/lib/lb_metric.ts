// How a leaderboard row's metric reads. Most boards show the number as it is; Bob's 27 ranks by
// how far you got, then points, so its row is reached*10000 + points (trainer/games/bobs_27.py)
// and reads "D15 · −3" — or "F · 437" for a played-out run.
const BOBS_REACH_SCALE=10000, BOBS_FINISHED=22;

export function lbMetric(mode:string, m:any):string{
  if(mode!=='bobs_27_reach'||typeof m!=='number') return m;
  const r=Math.floor((m+BOBS_REACH_SCALE/2)/BOBS_REACH_SCALE), pts=Math.round(m-r*BOBS_REACH_SCALE);
  const at=r>=BOBS_FINISHED?'F':(r===21?'Bull':'D'+r);
  return at+' · '+(pts<0?'−'+(-pts):pts);
}
