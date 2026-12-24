import { test } from 'node:test'
import assert from 'node:assert/strict'
import { lbMetric } from './lb_metric.ts'

test('Bob\'s 27 reach rows read as target · points', () => {
  assert.equal(lbMetric('bobs_27_reach', 15 * 10000 - 3), 'D15 · −3')
  assert.equal(lbMetric('bobs_27_reach', 21 * 10000 + 0), 'Bull · 0')
  assert.equal(lbMetric('bobs_27_reach', 22 * 10000 + 437), 'F · 437')
})

test('every other board shows its metric untouched', () => {
  assert.equal(lbMetric('bobs_27', 437), 437)
  assert.equal(lbMetric('count_up', 259), 259)
})
