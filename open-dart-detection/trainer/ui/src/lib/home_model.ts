/**
 * What the home screen shows. Pure: the board's answers in, a view out. The pane
 * (panes/home.ts) only paints it.
 *
 * Display rules:
 *  - green FILL means state: only a game in progress (Resume) is a filled card; "Play again"
 *    is an offer, so it reads in the past tense ("last time …") and gets a green KEY;
 *  - every recent card has the same three lines: when · who, the last result, one more fact;
 *  - a group of one or two games is a column, and consecutive columns share a row.
*/
import { LABELS, BOARD_LABELS } from './labels.ts'
import type { LastGame } from './rematch.ts'
import { planBlocks, type SessionBlock } from './practice_session.ts'

export type RecentEntry = {
  mode: string; key: string; label: string; ended_ts: number | null; with: string[]
  last: { kind: 'won' | 'lost' | 'value'; value: number | null }
  best: number | null; lower_better: boolean; config: Record<string, unknown>
}
/** The practice tile, written by the board (trainer/stats/practice.py).*/
export type PracticeResponse = {
  last7: { label: string; n: number }[]
  focus: { kind: string; line: string; drill: { mode: string; label: string; config: Record<string, unknown> } | null } | null
  /** The 3-block session's games: warm-up, focus, match; absent from an older board.*/
  session_plan?: unknown
}
export type RecentResponse = {
  player: string; x01_avg: number | null; x01_n: number; recent: RecentEntry[]
  practice?: PracticeResponse | null
}
export type HomePractice = {
  counts: string
  line: string | null
  drill: { mode: string; label: string; config: Record<string, unknown> } | null
  /** The 3-block session's games, checked: three or none.*/
  plan: SessionBlock[] | null
}

export type HomeQuick =
  | { kind: 'resume'; label: string; left: number | null }
  /** `last` null: nothing can be replayed exactly (a multi-player game with nothing stored) —
   *  the key opens that game's setup instead of guessing players or a ranked flag.*/
  | { kind: 'again'; mode: string; title: string; sub: string; past: string; last: LastGame | null
      /** the game's own settings, for setup when there is nothing exact to replay*/
      config?: Record<string, unknown> }
  | { kind: 'first-run' }

export type HomeView = {
  who: { name: string; line: string | null }
  quick: HomeQuick
  recents: { mode: string; title: string; when: string; last: string; extra: string; config: Record<string, unknown> }[]
  groups: { name: string; modes: string[]; column: boolean }[]
  calibrate: 'needed' | 'ok'
  /** In the second recent's place when the board has one for this player.*/
  practice: HomePractice | null
}

/** The five groups of the modes page (trainer/static/modes.html), in the mock's order.*/
export const GROUPS: { name: string; modes: string[] }[] = [
  { name: 'Scoring drills', modes: ['count_up', 'hs3', 'treble20', 'treble20_until', 'shanghai', 'jdc'] },
  { name: 'Doubles & finishing', modes: ['bobs_27', 'checkout', 'finishing50', 'checkout_routes'] },
  { name: 'Around the board', modes: ['around_the_clock', 'around_the_world'] },
  { name: 'Match & multiplayer', modes: ['x01', 'cricket'] },
  { name: 'Specialty', modes: ['bermuda', 'group_builder'] },
]
/** The Play tab's own party modes (trainer/stats/recent.py PLAY_ONLY_MODES). */
export const PLAY_ONLY = new Set(['party501', 'gotcha', 'killer', 'tictactoe', 'golf', 'pin_sniper', 'beat_score', 'scram'])
/** Offered by /games but never a tile of their own (same as the old start list). */
const HIDDEN = new Set(['match501', 'cricket_noscore', ...PLAY_ONLY])
/** A game started from the Play tab is never a Trainer quick card. The board leaves them
 *  out of /home/recent; this guard holds for an older board's answer too. Never hides match501.*/
const fromPlay = (e: RecentEntry): boolean =>
  PLAY_ONLY.has(e.mode) || (e.config || {}).origin === 'play'

const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']

function when(ts: number | null, now: number): string {
  if (ts == null) return ''
  const d = new Date(ts * 1000), n = new Date(now)
  const startOf = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime()
  const days = Math.round((startOf(n) - startOf(d)) / 86400_000)
  if (days <= 0) return 'today'
  if (days === 1) return 'yesterday'
  if (days < 7) return DAYS[d.getDay()]
  return d.getDate() + '.' + (d.getMonth() + 1) + '.'
}

const num = (v: number | null): string =>
  v == null ? '' : (Number.isInteger(v) ? String(v) : v.toFixed(1))

function lastText(e: RecentEntry): string {
  if (e.last.kind === 'won') return 'won'
  if (e.last.kind === 'lost') return 'lost'
  return num(e.last.value)
}

