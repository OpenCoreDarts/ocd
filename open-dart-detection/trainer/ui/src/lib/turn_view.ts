/**
 * Whose turn is it, and what should THIS player do — online 501.
 *
 * The two screens of an online match (the tablet at the oche and the hosted board page)
 * used to be identical for both players: the only cue was one card's outline, the waiting
 * player's visit buttons stayed live and silently no-op'd, and prompts meant for the thrower
 * ("all good? just pull") were shown to the person who had nothing to pull. This module is
 * the ONE decision about the turn line, written from the reader's side: "Your turn",
 * "Bob is throwing", "Bob is checking their darts", "Bob busts — stays on 141".
 *
 * Inputs are the board's own online view (GameView.online — the same object on the LAN
 * tablet and on the hosted page, which reads the same board through the relay) and, on the
 * hosted page only, the hub's public match state (`HubFacts`). Every field beyond what the
 * bridge sends today is OPTIONAL and read defensively: absent means "no information",
 * never "all clear" (same rule as the lean /poll ticks).
 *
 * DOM-free on purpose: node --test drives this file (turn_view.test.ts).
*/

import { visitDartCount } from './visit_slots.ts'
import { bullScreen, BULL_RULE } from './online/bull_screen.ts'

export type OpenVisitLike = {
  seat?: number | null
  darts?: unknown[] | null
  /** The standing visit busted — the hub's own flag (bridge).*/
  busted?: boolean | null
  /** The visit won a leg (bridge `last_visit` carries it; tolerated on open_visit too).*/
  leg_won?: boolean | null
}

/**
 * Why the board is not taking darts (bridge `waiting_on`): null = on turn, or one of
 * "opponent_joining" | "syncing" | "opponent_throwing" | "opponent_not_pulled" | "seat_lost" |
 * "match_over". Unknown words are ignored, never guessed at.
*/
export type WaitingOn = string | null

export type OnlineLike = {
  bound?: boolean
  hub_status?: string | null
  is_my_turn?: boolean | null
  /** The bull phase before leg 1 (bridge): null outside it.*/
  bull?: { round?: number; mine_in?: boolean; opponent_in?: boolean; rethrow_reason?: string | null } | null
  name?: string | null
  slot?: number | null
  /** Seats this board holds. Sent only when that is two or more (bridge). */
  local_slots?: number[] | null
  /** The local player just handed to, until their first dart. Omitted when unset. */
  local_handover?: string | null
  /** Each seat's colour (six-digit hex or null), in seat order. */
  player_colors?: (string | null)[] | null
  pending_early?: number | null
  open_visit?: OpenVisitLike | null
  waiting_on?: WaitingOn
  /** Another seat took its pull back and has not pulled again (bridge): who, or null.*/
  taken_back?: { by?: string | null; seat?: number | null } | null
  /** The opponent's name when the wait is on them (bridge).*/
  waiting_for?: string | null
  /** The last CLOSED visit with the hub's bust flag — what the opponent just did (bridge).*/
  last_visit?: OpenVisitLike | null
  /** Presence of the OTHER seat's board as the hub reports it (bridge). `online: null` =
   *  the hub does not say — unknown, never read as "down".*/
  opponent_board?: { seated?: boolean | null; online?: boolean | null; last_seen?: unknown } | null
  /** More than two seats: every OTHER seat's board, in seat order, instead of
   *  `opponent_board`. `online: null` = unknown, as above.*/
  other_boards?: Array<{ seat?: number | null; name?: string | null; seated?: boolean | null
                         online?: boolean | null; last_seen?: unknown }> | null
  /** The board dropped its own state for the hub's after a refusal (bridge).*/
  resync?: { at?: number | null; why?: string | null } | null
  /** What became of the last dart thrown out of turn (bridge/trainer, MINOR 32).*/
  out_of_turn?: { outcome?: string | null; n?: number | null; at?: number | null } | null
  /** Contract (not sent yet): how the last match this board was bound to ended.
   *  Sent while `bound` is false, so the player is told who ended it.*/
  last_match?: {
    match_id?: string | null
    status?: string | null
    ended_by?: string | null
    winner?: string | null
  } | null
}

export type MatchStateLike = {
  players?: Array<string | null> | null
  remaining?: Array<number | null> | null
  legs?: Array<number | null> | null
  current?: number | null
  display_current?: number | null
  legs_to_win?: number | null
  winner?: string | null
  is_over?: boolean | null
  score?: number | null
}

export type TurnViewInput = {
  online?: OnlineLike | null
  state?: MatchStateLike | null
  preview_state?: MatchStateLike | null
  held?: unknown[] | null
  preview_busted?: boolean | null
  preview_over?: boolean | null
  is_over?: boolean | null
  visit_cap?: number | null
  awaiting_pull?: boolean | null
  throw_in_visit?: number | null
}

/** The hub's public GET /api/matches/<id>/state — the subset read here (hosted only).*/
export type HubFacts = {
  status?: string | null
  /** The match settings as the hub holds them (legs_to_win, start, double_out).*/
  cfg?: Record<string, any> | null
  players?: Array<string | null> | null
  /** `online` (presence of that seat's board) is read when the hub sends it; absent =
   *  unknown, never "down".*/
  seats?: Array<{ board_identity?: string | null; online?: boolean | null; connected_twice?: boolean | null } | null> | null
  holder?: number | null
  holder_player?: string | null
  last_visit_busted?: boolean | null
  leg_just_won?: boolean | null
  winner?: string | null
  /** Contract (not sent yet): display name of the player who ended (voided) the match.*/
  voided_by?: string | null
  /** Contract (not sent yet): seat index of the player who ended the match.*/
  voided_by_seat?: number | null
}

