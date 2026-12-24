/** Bull-off panel copy — thin compat wrapper around the unified opening view.
 *
 * Callers and tests that import `bulloffLines` keep working; new
 * code should prefer `openingLines` from `opening_view.ts`.
*/
export type { OpeningView as BullView, OpeningLines as BullLines } from './opening_view.ts'
export { bulloffLines } from './opening_view.ts'
