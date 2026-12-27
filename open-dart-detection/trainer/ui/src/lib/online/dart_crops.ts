/**
 * The opponent's per-dart close-ups on the hosted board page: which picture sits under
 * which score. Pure state — no DOM, no transport. `app/dart_crop_strip.ts` paints it.
 *
 * Spec:  ("Page side").
 *
 * The tiles follow `online.open_visit.darts` (the hub journal, which already folds
 * corrections and voids), in that order. A crop from the opponent's board fills the tile
 * at its index. Three things this module exists to prevent:
 *   - the thrower seeing their own darts (own-board sender and own turn are refused),
 *   - a picture under another dart's score (a void or a middle insert renumbers the
 *     journal: the pictures go, the captions stay),
 *   - one visit's picture in the next (keys cleared at the pull are remembered).
*/

export type CropMeta = {
  /** `match_id:visit_no` of the THROWING board.*/
  visit: string
  /** Hub visit index of the dart.*/
  idx: number
  /** Sender's participant identity; '' when the SDK gave none.*/
  from: string
  /** The THROWER's seat, said by the board itself (bridge >= 0.2.28). The one signal
   *  that does not depend on the SDK handing over an identity or on the turn.*/
  seat?: number | null
  /** The board's own clock (epoch ms). Recorded, never subtracted from a page time.*/
  tHoldMs?: number
  tSentMs?: number
  /** The throwing board's own label for this dart (bridge >= 0.2.30). It captions the
   *  picture until the hub journal has the dart; the journal's score then overrules it.*/
  score?: string
}
/** `provisional`: the score is the one the board said, the journal has not confirmed it.*/
/** `bounce`: the journal says this dart bounced out — its caption is BO.*/
export type Tile = { score: string | null; url: string | null; provisional?: true; bounce?: true }

export type OnlineView = {
  slot?: number | null
  is_my_turn?: boolean | null
  /** The bull phase before leg 1; null/absent outside it.*/
  bull?: unknown
  open_visit?: { seat?: number | null; darts?: unknown[] | null } | null
  /** The hub journal position this view was built from (bridge online.last_seq).*/
  last_seq?: number | null
}

/** The most recent completed opponent visit whose pictures were kept for review. */
export type PreviousVisit = { key: string; tiles: Tile[] }

export type CropStrip = {
  /** Feed every online envelope. `undefined` = a lean tick (no news); `null` = not in a match.*/
  onOnline(o: OnlineView | null | undefined): void
  /** True when the crop was taken (the strip now owns `url`); false = the caller revokes it.*/
  onCrop(meta: CropMeta, url: string): boolean
  /** null = strip hidden. Otherwise one tile per dart, at most MAX_TILES.*/
  tiles(): Tile[] | null
  /** Archived opponent visit, or null. Blob URLs stay alive until replaced or dropped. */
  previous(): PreviousVisit | null
  /** Revoke the archived visit's pictures (match end, re-boot, a warp-only visit replacing it). */
  dropPrevious(): void
}

export const MAX_TILES = 3
/** A short dart label ("T20", "S5", "MISS"): anything else a sender puts there is dropped.*/
const SCORE_LABEL = /^[A-Za-z0-9]{1,8}$/
const CLEARED_KEPT = 8

import { noteEnvelope, noteFullEnvelope, notePic } from './pic_stats.ts'

