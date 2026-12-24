/**
 * The online bull-off screen: what both boards show from "throw at the bull" until the first
 * dart of leg 1. Pure state — no DOM. `app/bull_screen.ts` paints it.
 *
 * Why it exists: a bull-off can take several rounds. A tied round
 * showed neither player what the other had thrown; darts stood in the board
 * after their round was decided; and the switch to the leg was one faint line, so
 * the winner threw another dart at the bull while the other player waited.
 *
 * Three rules this module holds:
 *   - ONE instruction at a time: throw, pull, wait — or who throws first.
 *   - Every round is revealed, tied or not: both darts, both distances.
 *   - The opponent's dart stays hidden while its round is open: no
 *     score, no distance, no picture until the hub has decided the round.
 *   - The PULL is the confirm: a dart can be corrected until it is
 *     pulled, by either player, and the hub decides the round when both are pulled.
*/

type Dict = Record<string, unknown>

export type BullScreenInput = {
  online?: {
    bound?: boolean
    slot?: number | null
    bull?: {
      round?: number
      mine_in?: boolean
      opponent_in?: boolean
      /** The round the dart standing in THIS board was thrown in (bridge >= 0.2.32).*/
      dart_round?: number | null
      /** The hub decided the bull while this board's dart still stands (bridge >= 0.2.33):
       *  `bull_result` already holds the reveal, the 501 follows the pull.*/
      decided?: boolean | null
      /** The hub has this seat's PULL (bridge >= 0.2.33): the dart counts, no more corrections.
       *  The round is decided when both darts are pulled.*/
      mine_pulled?: boolean | null
      opponent_pulled?: boolean | null
      rethrow_reason?: string | null
      last_round?: { round?: number; darts?: Dict | null; mm?: Dict | null; reason?: string | null } | null
      /** More than two seats: this seat is out of the bull-off — the
       *  others tied for first and throw again. Absent for two seats.*/
      out?: boolean | null
      /** More than two seats: the seats still in the bull-off, and which of every seat's darts
       *  the hub holds / has the pull of (length = seats).*/
      in_play?: number[] | null
      seats_in?: boolean[] | null
      seats_pulled?: boolean[] | null
      /** Another seat's dart the hub already shows (bridge 0.2.49): it does so once every other
       *  seat has pulled, i.e. to players whose own dart is locked. Keyed by seat.*/
      seen?: Record<string, { score?: string | null; mm?: number | null } | null> | null
    } | null
    open_visit?: { seat?: number | null; darts?: unknown[] | null } | null
  } | null
  state?: { game?: string | null; players?: Array<string | null> | null
            legs?: Array<number | null> | null; darts?: Array<number | null> | null } | null
  held?: Array<{ score?: string | null; confirmed?: { x?: number | null; y?: number | null } | null
                 proposed?: { x?: number | null; y?: number | null } | null }> | null
  /** The hub's reveal once the bull-off decided leg 1 (bridge: both darts of that round).*/
  bull_result?: { round?: number; darts?: Dict | null; mm?: Dict | null; starter?: number | null; by?: string | null } | null
  /** The game changed under a dart still in the board (bull-off → match).*/
  awaiting_pull?: boolean | null
  /** This board's own bull dart as it stood when it was pulled (`heldBullDart`, kept by the
   *  painter): after the pull the board no longer holds it, and the player still sees it.*/
  my_bull?: { round: number; score: string | null; mm: number | null } | null
}

/**
 * This board's own bull dart while it stands in the board: its round, score and distance.
 * The painter keeps the last one, so the player's own lane shows it after the pull
 * (the lane still shows the dart after the pull). Null = no dart held
 * in a bull-off, or a dart of a round that is already over.
*/
export function heldBullDart(v: BullScreenInput | null | undefined): NonNullable<BullScreenInput['my_bull']> | null {
  const bull = v?.online?.bound ? v.online.bull : null
  const h = Array.isArray(v?.held) ? v!.held![0] : null
  if (!bull || typeof bull !== 'object' || !h) return null
  const round = Number(bull.round || 1)
  const dartRound = num(bull.dart_round)
  if (dartRound !== null && dartRound < round) return null
  return { round, score: label(h.score), mm: mmOf(h.confirmed || h.proposed) }
}

export type BullLane = {
  seat: number
  name: string
  you: boolean
  /** throw = still to throw · in = thrown, not revealed · shown = revealed · out = more than two
   *  seats: this seat is out of the bull-off (or was out of the revealed round) — not a dart*/
  state: 'throw' | 'in' | 'shown' | 'out'
  score: string | null
  /** Distance from the centre, one decimal; null = hidden, or a dart with no position.*/
  mm: number | null
  /** The opponent's close-up of this dart, once its round is revealed.*/
  url: string | null
  /** This dart won the bull.*/
  best: boolean
}

