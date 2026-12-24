/** Unified opening-phase panel copy (Bull-Off + Killer weak-hand claim).
 *
 * One view for every OpeningPhase. Shared standing / mid-round-pull /
 * dart-to-player mapping (via `batch_seats`); `bulloff_view` re-exports for compat.
*/

export type OpeningState = {
  game?: string | null
  opening_phase?: boolean | null
  mode?: string | null
  players?: string[] | null
  round?: number | null
  current?: number | null
  current_player?: string | null
  is_over?: boolean | null
  winner?: string | null
  rethrow_reason?: string | null
  /** Seats still needing a result this round, in throw order.*/
  in_play?: number[] | null
  /** Seats expected in THIS pull batch (≤3).*/
  batch_seats?: number[] | null
  remaining_in_round?: number | null
  /** Killer claim: seat → claimed sector 1–20, or null.*/
  claimed?: Array<number | null> | null
} | null | undefined

export type OpeningView = {
  state?: OpeningState
  preview_state?: OpeningState
  held?: { score?: string | null }[] | null
  throw_in_visit?: number | null
  visit_cap?: number | null
}

export type OpeningClaim = {
  name: string
  /** Chip body after the name: `D14 ✓` / `throwing…` / `—` / `re-throw`.*/
  detail: string
  slot: number
  throwing: boolean
}

export type OpeningLines = {
  /** Panel header (emoji + short title).*/
  header: string
  /** The rule in one line.*/
  rule: string
  /** Whose dart is whose, in throwing order; '' while no dart stands.*/
  darts: string
  /** The instruction. `who` is the player chip in front of it ('' = none).*/
  who: string
  main: string
  /** The engine's own reason for a re-throw ('' = none).*/
  note: string
  /** True while this batch's darts are all in the board and must be pulled.*/
  standing: boolean
  /** Status-line sentence while the darts stand ('' = leave it to the default).*/
  status: string
  /** Killer claim chips; absent for Bull-Off.*/
  claims?: OpeningClaim[]
}

function batchSeatsOf(cs: NonNullable<OpeningState>, cap: number): number[] {
  if (Array.isArray(cs.batch_seats) && cs.batch_seats.length) return cs.batch_seats.slice(0, cap)
  if (Array.isArray(cs.in_play) && cs.in_play.length) return cs.in_play.slice(0, cap)
  return []
}

function remainingInRound(cs: NonNullable<OpeningState>): number {
  if (typeof cs.remaining_in_round === 'number') return cs.remaining_in_round
  if (Array.isArray(cs.in_play)) return cs.in_play.length
  return 0
}

/** Map held darts onto the current pull batch (2p / 3p / 4p batch 1 & 2).*/
function dartsLine(
  v: OpeningView,
  cs: NonNullable<OpeningState>,
  players: string[],
  cap: number,
): string {
  const held = Array.isArray(v.held) ? v.held : []
  if (!held.length || (v.throw_in_visit || 0)) return ''
  const batch = batchSeatsOf(cs, cap)
  if (batch.length) {
    return held.slice(0, batch.length).map((h, i) =>
      `${players[batch[i]!] ?? '?'} ${h.score || '—'}`).join(' · ')
  }
  // Legacy 2p bull-off without batch_seats: alternate from who threw first.
  const first = cs.current
  if (players.length === 2 && (first === 0 || first === 1)) {
    return held.slice(0, 2).map((h, i) =>
      `${players[i === 0 ? first : 1 - first]} ${h.score || '—'}`).join(' · ')
  }
  return ''
}

function midRoundPull(
  standing: boolean,
  s: NonNullable<OpeningState>,
  cs: NonNullable<OpeningState>,
  players: string[],
  cap: number,
  heldLen: number,
): { main: string; status: string } | null {
  if (!standing || s.is_over) return null
  const batch = batchSeatsOf(cs, cap)
  const rem = remainingInRound(cs)
  const after = Math.max(0, rem - (batch.length || cap))
  if (after <= 0) return null
  const nextSeat = (Array.isArray(cs.in_play) ? cs.in_play : [])
    .find((i) => !batch.includes(i))
  const next = (nextSeat != null ? players[nextSeat] : null) || s.current_player || 'next'
  const n = heldLen || batch.length || cap
  const main = `${n} darts in the board — pull them, then ${next} throws`
  return { main, status: main }
}

