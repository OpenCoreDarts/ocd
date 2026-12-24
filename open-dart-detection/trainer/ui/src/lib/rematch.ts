/** 🔁 with several players: the next game starts with the next player.
 *
 * Pressing replay in an unranked multiplayer game
 * should change the starting order — "P1 macht den 3., P2 fängt an und P3 macht den zweiten".
 * 🔁 used to replay the stored game verbatim, so the same player started every time.
 *
 * The order moves up by one: [P1, P2, P3] -> [P2, P3, P1]. What belongs to a player moves with
 * them. Left alone: a solo game (nothing to rotate) and a ranked match (it decides its own
 * start, by coin or bull-off). Pure — the caller starts the game.
*/
export type LastGame = { mode: string; players: string[]; cfg?: Record<string, unknown> | null }

/** Config entries that are one value PER PLAYER, in player order. Named, not guessed: a
 *  two-player Checkout Routes game also has a two-element `routes` list that is NOT per player.*/
const PER_PLAYER = ['players', 'double_out', 'start', 'stats_off'] as const

const up = <T>(a: T[]): T[] => a.length > 1 ? [...a.slice(1), a[0]] : a

export function isRanked(g: LastGame): boolean {
  return g.mode === 'match501' ? (g.cfg?.ranked !== false) : g.cfg?.ranked === true
}

export function nextRematch(g: LastGame): LastGame {
  const n = Array.isArray(g.players) ? g.players.length : 0
  if (n < 2 || isRanked(g)) return g
  const cfg: Record<string, unknown> = { ...(g.cfg || {}) }
  for (const k of PER_PLAYER) {
    const v = cfg[k]
    if (Array.isArray(v) && v.length === n) cfg[k] = up(v)
  }
  return { mode: g.mode, players: up(g.players), cfg }
}
