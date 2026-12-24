/** A Pressure game's result line and its forfeit. Pure,
 *  no DOM. The board writes every word (trainer/stats/pressure.py); this only decides the tone —
 *  `ok` when the stake was met, `warn` when it was missed — and whether the forfeit's practice may
 *  be offered here, by the same rule as every other practice button (lib/drill_offer).*/
import { offerDrill, type Drill } from './drill_offer.ts'

export type PressureView = { text: string; passed: boolean; cls: string; forfeit: Drill | null }

export function pressureView(p: unknown, bound: boolean, hosted: boolean): PressureView | null {
  const r = p as { text?: unknown; passed?: unknown; forfeit?: { drill?: unknown } } | null | undefined
  if (!r || typeof r.text !== 'string' || !r.text) return null
  const passed = r.passed === true
  return {
    text: r.text,
    passed,
    cls: passed ? 'bg-ok-soft text-ok-text' : 'bg-warn-soft text-warn-text',
    forfeit: passed ? null : offerDrill(r.forfeit && r.forfeit.drill, bound, hosted),
  }
}
