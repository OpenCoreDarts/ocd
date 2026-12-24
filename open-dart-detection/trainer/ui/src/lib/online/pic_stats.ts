/**
 * What this page did with the opponent's pictures, for the Feedback report.
 * All four connections were up for the whole first match, the board sent every close-up, and
 * the opponent's page still showed none from the middle on — and nothing could say which rule
 * dropped them. Counts per kind and outcome, plus the last few refusals with the page state
 * that decided them. Pure bookkeeping: no network, no DOM.
*/
export type PicNote = Record<string, unknown>

const LAST_KEPT = 8
let counts: Record<string, number> = {}
let last: PicNote[] = []
/** Reads under way per kind, and when the oldest one began (a read that never
 *  finished left no trace — the report must show a picture stuck between arriving and shown).*/
let reading: Record<string, number> = {}
let oldestRead: Record<string, number> = {}
const started = new Map<number, { kind: string; at: number }>()
/** The last few envelope changes the close-up strip saw (phase, turn, journal position): a kept
 * picture that never showed needs the order of these to explain it.*/
let envs: PicNote[] = []
const ENVS_KEPT = 12

let fullEnvs = 0
let lastFull: { t: number; seq: unknown } | null = null
/** Every FULL online envelope the strip got (any change or not): a page whose state stopped
 *  updating shows here as a count that stops growing.*/
export function noteFullEnvelope(seq: unknown): void {
  fullEnvs += 1
  lastFull = { t: Date.now(), seq }
}

export function noteEnvelope(detail: PicNote): void {
  envs.push({ t: Date.now(), ...detail })
  if (envs.length > ENVS_KEPT) envs.shift()
}
let nextRead = 1

/** `kind`: 'crop' | 'warp' | 'bull'. `outcome`: 'kept' or the refusal's name.*/
export function notePic(kind: string, outcome: string, detail: PicNote = {}): void {
  const k = kind + ':' + outcome
  counts[k] = (counts[k] || 0) + 1
  if (outcome !== 'kept') {
    last.push({ kind, outcome, t: Date.now(), ...detail })
    if (last.length > LAST_KEPT) last.shift()
  }
}

/** A picture's bytes started arriving. Returns the ticket `readDone` takes.*/
export function readStart(kind: string, now: number = Date.now()): number {
  const id = nextRead++
  started.set(id, { kind, at: now })
  reading[kind] = (reading[kind] || 0) + 1
  return id
}

/** The read of ticket `id` ended — `failed` when it threw (counted as `<kind>:read_failed`).*/
export function readDone(id: number, failed = false): void {
  const s = started.get(id)
  if (!s) return
  started.delete(id)
  reading[s.kind] = Math.max(0, (reading[s.kind] || 0) - 1)
  if (failed) notePic(s.kind, 'read_failed')
}

export function picStats(): { counts: Record<string, number>; last_refused: PicNote[];
                              reading: Record<string, number>; oldest_read_ms: Record<string, number>;
                              envelopes: PicNote[]; full_envelopes: number;
                              last_full: { age_ms: number; seq: unknown } | null } {
  oldestRead = {}
  const now = Date.now()
  for (const s of started.values()) {
    const age = now - s.at
    if (!(s.kind in oldestRead) || age > oldestRead[s.kind]!) oldestRead[s.kind] = age
  }
  return { counts: { ...counts }, last_refused: last.map(n => ({ ...n })),
           reading: { ...reading }, oldest_read_ms: { ...oldestRead },
           envelopes: envs.map(n => ({ ...n })), full_envelopes: fullEnvs,
           last_full: lastFull ? { age_ms: now - lastFull.t, seq: lastFull.seq } : null }
}

/** Tests only.*/
export function resetPicStats(): void {
  counts = {}; last = []; reading = {}; oldestRead = {}; started.clear(); nextRead = 1; envs = []; fullEnvs = 0; lastFull = null
}
