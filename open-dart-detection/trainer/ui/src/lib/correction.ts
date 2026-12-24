/**
 * Whose correction style applies: the style of the player
 * whose dart is being corrected, else the tablet's own. A player's style is stored on their roster row
 * (POST /roster/correction); the tablet's stays in localStorage (lib/prefs) and is the fallback. The
 * hosted page always uses its own stored value: it is a different device. Pure: no DOM, no state bag.
*/
export type CorrPrefs = { style: string; confirm: string }

const norm = (n: unknown): string => String(n ?? '').trim().toLowerCase()

/** A stored value the board can use, or null.*/
export function validCorrection(p: unknown): CorrPrefs | null {
  const o = p as { style?: unknown; confirm?: unknown } | null
  if (!o) return null
  const style = o.style, confirm = o.confirm
  if ((style !== 'tap' && style !== 'crosshair') || (confirm !== 'timeout' && confirm !== 'button')) return null
  return { style, confirm }
}

/** normalised name → the player's own style, from GET /roster's rows.*/
export function correctionMap(rows: ReadonlyArray<{ name?: string; correction?: unknown }>): Record<string, CorrPrefs> {
  const out: Record<string, CorrPrefs> = {}
  for (const r of rows) {
    const c = validCorrection(r.correction)
    if (c && r.name) out[norm(r.name)] = c
  }
  return out
}

export function correctionFor(thrower: string | null | undefined, byPlayer: Record<string, CorrPrefs>,
                              tablet: CorrPrefs, hosted: boolean): CorrPrefs {
  if (hosted || !thrower) return tablet
  return validCorrection(byPlayer[norm(thrower)]) || tablet
}

type ViewLike = {
  player?: string | null
  state?: { display_current_player?: string | null; current_player?: string | null } | null
  preview_state?: { display_current_player?: string | null; current_player?: string | null } | null
} | null | undefined

/** The thrower of the darts on screen: the DISPLAY thrower (the seat rotates on the third dart while
 *  the darts still stand), the current one from a board that does not send it, the game's player for
 *  one player. In batch review the preview state is the one on screen.*/
export function viewThrower(v: ViewLike, batch = false): string | null {
  if (!v) return null
  const s = (batch && v.preview_state) ? v.preview_state : v.state
  return (s && (s.display_current_player || s.current_player)) || v.player || null
}