export function modeTitle(mode: string): string {
  return (BOARD_LABELS as Record<string, string>)[mode] || (LABELS as Record<string, string>)[mode] || mode
}

const norm = (s: unknown) => String(s ?? '').trim().toLowerCase()

/** The tablet's stored last game IS this recent: same mode, this player first, and for X01 the
 *  same start and out rule (another player's or another variant's game was
 *  offered as this player's).*/
function sameGame(g: LastGame | null, e: RecentEntry, player: string): g is LastGame {
  if (!g || g.mode !== e.mode || !Array.isArray(g.players) || norm(g.players[0]) !== norm(player)) return false
  if (e.mode === 'x01' || e.mode === 'match501') {
    const a = g.cfg || {}, b = e.config || {}
    const start = (c: Record<string, unknown>) => Number(c.start ?? 501)
    const dbl = (c: Record<string, unknown>) => {
      const d = c.double_out; return Array.isArray(d) ? d[0] !== false : d !== false
    }
    if (start(a) !== start(b) || dbl(a) !== dbl(b)) return false
  }
  return true
}

export function homeModel(input: {
  games: string[]; player: string; recent: RecentResponse | null
  resumable: { label: string; left?: number | null } | null; lastGame: LastGame | null
  calibrated: boolean; now: number
}): HomeView {
  // No player picked: nothing personal to show — not "someone's" Play again.
  const named = !!input.player.trim()
  const rec = named && input.recent && Array.isArray(input.recent.recent)
    ? input.recent.recent.filter(e => !fromPlay(e)) : []
  const avg = named && input.recent ? input.recent.x01_avg : null
  const who = {
    name: input.player,
    line: avg != null && input.recent!.x01_n > 0
      ? '501 average ' + num(avg) + ' · last ' + input.recent!.x01_n + (input.recent!.x01_n === 1 ? ' game' : ' games')
      : null,
  }

  let quick: HomeQuick = { kind: 'first-run' }
  let rest = rec
  if (input.resumable) {
    quick = { kind: 'resume', label: input.resumable.label, left: input.resumable.left ?? null }
  } else if (rec.length) {
    // The tablet's stored last game (dt_last_game) replays exactly — but only when it IS this
    // player's newest game; another player's game on this tablet must not be offered here.
    const e = rec[0]
    const last: LastGame | null = sameGame(input.lastGame, e, input.player) ? input.lastGame
      : (e.with.length ? null : { mode: e.mode, players: [input.player], cfg: e.config })
    const extra = e.last.kind === 'value' && e.best != null ? ' · best ' + num(e.best) : ''
    quick = {
      kind: 'again', mode: e.mode, title: e.label, last, config: e.config,
      sub: [when(e.ended_ts, input.now), e.with.length ? 'vs ' + e.with.join(', ') : 'solo'].filter(Boolean).join(' · '),
      past: 'last time ' + lastText(e) + extra,
    }
    rest = rec.slice(1)
  }

  const practice = named && input.recent ? practiceView(input.recent.practice) : null
  const recents = rest.slice(0, practice ? 1 : 2).map(e => ({
    mode: e.mode,
    title: e.label,
    when: [when(e.ended_ts, input.now), e.with.length ? 'vs ' + e.with.join(', ') : 'solo'].filter(Boolean).join(' · '),
    last: lastText(e),
    extra: e.best != null && e.last.kind === 'value' ? 'best ' + num(e.best) : (e.with.length ? e.label : ''),
    config: e.config || {},
  }))

  const offered = new Set(input.games.filter(m => !HIDDEN.has(m)))
  const groups: HomeView['groups'] = []
  const placed = new Set<string>()
  for (const g of GROUPS) {
    const modes = g.modes.filter(m => offered.has(m))
    modes.forEach(m => placed.add(m))
    if (modes.length) groups.push({ name: g.name, modes, column: modes.length <= 2 })
  }
  const more = [...offered].filter(m => !placed.has(m))
  if (more.length) groups.push({ name: 'More', modes: more, column: more.length <= 2 })

  return { who, quick, recents, groups, calibrate: input.calibrated ? 'ok' : 'needed', practice }
}

/** The tile's three lines from the board's answer; null when there is nothing to show.*/
export function practiceView(p: PracticeResponse | null | undefined): HomePractice | null {
  if (!p || !Array.isArray(p.last7) || !p.last7.length) return null
  const counts = p.last7.map(w => w.label + ' ' + w.n).join(' · ')
  const f = p.focus
  const d = f && f.drill
  const drill = d && typeof d.mode === 'string' && d.mode && typeof d.label === 'string' && d.label
    ? { mode: d.mode, label: d.label, config: { ...(d.config || {}) } } : null
  return { counts, line: f && f.line ? f.line : null, drill, plan: planBlocks(p.session_plan) }
}
