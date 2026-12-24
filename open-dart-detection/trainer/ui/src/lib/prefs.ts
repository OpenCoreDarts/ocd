/**
 * Correction prefs (client-only): how a tap corrects a dart, and how a crosshair edit
 * is confirmed. The core loop (app/) and the board (lib/board) both read them, so they
 * live here, below both; panes/settings owns only the UI that changes them.
 * See
*/
import { st } from './state'
import { correctionFor, viewThrower, type CorrPrefs } from './correction.ts'
import { isHostedSession } from './online/hosted_player'

export function loadCorrectionPrefs(){
  let style='tap', confirm='timeout';
  try{
    style = localStorage.getItem('dt_correction_style') || 'tap';
    confirm = localStorage.getItem('dt_correction_confirm') || 'timeout';
  }catch(e){ /* storage blocked (private mode, site data off): the in-memory default stands*/ }
  // GLIDE MIGRATION. Glide is no longer offered (its native-scroll panning came with Chrome's
  // directional scroll lock — the orthogonal snap, which no CSS disables; raster does the same job
  // without surrendering the gesture). It maps to 'crosshair', NOT to raster: glide was already a
  // crosshair style, the same CORRECTION mode differing only in pan driver, and this preserves
  // what the user actually chose. Dropping it from the validator WITHOUT this line would
  // silently land them on 'tap' — a different correction mode — and their crosshair would vanish.
  const stored=style;
  if(style==='glide') style='crosshair';
  if(style!=='tap' && style!=='crosshair') style='tap';
  if(confirm!=='timeout' && confirm!=='button') confirm='timeout';
  // PERSIST the migration, so the stored value becomes canonical instead of re-migrating on every
  // load and leaving a dead 'glide' in localStorage forever.
  if(style!==stored){ try{ saveCorrectionPrefs({style, confirm}); }catch(e){ /* migration retries next load*/ } }
  return {style, confirm};
}
export function saveCorrectionPrefs(p){
  try{
    localStorage.setItem('dt_correction_style', p.style);
    localStorage.setItem('dt_correction_confirm', p.confirm);
  }catch(e){ /* storage blocked: the choice still applies to this page, it just is not remembered*/ }
}
// The tablet's own style: the fallback for a player who set none.
st.CORR_TABLET = loadCorrectionPrefs();   // {style, confirm}

/** st.CORR = the style of the thrower whose darts are on screen, else the tablet's. Writing it
 *  writes the tablet's own value (Settings → Correction). No latch for an open crosshair edit: the
 *  thrower on screen changes only at a takeout, a new throw or a committed visit, and each of those
 *  already ends the edit (app/poll.ts, app/actions.ts cancelCrosshairEdit).*/
Object.defineProperty(st, 'CORR', {
  configurable: true, enumerable: true,
  get(): CorrPrefs {
    return correctionFor(viewThrower(st.VIEW, st.BATCH), st.PLAYER_CORRECTION, st.CORR_TABLET,
                                  isHostedSession())
  },
  set(v: CorrPrefs) { st.CORR_TABLET = v },
})

/** Crosshair correction style (vs tap). loadCorrectionPrefs has already folded a stored
 *  'glide' into 'crosshair', so this is the only style test there is.*/
export const isXhair = ()=> st.CORR.style==='crosshair';
