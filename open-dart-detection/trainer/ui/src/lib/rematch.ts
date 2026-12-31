import { cardNames, pairName } from './pair_cards.ts'
import { throwOrderFromTeams, type Teams } from './play_teams.ts'
import { STARTS } from './setup_schema.ts'

/** 🔁 and Play again with several players: the next game starts with the next player.
 *
 * Pressing replay in an unranked multiplayer game
 * should change the starting order — "P1 macht den 3., P2 fängt an und P3 macht den zweiten".
 * 🔁 used to replay the stored game verbatim, so the same player started every time.
 *
 * The order moves up by one: [P1, P2, P3] -> [P2, P3, P1]. What belongs to a player moves with
 * them; in 2v2 the partners stay together. Left alone: a solo game (nothing to rotate) and a ranked
 * match (it decides its own start, by coin or bull-off). Pure — the caller starts the game.
*/
export type LastGame = {
  mode: string; players: string[]; cfg?: Record<string, unknown> | null
  /** Who came into it later: they did not play it from their own start.*/
  joined?: string[]
  /** The winner's start was put one step up for the next game; `from` is what they played.*/
  up?: { name: string; from: number }
}

/** Config entries that are one value PER PLAYER, in player order. Named, not guessed: a
 *  two-player Checkout Routes game also has a two-element `routes` list that is NOT per player.*/
const PER_PLAYER = ['players', 'double_in', 'double_out', 'start', 'stats_off', 'numbers'] as const

/** The seats after the next player's: seat 1 throws first, seat 0 last.*/
const nextUp = (n: number): number[] => Array.from({ length: n }, (_x, i) => (i + 1) % n)

export function isRanked(g: LastGame): boolean {
  return g.mode === 'match501' ? (g.cfg?.ranked !== false) : g.cfg?.ranked === true
}

const seatsOf = (g: LastGame): number => Array.isArray(g.players) ? g.players.length : 0

/** The pairs, when the game is played in teams: there the teams say who throws when, not the players.*/
function teamsOf(g: LastGame): Teams | null {
  const t = g.cfg?.teams
  return Array.isArray(t) && t.length >= 2 && t.every((p) => Array.isArray(p) && p.length === 2) ? t as Teams : null
}

/** How many play against each other: pairs in a game in teams, else players.*/
export function sidesIn(g: LastGame): number {
  return teamsOf(g)?.length ?? seatsOf(g)
}

/** The same game with its seats in this order: `order[i]` is the seat that throws i-th now. A seat
 *  that is not in it leaves the game with all that belongs to it.*/
function reseated(g: LastGame, order: number[]): LastGame {
  const move = <T>(a: T[]): T[] => order.map((seat) => a[seat])
  const cfg: Record<string, unknown> = { ...(g.cfg || {}) }
  for (const k of PER_PLAYER) {
    const v = cfg[k]
    if (Array.isArray(v) && v.length === seatsOf(g)) cfg[k] = move(v)
  }
  const teams = teamsOf(g)
  const players = move(teams ? throwOrderFromTeams(teams) : g.players)
  const half = players.length / 2                      // seat i and seat half + i are partners
  if (teams) cfg.teams = players.slice(0, half).map((name, i) => [name, players[half + i]])
  return { mode: g.mode, players, cfg }
}

export function nextRematch(g: LastGame): LastGame {
  const n = seatsOf(g)
  return n < 2 || isRanked(g) ? g : reseated(g, nextUp(n))
}

/** Who has left: whoever still sits out when the game is over, a pair as "Ann + Dan". Before that
 *  they may come back.*/
export function satOut(v: BoardView | null | undefined): string[] {
  const s = v?.state
  if (!s?.is_over || !Array.isArray(s.sitting_out) || !Array.isArray(s.players)) return []
  const names = cardNames(s)
  return s.sitting_out.map((card: number) => names[card]).filter(Boolean)
}

/** This game without these players, a pair together; null when fewer than two sides are left.*/
export function withoutPlayers(g: LastGame, gone: string[]): LastGame | null {
  if (!gone.length) return g
  const away = new Set(gone.map((n) => n.toLowerCase()))
  const teams = teamsOf(g)
  if (teams) {
    const left = teams.map((_t, i) => i).filter((i) => !away.has(pairName(teams[i]!).toLowerCase()))
    return left.length < 2 ? null : reseated(g, [...left, ...left.map((i) => teams.length + i)])
  }
  const staying = g.players.map((_n, seat) => seat).filter((seat) => !away.has(g.players[seat].toLowerCase()))
  return staying.length < 2 ? null : reseated(g, staying)
}

/** What a player starts on who has no rules of their own.*/
const USUAL: Record<string, unknown> = { start: 501, double_out: true, double_in: false, stats_off: false }

/** The stored game with a player who came into it later. The next one they start like everybody:
 *  on `own` rules, else on the game's.*/
