/**
 * A tournament's setup and its playoffs as data, in the setup schema's words: the same controls, the
 * same answers per player, the same rule that nothing the board ignores is offered. Pure — the page
 * draws it (panes/tournament_create, panes/tournament_playoffs) and the tests read it.
 */
import { BASE_SETUP, ON_OFF, OUTS, STARTER, handicapOn, seatAnswers, settle } from './setup_schema.ts'
import type { Choice, Ctx, ModeSetup, SegOpt, Values } from './setup_schema.ts'
import type { Plan, Playoffs, SeatRules } from './tournament_time.ts'

/** Best of N is stored as the legs that win it. */
const winsOf = (bestOf: unknown): number => (Number(bestOf) + 1) / 2
export const legsLabel = (legs: number | null | undefined): string => legs ? 'best of ' + (2 * legs - 1) : ''
export const rulesText = (start: unknown, out: unknown): string =>
  `${start || 501} ${out === 'straight' ? 'straight' : 'double'} out`

const FORMATS: Record<string, string> = {
  open_pool: 'Open pool', single_elim: 'Single elimination', double_elim: 'Double elimination',
  round_robin: 'Round robin',
}
export const formatLabel = (f: string): string => FORMATS[f] || f
const FORMAT_NOTES: Record<string, string> = {
  open_pool: 'Whoever is free plays, in any order. Join or leave at any time, then playoffs or crown the leader.',
  single_elim: 'One lost match and you are out.',
  double_elim: 'Two lost matches and you are out.',
  round_robin: 'Everybody plays everybody once.',
}
const knockout = (c: Ctx) => c.values.format === 'single_elim' || c.values.format === 'double_elim'
const pool = (c: Ctx) => c.values.format === 'open_pool'

const LENGTHS: Choice[] = [1, 3, 5, 7].map((v) => ({ v, label: String(v) }))
const bestOf = (when?: (c: Ctx) => boolean): SegOpt =>
  ({ kind: 'seg', id: 'best_of', label: 'Best of', unit: 'legs', def: 3, choices: LENGTHS, when })
/** Only what is longer than the other matches: a shorter final is nobody's plan. */
const finalOf = (when: (c: Ctx) => boolean): SegOpt => ({
  kind: 'seg', id: 'final_of', label: 'Final', unit: 'legs', def: 0,
  choices: [{ v: 0, label: 'Same' },
    ...LENGTHS.slice(1).map((ch): Choice => ({ ...ch, when: (c) => Number(ch.v) > Number(c.values.best_of) }))],
  when: (c) => when(c) && Number(c.values.best_of) < 7,
})
const finalWins = (c: Ctx): number | null => Number(c.values.final_of) ? winsOf(c.values.final_of) : null

const rankedWhy = (c: Ctx): string => {
  if (c.values.handicap === true) return 'Ranked is played without handicap.'
  if (c.values.start !== 501 || c.values.finish !== 'double') return 'Ranked is 501 with double out.'
  if (Number(c.values.best_of) < 3 && !(knockout(c) && Number(c.values.final_of) >= 3)) {
    return 'Ranked needs best of 3 or longer.'
  }
  return ''
}

export const TOURNAMENT_STARTS: Choice[] = [501, 301, 170].map((v) => ({ v, label: String(v) }))

/** The body of POST /tournament/new, all but its name. */
function body(players: string[], c0: Ctx): Record<string, unknown> {
  const c = { ...c0, values: settle(TOURNAMENT, c0) }
  const v = c.values
  const out: Record<string, unknown> = {
    format: v.format, start: v.start, out: v.finish, legs_to_win: winsOf(v.best_of),
    ranked: v.ranked === true && !rankedWhy(c), starter_mode: v.starter, handicap: v.handicap === true,
  }
  const last = finalWins(c)
  if (knockout(c) && last) out.final_legs_to_win = last
  if (pool(c) && Number(v.target_games)) out.target_games = Number(v.target_games)
  if (players.length) {
    const rules = handicapOn(c) ? seatRules({ ...c, n: players.length }) : []
    out.entrants = players.map((name, i) => ({
      name,
      ...(rules[i] && rules[i].start !== v.start ? { start: rules[i].start } : {}),
      ...(rules[i] && rules[i].out !== v.finish ? { out: rules[i].out } : {}),
    }))
  }
  return out
}