export type TurnTone = '' | 'mine' | 'theirs' | 'warn' | 'over'

export type TurnInfo = {
  tone: TurnTone
  /** The big line. '' = nothing to show (not bound).*/
  headline: string
  /** One short sentence under it.*/
  detail: string
  /** True = this board's visit controls do nothing right now: disable them.*/
  lock: boolean
  /** What the status bar's explanation cell says instead of a thrower's prompt. null =
   *  leave it to the normal chain (it is this player's visit).*/
  msg: string | null
  /** Thrower's six-digit hex, written onto the status cell as data-turn-color. The headline is a
   *  string, so this is the colour hook. Absent when the line has none. */
  color?: string
  /** The status cell's sentence: with the banner over the panel gone,
   * this is the ONE place the turn is said. A waiting board: what the other
   * player is doing (the headline), or a dart it holds early. Its own turn: news only ('' = the
   * normal chain owns the cell), except a shared board, which names the thrower when there is
   * no other news. Filled in by turnView for every branch.*/
  say?: string
}

const NONE: TurnInfo = { tone: '', headline: '', detail: '', lock: false, msg: null }

/** A seat of a match of `nSeats` (two unless said; three online), else null.*/
function seat(n: unknown, nSeats = 2): number | null {
  return typeof n === 'number' && Number.isInteger(n) && n >= 0 && n < nSeats ? n : null
}

/** The match's seat count: the board's own player list (or the hub's), never fewer than two.*/
export function seatCount(v: TurnViewInput | null | undefined, hub?: HubFacts | null): number {
  const a = (v && (v.state || {}).players) || hub?.players || []
  if (Array.isArray(a) && a.length > 2) return a.length
  // Before the game is installed (open, joining) the board may carry no players yet: the bridge's
  // `other_boards` (more than two seats only) is one row per OTHER seat.
  const ob = v?.online?.other_boards
  return Array.isArray(ob) && ob.length >= 2 ? ob.length + 1 : 2
}

/** "ann, bob and cam" — in seat order, never a placing.*/
function andList(names: string[]): string {
  if (names.length <= 1) return names[0] || ''
  return names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1]
}

function name(s: unknown): string {
  return typeof s === 'string' ? s.trim() : ''
}

/** Only a six-digit hex reaches a style or an attribute — it is another board's word. */
const SEAT_HEX = /^#[0-9a-fA-F]{6}$/

/** This board holds two or more players of the match, and it is their turn. */
function sharedTurn(o: OnlineLike): boolean {
  return o.is_my_turn === true && Array.isArray(o.local_slots) && o.local_slots.length > 1
}

/** The player at the engine seat (`display_current`), else this board's own name. */
function throwerName(v: TurnViewInput, hub?: HubFacts | null): string {
  const s = seat(stateOf(v).display_current, seatCount(v, hub))
  const named = s !== null ? players(v, hub)[s] : ''
  return named || name(v.online?.name)
}

function throwerColor(v: TurnViewInput, hub?: HubFacts | null): string {
  const colors = v.online?.player_colors
  if (!Array.isArray(colors)) return ''
  const s = seat(stateOf(v).display_current, seatCount(v, hub))
  if (s === null) return ''
  const c = colors[s]
  return typeof c === 'string' && SEAT_HEX.test(c) ? c : ''
}

/** A handover leads the detail; busts and a board that is down stay after it. */
function withHandover(o: OnlineLike, who: string, detail: string): string {
  if (!name(o.local_handover) || !who) return detail
  const lead = `Next at this board: ${who}`
  return detail ? `${lead}. ${detail}` : lead
}

/** The status cell has no colour of its own: the thrower's hex, or cleared. */
export function applyTurnColor(
  cell: {
    getAttribute?(name: string): string | null
    setAttribute(name: string, value: string): void
    removeAttribute(name: string): void
  } | null,
  t: { color?: string | null },
): void {
  if (!cell) return
  const hex = t.color && SEAT_HEX.test(t.color) ? t.color : ''
  const cur = cell.getAttribute ? (cell.getAttribute('data-turn-color') || '') : ''
  if (cur === hex) return
  if (hex) cell.setAttribute('data-turn-color', hex)
  else cell.removeAttribute('data-turn-color')
}

function stateOf(v: TurnViewInput): MatchStateLike {
  // The committed state is the truth for the OPPONENT (their darts are already replayed in);
  // for the thrower's own preview the caller uses remainingOf(.., preview).
  return (v.state || {}) as MatchStateLike
}

/**
 * What the CARDS show: the committed state with the batch preview laid over it (same merge as
 * the hosted match view). Legs and the next leg's starter must be read from here, or
 * the line under the turn says "Legs 0–0" while the winner's card already says 1.
*/
export function shownState(v: TurnViewInput): MatchStateLike {
  const c = (v.state || {}) as MatchStateLike
  const p = v.preview_state
  return p && typeof p === 'object' ? { ...c, ...p } : c
}

/** This viewer's seat: the bridge's `slot`, else the player name found in the match.*/
export function mySeat(v: TurnViewInput): number | null {
  const o = v.online || {}
  const n = seatCount(v)
  const s = seat(o.slot, n)
  if (s !== null) return s
  const me = name(o.name).toLowerCase()
  const players = stateOf(v).players || []
  if (!me) return null
  const i = players.findIndex((p) => name(p).toLowerCase() === me)
  return seat(i, n)
}