export function bulloffLines(v: OpeningView): OpeningLines {
  const cs = v.state || {}
  const s = v.preview_state || cs
  const players = (s.players || cs.players || []) as string[]
  const held = Array.isArray(v.held) ? v.held : []
  const cap = (typeof v.visit_cap === 'number' && v.visit_cap > 0) ? v.visit_cap : 2
  const standing = held.length > 0 && held.length + (v.throw_in_visit || 0) >= cap
  const many = players.length > 2
  const rule = s.mode === 'bulloff_nearest'
    ? 'the dart closer to the centre throws first'
    : many ? 'only the bull counts: inner beats outer; the tied players throw again'
      : 'only the bull counts: inner beats outer, anything else ties and both throw again'
  const darts = dartsLine(v, cs, players, cap)
  const round = Number(s.round || 1) > 1 ? ` · round ${Number(s.round)}` : ''
  const note = s.rethrow_reason || ''
  const label = s.mode === 'bulloff_nearest' ? 'nearest dart' : 'official (zones)'
  const header = `🎯 Bull-off · ${label}`

  if (s.is_over) {
    const w = s.winner || ''
    return {
      header, rule, darts, who: w,
      main: standing ? 'wins the bull and throws first — pull the darts' : 'wins the bull — throws first',
      note: '', standing,
      status: standing ? `${w} throws first — pull the darts` : '',
    }
  }

  const mid = midRoundPull(standing, s, cs, players, cap, held.length)
  if (mid) {
    return { header, rule, darts, who: '', main: mid.main, note, standing, status: mid.status }
  }

  if (standing) {
    const pull = many ? 'pull the darts' : 'pull both darts'
    return {
      header, rule, darts, who: '',
      main: 'No winner yet — ' + pull + ', then throw again' + round,
      note, standing,
      status: 'no winner yet — ' + pull + '. wrong? tap the dart',
    }
  }
  return {
    header, rule, darts, who: s.current_player || '',
    main: 'to throw at the bull' + round, note, standing, status: '',
  }
}

function claimChips(
  s: NonNullable<OpeningState>,
  players: string[],
): OpeningClaim[] {
  const claimed = Array.isArray(s.claimed) ? s.claimed : players.map(() => null)
  const round = Number(s.round || 1)
  const cur = s.current
  return players.map((name, i) => {
    const n = claimed[i]
    if (n != null && Number.isFinite(Number(n))) {
      return { name, detail: `D${Number(n)} ✓`, slot: i, throwing: false }
    }
    const throwing = !s.is_over && cur === i
    if (throwing) return { name, detail: 'throwing…', slot: i, throwing: true }
    return {
      name,
      detail: round > 1 ? 're-throw' : '—',
      slot: i,
      throwing: false,
    }
  })
}

export function killerClaimLines(v: OpeningView): OpeningLines {
  const cs = v.state || {}
  const s = v.preview_state || cs
  const players = (s.players || cs.players || []) as string[]
  const held = Array.isArray(v.held) ? v.held : []
  const cap = (typeof v.visit_cap === 'number' && v.visit_cap > 0) ? v.visit_cap : 3
  const standing = held.length > 0 && held.length + (v.throw_in_visit || 0) >= cap
  const rule = 'throw 1 dart with your weak hand — any number 1–20 becomes yours'
  const header = '🎯 Killer · weak-hand claim'
  const darts = dartsLine(v, cs, players, cap)
  const note = s.rethrow_reason || ''
  const claims = claimChips(s, players)
  const round = Number(s.round || 1) > 1 ? ` · round ${Number(s.round)}` : ''

  if (s.is_over) {
    if (standing) {
      const main = 'All numbers claimed — pull the darts to start Killer'
      return { header, rule, darts, who: '', main, note: '', standing, status: main, claims }
    }
    return {
      header, rule, darts, who: '', main: 'Starting Killer…', note: '',
      standing, status: '', claims,
    }
  }

  const mid = midRoundPull(standing, s, cs, players, cap, held.length)
  if (mid) {
    return { header, rule, darts, who: '', main: mid.main, note, standing, status: mid.status, claims }
  }

  if (standing) {
    const main = 'Pull the darts, then re-throw'
    return {
      header, rule, darts, who: '', main, note, standing,
      status: note ? main + '. wrong? tap the dart' : main + '. wrong? tap the dart',
      claims,
    }
  }

  return {
    header, rule, darts, who: s.current_player || '',
    main: 'to throw weak-handed' + round, note, standing, status: '', claims,
  }
}

export function openingLines(v: OpeningView): OpeningLines {
  const s = v.preview_state || v.state || {}
  if (s.game === 'killer_claim') return killerClaimLines(v)
  return bulloffLines(v)
}