export type BullScreen = {
  kind: 'bull' | 'handover'
  round: number
  rule: string
  /** throw / pull / wait in the bull-off; first / second = who opens leg 1.*/
  action: 'throw' | 'pull' | 'wait' | 'first' | 'second'
  headline: string
  detail: string
  /** One per seat, in seat order (two, or three online).*/
  lanes: BullLane[]
  /** The round that just tied, revealed; null in round 1 and after the decision.*/
  last: { round: number; reason: string; lanes: BullLane[] } | null
  /** Always false while this screen exists: the match has not started scoring.*/
  scoring: false
  /** "<name> starts" once the bull-off is decided; null while the round is still open.*/
  starts: string | null
}

export const BULL_RULE = 'Closest to the centre throws first'

/** Opponent pictures by round and seat; the caller owns the blobs.*/
export type BullPics = (round: number, seat: number) => string | null

const noPics: BullPics = () => null

function num(v: unknown): number | null {
  return typeof v === 'number' && isFinite(v) ? v : null
}
function label(v: unknown): string | null {
  return typeof v === 'string' && v ? v : null
}
function mmOf(p: { x?: number | null; y?: number | null } | null | undefined): number | null {
  const x = num(p?.x), y = num(p?.y)
  return x === null || y === null ? null : Math.round(Math.hypot(x, y) * 10) / 10
}

/** "ann, bob and cam" — in seat order.*/
function andList(names: string[]): string {
  if (names.length <= 1) return names[0] || ''
  return names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1]
}

export function bullScreen(v: BullScreenInput | null | undefined, pics: BullPics = noPics): BullScreen | null {
  const s = bullScreenRaw(v, pics)
  if (!s) return null
  const winner = s.lanes.find((l) => l.best)
  return {
    ...s,
    scoring: false,
    starts: s.kind === 'handover' && winner ? `${winner.name} starts` : null,
  }
}

type BullScreenRaw = Omit<BullScreen, 'scoring' | 'starts'>