function players(v: TurnViewInput, hub?: HubFacts | null): string[] {
  const a = stateOf(v).players || hub?.players || []
  return Array.from({ length: seatCount(v, hub) }, (_, s) => name(a[s]))
}

/** The opponent's display name — never empty.*/
export function opponentName(v: TurnViewInput, hub?: HubFacts | null): string {
  const wf = name(v.online?.waiting_for)
  if (wf) return wf
  const me = mySeat(v)
  const p = players(v, hub)
  // More than two seats: no one opponent — the player who throws after this one, round the table.
  if (p.length > 2) return (me !== null && p[(me + 1) % p.length]) || 'the next player'
  if (me !== null && p[1 - me]) return p[1 - me]
  const mine = name(v.online?.name).toLowerCase()
  const other = p.find((n) => n && n.toLowerCase() !== mine)
  return other || 'Your opponent'
}

/**
 * The remaining of the player whose darts are on the board (the thrower), not of whoever
 * `cur` points at. After a bust the engine has already rotated `cur` to the opponent, so the
 * legged state's `score` is the OPPONENT's remaining — that is how "score stays 441" was
 * printed to a player on 141. Falls back to `score` for single-player x01.
*/
export function throwerRemaining(s: MatchStateLike | null | undefined): number | null {
  if (!s) return null
  const rem = s.remaining
  if (Array.isArray(rem)) {
    const dc = seat(s.display_current, rem.length) ?? seat(s.current, rem.length)
    if (dc !== null && typeof rem[dc] === 'number') return rem[dc] as number
  }
  return typeof s.score === 'number' ? s.score : null
}

function legsLine(v: TurnViewInput, hub?: HubFacts | null): string {
  const s = shownState(v)
  const L = s.legs
  if (!Array.isArray(L)) return ''
  const p = players(v, hub)
  const a = Number(L[0] || 0), b = Number(L[1] || 0)
  const to = typeof s.legs_to_win === 'number' ? ` · first to ${s.legs_to_win}` : ''
  if (p.length > 2) {
    const each = p.map((_, i) => Number(L[i] || 0))
    if (p.some((x) => !x)) return `Legs ${each.join('–')}${to}`
    return `Legs: ${p.map((x, i) => `${x} ${each[i]}`).join(' · ')}${to}`
  }
  if (!p[0] || !p[1]) return `Legs ${a}–${b}${to}`
  return `Legs: ${p[0]} ${a} · ${p[1]} ${b}${to}`
}

function waitingReason(w: WaitingOn | undefined): string {
  return typeof w === 'string' ? w.trim() : ''
}

function opponentBoardDown(v: TurnViewInput, hub: HubFacts | null | undefined, opp: number | null): boolean {
  if (seatCount(v, hub) > 2) return opp !== null && downBoards(v, hub).includes(opp)
  const ob = v.online?.opponent_board
  if (ob && typeof ob === 'object' && ob.seated !== false && ob.online === false) return true
  if (opp !== null && hub && Array.isArray(hub.seats)) {
    const s = hub.seats[opp]
    if (s && s.board_identity && s.online === false) return true
  }
  return false
}

/** More than two seats: the OTHER seats whose board the bridge (`other_boards`) or the hub says is
 *  not answering. Unknown presence is never "down".*/
function downBoards(v: TurnViewInput, hub: HubFacts | null | undefined): number[] {
  const n = seatCount(v, hub)
  const me = mySeat(v)
  const out: number[] = []
  for (let s = 0; s < n; s++) {
    if (s === me) continue
    const row = (v.online?.other_boards || []).find((b) => b && seat(b.seat, n) === s)
    const viaBridge = !!(row && row.seated !== false && row.online === false)
    const h = hub && Array.isArray(hub.seats) ? hub.seats[s] : null
    const viaHub = !!(h && h.board_identity && h.online === false)
    if (viaBridge || viaHub) out.push(s)
  }
  return out
}

/** The board threw its own visit away for the hub's (bridge `resync`) — said while it is news.*/
export function resyncNote(v: TurnViewInput, nowS: number = Date.now() / 1000): string {
  const r = v.online?.resync
  if (!r || typeof r.at !== 'number' || nowS - r.at > 30) return ''
  return 'ocdarts.com did not count that dart — board re-synced from the site.'
}

/** The out-of-turn dart the player should hear about — only the outcomes that LOST it,
 *  and only while it is news (the stamp is epoch seconds). Parked darts are said elsewhere.*/
export function outOfTurnNote(v: TurnViewInput, nowS: number = Date.now() / 1000): string {
  const o = v.online?.out_of_turn
  // Brief: news for one look at the board, then the line goes back to its job.
  if (!o || typeof o.at !== 'number' || nowS - o.at > 15) return ''
  const out = name(o.outcome)
  const n = Math.max(1, Number(o.n || 1))
  if (out === 'played') {
    return n === 1 ? 'Your early dart counts as dart 1.' : `Your ${n} early darts count as darts 1–${n}.`
  }
  if (out === 'overflow') return 'A dart thrown before your turn did not count — only 3 are held.'
  if (out === 'leg_over') return 'A dart thrown before your turn did not count — that leg is over.'
  if (out === 'discarded') return 'A dart thrown before your turn did not count.'
  if (out === 'pulled') return 'An early dart was pulled out before your turn — it did not count.'
  if (out === 'no_tip') return 'A dart thrown before your turn could not be read — tap it in on your turn.'
  return ''
}