export function createCropStrip(deps: { ownBoard: string; revoke: (url: string) => void }): CropStrip {
  /** Whose darts the journal shows: 'opp' | 'me' | 'none' (no seat yet) | 'off' (cannot tell).*/
  let phase: 'opp' | 'me' | 'none' | 'off' = 'off'
  let myTurn: boolean | null = null
  let mySlot: number | null = null
  let darts: unknown[] = []
  let prev: string[] = []                 // the journal's darts at the last read, one JSON each
  let hadJournal = false                  // this visit has been seen in the journal
  let key: string | null = null           // the visit the pictures belong to
  let dropped = false                     // renumbered: no pictures until the pull
  /** Per dart index: the picture, and the score its board said with it (same lifetime).*/
  const crops = new Map<number, { url: string; said: string | null }>()
  const cleared: string[] = []
  /** The opponent's pictures that arrived while this page still showed its OWN visit: the
   * close-up (the live lane) outruns the turn change (board -> hub -> board -> page). Refused, they
   * were lost for the whole visit; kept here, they
   * join the opponent's visit as soon as the journal shows it.*/
  let early: { key: string; crops: Map<number, { url: string; said: string | null }> } | null = null
  /** The newest journal position seen. Envelopes reach a hosted page out of order (the tunnel,
   * a slow tab): an older one still showing my finished visit "ended" the opponent's running
   * visit and every later picture of it was refused (seen in Firefox).*/
  let newestSeq = -1
  /** Set when a picture opened their next visit before the journal did: the position the journal
   * was read at then. Until it shows a visit that began later, its scores may still be those of
   * the visit before; `stale` when they certainly are.*/
  let behind: { seq: number; stale: boolean } | null = null
  let prevPhase: string | null = null, prevTurn: boolean | null = null
  /** Last completed opponent visit that had at least one close-up. Replaced, never stacked. */
  let previous: PreviousVisit | null = null

  const dropEarly = () => {
    if (early) for (const c of early.crops.values()) deps.revoke(c.url)
    early = null
  }
  const dropPrevious = () => {
    if (!previous) return
    for (const t of previous.tiles) if (t.url) deps.revoke(t.url)
    previous = null
  }
  /** Not my visit any more: the held-back pictures become the opponent's visit's.*/
  const adoptEarly = () => {
    if (!early) return
    if (cleared.includes(early.key) || (key !== null && key !== early.key)) { dropEarly(); return }
    key = early.key
    for (const [i, c] of early.crops) {
      const old = crops.get(i)
      if (old === undefined) crops.set(i, c)
      else if (old.url !== c.url) deps.revoke(c.url)
    }
    early = null
  }

  const dropPictures = () => {
    for (const c of crops.values()) deps.revoke(c.url)
    crops.clear()
  }
  /** Tiles as they stand, even after `phase` has left the opponent's visit. */
  const snapshotTiles = (): Tile[] => {
    let n = darts.length
    for (const i of crops.keys()) n = Math.max(n, i + 1)
    n = Math.min(n, MAX_TILES)
    const out: Tile[] = []
    for (let i = 0; i < n; i++) {
      const d = darts[i] as { score?: unknown; bounce?: unknown } | undefined
      const score = d && d.score !== undefined && d.score !== null ? String(d.score) : null
      const c = crops.get(i)
      const url = c ? c.url : null
      if (score === null && c && c.said !== null) out.push({ score: c.said, url, provisional: true })
      else out.push(d && d.bounce === true && score !== null ? { score, url, bounce: true } : { score, url })
    }
    return out
  }
  /** Keep this visit's close-ups for review instead of revoking them. */
  const archiveLive = () => {
    if (crops.size === 0) return false
    dropPrevious()
    previous = { key: key ?? '', tiles: snapshotTiles() }
    crops.clear()
    return true
  }
  const endVisit = (archive = true) => {
    if (!(archive && archiveLive())) dropPictures()
    if (key !== null) {
      cleared.push(key)
      if (cleared.length > CLEARED_KEPT) cleared.shift()
    }
    key = null; dropped = false; hadJournal = false; prev = []; behind = null
  }
  /** A visit is standing on this strip: the journal shows the opponent's, or a picture
   *  of it arrived before the journal did.*/
  const active = () => phase === 'opp' || (phase === 'none' && crops.size > 0)

  function onOnline(o: OnlineView | null | undefined): void {
    if (o === undefined) return
    if (o === null) { phase = 'off'; myTurn = null; mySlot = null; endVisit(false); darts = []; dropEarly(); dropPrevious(); newestSeq = -1; return }
    if (o.open_visit === undefined) return                    // lean envelope
    noteFullEnvelope(o.last_seq ?? null)
    if (typeof o.last_seq === 'number' && Number.isFinite(o.last_seq)) {
      if (o.last_seq < newestSeq) return                       // older than what we know: stale
      newestSeq = o.last_seq
    }
    const ov = o.open_visit || {}
    const list = Array.isArray(ov.darts) ? ov.darts : []
    const mine = typeof o.slot === 'number' ? o.slot : null
    myTurn = typeof o.is_my_turn === 'boolean' ? o.is_my_turn : null
    mySlot = mine
    // The bull-off takes no pictures: it has no journal visit to caption or to end them,
    // and one taken there used to sit under the first score of leg 1.
    if (mine === null || o.bull) phase = 'off'
    else if (typeof ov.seat === 'number' && list.length) phase = ov.seat === mine ? 'me' : 'opp'
    else phase = 'none'

    if (prevPhase !== phase || prevTurn !== myTurn) {
      noteEnvelope({ phase, my_turn: myTurn, seq: o.last_seq ?? null, n: list.length, key, early: early?.key ?? null })
      prevPhase = phase; prevTurn = myTurn
    }
    if (phase !== 'opp') {
      // Pictures of a visit NEWER than the last one that ended (the page switched past it),
      // never seen in the journal, while the journal shows my visit: their next visit outran
      // a late envelope of my earlier one (stress run). Held for it, not dropped.
      if (!hadJournal && key !== null && crops.size > 0 && cleared.length > 0
          && newerVisit(key, cleared[cleared.length - 1]!) && (phase === 'me' || myTurn === true)
          && (early === null || early.key === key)) {
        early = { key, crops: new Map(crops) }
        crops.clear()
        key = null; dropped = false; prev = []; darts = []
        return
      }
      // The opponent's visit is over when the journal had it and no longer shows it, or
      // when it is plainly this seat's throw. A picture that beat the journal (phase
      // 'none') stays until one of those happens.
      if (hadJournal || phase !== 'none' || myTurn === true) endVisit(phase !== 'off')
      darts = []
      if (phase === 'off') { dropEarly(); dropPrevious() }
      else if (phase === 'none' && myTurn === false) adoptEarly()
      return
    }
    if (behind && typeof o.last_seq === 'number') {
      // Every dart takes a place in the journal, and so does the pull between two visits: only
      // a visit that began after `behind.seq` is further away than it has darts.
      if (o.last_seq - behind.seq > list.length) { behind = null; prev = []; hadJournal = false; dropped = false }
      else if (behind.stale) return
      else behind.seq = o.last_seq
    }
    adoptEarly()
    const next = list.map((d) => JSON.stringify(d))
    if (hadJournal && !dropped && renumbered(prev, next)) { dropPictures(); dropped = true }
    darts = list
    prev = next
    hadJournal = true
  }

  function onCrop(meta: CropMeta, url: string): boolean {
    const ok = take(meta, url)
    notePic('crop', ok === true ? 'kept' : ok, {
      visit: meta && meta.visit, idx: meta && meta.idx, seat: meta && meta.seat,
      from: meta && meta.from, phase, my_slot: mySlot, my_turn: myTurn, key, dropped,
    })
    return ok === true
  }

  /** true, or the name of the rule that refused the picture (pic_stats, Feedback report).*/
  function take(meta: CropMeta, url: string): true | string {
    if (!meta || !Number.isInteger(meta.idx) || meta.idx < 0 || meta.idx >= MAX_TILES) return 'bad_index'
    if (!meta.visit) return 'no_visit'
    if (cleared.includes(meta.visit)) return 'visit_cleared'
    if (meta.from && meta.from === deps.ownBoard) return 'own_board'
    // Any room participant can publish on the topic. The hub names boards `board-<rig_id>`
    // and only the two seated boards hold a board token, so a named sender must be one.
    // A MISSING identity still passes (the SDK can hand over none): fail open, as the warp does.
    if (meta.from && !meta.from.startsWith('board-')) return 'not_a_board'
    // The thrower never sees their own darts. Three independent refusals: the sender is
    // this page's board (above), the crop names this page's seat, or the journal shows
    // this seat's visit (phase 'me', below).
    const seat = typeof meta.seat === 'number' && Number.isInteger(meta.seat) ? meta.seat : null
    if (seat !== null && mySlot !== null && seat === mySlot) return 'my_seat'
    // Only the opponent's visit takes pictures. The crop travels faster than the journal
    // (board -> hub -> board -> page), so the first dart's usually arrives while no seat
    // is named yet. In that gap a crop that names the other seat is taken unless it is
    // plainly this seat's throw (then it is a late picture of a visit already pulled); a
    // crop that names no seat needs the turn to say "not mine".
    const gap = phase === 'none' && (seat !== null ? myTurn !== true : myTurn === false)
    if (dropped && !(key !== null && newerVisit(meta.visit, key))) return 'renumbered_visit'
    const lastSeen = key ?? (cleared.length ? cleared[cleared.length - 1]! : null)
    const startsTheirNext = meta.idx === 0 && (lastSeen === null || newerVisit(meta.visit, lastSeen))
    if ((phase === 'me' || (phase === 'none' && myTurn === true))
        && seat !== null && mySlot !== null && seat !== mySlot
        && (startsTheirNext || (early !== null && early.key === meta.visit))) {
      // Only the FIRST dart of their NEXT visit (or more of a visit already held): a later
      // index, or a visit not newer than the last one seen, is a late picture of a visit
      // that is over — refused as before.
      // The board says this is the OPPONENT's dart while this page still shows its own visit,
      // or still believes it is its turn: the picture beat the turn change. Hold it back for
      // their visit (see `early`). A picture naming no seat proves nothing and is refused.
      if (early && early.key !== meta.visit) {
        if (!newerVisit(meta.visit, early.key)) return 'older_visit'
        dropEarly()
      }
      if (!early) early = { key: meta.visit, crops: new Map() }
      const prev = early.crops.get(meta.idx)
      if (prev !== undefined && prev.url !== url) deps.revoke(prev.url)
      early.crops.set(meta.idx, { url, said: typeof meta.score === 'string' && SCORE_LABEL.test(meta.score) ? meta.score : null })
      return true
    }
    if (!(phase === 'opp' || gap)) return 'not_their_visit:' + phase
    if (key !== null && meta.visit !== key) {
      // Visit numbers only grow on a board. A crop of a NEWER visit means the pictures
      // held are a late leftover of one already over (its pull was never seen here, or
      // the crop arrived after it): they give way. Otherwise they block the new visit's
      // crops and sit under its scores. An older or unreadable key is refused.
      if (!newerVisit(meta.visit, key)) return 'older_visit'
      dropPictures()
      cleared.push(key)
      if (cleared.length > CLEARED_KEPT) cleared.shift()
      // The journal darts held are that OLD visit's too: a page that samples envelopes slower
      // than a turn (Firefox, ~1/s) jumps from one of their visits to the next. Kept, the old
      // scores sat under the new picture (shown as a finished visit), and the next envelope's
      // shorter list read as a renumbering that dropped it.
      // Only when the list is AHEAD of this picture (dart 1's close-up over three scores): a
      // journal already showing the new visit's first dart is that visit's and stays.
      const stale = darts.length > meta.idx + 1
      if (stale) { darts = []; prev = [] }
      behind = newestSeq >= 0 ? { seq: newestSeq, stale } : null
      // "The journal had this visit" was about the OLD one. Kept, the next envelope with no
      // visit in it yet (the new dart not journaled) read as "their visit ended" and cleared
      // the brand-new key (release gate, Firefox).
      hadJournal = false; dropped = false
    }
    key = meta.visit
    const old = crops.get(meta.idx)
    if (old !== undefined && old.url !== url) deps.revoke(old.url)
    const said = typeof meta.score === 'string' && SCORE_LABEL.test(meta.score) ? meta.score : null
    crops.set(meta.idx, { url, said })
    return true
  }

  function tiles(): Tile[] | null {
    if (!active()) return null
    return snapshotTiles()
  }

  return { onOnline, onCrop, tiles, previous: () => previous, dropPrevious }
}

