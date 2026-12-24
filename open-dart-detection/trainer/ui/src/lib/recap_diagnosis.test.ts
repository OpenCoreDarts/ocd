// The result comes at once, its diagnosis line a moment later.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { applyDiagnosis, carryDiagnosis, diagnosisPending, diagnosisUrl, diagnosisView, recapUrl } from './recap_diagnosis.ts'

const line = { kind: 'weak_double', text: 'D16: 2 of 31 darts over 9 games. Other doubles: 30 of 88.' }

function body() {
  return { run_id: 'm1', by_player: {
    ann: { diagnosis: null, diagnosis_pending: true },
    cat: { diagnosis: null, diagnosis_pending: true },
  } } as any
}

test('the page asks the board for the result without its diagnosis, on the board and hosted', () => {
  assert.equal(recapUrl('x01 1/2', false), '/stats/run/x01%201%2F2?diagnosis=later')
  assert.equal(recapUrl('m1', true), '/stats/run/m1?part=stats&diagnosis=later')
  assert.equal(diagnosisUrl('x01 1/2'), '/stats/diagnosis/x01%201%2F2')
})

test('a block the board marks pending shows a quiet placeholder, then the line', () => {
  const b = body()
  assert.equal(diagnosisPending(b), true)
  assert.deepEqual(diagnosisView(b.by_player.ann), { text: '…', pending: true })
  applyDiagnosis(b, { by_player: { ann: line, cat: null } })
  assert.equal(diagnosisPending(b), false)
  assert.deepEqual(diagnosisView(b.by_player.ann), { text: line.text, pending: false })
  assert.deepEqual(diagnosisView(b.by_player.cat), { text: '', pending: false })
})

test('a failed diagnosis call leaves no line and no placeholder', () => {
  const b = body()
  applyDiagnosis(b, null)
  assert.equal(diagnosisPending(b), false)
  assert.deepEqual(diagnosisView(b.by_player.ann), { text: '', pending: false })
  applyDiagnosis(b, { by_player: 'garbage' } as any)
  assert.deepEqual(diagnosisView(b.by_player.ann), { text: '', pending: false })
})

test('an older board sends the line inline and no marker: it shows as it always did', () => {
  const old = { by_player: { ann: { diagnosis: line } } } as any
  assert.equal(diagnosisPending(old), false)
  assert.deepEqual(diagnosisView(old.by_player.ann), { text: line.text, pending: false })
  assert.deepEqual(diagnosisView({ diagnosis: null }), { text: '', pending: false })
  assert.deepEqual(diagnosisView(undefined), { text: '', pending: false })
})

test('a line already filled in survives a fresh copy of the result (the rating poll)', () => {
  const was = body()
  applyDiagnosis(was, { by_player: { ann: line, cat: null } })
  const fresh = body()
  carryDiagnosis(was, fresh)
  assert.equal(diagnosisPending(fresh), false)
  assert.equal(diagnosisView(fresh.by_player.ann).text, line.text)
  // ...but a pending one stays pending, and another run's line never moves over
  const still = body()
  carryDiagnosis(body(), still)
  assert.equal(diagnosisPending(still), true)
  const other = body(); other.run_id = 'm2'
  carryDiagnosis(was, other)
  assert.equal(diagnosisPending(other), true)
})
