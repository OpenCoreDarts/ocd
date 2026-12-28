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
 *  carries no player list, so the view's own player is the one. `opening`: the throws that decide
 *  who starts are on the board, and they do not name the game they open.*/
export type ShownGame = { mode?: string | null; players?: unknown; opening?: boolean }

/** What this file reads of a board view.*/
export type BoardView = { mode?: string | null; player?: string | null; run_id?: unknown; state?: any; tournament?: unknown }

/** An online match, also after it ended and the board let go of it.*/
export const isOnlineRun = (runId: unknown): boolean => /^online-/.test(String(runId || ''))

export function shownGame(v: BoardView | null | undefined): ShownGame | null {
  if (!v) return null
  const p = v.state && Array.isArray(v.state.players) && v.state.players.length ? v.state.players : (v.player ? [v.player] : [])
  return { mode: v.mode, players: p, ...(v.state?.opening_phase ? { opening: true } : {}) }
}

/** Is this stored game the one shown? The order may have moved, so only who plays counts.*/
export function isThatGame(g: LastGame | null, shown: ShownGame | null | undefined): g is LastGame {
  if (!g || !shown || !shown.mode || (!shown.opening && g.mode !== shown.mode)) return false
  const key = (p: unknown) => (Array.isArray(p) ? p : []).map(x => String(x || '').trim().toLowerCase()).sort().join('|')
  return key(g.players) === key(shown.players)
}

/** Play's own party modes: Play's also with one player (trainer/stats/recent.py PLAY_ONLY_MODES).*/
export const PLAY_ONLY = new Set(['party501', 'gotcha', 'killer', 'tictactoe', 'golf', 'pin_sniper', 'beat_score', 'scram'])

export type GameOwner = 'trainer' | 'play' | 'tournaments'

/** Which start screen a game belongs to; the first rule that fits decides. It only ever moves a game
 *  TO Play: a drill started from a Play result stays Play's, so a board locked on Play asks no guest
 *  for the PIN there. Null = no game may start from this page (an online match, the hosted page):
 *  the caller keeps to the view it was started from.*/
export function ownerOfGame(g: {
  canStart: boolean; launchedFrom: string; tournament: boolean; mode: string; players: number
}): GameOwner | null {
  if (!g.canStart) return null
  if (g.launchedFrom === 'tournaments' || g.tournament) return 'tournaments'
  if (g.players > 1 || PLAY_ONLY.has(g.mode)) return 'play'
  return g.launchedFrom === 'play' ? 'play' : 'trainer'
}

/** The same for a board view. Null also when the view shows no game.*/
export function ownerFromView(v: BoardView | null | undefined, launchedFrom: string, canStart: boolean): GameOwner | null {
  const shown = shownGame(v)
  if (!v || !shown || !shown.mode) return null
  return ownerOfGame({
    canStart: canStart && !isOnlineRun(v.run_id), launchedFrom, tournament: !!v.tournament, mode: shown.mode, players: (shown.players as unknown[]).length,
  })
}

/** A stored game and the start it goes through: the Trainer's or Play's.*/
export type Repeat = { game: LastGame; launch: 'trainer' | 'play' }

/** The stored game that IS the one shown, or null: 🔁 and the result's Play again start that game or
 *  nothing. A tablet keeps one last game for Trainer and one for Play; when both are the shown one,
 *  its owner decides. Each starts again the way it was started, except that several players always
 *  start through Play — also a game the Trainer stored when it still seated more than one.
 *  A tournament's match goes on in its bracket, so an equal free game is not started for it. Its
 *  matches always have several players: a one-player game there is the drill its result offers.
 *  During the opening throws the board does not say which game they open: a stored game of the same
 *  players is taken for it. This tablet's own start has stored the right one by then; a game started
 *  elsewhere can be mistaken for an older one of the same players until the throws are done.*/
export function gameToRepeat(
  stored: { trainer: LastGame | null; play: LastGame | null },
  shown: ShownGame | null | undefined,
  owner: GameOwner | null,
): Repeat | null {
  if (owner === 'tournaments' && !(Array.isArray(shown?.players) && shown.players.length === 1)) return null
  const t = isThatGame(stored.trainer, shown) ? stored.trainer : null
  const p = isThatGame(stored.play, shown) ? stored.play : null
  const game = owner === 'play' ? p || t : t || p
  if (!game) return null
  return { game, launch: game === p || game.players.length > 1 ? 'play' : 'trainer' }
}