/** Did the journal renumber its darts between two reads? A shrink (void), a growth that
 *  is not a tail append (middle insert), or more than one index changed at the same
 *  length (void + re-throw). One changed index at the same length is a correction.*/
function renumbered(a: string[], b: string[]): boolean {
  if (b.length < a.length) return true
  if (b.length > a.length) return a.some((s, i) => s !== b[i])
  let diff = 0
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) diff++
  return diff > 1
}

/** `match_id:visit_no` — is `a` a later visit of the same match than `b`?*/
function newerVisit(a: string, b: string): boolean {
  const ia = a.lastIndexOf(':'), ib = b.lastIndexOf(':')
  if (ia < 0 || ib < 0 || a.slice(0, ia) !== b.slice(0, ib)) return false
  const na = Number(a.slice(ia + 1)), nb = Number(b.slice(ib + 1))
  return Number.isInteger(na) && Number.isInteger(nb) && na > nb
}

/** Points of a dart label ("T20" 60, "D16" 32, "S5" 5, "BULL" 50, "25" 25, anything else 0).*/
function labelPoints(s: string): number {
  if (s === 'BULL') return 50
  if (s === '25') return 25
  const m = /^([SDT])(\d{1,2})$/.exec(s)
  return m ? Number(m[2]) * ({ S: 1, D: 2, T: 3 } as Record<string, number>)[m[1]] : 0
}
const isDoubleOut = (s: string) => s === 'BULL' || /^D\d{1,2}$/.test(s)
const atDouble = (left: number) => left === 50 || (left >= 2 && left <= 40 && left % 2 === 0)

