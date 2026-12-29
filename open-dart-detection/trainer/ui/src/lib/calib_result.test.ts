import { test } from 'node:test'
import assert from 'node:assert/strict'
import { attemptLine, calibPhase, cameraTrouble, camLabel, camLabelsFrom, liveLine, stuckHint } from './calib_result.ts'

test('a camera is named by where it sits, else counted from one', () => {
  const labels = camLabelsFrom({ calibration: { camera_fit: { cams: { '2': { label: 'Camera 3 (right)' } } } } })
  assert.equal(camLabel(labels, 2), 'Camera 3 (right)')
  assert.equal(camLabel(labels, '0'), 'Camera 1')
  assert.equal(camLabel(null, 1), 'Camera 2')
  assert.deepEqual(camLabelsFrom(null), {})
})

test('the result page is done only once the board says the orientation is confirmed', () => {
  assert.equal(calibPhase(false, true), 'done')
  assert.equal(calibPhase(false, false), 'confirm')
  assert.equal(calibPhase(false, undefined), 'confirm')
  assert.equal(calibPhase(true, true), 'rejected')
})

const CODES = ['no_picture', 'no_board', 'few_wires', 'wires', 'no_double_ring', 'reproj', 'interp', 'ring_flips',
  'ring_in_bed', 'no_ring_report', 'solver_failed', 'something_new']

test('every reason a camera can fail for says what is wrong and what to do, in plain words', () => {
  for (const code of CODES) for (const hint of [undefined, 'dark', 'bright', 'blurred', 'something_new']) {
    const t = cameraTrouble({ code, hint, wires: 14 }, 18)
    const said = t.what + ' ' + t.todo
    assert.ok(t.what && t.todo.endsWith('.'), code)
    assert.ok(said.length <= 220, code + ' is ' + said.length + ' long')
    assert.doesNotMatch(said, /\b(solver|homography|reproj|ellipse|blueprint|undefined|null|cam\d|anchor)/i, code)
  }
})

test('missing wires are counted, and the other cameras cannot help out', () => {
  const t = cameraTrouble({ code: 'few_wires', wires: 14 }, 18)
  assert.equal(t.what, 'only 14 of the 20 wires found, 18 are needed')
  assert.match(t.todo, /sharp.*other cameras cannot fill them in/i)
  assert.equal(cameraTrouble({ code: 'few_wires', wires: 14 }).what, 'only 14 of the 20 wires found')
  assert.equal(cameraTrouble({ code: 'few_wires' }).what, 'too few wires found')
})

test('what is plainly wrong with the picture comes before the general advice', () => {
  assert.match(cameraTrouble({ code: 'no_board', hint: 'dark' }).todo, /too dark/)
  assert.match(cameraTrouble({ code: 'wires', wires: 17, hint: 'blurred' }).todo, /blurred.*lens/)
  assert.match(cameraTrouble({ code: 'few_wires', wires: 9, hint: 'bright' }).todo, /washed out/)
  assert.match(cameraTrouble({ code: 'no_picture', hint: 'dark' }).todo, /cable/)
})

const ok = (cam: number) => ({ cam, ok: true })
const bad = (cam: number) => ({ cam, ok: false, why: { code: 'no_board' } })

test('a rejected attempt says how far it got and which cameras are left', () => {
  assert.equal(attemptLine({}, [ok(0), bad(1), ok(2)]), '2 of 3 cameras are done. Still to do: Camera 2.')
  assert.equal(attemptLine({ '2': 'Camera 3 (right)' }, [ok(0), bad(1), bad(2)]),
    '1 of 3 cameras is done. Still to do: Camera 2, Camera 3 (right).')
  assert.equal(attemptLine({}, [bad(0), bad(1), bad(2)]), 'No camera is done yet.')
})

test('the live view says when to stop, else what is still wrong', () => {
  assert.deepEqual(liveLine('Camera 2', { ok: true }), { line: '✓ Camera 2 fits', note: 'Leave it just like that.', ok: true })
  const few = liveLine('Camera 2', { ok: false, why: 'few_wires', wires: '15' })
  assert.equal(few.line, 'Only 15 of the 20 wires found')
  assert.match(few.note, /Turn the lens/)
  assert.match(liveLine('Camera 2', { ok: false, why: 'no_board', hint: 'dark' }).note, /too dark/)
  // a board before the reasons: its numbers, or that nothing was found
  assert.equal(liveLine('Camera 2', { ok: false, reproj: '3.1', rings: 'triple 12/20' }).line, 'Not yet: 3.1 mm · triple 12/20')
  assert.equal(liveLine('Camera 2', { ok: false }).line, 'Board not found')
})

test('after two rejections in a row, the stuck hint invites feedback', () => {
  assert.equal(stuckHint(0), null)
  assert.equal(stuckHint(1), null)
  const sh = stuckHint(2)
  assert.ok(sh)
  assert.equal([sh.lead, sh.action, sh.tail].join(' '), 'Still not working? Send feedback so we can help.')
})