function dartsOf(ov: OpenVisitLike | null | undefined, who: number | null, nSeats = 2): number {
  if (!ov || who === null || seat(ov.seat, nSeats) !== who) return 0
  return Array.isArray(ov.darts) ? ov.darts.length : 0
}

/** Who ended the match, in words — null when nobody can say.*/
export function endedBy(v: TurnViewInput, hub?: HubFacts | null): string | null {
  const lm = v.online?.last_match
  const fromBoard = name(lm?.ended_by)
  if (fromBoard) return fromBoard
  const byName = name(hub?.voided_by)
  if (byName) return byName
  const bySeat = seat(hub?.voided_by_seat, seatCount(v, hub))
  if (bySeat !== null) {
    const p = players(v, hub)
    if (p[bySeat]) return p[bySeat]
  }
  return null
}

function endedLine(v: TurnViewInput, hub: HubFacts | null | undefined): TurnInfo {
  const who = endedBy(v, hub)
  const me = name(v.online?.name).toLowerCase()
  const headline = who
    ? (who.toLowerCase() === me ? 'You ended the match' : `${who} ended the match`)
    : 'The match was ended'
  return { tone: 'over', headline, detail: 'Nothing more counts here. Back to the room to play again.', lock: true, msg: null }
}

/** THE decision. See the module comment.*/
export function turnView(v: TurnViewInput | null | undefined, hub?: HubFacts | null): TurnInfo {
  const t0 = turnViewCore(v, hub)
  const t: TurnInfo = { ...t0, say: t0.say ?? (t0.lock ? t0.headline.replace(/ — wait$/, '') : '') }
  // A board in the live room twice (the hub saw it pushed out under its own name twice):
  // its pictures get lost. Said under the turn line, which keeps saying whose turn it is
  // (the only symptom had been close-ups that never came).
  if (!v || !v.online || !v.online.bound || !t.headline || !hub || !Array.isArray(hub.seats)) return t
  const me = mySeat(v)
  if (me === null) return t
  const twice = (s: number) => !!(hub.seats && hub.seats[s] && hub.seats[s]!.connected_twice)
  if (twice(me)) return withTwice(t, 'Your board is in the live room twice — pictures get lost. Restart your board.',
    'Your board is in the live room twice — restart it')
  const p = players(v, hub)
  if (p.length > 2) {
    const other = p.findIndex((_, s) => s !== me && twice(s))
    if (other >= 0) {
      const whoTwice = p[other] || 'A player'
      return withTwice(t, `${whoTwice}’s board is in the live room twice — its pictures get lost until it is restarted.`,
        `${whoTwice}’s board is in the live room twice`)
    }
    return t
  }
  const opp = 1 - me
  if (twice(opp)) {
    const whoTwice = opponentName(v, hub)
    return withTwice(t, `${whoTwice}’s board is in the live room twice — its pictures get lost until it is restarted.`,
      `${whoTwice}’s board is in the live room twice`)
  }
  return t
}

/** A closer already ends the sentence: a space. Otherwise a period, never two. */
function joinSentence(left: string, right: string): string {
  const a = left.trim()
  if (!a) return right
  return a + (/[.!?]$/.test(a) ? ' ' : '. ') + right
}

/** A board reported twice is said after the turn line. An empty detail keeps today's warning
 *  alone. A detail that is already set stays, and so does a say that is not that detail
 *  (the bull line is the headline, while the detail is the rules). */
function withTwice(t: TurnInfo, warning: string, alone: string): TurnInfo {
  if (!t.detail) return { ...t, detail: warning, say: alone }
  const detail = joinSentence(t.detail, warning)
  const say = t.say && t.say !== t.detail ? joinSentence(t.say, warning) : detail
  return { ...t, detail, say }
}

