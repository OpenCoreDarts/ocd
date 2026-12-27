/** Which darts the three visit slots should show.

Local batch-review `held` wins (those are correctable). When that's empty the
hub journal's standing visit is the computer / opponent throws — same three
fields, display-only.
*/
import type { HeldDart, OpenVisit, SavedDart } from './types.ts'

/** What a slot shows: a held dart, or a display-only dart synthesised from the hub's
 *  open visit (score only is guaranteed).*/
export type SlotDart = Partial<HeldDart> & { score: string; [k: string]: unknown }
export type { OpenVisit }

export function visitIsLocal(v: { held?: unknown[] } | null | undefined): boolean {
  return !!(v && Array.isArray(v.held) && v.held.length)
}

type SlotView = {
  held?: SlotDart[]
  throw_in_visit?: number | null
  visit_cap?: number | null
  online?: {
    bound?: boolean
    slot?: number | null
    resumed_darts?: number | null
    open_visit?: OpenVisit | null
  } | null
} | null | undefined

/**
 * Darts of THIS board's open visit that already count and that this board cannot correct
 * after a restart: the board restarted mid-visit, the hub kept dart 1, and the bridge
 * seeds `throw_in_visit` with it. They lead the visit, so they lead the slots — shown as
 * counted, never selectable. Empty in every other situation (LAN, a normal visit, after
 * Confirm when the whole visit is committed and the slots are rightly empty).
*/
export function countedPrefix(v: SlotView): SlotDart[] {
  const o = v && v.online
  if (!o || !o.bound) return []
  const cap = (v && typeof v.visit_cap === 'number' && v.visit_cap > 0) ? v.visit_cap : 3
  const n = Number((v && v.throw_in_visit) || 0)
  const held = (v && v.held) || []
  if (n <= 0 || n >= cap) return []                          // nothing seeded / visit committed
  if (!(Number(o.resumed_darts || 0) > 0 || held.length)) return []
  if (n + held.length > cap) return []
  const ov = o.open_visit
  const mine = !!(ov && ov.seat != null && o.slot != null && Number(ov.seat) === Number(o.slot))
  const darts = (mine && ov && ov.darts) || []
  const out: SlotDart[] = []
  for (let i = 0; i < n; i++) {
    const d = darts[i]
    const x = d && d.x, y = d && d.y
    const mm = (typeof x === 'number' && typeof y === 'number') ? { x, y } : null
    out.push({
      score: (d && d.score) || '✓', ring: d && d.ring, sector: (d && d.sector) ?? null,
      confirmed_mm: mm, proposed_mm: mm, source: 'hub', confidence: 1, bounce: !!(d && d.bounce),
      counted: true,
    })
  }
  return out
}

/** How many leading slots are counted (display-only) darts — the slot index offset.*/
export function countedLead(slots: SlotDart[] | null | undefined): number {
  let n = 0
  for (const d of slots || []) { if (d && d.counted === true) n++; else break }
  return n
}

/** How many leading slots scored nothing: `n` darts held here came before the opening double
 *  (Double-In), so the counted ones in front of them did too.*/
export function unopenedDarts(slots: SlotDart[], n: number | null | undefined): number {
  return n ? countedLead(slots) + n : 0
}

/** Local held darts with this view's counted prefix in front (idempotent).*/
export function withCountedPrefix(v: SlotView, held: SlotDart[]): SlotDart[] {
  if (countedLead(held)) return held
  const pre = countedPrefix(v)
  return pre.length && held.length ? [...pre, ...held] : held
}

/** The darts already saved in this visit, on a board that counts each one at once. They carry
 *  `counted` like every dart a slot only shows; `saved` keeps the word off the slot, where it
 *  would stand on all three.*/
export function savedForSlots(v: { saved?: SavedDart[] } | null | undefined): SlotDart[] {
  return ((v && v.saved) || []).map((d) => ({
    ...d, source: d.source || 'manual', proposed_mm: d.confirmed_mm, confidence: 1,
    counted: true, saved: true,
  }))
}

/** Darts standing in THIS visit as the board counts them (THROW n / visit full).*/
export function visitDartCount(v: SlotView): number {
  const held = (v && v.held) || []
  return held.length + countedPrefix(v).length
}

export function visitForSlots(v: SlotView): SlotDart[] {
  const held = (v && v.held) || []
  if (held.length) return withCountedPrefix(v, held)
  const darts = v && v.online && v.online.open_visit && v.online.open_visit.darts
  if (!darts || !darts.length) return []
  return darts.map((d) => {
    const x = d.x, y = d.y
    const mm = (typeof x === 'number' && typeof y === 'number') ? { x, y } : null
    return {
      score: d.score || '?',
      ring: d.ring,
      sector: d.sector ?? null,
      confirmed_mm: mm,
      proposed_mm: mm,
      source: 'hub',
      confidence: 1,
      // The journal's bounce flag: without it the opponent's bounce-out said "M" here while
      // their own slot said BO.
      bounce: !!d.bounce,
    }
  })
}