/**
 * Was the opponent's last dart thrown at a double? (The pictures viewer then opens on that
 * dart's close-up.) From their score after the visit as the board's replay has it
 * and the visit's dart labels: the visit started on `leftAfter` + its points, or on `leftAfter`
 * itself when the visit busted (a bust leaves the number where it was; `busted` is the hub's word
 * for it, and without it the scores decide). null when it cannot say.
*/
export function lastDartAtDouble(leftAfter: number | null | undefined, scores: string[],
                                 busted?: boolean | null): boolean | null {
  if (typeof leftAfter !== 'number' || !Number.isFinite(leftAfter) || !scores.length) return null
  const pts = scores.map(labelPoints)
  const sum = pts.reduce((a, b) => a + b, 0)
  // a visit that would leave below 2, or 0 not on a double, busted: the board stayed on its start
  const valid = (start: number) => {
    let left = start
    for (let i = 0; i < pts.length; i++) {
      left -= pts[i]
      if (left < 0 || left === 1 || (left === 0 && !isDoubleOut(scores[i]))) return false
      if (left === 0) return i === pts.length - 1
    }
    return left === leftAfter
  }
  // the hub says whether the visit busted (open_visit.busted); without it, the scores decide
  const start = busted === true ? leftAfter
    : busted === false ? leftAfter + sum
    : valid(leftAfter + sum) ? leftAfter + sum : leftAfter
  let left = start
  for (let i = 0; i < pts.length - 1; i++) left -= pts[i]
  return atDouble(left)
}