function turnViewCore(v: TurnViewInput | null | undefined, hub?: HubFacts | null): TurnInfo {
  if (!v) return NONE
  const o = v.online
  if (!o) return NONE
  const hubStatus = name(hub?.status)
  if (!o.bound) {
    // The board lets go of a match the moment it ends. Say how it ended, if anyone knows.
    const lmStatus = name(o.last_match?.status)
    if (lmStatus === 'voided' || hubStatus === 'voided') return endedLine(v, hub)
    return NONE
  }
  const status = name(o.hub_status) || hubStatus
  const me = mySeat(v)
  const n = seatCount(v, hub)
  const many = n > 2
  // Two seats: THE opponent. More: the seat holding the board (display_current, the thrower until
  // their pull) when it is not this one — the one this board waits on (bridge `waiting_for`).
  const holderSeat = seat(stateOf(v).display_current, n)
  const oppSeat: number | null = me === null ? null
    : !many ? 1 - me : holderSeat !== null && holderSeat !== me ? holderSeat : null
  const opp = opponentName(v, hub)
  // Who throws after the holder: the engine's `current` once the holder's visit is over.
  const nextSeat = seat(stateOf(v).current, n)
  const nextName = (s: number | null) => (s !== null && players(v, hub)[s]) || 'the next player'

  const legs = legsLine(v, hub)

  if (status === 'voided' || hubStatus === 'voided') return endedLine(v, hub)
  if (status === 'done' || v.is_over || stateOf(v).is_over) {
    const w = name(stateOf(v).winner) || name(hub?.winner)
    const mine = w && w.toLowerCase() === name(o.name).toLowerCase()
    return {
      tone: 'over',
      headline: w ? (mine ? 'You win the match' : `${w} wins the match`) : 'Match over',
      detail: legs, lock: false, msg: null,
    }
  }
  if (status === 'open' && many) {
    const p = players(v, hub)
    const missing = hub && Array.isArray(hub.seats)
      ? p.map((x, s) => ({ x, s })).filter(({ s }) => s !== me && !(hub.seats![s] && hub.seats![s]!.board_identity))
      : []
    return {
      tone: 'theirs', headline: 'Waiting for the other players',
      detail: missing.length
        ? `${andList(missing.map(({ x, s }) => x || `Player ${s + 1}`))} ${missing.length === 1 ? 'has' : 'have'} not put a board in this match yet.`
        : 'The match starts when every board is in.',
      lock: true, msg: 'match not started yet',
    }
  }
  if (status === 'open') {
    let detail = 'The match starts when both boards are in.'
    if (oppSeat !== null && hub && Array.isArray(hub.seats)) {
      const s = hub.seats[oppSeat]
      if (!s || !s.board_identity) detail = `${opp} has not put a board in this match yet.`
    }
    const known = opp !== 'Your opponent'
    return {
      tone: 'theirs', headline: known ? `Waiting for ${opp}` : 'Waiting for your opponent',
      detail, lock: true, msg: 'match not started yet',
    }
  }
  if (status !== 'live') return NONE

  const reason = waitingReason(o.waiting_on)
  if (reason === 'match_over') {
    return { tone: 'over', headline: 'Match over', detail: legs, lock: false, msg: null }
  }
  if (reason === 'seat_lost') {
    // The alert row above the scoreboard carries the full sentence (lib/online/online_alert).
    return {
      tone: 'warn', headline: 'This board lost its seat',
      detail: 'Re-seat it from ocdarts.com — your darts are held, none are lost.',
      lock: false, msg: null,
    }
  }
  // Another seat reopened its visit (online revert pull): its darts are back
  // in play until its second pull. This board may already have been told "your turn" — say
  // the wait at once; darts thrown meanwhile are kept by the bridge and count after the pull.
  const tb = o.taken_back
  if (tb && typeof tb === 'object' && typeof tb.by === 'string' && tb.by) {
    return {
      tone: 'theirs', headline: `${tb.by} took their pull back — wait`,
      detail: 'Their visit is open again. A dart you throw now is kept and counts once they pull.',
      lock: true, msg: `waiting for ${tb.by} to pull`,
    }
  }
  const down = opponentBoardDown(v, hub, oppSeat)
  const turn = o.is_my_turn
  const oot = [resyncNote(v), outOfTurnNote(v)].filter(Boolean).join(' ')
  const shared = sharedTurn(o)
  const who = shared ? throwerName(v, hub) : ''
  const seatHex = who ? throwerColor(v, hub) : ''
  const bull = o.bull
  if (bull && typeof bull === 'object') {
    // The bull-off before leg 1: one dart each at their own bull, at the same time, hidden
    // from each other until both are in; the hub then reveals the round. The board is
    // covered by the bull-off screen (lib/online/bull_screen), and this line says the SAME
    // thing in the same words — one instruction, never two.
    const bs = bullScreen(v as any)
    if (bs) {
      const waiting = bs.action === 'wait'
      // This board still has its bull dart to throw: name the local player.
      const naming = !!(who && bs.action === 'throw')
      const again = bs.action === 'throw' && bs.last ? `Round ${bs.last.round}: ${bs.last.reason}. ` : ''
      const detail = `${again}${bs.detail} ${bs.rule}.`
      const info: TurnInfo = {
        tone: waiting ? 'theirs' : 'mine',
        headline: naming ? `Bull-off: ${who} throws` : bs.headline,
        detail: naming ? withHandover(o, who, detail) : detail,
        lock: waiting, msg: waiting ? (many ? 'waiting for the bull-off' : `waiting for ${opp}’s bull`) : null,
      }
      if (naming && seatHex) info.color = seatHex
      // The cell says this line. A handover already leads the detail; otherwise the headline.
      if (naming) info.say = name(o.local_handover) ? info.detail : info.headline
      return info
    }
    // No seat known yet (the envelope names none): say only what is certain.
    return { tone: 'theirs', headline: 'Bull-off', detail: `${BULL_RULE}.`, lock: false, msg: null }
  }
  if (turn === true) {
    // The thrower's own prompts (bust, leg won, "all good? just pull") stay with the normal
    // chain — they are addressed to the right person now. The banner only says whose turn,
    // and what the opponent just did if it was a bust (their open visit is gone by now).
    const lv = o.last_visit
    // Whose visit that was: THE opponent's, or (more seats) any other seat's.
    const lvSeat = many ? (lv ? seat(lv.seat, n) : null) : oppSeat
    const lvBust = !!(lv && lvSeat !== null && lvSeat !== me && seat(lv.seat, n) === lvSeat && lv.busted
      && Array.isArray(lv.darts) && lv.darts.length && !v.held?.length)
    const s0 = stateOf(v)
    const oppLeft = lvSeat !== null && Array.isArray(s0.remaining) && typeof s0.remaining[lvSeat] === 'number'
      ? ` — still on ${s0.remaining[lvSeat]}` : ''
    const cap0 = typeof v.visit_cap === 'number' && v.visit_cap > 0 ? v.visit_cap : 3
    // Darts the BOARD counts in this visit — including the hub's counted dart after a restart
    // mid-visit, or the line said "Your turn" over a full visit.
    const held = visitDartCount(v as any)
    const sh = shownState(v)
    // The line tracks the thrower's own visit, so it never contradicts the panel under it.
    // A leg won by darts still in review: the engine's preview has already counted it
    // (preview legs > committed legs) — `preview_over` only flags the MATCH-winning one.
    const sumLegs = (x: MatchStateLike) => Array.isArray(x.legs) ? x.legs.reduce<number>((t, y) => t + Number(y || 0), 0) : 0
    if (v.preview_over || (v.preview_state && sumLegs(sh) > sumLegs(stateOf(v)))) {
      const legNo = sumLegs(sh)
      const next = seat(sh.current, n)
      const p = players(v, hub)
      const starter = next === null ? '' : next === me ? 'you throw first' : `${p[next] || opp} throws first`
      return {
        tone: 'mine', headline: sh.is_over ? 'You win the match!' : `You win leg ${legNo}!`,
        detail: sh.is_over ? 'Confirm your visit to finish it.'
          : `Confirm, then pull${starter ? ` — ${starter} in leg ${legNo + 1}` : ''}`,
        lock: false, msg: null,
      }
    }
    if (v.preview_busted) {
      return { tone: 'mine', headline: 'Bust — pull your darts', detail: `then it’s ${opp}’s turn`, lock: false, msg: null }
    }
    if (!held && (v.awaiting_pull || Number(v.throw_in_visit || 0) >= cap0)) {
      return { tone: 'mine', headline: 'Pull your darts', detail: `then it’s ${opp}’s turn`, lock: false, msg: null }
    }
    if (held >= cap0) {
      return { tone: 'mine', headline: 'Visit full — pull your darts', detail: `check them first — then it’s ${opp}’s turn`, lock: false, msg: null }
    }
    // More seats: on my own turn no one holds the board but me — any other board that is down.
    const downOther = many ? downBoards(v, hub) : []
    // Two or more local players share this board: "Your turn" does not say who is throwing.
    const named = !!who
    const raw = many
      ? (downOther.length ? `${nextName(downOther[0]!)}’s board is not answering — your darts still count`
        : lvBust ? `${nextName(lvSeat)} busted${oppLeft}` : (oot || ''))
      : down ? `${opp}’s board is not answering — your darts still count`
      : lvBust ? `${opp} busted${oppLeft}` : (oot || '')   // legs: on the cards, '(1)'
    const mineTurn: TurnInfo = {
      tone: 'mine', headline: named ? `${who}'s turn` : 'Your turn',
      detail: named ? withHandover(o, who, raw) : raw,
      lock: false, msg: null,
    }
    if (named && seatHex) mineTurn.color = seatHex
    // The cell says the name when it has no other news; a handover or a bust stays the sentence.
    mineTurn.say = mineTurn.detail || (named ? mineTurn.headline : '')
    return mineTurn
  }
  if (reason === 'syncing' || turn !== false) {
    return { tone: 'theirs', headline: 'Joining the match…', detail: legs, lock: true, msg: 'joining the match…' }
  }

  // Not my turn. What is the opponent doing?
  if (down) {
    return {
      tone: 'warn', headline: `${opp}’s board is not answering`, say: `${opp}’s board is not answering — wait, or End match`,
      detail: `${opp}’s darts cannot reach the match. Wait for the board to come back, or End match.`,
      lock: true, msg: 'wait, or End match',
    }
  }
  const s = stateOf(v)
  const ov = o.open_visit || null
  const cap = typeof v.visit_cap === 'number' && v.visit_cap > 0 ? v.visit_cap : 3
  const standing = dartsOf(ov, oppSeat, n)
  const hubHolds = oppSeat !== null && hub && seat(hub.holder, n) === oppSeat
  const busted = !!(dartsOf(ov, oppSeat, n) && ov?.busted) || !!(hubHolds && hub!.last_visit_busted)
  const legWon = !!(dartsOf(ov, oppSeat, n) && ov?.leg_won) || !!(hubHolds && hub!.leg_just_won)
  // The engine's `current` has moved past the holder: their visit is over, the darts still stand.
  const rotated = oppSeat !== null && seat(s.display_current, n) === oppSeat
    && (many ? nextSeat !== null && nextSeat !== oppSeat : seat(s.current) === me)
  const done = busted || legWon || standing >= cap || (rotated && standing > 0)
    || reason === 'opponent_not_pulled'
  // More seats: who throws after the holder. The engine moves `current` on at dart 3; after a
  // bust or a short visit it stays on the holder until the commit — then the next thrower is the
  // seat after the holder, round the table (never "me" by default).
  const upNext = many && oppSeat !== null && (nextSeat === null || nextSeat === oppSeat)
    ? (oppSeat + 1) % n : nextSeat
  const mineNext = !many || upNext === me
  const after = (who: string) => mineNext ? `Your turn as soon as ${who} pulls.`
    : `${nextName(upNext)} throws next, once ${who} pulls.`
  const afterMsg = mineNext ? 'your turn after the pull' : `${nextName(upNext)} throws next`
  const early = Number(o.pending_early || 0)
  const when = (reason === 'opponent_not_pulled' || done) && mineNext ? `when ${opp} pulls` : 'on your turn'
  const earlyNote = (early > 0
    ? ` ${early} dart${early === 1 ? '' : 's'} held — ${early === 1 ? 'counts' : 'count'} ${when}.`
    : '') + (oot ? ' ' + oot : '')

  if (busted) {
    const left = oppSeat !== null && Array.isArray(s.remaining) && typeof s.remaining[oppSeat] === 'number'
      ? ` — stays on ${s.remaining[oppSeat]}` : ''
    return {
      tone: 'theirs', headline: `${opp} busts${left}`,
      say: early > 0 || oot ? earlyNote.trim() : undefined,
      detail: (many && !mineNext ? `That visit does not count. ${nextName(upNext)} throws next, once ${opp} pulls.`
        : `That visit does not count. Your turn once ${opp} pulls.`) + earlyNote,
      lock: true, msg: afterMsg,
    }
  }
  if (legWon) {
    return {
      tone: 'theirs', headline: `${opp} takes the leg`,
      say: early > 0 || oot ? earlyNote.trim() : undefined,
      // What happened to a dart thrown into that leg outranks the score (the cards show the
      // legs): "did not count — that leg is over" was never seen.
      detail: earlyNote.trim() || legs || 'Next leg starts after the pull.',
      lock: true, msg: 'next leg after the pull',
    }
  }
  if (done) {
    return {
      tone: 'theirs', headline: `${opp} is checking the darts`,
      say: early > 0 || oot ? earlyNote.trim() : undefined,
      detail: after(opp) + earlyNote,
      lock: true, msg: afterMsg,
    }
  }
  const nth = standing > 0 ? ` · dart ${standing + 1} of ${cap}` : ''
  return {
    tone: 'theirs', headline: `${opp} is throwing${nth}`,
      say: early > 0 || oot ? earlyNote.trim() : undefined,
    // only news: the WAIT box below already says wait (duplicate messages)
    detail: earlyNote ? earlyNote.trim() : '',
    lock: true, msg: 'wait for your turn',
  }
}

