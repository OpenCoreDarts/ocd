/**
 * A tournament's setup, its playoffs and its finals as data, in the setup schema's words: the same controls, the
 * same answers per player, the same rule that nothing the board ignores is offered. Pure — the page
 * draws it (panes/tournament_create, tournament_playoffs, tournament_finals) and the tests read it.
 */
import { BASE_SETUP, ON_OFF, OUTS, STARTER, handicapOn, seatAnswers, settle } from './setup_schema.ts'
import type { Choice, Ctx, ModeSetup, Opt, SegOpt, Values } from './setup_schema.ts'
import { isDoubles, isPoolFormat, playersNeeded } from './tournament_formats.ts'
import { estimatePlayoffs, span } from './tournament_time.ts'
import type { Finals, Pace, Plan, Playoffs, SeatRules } from './tournament_time.ts'

/** Best of N is stored as the legs that win it. */
const winsOf = (bestOf: unknown): number => (Number(bestOf) + 1) / 2
export const legsLabel = (legs: number | null | undefined): string => legs ? 'best of ' + (2 * legs - 1) : ''
export const rulesText = (start: unknown, out: unknown): string =>
  `${start || 501} ${out === 'straight' ? 'straight' : 'double'} out`

const FORMATS: Record<string, string> = {
  open_pool: 'Open pool', open_doubles: 'Open doubles', groups_finals: 'Groups and finals', round_robin: 'Round robin',
  single_elim: 'Single elimination', double_elim: 'Double elimination',
}
export const formatLabel = (f: string): string => FORMATS[f] || f
const FORMAT_NOTES: Record<string, string> = {
  open_pool: 'Whoever is free plays, in any order. Join or leave at any time, then playoffs or crown the leader.',
  open_doubles: 'Two against two, with another partner every match. Everybody has their own row in the table, and at the end the top four play one final.',
  groups_finals: 'Two groups, everybody plays everybody in theirs. Then every place is played for, so nobody is out early.',
  single_elim: 'One lost match and you are out.',
  double_elim: 'Two lost matches and you are out.',
  round_robin: 'Everybody plays everybody once.',
}
const knockout = (c: Ctx) => c.values.format === 'single_elim' || c.values.format === 'double_elim'
const doubles = (c: Ctx) => isDoubles(c.values.format)
/** Own rules per player. In doubles two share one score, so the switch is not there, and what it said
 *  in another format waits for the way back. */
const ownRules = (c: Ctx) => handicapOn(c) && !doubles(c)
const pool = (c: Ctx) => isPoolFormat(c.values.format)
const groups = (c: Ctx) => c.values.format === 'groups_finals'
/** The formats whose last match can be longer than the others. */
const hasFinal = (c: Ctx) => knockout(c) || groups(c)

export const GROUPS_MIN = 6
export const GROUPS_MAX = 10
/** `values.unlisted`: the players come later, so their number is only a guess. */
const groupsFit = (c: Ctx) => c.values.unlisted === true || (c.n >= GROUPS_MIN && c.n <= GROUPS_MAX)
const doublesFit = (c: Ctx) => c.values.unlisted === true || c.n >= playersNeeded('open_doubles')
const FITS: Record<string, (c: Ctx) => boolean> = { groups_finals: groupsFit, open_doubles: doublesFit }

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

const semisOpt = (when?: (c: Ctx) => boolean): Opt => ({
  kind: 'toggle', id: 'semis', label: 'Semi-finals', def: true, when,
  note: (c) => c.values.semis === true ? 'First and second of the two groups cross over, then the final and the match for 3rd. The others play for the places below.'
    : 'First plays first, second plays second, and so on. Only the two group winners can still win.',
})

const rankedWhy = (c: Ctx): string => {
  if (c.values.handicap === true) return 'Ranked is played without handicap.'
  if (c.values.start !== 501 || c.values.finish !== 'double') return 'Ranked is 501 with double out.'
  if (Number(c.values.best_of) < 3 && !(hasFinal(c) && Number(c.values.final_of) >= 3)) {
    return 'Ranked needs best of 3 or longer.'
  }
  return ''
}

export const TOURNAMENT_STARTS: Choice[] = [170, 301, 501].map((v) => ({ v, label: String(v) }))