export const TOURNAMENT: ModeSetup = {
  ...BASE_SETUP,
  seat: [
    { kind: 'seg', id: 'start', label: 'Start', choices: TOURNAMENT_STARTS, when: handicapOn,
      def: (c) => Number(c.values.start) || 501 },
    { kind: 'toggle', id: 'double_out', label: 'Double out', choices: ON_OFF, when: handicapOn,
      def: (c) => c.values.finish === 'straight' ? 'off' : 'on' },
  ],
  game: [
    { kind: 'seg', id: 'format', label: 'Format', def: 'single_elim', wrap: true,
      choices: Object.keys(FORMATS).map((v) => ({ v, label: FORMATS[v] })),
      note: (c) => FORMAT_NOTES[String(c.values.format)] || '' },
    { kind: 'seg', id: 'target_games', label: 'Games each', def: 3, when: pool,
      choices: [{ v: 2, label: '2' }, { v: 3, label: '3' }, { v: 4, label: '4' }, { v: 0, label: 'All' }] },
    { kind: 'seg', id: 'start', label: 'Starting score', def: 501, choices: TOURNAMENT_STARTS },
    { kind: 'seg', id: 'finish', label: 'Finish', def: 'double', choices: OUTS },
    { kind: 'toggle', id: 'handicap', label: 'Handicap', def: false,
      note: (c) => c.values.handicap === true ? 'Each player can have their own start and finish.' : '' },
  ],
  match: [
    bestOf(),
    finalOf(knockout),
    { ...STARTER, id: 'starter', choices: [{ v: 'off', label: 'First player' }, ...STARTER.choices] },
    { kind: 'toggle', id: 'ranked', label: 'Ranked', def: true, enabled: (c) => !rankedWhy(c),
      note: (c) => rankedWhy(c)
        || (c.values.ranked === true ? 'A match counts when both players have a Player ID.' : '') },
  ],
  build: (_mode, players, c) => ({ mode: 'tournament', cfg: body(players, c) }),
}

export function tournamentValues(starter: string): Values {
  return { format: 'single_elim', target_games: 3, start: 501, finish: 'double', best_of: 3, final_of: 0,
    starter, handicap: false, ranked: true }
}
/** What a party started from Play opens on. */
export const PARTY_VALUES: Values = { format: 'open_pool', best_of: 1, starter: 'bulloff_nearest', ranked: false }

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
export const partyName = (d: Date): string => `Party ${d.getDate()} ${MONTHS[d.getMonth()]}`

/** Who throws first: what was picked here, else a bull-off for a single leg, which mostly belongs to
 *  whoever starts it, else the answer from Settings. */
export const starterFor = (legs: number, settings: string, picked: string | null): string =>
  picked ?? (legs === 1 ? 'bulloff_nearest' : settings)

export function tournamentBody(name: string, c: Ctx, players: string[] = []): Record<string, any> {
  return { name, ...body(players, c) }
}

/** Every player's own rules, in list order. */
export function seatRules(c: Ctx): Required<SeatRules>[] {
  const a = seatAnswers(TOURNAMENT, c)
  return a.start.map((start, i) => ({ start: Number(start), out: a.double_out[i] === 'off' ? 'straight' : 'double' }))
}

/** `listed`: the players are in already, so their own rules count; else `c.n` is only a guess. */
export function planOf(c0: Ctx, listed: boolean): Plan {
  const c = { ...c0, values: settle(TOURNAMENT, c0) }
  const v = c.values
  return {
    format: String(v.format), players: c.n, legs_to_win: winsOf(v.best_of),
    final_legs_to_win: knockout(c) ? finalWins(c) : null, start: Number(v.start), out: String(v.finish),
    starter_mode: String(v.starter), target_games: pool(c) ? Number(v.target_games) || null : null,
    handicap: v.handicap === true, seats: listed && handicapOn(c) ? seatRules(c) : undefined,
  }
}

// ── the playoffs of an open pool ─────────────────────────────────────────────────────────
const SIZES: Choice[] = [
  { v: 0, label: 'Crown the leader', when: (c) => c.values.played !== 0 },
  { v: 2, label: 'Final', when: (c) => c.n >= 2 },
  { v: 4, label: 'Top 4', when: (c) => c.n >= 4 },
  { v: 8, label: 'Top 8', when: (c) => c.n >= 8 },
]
const size = (c: Ctx) => Number(c.values.size)

/** The sizes there are players for; without a match played there is no leader to crown. */
export function playoffSizes(players: number, played: number): number[] {
  const c: Ctx = { n: players, values: { played } }
  return SIZES.filter((s) => s.when!(c)).map((s) => Number(s.v))
}

export const PLAYOFFS: ModeSetup = {
  ...BASE_SETUP,
  game: [
    { kind: 'seg', id: 'size', label: 'Who plays on', def: 2, wrap: true, choices: SIZES,
      note: (c) => size(c) === 2 ? 'The two best of the table play for the win.'
        : size(c) ? `Two semi-finals${size(c) === 8 ? ' after four quarter-finals' : ''}, then the final.` : '' },
    { kind: 'toggle', id: 'bronze', label: 'Match for 3rd place', def: false, when: (c) => size(c) >= 4 },
  ],
  match: [bestOf((c) => size(c) > 0), finalOf((c) => size(c) >= 4)],
}

export function playoffsOf(c0: Ctx): Playoffs {
  const c = { ...c0, values: settle(PLAYOFFS, c0) }
  if (!size(c)) return { size: 0, legs_to_win: 1, bronze: false }
  const last = size(c) >= 4 ? finalWins(c) : null
  return { size: size(c), legs_to_win: winsOf(c.values.best_of), ...(last ? { final_legs_to_win: last } : {}),
    bronze: size(c) >= 4 && c.values.bronze === true }
}
