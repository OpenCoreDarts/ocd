/**
 * A successfully hit double in a double-target trainer mode must
 * stand out from the single of the same number (S16 vs D16). Pure — no DOM.
 *
 * Target-ring modes (Bob's 27, Checkout Routes, Around the Clock doubles, Bermuda's
 * Double / inner-bull rounds, JDC doubles, Killer, Pin Sniper on a double pin) send
 * `target_ring === "double"` and `held_hits`. Checkout-family modes (x01, match 501,
 * Checkout, Finishing 50) have no target ring: a double counts when the dart matches
 * the double that remaining asked for.
 */

export type DoubleHitDart = {
  score?: string | null
  ring?: string | null
  sector?: number | string | null
  bounce?: boolean | null
}

export type DoubleHitContext = {
  mode?: string | null
  targetRing?: string | null
  target?: string | number | null
  plan?: Array<string | null | undefined> | null
  planKind?: string | null
  /** Game verdict for this dart: true hit, false miss, null = no target game. */
  hit?: boolean | null
  /** Remaining AFTER the visit as the board shows it (checkout family). */
  remainingAfter?: number | null
  /** Scores of the visit in dart order, for remaining-before reconstruction. */
  visitScores?: Array<string | null | undefined> | null
  dartIndex?: number | null
  busted?: boolean | null
  /** Checkout / Finishing 50 bump the number on a finish, so remaining is no longer 0.
   *  preview_success (or remaining 0) says this visit checked out. */
  checkedOut?: boolean | null
}

const CHECKOUT_MODES = new Set([
  'x01', 'match501', 'checkout', 'finishing50', 'x01_match',
])

/** Inner bull is the double bull (50). Outer 25 is not a double. */
export function dartIsDouble(d: DoubleHitDart | null | undefined): boolean {
  if (!d || d.bounce) return false
  if (d.ring === 'double' || d.ring === 'bull') return true
  const s = String(d.score || '')
  return s === 'BULL' || s === '50' || /^D(?:BULL|\d{1,2})$/.test(s)
}

export function labelIsDouble(lab: string | null | undefined): boolean {
  if (!lab) return false
  const s = String(lab)
  return s === 'BULL' || s === '50' || s === 'DBULL' || s === 'any D' || /^D\d{1,2}$/.test(s)
}

function labelPoints(s: string): number {
  if (s === 'BULL' || s === '50') return 50
  if (s === '25') return 25
  const m = /^([SDT])(\d{1,2})$/.exec(s)
  return m ? Number(m[2]) * ({ S: 1, D: 2, T: 3 } as Record<string, number>)[m[1]!]! : 0
}

function atDouble(left: number): boolean {
  return left === 50 || (left >= 2 && left <= 40 && left % 2 === 0)
}

function remainingBefore(ctx: DoubleHitContext): number | null {
  const after = ctx.checkedOut === true ? 0 : ctx.remainingAfter
  const scores = (ctx.visitScores || []).map((s) => String(s || ''))
  const idx = typeof ctx.dartIndex === 'number' ? ctx.dartIndex : scores.length - 1
  if (typeof after !== 'number' || !Number.isFinite(after) || idx < 0) return null
  const pts = scores.map(labelPoints)
  const sum = pts.reduce((a, b) => a + b, 0)
  const start = ctx.busted === true ? after : after + sum
  let left = start
  for (let i = 0; i < idx && i < pts.length; i++) left -= pts[i]!
  return left
}

function dartMatchesTarget(d: DoubleHitDart, target: string | number | null | undefined): boolean {
  if (!dartIsDouble(d)) return false
  if (target == null || target === '') return true
  const t = String(target)
  if (t === 'Double' || t === 'D' || t === 'any D' || t === 'any DOUBLE') return true
  if (t === 'Bull' || t === 'IB' || t === '25' || t === '50') {
    const s = String(d.score || '')
    return s === 'BULL' || s === '50' || d.ring === 'bull'
  }
  const n = Number(t)
  if (!Number.isInteger(n)) return dartIsDouble(d)
  const s = String(d.score || '')
  if (s === 'D' + n) return true
  return d.ring === 'double' && Number(d.sector) === n
}

function dartMatchesLeft(d: DoubleHitDart, left: number): boolean {
  if (!dartIsDouble(d) || !atDouble(left)) return false
  if (left === 50) {
    const s = String(d.score || '')
    return s === 'BULL' || s === '50' || d.ring === 'bull'
  }
  return dartMatchesTarget(d, left / 2)
}

/** True when this visit is aiming at a double (target ring, plan, or checkout remaining). */
export function isDoubleTargetContext(ctx: DoubleHitContext): boolean {
  if (ctx.targetRing === 'double') return true
  if (ctx.plan && ctx.plan.some((p) => labelIsDouble(p ?? null))) return true
  if (ctx.planKind === 'checkout') return true
  if (ctx.mode && CHECKOUT_MODES.has(ctx.mode)) {
    const left = remainingBefore(ctx)
    if (left != null && atDouble(left)) return true
    if (ctx.remainingAfter === 0 || ctx.checkedOut === true) return true
  }
  return false
}

/**
 * This thrown dart successfully hit the double that was the target.
 * S16 on D16, a miss, a bounce, and a non-double mode all return false.
 */
export function successfulDoubleHit(d: DoubleHitDart | null | undefined, ctx: DoubleHitContext): boolean {
  if (!d || !dartIsDouble(d)) return false
  if (!isDoubleTargetContext(ctx)) return false
  if (ctx.hit === false) return false
  if (ctx.targetRing === 'double') {
    // Trust the game's hit: JDC / Checkout Routes advance the target on the dart, so
    // the live target after a hit is already the NEXT double.
    if (ctx.hit === true) return true
    return dartMatchesTarget(d, ctx.target)
  }
  if (ctx.hit === true) return true
  const left = remainingBefore(ctx)
  if (left != null) return dartMatchesLeft(d, left)
  if (ctx.plan) {
    const score = String(d.score || '')
    if (ctx.plan.some((p) => p === score || ((score === 'BULL' || score === '50') && (p === 'BULL' || p === '50' || p === 'DBULL')))) {
      return true
    }
  }
  return (ctx.remainingAfter === 0 || ctx.checkedOut === true) && dartIsDouble(d)
}

/** Slot classes for a double hit: ok fill + border + ok ink (tokens). */
export const DOUBLE_HIT_SLOT_CLS = 'border-ok bg-ok-soft text-ok-text'