/** The body of POST /tournament/new, all but its name. */
function body(players: string[], c0: Ctx): Record<string, unknown> {
  const c = { ...c0, values: settle(TOURNAMENT, c0) }
  const v = c.values
  const out: Record<string, unknown> = {
    format: v.format, start: v.start, out: v.finish, legs_to_win: winsOf(v.best_of),
    ranked: v.ranked === true && !doubles(c) && !rankedWhy(c), starter_mode: v.starter,
    handicap: v.handicap === true && !doubles(c),
  }
  const last = finalWins(c)
  if (hasFinal(c) && last) out.final_legs_to_win = last
  if (groups(c)) out.semis = v.semis === true
  if (pool(c) && Number(v.target_games)) out.target_games = Number(v.target_games)
  if (players.length) {
    const rules = ownRules(c) ? seatRules({ ...c, n: players.length }) : []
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
    { kind: 'seg', id: 'start', label: 'Start', choices: TOURNAMENT_STARTS, when: ownRules,
      def: (c) => Number(c.values.start) || 501 },
    { kind: 'toggle', id: 'double_out', label: 'Double out', choices: ON_OFF, when: ownRules,
      def: (c) => c.values.finish === 'straight' ? 'off' : 'on' },
  ],
  game: [
    { kind: 'seg', id: 'format', label: 'Format', def: 'single_elim', wrap: true,
      choices: Object.keys(FORMATS).map((v): Choice => ({ v, label: FORMATS[v], ...(FITS[v] ? { when: FITS[v] } : {}) })),
      note: (c) => (FORMAT_NOTES[String(c.values.format)] || '')
        + (groups(c) && c.values.unlisted === true ? ` For ${GROUPS_MIN} to ${GROUPS_MAX} players.` : '') },
    semisOpt(groups),
    { kind: 'seg', id: 'target_games', label: 'Games each', def: 3, when: pool,
      choices: [{ v: 2, label: '2' }, { v: 3, label: '3' }, { v: 4, label: '4' },
        { v: 0, label: 'All', when: (c) => !doubles(c) }] },
    { kind: 'seg', id: 'start', label: 'Starting score', def: 501, choices: TOURNAMENT_STARTS },
    { kind: 'seg', id: 'finish', label: 'Finish', def: 'double', choices: OUTS },
    // two players share one score, and a rating is one player's
    { kind: 'toggle', id: 'handicap', label: 'Handicap', def: false, when: (c) => !doubles(c),
      note: (c) => c.values.handicap === true ? 'Each player can have their own start and finish.'
        : 'Switch it on and each player can have their own start and finish.' },
  ],
  match: [
    bestOf(),
    finalOf(hasFinal),
    { ...STARTER, id: 'starter', choices: [{ v: 'off', label: 'First player' }, ...STARTER.choices] },
    { kind: 'toggle', id: 'ranked', label: 'Ranked', def: true, when: (c) => !doubles(c), enabled: (c) => !rankedWhy(c),
      note: (c) => rankedWhy(c)
        || (c.values.ranked === true ? 'A match counts when both players have a Player ID.' : '') },
  ],
  build: (_mode, players, c) => ({ mode: 'tournament', cfg: body(players, c) }),
}

export function tournamentValues(starter: string): Values {
  return { format: 'single_elim', target_games: 3, start: 501, finish: 'double', best_of: 3, final_of: 0,
    starter, handicap: false, ranked: true, semis: true }
}
/** What a party started from Play opens on. */
export const PARTY_VALUES: Values = { format: 'open_pool', best_of: 1, starter: 'bulloff_nearest', ranked: false }

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
export const partyName = (d: Date): string => `Party ${d.getDate()} ${MONTHS[d.getMonth()]}`

/** Who throws first: what was picked here, else a bull-off for a single leg, which mostly belongs to
 *  whoever starts it, else the answer from Settings. */
export const starterFor = (legs: number, settings: string, picked: string | null): string =>
  picked ?? (legs === 1 ? 'bulloff_nearest' : settings)

const MANY_IN_A_POOL = 8
/** The start: what was picked here, else 301 where everybody plays many matches in one evening.
 *  `players`: how many are in; null while their number is only a guess, which changes no rule. */
export const startFor = (format: string, players: number | null, picked: number | null): number =>
  picked ?? (format === 'groups_finals' || (format === 'open_pool' && (players ?? 0) >= MANY_IN_A_POOL) ? 301 : 501)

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
    final_legs_to_win: hasFinal(c) ? finalWins(c) : null, start: Number(v.start), out: String(v.finish),
    starter_mode: String(v.starter), target_games: pool(c) ? Number(v.target_games) || null : null,
    handicap: v.handicap === true && !doubles(c), semis: v.semis === true, seats: listed && ownRules(c) ? seatRules(c) : undefined,
  }
}

// ── the playoffs of an open pool ─────────────────────────────────────────────────────────
const inPairs = (c: Ctx) => c.values.pairs === true
/** `values.any_size`: the board also plays a bracket that is not full. `values.pairs`: the end of
 *  open doubles, one final or the leader. */
