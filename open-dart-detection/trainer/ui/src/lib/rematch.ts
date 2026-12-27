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
const PER_PLAYER = ['players', 'double_in', 'double_out', 'start', 'stats_off', 'numbers'] as const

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

/** The game on the board, as a stored one names it: the mode and who plays. A solo game's state
 *  carries no player list, so the view's own player is the one.*/
export type ShownGame = { mode?: string | null; players?: unknown }

export function shownGame(v: { mode?: string | null; player?: string | null; state?: any } | null | undefined): ShownGame | null {
  if (!v) return null
  const p = v.state && Array.isArray(v.state.players) && v.state.players.length ? v.state.players : (v.player ? [v.player] : [])
  return { mode: v.mode, players: p }
}

/** Is this stored game the one shown? The order may have moved, so only who plays counts.*/
export function isThatGame(g: LastGame | null, shown: ShownGame | null | undefined): g is LastGame {
  if (!g || !shown || !shown.mode || g.mode !== shown.mode) return false
  const key = (p: unknown) => (Array.isArray(p) ? p : []).map(x => String(x || '').trim().toLowerCase()).sort().join('|')
  return key(g.players) === key(shown.players)
}

/** Which stored game 🔁 starts again. A tablet keeps one last game for Trainer and one for Play, so
 *  a game from one tab never fills the other's cards. The one that IS the game on the board wins;
 *  when both or neither are, the tab the game was started from decides.*/
export function tabToRepeat(
  stored: { trainer: LastGame | null; play: LastGame | null },
  from: string,
  shown: ShownGame | null | undefined,
): 'trainer' | 'play' {
  const t = isThatGame(stored.trainer, shown), p = isThatGame(stored.play, shown)
  if (t !== p) return p ? 'play' : 'trainer'
  return from === 'play' ? 'play' : 'trainer'
}