export function withJoined(g: LastGame, name: string, own: Record<string, unknown> = {}): LastGame {
  const n = seatsOf(g)
  const cfg: Record<string, unknown> = { ...(g.cfg || {}) }
  if (Array.isArray(cfg.players)) cfg.players = [...cfg.players, name]
  for (const [k, usual] of Object.entries(USUAL)) {
    const v = cfg[k]
    const each = Array.isArray(v) && v.length === n
    const mine = own[k] ?? (each || v === undefined ? usual : v)
    if (each) cfg[k] = [...v, mine]
    else if (mine !== (v ?? usual)) cfg[k] = [...Array<unknown>(n).fill(v ?? usual), mine]
  }
  return { mode: g.mode, players: [...g.players, name], cfg, joined: [...(g.joined || []), name] }
}

const same = (a: string, b: string): boolean => a.trim().toLowerCase() === b.trim().toLowerCase()

/** The start above this one, of those a player can choose; null on the highest.*/
const stepAbove = (start: number): number | null => STARTS.find((s) => s > start) ?? null

/** Handicap: the winner may start the next game one step higher. `on`: it is set already. Null when
 *  there is no higher step, or they came in later and did not play from their own start.*/
export function winnersStep(g: LastGame, winner: string): { to: number; on: boolean } | null {
  const seat = g.players.findIndex((n) => same(n, winner))
  if (seat < 0 || (g.joined || []).some((n) => same(n, winner))) return null
  const on = !!g.up && same(g.up.name, winner)
  const start = g.cfg?.start
  const to = stepAbove(on ? g.up!.from : Number((Array.isArray(start) ? start[seat] : start) ?? USUAL.start))
  return to === null ? null : { to, on }
}

/** Who won the finished game alone; '' while it runs, and where several share the win.*/
export function soleWinner(s: Record<string, any> | null | undefined): string {
  if (!s?.is_over || (Array.isArray(s.winners) && s.winners.length > 1)) return ''
  return String(s.winner || '')
}

/** The stored game with the winner's step taken, or taken back.*/
export function withStep(game: LastGame, winner: string, on: boolean): LastGame {
  // a corrected result has another winner: the step the first one took is not theirs
  const g = game.up && !same(game.up.name, winner) ? withStep(game, game.up.name, false) : game
  const step = winnersStep(g, winner)
  if (!step || step.on === on) return g
  const n = seatsOf(g), start = g.cfg?.start ?? USUAL.start
  const starts = Array.isArray(start) ? [...start] : Array<unknown>(n).fill(start)
  const seat = g.players.findIndex((p) => same(p, winner))
  const from = on ? Number(starts[seat]) : g.up!.from
  starts[seat] = on ? step.to : from
  const { up: _taken, ...rest } = g
  return { ...rest, cfg: { ...(g.cfg || {}), start: starts }, ...(on ? { up: { name: g.players[seat], from } } : {}) }
}

/** The persons behind these names of a result: a pair's two.*/
export function peopleOf(g: LastGame, names: string[]): string[] {
  const teams = teamsOf(g)
  return names.flatMap((name) => teams?.find((pair) => pairName(pair) === name) ?? [name])
}

/** What the result says about whoever sat out, over a key each. `playing`: how many the next game
 *  has, pairs in a game of `pairs`.*/
export function satOutSay(sat: string[], playing: number, pairs = false): string {
  if (!sat.length) return ''
  const one = sat.length === 1
  const who = one ? sat[0] : sat.slice(0, -1).join(', ') + ' and ' + sat[sat.length - 1]
  return playing < 2
    ? who + ' sat out, and one ' + (pairs ? 'pair' : 'player') + ' alone is no game. Tap ' + (one ? who : 'somebody') + ' to play again.'
    : who + ' sat out. Tap to choose who is in the next game.'
}

/** With two players the next player's turn to start is the only other order.*/
export function canShuffle(g: LastGame): boolean {
  return seatsOf(g) > 2 && !isRanked(g)
}

/** Shuffle & rematch: a drawn order, never the one that was just played.*/
export function shuffleRematch(g: LastGame, rng: () => number = Math.random): LastGame {
  if (!canShuffle(g)) return g
  const n = seatsOf(g)
  const either = <T>(a: T, b: T): [T, T] => rng() < 0.5 ? [a, b] : [b, a]
  const mixed = (count: number): number[] => {
    const seats = Array.from({ length: count }, (_x, i) => i)
    for (let i = count - 1; i > 0; i--) {
      const j = Math.floor(rng() * (i + 1));
      [seats[i], seats[j]] = [seats[j], seats[i]]
    }
    return seats
  }
  const pairs = teamsOf(g)?.length ?? 0
  const draw = (): number[] => {
    if (!pairs) return mixed(n)            // partners stay together: seat i and seat pairs + i
    return throwOrderFromTeams(mixed(pairs).map((i) => either(String(i), String(pairs + i)))).map(Number)
  }
  let order = draw()
  for (let i = 0; i < 20 && order.every((seat, k) => seat === k); i++) order = draw()
  return reseated(g, order.every((seat, k) => seat === k) ? nextUp(n) : order)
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