const SIZES: Choice[] = [
  { v: 0, label: 'Crown the leader', when: (c) => c.values.played !== 0 },
  { v: 2, label: 'Final', when: (c) => c.n >= 2 && !inPairs(c) },
  { v: 3, label: 'All 3', when: (c) => c.n === 3 && c.values.any_size === true && !inPairs(c) },
  { v: 4, label: 'Top 4', when: (c) => c.n >= 4 && !inPairs(c) },
  { v: 4, label: 'Final of the top 4', when: (c) => c.n >= 4 && inPairs(c) },
  { v: 5, label: 'All 5', when: (c) => c.n === 5 && c.values.any_size === true && !inPairs(c) },
  { v: 6, label: 'Top 6', when: (c) => c.n >= 6 && c.values.any_size === true && !inPairs(c) },
  { v: 7, label: 'All 7', when: (c) => c.n === 7 && c.values.any_size === true && !inPairs(c) },
  { v: 8, label: 'Top 8', when: (c) => c.n >= 8 && !inPairs(c) },
]
const size = (c: Ctx) => Number(c.values.size)

/** The sizes there are players for; without a match played there is no leader to crown. */
export function playoffSizes(players: number, played: number, anySize = true): number[] {
  const c: Ctx = { n: players, values: { played, any_size: anySize } }
  return SIZES.filter((s) => s.when!(c)).map((s) => Number(s.v))
}

function sizeNote(n: number): string {
  if (!n) return 'No more matches: whoever leads the table wins.'
  if (n === 2) return 'The two best of the table play for the win.'
  if (n === 4) return 'Two semi-finals, then the final.'
  if (n === 8) return 'Four quarter-finals, two semi-finals, then the final.'
  const resting = (n < 4 ? 4 : 8) - n
  return (resting === 1 ? 'The first of the table goes' : `The first ${resting} of the table go`)
    + ' straight to the ' + (n === 3 ? 'final.' : 'semi-finals.')
}

/** What the playoffs open on; the last one here is crowned. */
export const playoffsStart = (players: number, pairs = false): Values =>
  ({ size: players >= 4 ? 4 : players >= 2 && !pairs ? 2 : 0, bronze: false, best_of: 3, final_of: 0, pairs })

/** What they add to a pool's evening, or '' where there is no top 4. */
export function playoffsNote(p: Plan, pace: Pace | null): string {
  if (!isPoolFormat(p.format) || p.players < 4) return ''
  const pairs = isDoubles(p.format)
  const values = playoffsStart(p.players, pairs)
  const e = estimatePlayoffs(p, playoffsOf({ n: p.players, values }), pace)
  return e ? `Plus about\u00a0${span(e.avgMin)} for ${pairs ? 'the final' : 'Top 4 playoffs'}, best of ${values.best_of}.` : ''
}

export const PLAYOFFS: ModeSetup = {
  ...BASE_SETUP,
  game: [
    { kind: 'seg', id: 'size', label: 'Who plays on', def: 2, wrap: true, choices: SIZES,
      note: (c) => inPairs(c) && size(c) ? 'One match: 1st and 4th against 2nd and 3rd.' : sizeNote(size(c)) },
    { kind: 'toggle', id: 'bronze', label: 'Match for 3rd place', def: false, when: (c) => size(c) >= 4 && !inPairs(c) },
  ],
  match: [bestOf((c) => size(c) > 0), finalOf((c) => size(c) >= 3 && !inPairs(c))],
}

export function playoffsOf(c0: Ctx): Playoffs {
  const c = { ...c0, values: settle(PLAYOFFS, c0) }
  if (!size(c)) return { size: 0, legs_to_win: 1, bronze: false }
  const last = size(c) >= 3 && !inPairs(c) ? finalWins(c) : null
  return { size: size(c), legs_to_win: winsOf(c.values.best_of), ...(last ? { final_legs_to_win: last } : {}),
    bronze: size(c) >= 4 && !inPairs(c) && c.values.bronze === true }
}

// ── the finals of Groups and finals, once the groups are done ────────────────────────────
export const FINALS: ModeSetup = {
  ...BASE_SETUP,
  game: [semisOpt()],
  match: [bestOf(), finalOf(() => true)],
}

/** What the board answers: how the finals are planned, or were set. */
export interface FinalsState { semis: boolean; finals: { legs_to_win: number; final_legs_to_win: number } }

export function finalsValues(e: FinalsState): Values {
  const { legs_to_win: legs, final_legs_to_win: last } = e.finals
  return { semis: e.semis, best_of: 2 * legs - 1, final_of: last > legs ? 2 * last - 1 : 0 }
}

export function finalsOf(c0: Ctx): Finals {
  const c = { ...c0, values: settle(FINALS, c0) }
  const last = finalWins(c)
  return { semis: c.values.semis === true, legs_to_win: winsOf(c.values.best_of), ...(last ? { final_legs_to_win: last } : {}) }
}