/** Was the standing visit of `seatIdx` a bust? (paints BUST instead of −180 on the card)*/
export function visitBustedFor(v: TurnViewInput, seatIdx: number, hub?: HubFacts | null): boolean {
  const me = mySeat(v)
  const n = seatCount(v, hub)
  if (me !== null && seatIdx === me && v.preview_busted) return true
  const ov = v.online?.open_visit
  if (ov && seat(ov.seat, n) === seatIdx && ov.busted && dartsOf(ov, seatIdx, n)) return true
  return !!(hub && seat(hub.holder, n) === seatIdx && hub.last_visit_busted)
}

/**
 * The leg-win announcement, from the legs moving between two views of the SAME match.
 * Returns null when nothing was won (or on the first view — a reload must not re-announce).
*/
export function legWonNotice(
  prevLegs: Array<number | null> | null | undefined,
  v: TurnViewInput,
): string | null {
  const s = shownState(v)
  const L = s.legs
  if (!Array.isArray(prevLegs) || !Array.isArray(L)) return null
  if (L.length > 2) return legWonNoticeMany(prevLegs, v, L)
  const a0 = Number(prevLegs[0] || 0), b0 = Number(prevLegs[1] || 0)
  const a = Number(L[0] || 0), b = Number(L[1] || 0)
  if (a + b <= a0 + b0) return null
  const winSeat: 0 | 1 = a > a0 ? 0 : 1
  const p = players(v)
  const me = mySeat(v)
  const who = me === winSeat ? 'You win' : `${p[winSeat] || 'Seat ' + (winSeat + 1)} wins`
  const legNo = a + b
  // The deciding leg is the MATCH — "wins leg 2 · 2–0" undersold it.
  const need = typeof s.legs_to_win === 'number' ? s.legs_to_win : null
  if (s.is_over || v.is_over || (need !== null && Math.max(a, b) >= need)) {
    return `🏆 ${who} the match ${a}–${b}!`
  }
  let next = ''
  if (!s.is_over && !v.is_over) {
    const starter = seat(s.current)
    if (starter !== null) {
      next = me === starter
        ? ` · you throw first in leg ${legNo + 1}`
        : ` · ${p[starter] || 'Seat ' + (starter + 1)} throws first in leg ${legNo + 1}`
    }
  }
  return `🎉 ${who} leg ${legNo} · ${a}–${b}${next}`
}

