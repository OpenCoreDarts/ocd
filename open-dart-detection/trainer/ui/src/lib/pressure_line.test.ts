import { test } from 'node:test'
import assert from 'node:assert/strict'
import { pressureView } from './pressure_line.ts'

const drill = { mode: 'checkout_routes', label: 'Forfeit: 30 darts at D12', config: { routes: 'D12,D12,D12', rounds: 10 } }

test('a met stake is an ok line with no forfeit', () => {
  const v = pressureView({ passed: true, text: 'Pressure target met (185 vs 160)' }, false, false)
  assert.deepEqual(v, { text: 'Pressure target met (185 vs 160)', passed: true, cls: 'bg-ok-soft text-ok-text', forfeit: null })
})

test('a missed stake is a warn line and offers its forfeit as a practice', () => {
  const v = pressureView({ passed: false, text: 'Pressure: 2 step-backs', forfeit: { text: 'x', drill } }, false, false)!
  assert.equal(v.cls, 'bg-warn-soft text-warn-text')
  assert.deepEqual(v.forfeit, drill)
})

test('the forfeit follows the practice rule: none on the hosted page or in an online match', () => {
  const p = { passed: false, text: 'Short of the target (120 vs 160)', forfeit: { drill } }
  assert.equal(pressureView(p, false, true)!.forfeit, null)
  assert.equal(pressureView(p, true, false)!.forfeit, null)
  assert.equal(pressureView(p, true, false)!.text, 'Short of the target (120 vs 160)')
})

test('no pressure block, or one without words, shows nothing', () => {
  assert.equal(pressureView(null, false, false), null)
  assert.equal(pressureView({ passed: true }, false, false), null)
})
