import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  dartIsDouble, isDoubleTargetContext, successfulDoubleHit, DOUBLE_HIT_SLOT_CLS,
  type DoubleHitContext, type DoubleHitDart,
} from './double_hit.ts'

const D = (score: string, over: Partial<DoubleHitDart> = {}): DoubleHitDart => {
  const m = /^D(\d{1,2})$/.exec(score)
  return {
    score,
    ring: score === 'BULL' || score === '50' ? 'bull' : m ? 'double' : score.startsWith('T') ? 'triple' : score.startsWith('S') ? 'single' : 'miss',
    sector: m ? Number(m[1]) : score === 'BULL' || score === '50' ? 25 : null,
    ...over,
  }
}

const hit = (d: DoubleHitDart, ctx: DoubleHitContext) => successfulDoubleHit(d, ctx)

test('dartIsDouble: D16 and BULL are doubles; S16, T16, 25, MISS, bounce are not', () => {
  assert.equal(dartIsDouble(D('D16')), true)
  assert.equal(dartIsDouble(D('BULL')), true)
  assert.equal(dartIsDouble({ score: '50', ring: 'bull' }), true)
  assert.equal(dartIsDouble(D('S16')), false)
  assert.equal(dartIsDouble(D('T16')), false)
  assert.equal(dartIsDouble({ score: '25', ring: 'outer_bull' }), false)
  assert.equal(dartIsDouble({ score: 'MISS', ring: 'miss' }), false)
  assert.equal(dartIsDouble({ score: 'D16', ring: 'double', bounce: true }), false)
})

test('Bob\'s 27: D16 on D16 is a double hit; S16 and a miss are not', () => {
  const ctx: DoubleHitContext = { mode: 'bobs_27', targetRing: 'double', target: 16, hit: true }
  assert.equal(hit(D('D16'), ctx), true)
  assert.equal(hit(D('S16'), { ...ctx, hit: false }), false)
  assert.equal(hit({ score: 'MISS', ring: 'miss' }, { ...ctx, hit: false }), false)
  assert.equal(hit(D('D20'), { ...ctx, target: 16, hit: false }), false)
})

test('Bob\'s 27 bull: BULL counts; outer 25 does not', () => {
  const ctx: DoubleHitContext = { mode: 'bobs_27', targetRing: 'double', target: 'Bull', hit: true }
  assert.equal(hit(D('BULL'), ctx), true)
  assert.equal(hit({ score: '25', ring: 'outer_bull', sector: 25 }, { ...ctx, hit: false }), false)
})

test('Checkout Routes: the route double highlights; S of that number does not', () => {
  const ctx: DoubleHitContext = { mode: 'checkout_routes', targetRing: 'double', target: 16, hit: true }
  assert.equal(hit(D('D16'), ctx), true)
  assert.equal(hit(D('S16'), { ...ctx, hit: false }), false)
})

test('Around the Clock doubles: D7 on 7 highlights; S7 does not; any-ring ATC is unchanged', () => {
  assert.equal(hit(D('D7'), { mode: 'around_the_clock', targetRing: 'double', target: 7, hit: true }), true)
  assert.equal(hit(D('S7'), { mode: 'around_the_clock', targetRing: 'double', target: 7, hit: false }), false)
  assert.equal(hit(D('D7'), { mode: 'around_the_clock', targetRing: 'segment', target: 7, hit: true }), false)
})

test('Bermuda Double round: any double highlights; a single does not', () => {
  const ctx: DoubleHitContext = { mode: 'bermuda', targetRing: 'double', target: 'Double', hit: true }
  assert.equal(hit(D('D16'), ctx), true)
  assert.equal(hit(D('D3'), ctx), true)
  assert.equal(hit(D('S16'), { ...ctx, hit: false }), false)
})

test('Bermuda inner bull: BULL highlights', () => {
  assert.equal(hit(D('BULL'), { mode: 'bermuda', targetRing: 'double', target: 'Bull', hit: true }), true)
})

test('JDC doubles phase: D1 on D1 highlights; S1 does not; Shanghai phase is unchanged', () => {
  assert.equal(hit(D('D1'), { mode: 'jdc', targetRing: 'double', target: 1, hit: true }), true)
  // After the hit the live target is already D2: held_hits still says this dart hit.
  assert.equal(hit(D('D1'), { mode: 'jdc', targetRing: 'double', target: 2, hit: true }), true)
  assert.equal(hit(D('S1'), { mode: 'jdc', targetRing: 'double', target: 1, hit: false }), false)
  assert.equal(hit(D('D10'), { mode: 'jdc', targetRing: 'segment', target: 10, hit: true }), false)
})