/** legWonNotice for more than two seats: the legs read in seat order ("1–0–0"), never as a placing.*/
function legWonNoticeMany(prevLegs: Array<number | null>, v: TurnViewInput, L: Array<number | null>): string | null {
  const s = shownState(v)
  const now = L.map((x) => Number(x || 0))
  const before = now.map((_, i) => Number(prevLegs[i] || 0))
  const sum = (x: number[]) => x.reduce((t, y) => t + y, 0)
  if (sum(now) <= sum(before)) return null
  const winSeat = now.findIndex((x, i) => x > before[i]!)
  const p = players(v)
  const me = mySeat(v)
  const who = me === winSeat ? 'You win' : `${p[winSeat] || 'Seat ' + (winSeat + 1)} wins`
  const legNo = sum(now)
  const score = now.join('–')
  const need = typeof s.legs_to_win === 'number' ? s.legs_to_win : null
  if (s.is_over || v.is_over || (need !== null && Math.max(...now) >= need)) return `🏆 ${who} the match ${score}!`
  const starter = seat(s.current, now.length)
  const next = starter === null ? ''
    : me === starter ? ` · you throw first in leg ${legNo + 1}`
    : ` · ${p[starter] || 'Seat ' + (starter + 1)} throws first in leg ${legNo + 1}`
  return `🎉 ${who} leg ${legNo} · ${score}${next}`
}

