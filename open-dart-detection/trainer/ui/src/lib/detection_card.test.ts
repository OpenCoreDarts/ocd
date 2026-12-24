// The Stats page shows the board's own detection, from the board's own /stats/rigs.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { detectionCard, detectionMm, detectionNotes, detectionPct, detectionRows, detectionShare, ownRig, DASH } from './detection_card.ts'
import { formatCount } from './correction_streak.ts'
import type { CorrectionStreak } from './correction_streak.ts'
import type { Detection, RigsPayload } from './detection_card.ts'

function det(over: Partial<Detection> = {}): Detection {
  return {
    detection_acceptance: null, numerator: 0, denominator: 0,
    detected: 0, detected_ok: 0, detected_corrected: 0, bounced_by_player: 0,
    auto_bounce: 0, auto_bounce_ok: 0, auto_bounce_overturned: 0,
    added_by_player: 0, bounce_by_player: 0, unknown: 0, unstamped: 0,
    phantoms: 0, removed_player_added: 0, removed_unknown: 0, removed_other: 0,
    voided: 0, missed_board_by_player: 0, undone: 0, cleared: 0, superseded: 0, ...over,
  } as Detection
}

function payload(d: Detection, throws = 10): RigsPayload {
  return { rigs: [{ rig_id: 'rig-1', throws, detection: d }], source: 'local', own_rig_id: 'rig-1' }
}

const EVENING = det({
  detection_acceptance: 198 / 240, numerator: 198, denominator: 240,
  detected: 213, detected_ok: 192, detected_corrected: 19, bounced_by_player: 2,
  auto_bounce: 7, auto_bounce_ok: 6, auto_bounce_overturned: 1,
  added_by_player: 9, bounce_by_player: 1, phantoms: 10, missed_board_by_player: 4, unstamped: 1200,
})

test('the detection card shows the share and every count behind it', () => {
  const html = detectionCard(payload(EVENING))
  assert.match(html, /id="stats-detection"/)
  assert.match(html, /id="stats-detection-share"[^>]*>82\.50%</)
  assert.match(html, /id="stats-detection-n"[^>]*>240</)
  assert.deepEqual(detectionRows(EVENING), [
    ['Detected and left as scored', 192],
    ['Detected, then moved by you', 19],
    ['Detected, then marked as a bounce-out', 2],
    ['Bounce-outs the board called', 6],
    ['Called a bounce-out, but the dart was in the board', 1],
    ['Darts you had to add', 9],
    ['Bounce-outs you had to add', 1],
    ['Taken off as never thrown (👻)', 10],
  ])
  for (const [label] of detectionRows(EVENING)) assert.ok(html.includes(label), label)
  assert.ok(html.includes('Counted on this board itself, no internet needed.'))
})

test('the detection card shows a dash, never a 0 or a guess, when no dart was counted', () => {
  const none = det({ unstamped: 3 })
  assert.equal(detectionShare(none), DASH)
  const html = detectionCard(payload(none))
  assert.match(html, /id="stats-detection-share"[^>]*>—</)
  assert.match(html, /id="stats-detection-n"[^>]*>—</)
  assert.ok(!/>0(\.0)?%</.test(html), 'no 0% anywhere')
  assert.ok(html.includes('No darts counted yet.'))
  assert.ok(!html.includes('Detected and left as scored'), 'no table of zeros')
  // a share the server could not compute is a dash even when a denominator is claimed
  assert.equal(detectionShare(det({ denominator: 5, detection_acceptance: null })), DASH)
  assert.equal(detectionShare(null), DASH)
})

test('the detection card says how many darts from before the board recorded this are left out', () => {
  assert.deepEqual(detectionNotes(EVENING), [
    '1200 darts from before the board recorded this are not counted.',
    '4 darts that missed the board are not counted.',
  ])
  assert.deepEqual(detectionNotes(det({ denominator: 3, unstamped: 1, missed_board_by_player: 1 })), [
    '1 dart from before the board recorded this is not counted.',
    '1 dart that missed the board is not counted.',
  ])
  assert.deepEqual(detectionNotes(det({ denominator: 3 })), [])
  assert.ok(detectionCard(payload(EVENING)).includes('1200 darts from before the board recorded this are not counted.'))
})

test('the detection card is left out when the board has no answer', () => {
  assert.equal(detectionCard(null), '')
  assert.equal(detectionCard({ rigs: [], own_rig_id: 'rig-1' }), '')
  assert.equal(ownRig({ rigs: [] }), null)
})

test('the detection card is the row the board names as its own, never another rig', () => {
  const here = { rig_id: 'here', throws: 12, detection: det({ denominator: 4, numerator: 3, detection_acceptance: 0.75, detected_ok: 3 }) }
  const other = { rig_id: 'old-card', throws: 900, detection: det({ denominator: 9, numerator: 9, detection_acceptance: 1, detected_ok: 9 }) }
  const p: RigsPayload = { rigs: [other, here], own_rig_id: 'here' }
  assert.equal(ownRig(p)!.rig_id, 'here')
  assert.match(detectionCard(p), />75\.00%</)
  // only another board's darts in the file, or a reply that does not say whose it is: no card
  assert.equal(detectionCard({ rigs: [other], own_rig_id: 'here' }), '')
  assert.equal(detectionCard({ rigs: [other, here] }), '')
})

test('the correction count uses the same digits as the detection counts', () => {
  const streak: CorrectionStreak = {
    state: 'clean_run', darts: 1284, last_ts: Date.now() / 1000,
    kind: 'wrong_placement', detail: 'cosmetic',
  }
  const html = detectionCard({ ...payload(EVENING), correction_streak: streak })
  assert.equal(formatCount(1284), '1284')
  assert.ok(html.includes('>192<'))
  assert.ok(html.includes('>1284<'))
  assert.ok(!html.includes('1,284'))
  assert.ok(html.includes('Darts since the last correction'))
  assert.ok(!html.includes('1284 darts'))
  assert.ok(html.includes('data-last-correction'))
  assert.ok(html.includes('Wrong placement — the score was right, the marker was off.'))
})

test('detection shares and millimetre figures show one extra decimal', () => {
  assert.equal(detectionShare(EVENING), '82.50%')
  assert.equal(detectionPct(0.868), '86.80%')
  assert.equal(detectionPct(0.999), '99.90%')
  assert.equal(detectionPct(null), DASH)
  assert.equal(detectionMm(15.7), '15.70 mm')
  assert.equal(detectionMm(null), DASH)
})

test('the detection card has no em dash in its sentences', () => {
  const streak: CorrectionStreak = {
    state: 'clean_run', darts: 4, last_ts: Date.now() / 1000,
    kind: 'wrong_placement', detail: 'cosmetic',
  }
  const html = detectionCard({ ...payload(EVENING), correction_streak: streak })
    + detectionCard(payload(det({ unstamped: 2, unknown: 1 })))
  // the dash stands alone as an empty value (>—<). The one join that uses it is the
  // correction's muted reason, shown as name — reason.
  assert.ok(html.includes('data-det-detail'))
  const prose = html.replace(/<span[^>]*data-det-detail[^>]*>[^<]*<\/span>/g, '')
  assert.ok(prose.includes('>—<'))
  assert.ok(!prose.replace(/>—</g, '><').includes('—'))
  assert.ok(!prose.includes('–'))
})