function bullScreenRaw(v: BullScreenInput | null | undefined, pics: BullPics): BullScreenRaw | null {
  const o = v?.online
  if (!v || !o || !o.bound) return null
  const p = v.state?.players || []
  // The seat count: the board's player list (three online), never fewer than two.
  const n = Array.isArray(p) && p.length > 2 ? p.length : 2
  const isSeat = (x: unknown): x is number => typeof x === 'number' && Number.isInteger(x) && x >= 0 && x < n
  const me = isSeat(o.slot) ? o.slot : null
  if (me === null) return null
  const opp = 1 - me
  const names: string[] = Array.from({ length: n }, (_, s) => String(p[s] || `Player ${s + 1}`))
  const seats = names.map((_, s) => s)
  const held = Array.isArray(v.held) ? v.held : []

  const lane = (seat: number, over: Partial<BullLane>): BullLane => ({
    seat, name: names[seat]!, you: seat === me, state: 'throw', score: null, mm: null, url: null,
    best: false, ...over,
  })
  /** My own dart once it is in: my score, my distance and my picture, never a blank "dart is
   *  in" — nothing about it is hidden from me. A dart this page did not see held (a reload)
   *  has only "dart is in".*/
  const mineIn = (round: number): BullLane => {
    const d = v.my_bull
    return d && d.round === round
      ? lane(me, { state: 'shown', score: d.score, mm: d.mm, url: pics(round, me) })
      : lane(me, { state: 'in' })
  }
  /** Another seat's dart while its round is open: what the hub shows of it — which is nothing
   *  until MY dart is pulled. Asked for only once my pull is in, whatever the hub sent.*/
  const theirs = (seat: number, round: number, isIn: boolean, minePulled: boolean,
                  seen: NonNullable<NonNullable<BullScreenInput['online']>['bull']>['seen']): BullLane => {
    const d = minePulled && isIn && seen && typeof seen === 'object' ? seen[String(seat)] : null
    return d && typeof d === 'object'
      ? lane(seat, { state: 'shown', score: label(d.score), mm: num(d.mm), url: pics(round, seat) })
      : lane(seat, { state: isIn ? 'in' : 'throw' })
  }
  /** A revealed round: every dart with what the hub said about it. More than two seats: a seat
   *  with no dart in that round was OUT of it (the hub leaves its key out, the bridge sends null),
   *  never an empty or voided dart.*/
  const revealed = (round: number, darts: Dict | null | undefined, mm: Dict | null | undefined,
                    best: number | null): BullLane[] => seats.map((seat) => {
    const score = label(darts?.[String(seat)])
    if (n > 2 && score === null) return lane(seat, { state: 'out' })
    return lane(seat, {
      state: 'shown', score, mm: num(mm?.[String(seat)]), url: pics(round, seat), best: best === seat,
    })
  })

  /** The decided bull, as both boards show it: both darts, and who opens leg 1.*/
  const decided = (res: NonNullable<BullScreenInput['bull_result']>, pulling: boolean): BullScreenRaw | null => {
    const starter = isSeat(res.starter) ? res.starter : null
    if (starter === null) return null
    const round = Number(res.round || 1)
    const mine = starter === me
    const base = { kind: 'handover' as const, round, rule: BULL_RULE, last: null,
      lanes: revealed(round, res.darts, res.mm, starter) }
    if (pulling) {
      return { ...base, action: 'pull', headline: 'Pull your dart',
        detail: mine ? 'You won the bull. Pull it, then throw your three darts.'
          : `${names[starter]} won the bull and throws first.` }
    }
    // Who won is the news ('a clear "This player won the bull off"');
    // who throws follows from it and is the second line.
    return mine
      ? { ...base, action: 'first', headline: 'You won the bull-off', detail: 'You throw first. Throw your three darts now.' }
      : { ...base, action: 'second', headline: `${names[starter]} won the bull-off`,
          detail: `${names[starter]} throws first. Wait for ${names[starter]}’s visit.` }
  }

  /** The bull-off of more than two seats, round by round: everyone still in it throws at once;
   *  a seat tied out waits while the others throw again (hub `in_play`, bridge `out`).*/
  const many = (bull: NonNullable<NonNullable<BullScreenInput['online']>['bull']>,
                base: { kind: 'bull'; round: number; rule: string; last: BullScreen['last'] }): BullScreenRaw => {
    const inPlay = Array.isArray(bull.in_play) ? bull.in_play.filter(isSeat) : seats
    const sIn = (s: number) => !!(Array.isArray(bull.seats_in) && bull.seats_in[s])
    const sPulled = (s: number) => !!(Array.isArray(bull.seats_pulled) && bull.seats_pulled[s])
    const out = bull.out === true
    const lanes = seats.map((s) => !inPlay.includes(s) ? lane(s, { state: 'out' })
      : s === me ? (bull.mine_in ? mineIn(base.round) : lane(s, { state: 'throw' }))
      : theirs(s, base.round, sIn(s), bull.mine_pulled === true, bull.seen))
    const others = inPlay.filter((s) => s !== me)
    // The bridge fails closed on a malformed `in_play` (out, with an empty list): nobody to name.
    const throwAgain = inPlay.length ? `${andList(inPlay.map((s) => names[s]!))} throw again for first.`
      : 'The others throw again for first.'
    if (held.length) {
      if (out) {
        return { ...base, action: 'pull', headline: 'Pull your dart', lanes,
          detail: `You are out of the bull-off — that dart does not count. Pull it. ${throwAgain}` }
      }
      const dartRound = num(bull.dart_round)
      const stale = base.last !== null && dartRound !== null && dartRound < base.round
      const h = held[0] || {}
      if (!stale) lanes[me] = lane(me, { state: 'shown', score: label(h.score), mm: mmOf(h.confirmed || h.proposed) })
      return { ...base, action: 'pull', headline: 'Pull your dart', lanes,
        detail: stale ? `Round ${base.last!.round} is over: ${base.last!.reason}. Pull, then throw again.`
          : 'Right? Pull it — that locks it in. Wrong? Tap here to see the board, then tap the dart.' }
    }
    if (out) return { ...base, action: 'wait', headline: 'Out of the bull-off', lanes, detail: throwAgain }
    const stillThrow = others.filter((s) => !sIn(s))
    const stillPull = others.filter((s) => sIn(s) && !sPulled(s))
    if (bull.mine_in) {
      if (bull.mine_pulled === false && !bull.opponent_pulled) {
        return { ...base, action: 'pull', lanes, headline: 'Pull your dart',
          detail: 'Pull it to lock it in — confirming on the tablet is not enough.' }
      }
      if (bull.mine_pulled === false) {
        return { ...base, action: 'pull', lanes, headline: 'Pull your dart',
          detail: `${andList(others.map((s) => names[s]!))} ${others.length === 1 ? 'has' : 'have'} pulled. Pull yours to lock it in — the result follows.` }
      }
      const waitOn = [...stillThrow, ...stillPull].sort((a, b) => a - b)
      if (!waitOn.length) {
        return { ...base, action: 'wait', lanes, headline: 'All darts are pulled', detail: 'The result is on its way.' }
      }
      const parts: string[] = []
      if (stillThrow.length) parts.push(`${andList(stillThrow.map((s) => names[s]!))} ${stillThrow.length === 1 ? 'still has' : 'still have'} to throw.`)
      if (stillPull.length) parts.push(`${andList(stillPull.map((s) => names[s]!))} ${stillPull.length === 1 ? 'still has' : 'still have'} to pull.`)
      return { ...base, action: 'wait', lanes, headline: `Wait for ${andList(waitOn.map((s) => names[s]!))}`,
        detail: `Your dart counts. ${parts.join(' ')}` }
    }
    const thrown = others.filter(sIn)
    return { ...base, action: 'throw', lanes,
      headline: base.round > 1 ? 'Throw again at the bull' : 'Throw one dart at the bull',
      detail: thrown.length
        ? `${andList(thrown.map((s) => names[s]!))}’s ${thrown.length === 1 ? 'dart is' : 'darts are'} in. Throw yours, check it, then pull it.`
        : 'You all throw now, each at your own board. Pull your dart to lock it in — all are shown when all are pulled.' }
  }

  const bull = o.bull
  if (bull && typeof bull === 'object') {
    // Decided while my dart still stands (it usually does: the second dart decides the round
    // the moment it lands). The reveal is NOW, not after the pull.
    const early = bull.decided && v.bull_result && typeof v.bull_result === 'object'
      ? decided(v.bull_result, held.length > 0) : null
    if (early) return early
    const round = Number(bull.round || 1)
    const lr = bull.last_round
    const lastRound = lr && typeof lr === 'object' ? Number(lr.round || round - 1) : null
    const last = lr && typeof lr === 'object' && lastRound !== null
      ? { round: lastRound, reason: String(lr.reason || '').split(' — ')[0] || 'the darts tied',
          lanes: revealed(lastRound, lr.darts, lr.mm, null) }
      : null
    const base = { kind: 'bull' as const, round, rule: BULL_RULE, last }
    if (n > 2) return many(bull, base)
    const lanes: BullLane[] = [lane(0, {}), lane(1, {})]
    lanes[opp] = theirs(opp, round, !!bull.opponent_in, bull.mine_pulled === true, bull.seen)
    if (held.length) {
      // A dart of mine is in the board. Whatever else is true, it comes out next. If the hub
      // has already moved to the next round, the dart is the OLD round's — say so, and do
      // not paint it into the new one.
      const dartRound = num(bull.dart_round)
      const stale = last !== null && dartRound !== null && dartRound < round
      const h = held[0] || {}
      if (!stale) lanes[me] = lane(me, { state: 'shown', score: label(h.score), mm: mmOf(h.confirmed || h.proposed) })
      return { ...base, action: 'pull', headline: 'Pull your dart', lanes,
        detail: stale ? `Round ${last!.round} is over: ${last!.reason}. Pull, then throw again.`
          : 'Right? Pull it — that locks it in. Wrong? Tap here to see the board, then tap the dart.' }
    }
    if (bull.mine_in) {
      lanes[me] = mineIn(round)
      if (bull.mine_pulled === false && !bull.opponent_pulled) {
        // Confirmed on the tablet, not pulled: "Confirm visit" commits
        // the dart here, but only the PULL tells the hub it counts. Saying "your dart counts"
        // now would leave both players waiting. (`=== false`: a bridge before 0.2.33 does not
        // send the field, and must not be told to pull for ever.)
        return { ...base, action: 'pull', lanes, headline: 'Pull your dart',
          detail: 'Pull it to lock it in — confirming on the tablet is not enough.' }
      }
      if (bull.mine_pulled === false) {
        return { ...base, action: 'pull', lanes, headline: 'Pull your dart',
          detail: `${names[opp]} has pulled. Pull yours to lock it in — the result follows.` }
      }
      return { ...base, action: 'wait', lanes,
        headline: bull.opponent_pulled ? 'Both darts are pulled' : `Wait for ${names[opp]}`,
        detail: bull.opponent_pulled ? 'The result is on its way.'
          : bull.opponent_in ? (lanes[opp]!.state === 'shown'
            ? `Your dart counts. ${names[opp]} can still correct that dart — it counts when it is pulled.`
            : `Your dart counts. ${names[opp]}’s dart is in — it still has to be pulled.`)
          : `Your dart counts. ${names[opp]} still has to throw.` }
    }
    return { ...base, action: 'throw', lanes,
      headline: round > 1 ? 'Throw again at the bull' : 'Throw one dart at the bull',
      detail: bull.opponent_in ? `${names[opp]}’s dart is in. Throw yours, check it, then pull it.`
        : 'You both throw now, each at your own board. Pull your dart to lock it in — both are shown when both are pulled.' }
  }

  // After the decision: who opens leg 1, until that leg has a dart.
  const res = v.bull_result
  const s = v.state || {}
  if (!res || typeof res !== 'object' || s.game !== 'match501') return null
  const sum = (a: unknown) => Array.isArray(a) ? a.reduce((n: number, x) => n + (Number(x) || 0), 0) : 0
  const pulling = !!v.awaiting_pull
  if (sum(s.legs) > 0 || sum(s.darts) > 0) return null
  if ((o.open_visit?.darts || []).length) return null
  if (held.length && !pulling) return null
  return decided(res, pulling)
}