/** "pull the darts off the board, then throw" — online, the next throw is the opponent's.*/
export function pullMsg(v: TurnViewInput | null | undefined): string {
  if (v && v.online && v.online.bound && name(v.online.hub_status) === 'live') {
    return `pull your darts — then it’s ${opponentName(v)}’s turn`
  }
  return 'pull the darts off the board, then throw'
}

/** ➕ Dart on a visit with no dart left to add: the darts ✓ Confirm already
 *  committed count as well as the card's. With nothing on the card there is nothing to phantom —
 *  the next thing is the pull. null = there is room.*/
export function addFullMsg(a: { heldN: number; committed: number; cap: number },
                           v: TurnViewInput | null | undefined): string | null {
  if (a.heldN + a.committed < a.cap) return null
  return a.heldN === 0
    ? 'visit is full — ' + pullMsg(v)
    : 'visit is full — phantom the miss-detection first, then ➕ Dart'
}

/** A held dart ended the visit before its third dart (server `preview_visit_closed`): a checkout
 *  in Checkout 121 / Finishing 50, a leg won in a match. The next thing at the board is the pull,
 *  never a dart. A bust and a finished
 *  game keep their own sentences; this is only the finish that is not the game's end.*/
export function closedVisitMsg(mode: string | null | undefined): string {
  return (mode === 'checkout' || mode === 'finishing50')
    ? 'checked out — pull the darts' : 'leg won — pull the darts'
}

/** The thrower's own commit line, online-aware: after the pull it is the opponent's turn.*/
export function afterCommitMsg(v: TurnViewInput | null | undefined): string {
  if (v && v.online && v.online.bound && name(v.online.hub_status) === 'live') {
    return `visit locked — pull your darts, then it’s ${opponentName(v)}’s turn`
  }
  return 'visit locked — pull, then throw dart 1'
}

// The hosted page's latest read of the hub's public match state (main.ts polls it; the LAN
// tablet never sets it — it has no route to the hub, and offline-first says it never needs
// one). Module state rather than a parameter threaded through renderView, because the poll
// loop and the hub poll tick independently.
let hubFacts: HubFacts | null = null
// The hub this board last played an online match on. The board lets go of the binding the
// moment the match ends, so the results screen can no longer read it off `online`.
let lastHubUrl = ''
export function rememberHubUrl(u: unknown): void { if (typeof u === 'string' && u.trim()) lastHubUrl = u.trim() }
export function lastOnlineHubUrl(): string { return lastHubUrl }

/**
 * Where the full scoresheet of an online match lives. This board keeps no per-dart recap for
 * online runs (GET /stats/run/online-<id> answers 404 "run not found" — the bridge installs
 * the replayed game with resume_board, which writes no stats.db games row), but ocdarts.com
 * has the whole match at /match/<id>. '' when this is not an online run or no hub is known.
*/
export function onlineScoresheetHref(runId: unknown, hosted: boolean, hubUrl: string = lastHubUrl): string {
  const m = typeof runId === 'string' ? /^online-([A-Za-z0-9_-]+)$/.exec(runId) : null
  if (!m) return ''
  if (hosted) return '/match/' + m[1]
  const base = (hubUrl || '').replace(/\/+$/, '')
  return /^https?:\/\//.test(base) ? base + '/match/' + m[1] : ''
}
/**
 * Where the room's Standings are after an online match: an online match
 * writes no row to this board's leaderboards (it is not ranked, and close_external_run
 * posts to no board), so the results screen's button leads to the table the match did
 * change. The board knows the match id, not the room: the hub redirects from it.
*/
export function onlineStandingsHref(runId: unknown, hosted: boolean, hubUrl: string = lastHubUrl): string {
  const sheet = onlineScoresheetHref(runId, hosted, hubUrl)
  return sheet ? sheet + '/standings' : ''
}
export function setHubFacts(f: HubFacts | null): void { hubFacts = f }
export function getHubFacts(): HubFacts | null { return hubFacts }

/**
 * The bull-off waits for THIS board's pull: my dart is in and the hub has no pull from me.
 * The bull-off lifecycle is throw → dart in → pulled: one dart, and the
 * PULL is its confirm — there is no OK step. So from the moment the dart is in, held for
 * review or not, the page's key is 🖐 Pulled (POST /visit/new: commits a held dart and sends
 * the bull-off pull, exactly like a pull the cameras see). The cameras never saw
 * the pull, the match waited on it for good, and the screen offered no key for it.
*/
/**
 * The board is waiting for a pull only the 🖐 Pulled key can give it: the
 * bull-off dart that is in and not pulled, or a reverted visit that was confirmed on a board
 * which does not read empty (`pull_owed` — the game and the hub were never told the darts are
 * out). Both wait the same few seconds before the key shows (lib/online/bull_pull_key.ts).
*/
export function pullKeyAwaited(
  v: ({ pull_owed?: boolean | null } & { held?: unknown[] | null; online?: { bound?: boolean; bull?: unknown } | null }) | null | undefined,
): boolean {
  return bullAwaitsMyPull(v) || v?.pull_owed === true
}

export function bullAwaitsMyPull(
  v: { held?: unknown[] | null; online?: { bound?: boolean; bull?: unknown } | null } | null | undefined,
): boolean {
  const b = v?.online?.bound ? v.online.bull : null
  if (!b || typeof b !== 'object') return false
  const bull = b as { mine_in?: unknown; mine_pulled?: unknown }
  return bull.mine_in === true && bull.mine_pulled !== true
}
