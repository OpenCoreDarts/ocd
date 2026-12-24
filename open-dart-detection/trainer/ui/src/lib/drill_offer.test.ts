// The practice button under an X01 result's diagnosis line.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { drillOffer, offerDrill } from './drill_offer.ts'
import { presetValues, setupFor } from './setup_schema.ts'

const weak = { kind: 'weak_double', text: 'D16: 2 of 31 darts over 9 games. Other doubles: 30 of 88.',
  drill: { mode: 'checkout_routes', label: 'Practise D16', config: { routes: 'D16,D16,D16', rounds: 10 } } }

test('the board\'s drill is offered on the board\'s own page', () => {
  assert.deepEqual(drillOffer(weak, false, false), weak.drill)
})

test('a line without a drill, and no line, have no button', () => {
  assert.equal(drillOffer({ kind: 'route', text: '119: ...', drill: null }, false, false), null)
  assert.equal(drillOffer({ kind: 'route', text: '119: ...' }, false, false), null)
  assert.equal(drillOffer(null, false, false), null)
  assert.equal(drillOffer({ ...weak, text: '' }, false, false), null)
})

test('the hosted page and a board held by an online match offer no practice button', () => {
  assert.equal(drillOffer(weak, false, true), null)
  assert.equal(drillOffer(weak, true, false), null)
  assert.equal(drillOffer(weak, true, true), null)
})

test('the drill is a config the mode\'s own setup screen shows and builds', () => {
  const s = setupFor('checkout_routes')
  const values = presetValues(s, weak.drill.config)
  assert.deepEqual(values, { routes: 'D16,D16,D16', rounds: 10 })
  const built = s.build('checkout_routes', ['ann'], { n: 1, values }, [])
  assert.deepEqual(built, { mode: 'checkout_routes', cfg: { players: ['ann'], rounds: 10, routes: [[16, 16, 16]] } })
  // Treble 20 defaults to T20 with no target in cfg, and passes target when set (e.g. T14)
  assert.deepEqual(setupFor('treble20').build('treble20', ['ann'], { n: 1, values: { target: 20 } }, []),
    { mode: 'treble20', cfg: { players: ['ann'] } })
  const t14 = presetValues(setupFor('treble20'), { target: 14 })
  assert.deepEqual(t14, { target: 14 })
  assert.deepEqual(setupFor('treble20').build('treble20', ['ann'], { n: 1, values: t14 }, []),
    { mode: 'treble20', cfg: { players: ['ann'], target: 14 } })
})

test('a drill result offers its weakest double by the same rule', () => {
  const d = { mode: 'checkout_routes', label: 'Practise D8', config: { routes: 'D8,D8,D8', rounds: 10 } }
  assert.deepEqual(offerDrill(d, false, false), d)
  assert.equal(offerDrill(null, false, false), null)
  assert.equal(offerDrill(undefined, false, false), null)
  assert.equal(offerDrill(d, false, true), null)
  assert.equal(offerDrill(d, true, false), null)
})
