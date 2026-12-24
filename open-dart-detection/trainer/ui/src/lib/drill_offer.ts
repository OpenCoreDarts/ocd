/** The practice button under an X01 result's diagnosis line. Pure, no DOM.
 *
 * The board picks the drill and writes the button's words (trainer/stats/diagnosis.py): an
 * existing mode with a config its own setup screen can show. This only decides whether this page
 * may offer it: only where "New game" opens the picker. On the hosted page games start from the
 * room and the way on is Back to room; during an online match the board is held
 * (lib/online/online_session.newGameAction).
*/
import { newGameAction } from './online/online_session.ts'

export type Drill = { mode: string; label: string; config: Record<string, unknown> }

export function drillOffer(diagnosis: unknown, bound: boolean, hosted: boolean): Drill | null {
  const d = diagnosis as { text?: unknown; drill?: unknown } | null
  if (!d || !d.text) return null
  return offerDrill(d.drill, bound, hosted)
}

/** The same offer for a drill the board attached elsewhere: the weakest double of a drill's
 *  result. Same words, same rule for where it may be offered.*/
export function offerDrill(drill: unknown, bound: boolean, hosted: boolean): Drill | null {
  const dr = drill as { mode?: unknown; label?: unknown; config?: unknown } | null | undefined
  if (!dr) return null
  const { mode, label, config } = dr
  if (typeof mode !== 'string' || !mode || typeof label !== 'string' || !label) return null
  if (newGameAction(bound, hosted) !== 'start-picker') return null
  return { mode, label, config: { ...((config && typeof config === 'object') ? config as Record<string, unknown> : {}) } }
}
