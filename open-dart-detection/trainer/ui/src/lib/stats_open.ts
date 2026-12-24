/** Which player the Stats page opens on. Pure, no DOM.
 *
 * The player picked on the home, when they have a finished game on this board; else the whole
 * board (where the Detection card lives), which stays one tap away in the selector either way.
 * The unnamed player and a name the board does not know open the whole board. On the hosted page
 * the board's per-player Stats are not relayed, so it always opens the whole board.
*/
export type StatsPlayer = { player: string; finished?: number }

export function statsOpensOn(active: string | null | undefined, players: StatsPlayer[],
                             hosted: boolean): string | null {
  const name = (active || '').trim().toLowerCase()
  if (hosted || name.length < 3 || name === 'player') return null
  const row = players.find(p => p.player === name)
  return row && (row.finished || 0) > 0 ? row.player : null
}