/** After the visit viewer opens on dart 3, wait this long before All. */
export const VISIT_VIEWER_HOLD_MS = 1000
/** Picture index of dart 3 in the visit viewer (0, 1, 2, then 3 = All). */
export const VISIT_VIEWER_THIRD = 2
/** Picture index of the whole board ("All"). */
export const VISIT_VIEWER_ALL = 3

export type VisitViewerHint = {
  lastAtDouble?: boolean | null
  /** The third dart checked out / won the leg: keep dart 3, do not auto-switch to All. */
  checkout?: boolean | null
  /** Points scored this visit; used with the thrower's average for a high-finish Player Cam cut. */
  visitTotal?: number | null
  opponentAvg?: number | null
  throwerSeat?: number | null
}

/** The visit viewer always opens on dart 3, never on All. */
export function visitViewerOpenPos(): number {
  return VISIT_VIEWER_THIRD
}

/** Auto-switch to All after the hold, unless the third dart was a checkout. */
export function visitViewerShouldAutoAll(hint?: VisitViewerHint | null): boolean {
  return hint?.checkout !== true
}

/** Remaining 0 after the visit is a checkout / leg finish. */
export function visitIsCheckout(leftAfter: number | null | undefined): boolean {
  return leftAfter === 0
}

/** Points scored by a visit's dart labels (MISS / BO / unknown = 0). */
export function visitScoreTotal(scores: string[]): number {
  let n = 0
  for (const s of scores) n += labelPoints(s === 'BO' ? 'MISS' : s)
  return n
}

export type HoldScheduler = {
  schedule: (fn: () => void, ms: number) => unknown
  cancel: (id: unknown) => void
}

/** One pending hold: arm replaces any previous timer; cancel is idempotent. */
export function createHoldTimer(sched: HoldScheduler, delayMs = VISIT_VIEWER_HOLD_MS) {
  let id: unknown = null
  return {
    arm(fn: () => void): void {
      this.cancel()
      id = sched.schedule(() => { id = null; fn() }, delayMs)
    },
    cancel(): void {
      if (id != null) { sched.cancel(id); id = null }
    },
    pending(): boolean { return id != null },
  }
}