test('Killer and Pin Sniper: target_ring double + a matching double highlights', () => {
  assert.equal(hit(D('D12'), { mode: 'killer', targetRing: 'double', target: 12, hit: true }), true)
  assert.equal(hit(D('S12'), { mode: 'killer', targetRing: 'double', target: 12, hit: false }), false)
  assert.equal(hit(D('D16'), { mode: 'pin_sniper', targetRing: 'double', target: 16, hit: true }), true)
  assert.equal(hit(D('T20'), { mode: 'pin_sniper', targetRing: 'triple', target: 20, hit: true }), false)
})

test('Checkout / Finishing 50 / x01: D16 from 32 highlights; S16 does not; a miss does not', () => {
  const base: DoubleHitContext = {
    mode: 'checkout', remainingAfter: 0, visitScores: ['D16'], dartIndex: 0, busted: false,
  }
  assert.equal(hit(D('D16'), base), true)
  assert.equal(hit(D('S16'), { ...base, remainingAfter: 16, visitScores: ['S16'] }), false)
  assert.equal(hit({ score: 'MISS', ring: 'miss' }, { ...base, remainingAfter: 32, visitScores: ['MISS'] }), false)

  const f50: DoubleHitContext = {
    mode: 'finishing50', remainingAfter: 60, checkedOut: true, visitScores: ['S10', 'D20'], dartIndex: 1, busted: false,
  }
  assert.equal(hit(D('D20'), f50), true)
  assert.equal(hit(D('S10'), { ...f50, dartIndex: 0 }), false)

  const x01: DoubleHitContext = {
    mode: 'x01', remainingAfter: 0, visitScores: ['T20', 'D16'], dartIndex: 1, plan: [], planKind: null,
  }
  assert.equal(hit(D('D16'), x01), true)
  assert.equal(hit(D('S16'), { mode: 'x01', remainingAfter: 16, visitScores: ['S16'], dartIndex: 0 }), false)
})

test('x01: D8 from 32 is a double but not the finish double — not highlighted', () => {
  assert.equal(hit(D('D8'), {
    mode: 'x01', remainingAfter: 16, visitScores: ['D8'], dartIndex: 0, plan: ['D8'], planKind: 'checkout',
  }), false)
})

test('checkout setup double: D10 on 40 is not a successful double hit', () => {
  // 40 left, D10 leaves 20 (still a finish). hit stays unset: checkout does not
  // send a hit bit, and D10 is not the double 40 asked for (D20).
  assert.equal(hit(D('D10'), {
    mode: 'checkout', remainingAfter: 20, visitScores: ['D10'], dartIndex: 0,
    plan: ['D20'], planKind: 'checkout', hit: null,
  }), false)
  assert.equal(hit(D('D10'), {
    mode: 'finishing50', remainingAfter: 20, visitScores: ['D10'], dartIndex: 0,
    hit: null,
  }), false)
})

test('x01 scoring visit (no double target): D20 is not highlighted', () => {
  assert.equal(isDoubleTargetContext({
    mode: 'x01', remainingAfter: 461, visitScores: ['D20'], dartIndex: 0, plan: [], targetRing: null,
  }), false)
  assert.equal(hit(D('D20'), {
    mode: 'x01', remainingAfter: 461, visitScores: ['D20'], dartIndex: 0, targetRing: null,
  }), false)
})

test('match501 checkout on the bull: BULL from 50 highlights', () => {
  assert.equal(hit(D('BULL'), {
    mode: 'match501', remainingAfter: 0, visitScores: ['BULL'], dartIndex: 0,
  }), true)
})

test('non-double modes stay unchanged even when a double lands', () => {
  for (const mode of ['count_up', 'high_score_3', 'shanghai', 'treble_test', 'cricket', 'golf']) {
    assert.equal(hit(D('D16'), { mode, targetRing: mode === 'treble_test' ? 'triple' : 'segment', target: 16, hit: true }), false, mode)
  }
})

test('the slot class uses theme ok tokens', () => {
  assert.match(DOUBLE_HIT_SLOT_CLS, /bg-ok-soft/)
  assert.match(DOUBLE_HIT_SLOT_CLS, /border-ok/)
  assert.match(DOUBLE_HIT_SLOT_CLS, /text-ok-text/)
})
