import { test } from 'node:test'
import assert from 'node:assert/strict'
import { boardCams, cameraFitLine, cameraNotice, camerasPane, severeBanner, severeNotice, sinceWhen } from './camera_notice.ts'
import type { CameraFit, CameraFitCam } from './types.ts'

function cam(over: Partial<CameraFitCam> = {}): CameraFitCam {
  return { label: 'Camera 2 (lower left)', position: 'lower left', azimuth: 225, score: 0.7, judged: true, why: null,
    fail: false, moved: false, last_judged_ts: 1000, shift_mm: null, keeps_moving: false, ...over }
}
function fit(over: Partial<CameraFit> = {}): CameraFit {
  return { enabled: true, calibration_id: 'calA', moved: [], keeps_moving: [],
    cams: { '0': cam({ label: 'Camera 1 (top)' }), '1': cam({ moved: true, shift_mm: 12.6 }), '2': cam({ label: 'Camera 3 (right)' }) },
    ...over }
}
const none = () => false

test('a moved camera is named by where it sits, between visits only', () => {
  const n = cameraNotice(fit({ moved: [1] }), true, none)
  assert.equal(n?.text, '📷 Camera 2 (lower left) has moved — scores may be off. Recalibrate?')
  assert.equal(n?.cam, 1)
  assert.equal(cameraNotice(fit({ moved: [1] }), false, none), null)       // a visit's darts stand: silent
  assert.equal(cameraNotice(fit(), true, none), null)                      // nothing moved: silent
  assert.equal(cameraNotice(null, true, none), null)                       // a board before 0.11.45
})

test('dismissed is per camera and per calibration', () => {
  const gone = new Set(['moved:calA:1'])
  assert.equal(cameraNotice(fit({ moved: [1] }), true, k => gone.has(k)), null)
  assert.ok(cameraNotice(fit({ moved: [1], calibration_id: 'calB' }), true, k => gone.has(k)))
})

test('keeps moving says tighten the mount, and comes first', () => {
  const n = cameraNotice(fit({ moved: [1], keeps_moving: [1] }), true, none)
  assert.equal(n?.kind, 'keeps_moving')
  assert.equal(n?.text, '📷 Camera 2 (lower left) keeps moving — tighten its mount, then recalibrate')
})

test('each feed carries only its own measurements, never the state the status says', () => {
  assert.equal(cameraFitLine(cam({ moved: true, shift_mm: 12.6, last_judged_ts: 1000 }), 1030),
    '⚠ rings about 13 mm off · checked just now')
  assert.equal(cameraFitLine(cam({ moved: true, shift_mm: null, last_judged_ts: 1000 }), 1030),
    '⚠ rings off the metal · checked just now')
  assert.equal(cameraFitLine(cam({ last_judged_ts: 1000 }), 1000 + 600), '✓ rings on the board · checked 10 min ago')
  assert.equal(cameraFitLine(cam({ judged: false, why: 'dark', score: null }), 1000), 'not checked: board too dark to check · last check just now')
  assert.equal(cameraFitLine(cam({ score: null, judged: null, last_judged_ts: null }), 1000),
    'not checked yet — the board checks at every new round')
})

const saved = { 0: { cal: 'saved' as const }, 1: { cal: 'saved' as const }, 2: { cal: 'saved' as const } }

test('the Cameras pane says the board\'s camera state once, in one status cell', () => {
  // all three judged and fitting
  const ok = camerasPane(fit({ cams: { '0': cam({ label: 'Camera 1 (top)' }), '1': cam(), '2': cam({ label: 'Camera 3 (right)' }) } }), saved, 1030)
  assert.equal(ok.status.tone, 'ok')
  assert.equal(ok.status.line, '✓ Every camera fits the board')
  // one moved: the status names it and says what to do; its feed carries the numbers, not the word
  const mv = camerasPane(fit({ moved: [1] }), saved, 1030)
  assert.equal(mv.status.tone, 'warn')
  assert.equal(mv.status.line, 'Camera 2 (lower left) has moved')
  assert.match(mv.status.note || '', /Tap 🎯 Recalibrate/)
  assert.equal(mv.cams[1].text, '⚠ rings about 13 mm off · checked just now')
  assert.equal(mv.cams[1].tone, 'warn')
  assert.doesNotMatch(mv.cams[1].text, /moved|recalibrate/i)
  // keeps moving: the mount, first
  const km = camerasPane(fit({ moved: [1], keeps_moving: [1] }), saved, 1030)
  assert.equal(km.status.line, 'Camera 2 (lower left) keeps moving')
  assert.match(km.status.note || '', /^Tighten its mount/)
  // no calibration on the board: said once at the top, not under every feed
  const nc = camerasPane(null, { 0: { cal: 'none' }, 1: { cal: 'none' }, 2: { cal: 'none' } }, 1030)
  assert.equal(nc.status.line, 'This board is not calibrated yet')
  assert.match(nc.status.note || '', /Tap 🎯 Recalibrate/)
  for (const c of [0, 1, 2]) assert.equal(nc.cams[c].text, '')
  // an older board (no camera_fit) with a calibration: neutral, the hint, nothing claimed
  const old = camerasPane(null, saved, 1030)
  assert.equal(old.status.tone, 'info')
  assert.equal(old.status.line, 'The saved calibration is drawn on each feed')
  // a camera that sends no picture: its own feed says so, and nothing claims every camera fits
  const down = camerasPane(fit({ cams: { '0': cam(), '1': cam(), '2': cam() } }), { ...saved, 2: { cal: null, down: 'no picture — camera down?' } }, 1030)
  assert.notEqual(down.status.tone, 'ok')
  assert.equal(down.cams[2].text, 'no picture — camera down?')
})

test('a feed is named by where it sits, else counted from one, never by its USB number', () => {
  const v = camerasPane(fit(), saved, 1030)
  assert.deepEqual([0, 1, 2].map(c => v.cams[c].name), ['Camera 1 (top)', 'Camera 2 (lower left)', 'Camera 3 (right)'])
  assert.deepEqual([0, 1, 2].map(c => camerasPane(null, saved, 1030).cams[c].name), ['Camera 1', 'Camera 2', 'Camera 3'])
})

// ---- scoring runs without a camera ----------------------------------

function severe(over: Partial<CameraFit> = {}, cams: Record<string, Partial<CameraFitCam>> = {}): CameraFit {
  const base: Record<string, CameraFitCam> = {
    '0': cam({ label: 'Camera 1 (lower left)' }), '1': cam({ label: 'Camera 2 (right)' }), '2': cam({ label: 'Camera 3 (top)' }) }
  for (const [k, v] of Object.entries(cams)) base[k] = { ...base[k], ...v }
  return { enabled: true, calibration_id: 'calA', moved: [], keeps_moving: [], severe: [], cams: base, ...over }
}
const out0 = { moved: true, severe: 'unused' as const, unused_darts: 5, unused_since: 1000, shift_mm: 45, score: 0.056, base: 0.694 }

test('scoring without a camera names it, says how many cameras score, and where to go', () => {
  const n = severeNotice(severe({ moved: [0], severe: [0] }, { '0': out0 }), true, none)
  assert.equal(n?.text, '📷 Camera 1 (lower left) is too far off — scoring uses 2 cameras. Check the calibration page.')
  assert.equal(n?.cam, 0)
  assert.equal(severeNotice(severe({ moved: [0], severe: [0] }, { '0': out0 }), false, none), null)   // darts stand: silent
  assert.equal(severeNotice(severe({ moved: [0] }, { '0': { moved: true } }), true, none), null)        // mild: the milder line
  assert.equal(severeNotice(null, true, none), null)
})

test('a board with four cameras counts four', () => {
  const four = severe({ moved: [0], severe: [0] }, { '0': out0, '3': cam({ label: 'Camera 4 (left)' }) })
  assert.match(severeNotice(four, true, none)?.text || '', /scoring uses 3 cameras/)
  const v = camerasPane({ ...four, moved: [], severe: [], cams: { ...four.cams, '0': cam({ label: 'Camera 1 (top)' }) } },
    { 0: { cal: 'saved' }, 1: { cal: 'saved' }, 2: { cal: 'saved' }, 3: { cal: 'saved' } }, 1030, true, [0, 1, 2, 3])
  assert.deepEqual([v.status.line, v.cams[3].name], ['✓ Every camera fits the board', 'Camera 4 (left)'])
  const dark = camerasPane({ ...four, moved: [], severe: [], cams: { ...four.cams, '0': cam(), '3': cam({ judged: false, why: 'dark' }) } },
    {}, 1030, true, [0, 1, 2, 3])
  assert.notEqual(dark.status.line, '✓ Every camera fits the board', 'the fourth camera was not checked')
})

test('the cameras are the ones the board names, and 0 to 2 where it names none', () => {
  assert.deepEqual(boardCams({ camera_ids: [0, 1, 3] }), [0, 1, 3])
  assert.deepEqual([boardCams({}), boardCams(null), boardCams({ camera_ids: [] })], [[0, 1, 2], [0, 1, 2], [0, 1, 2]])
})

test('two cameras out are said in one line', () => {
  const n = severeNotice(severe({ moved: [0, 1], severe: [0, 1] },
    { '0': out0, '1': { ...out0, shift_mm: 6, score: 0.52, base: 0.78 } }), true, none)
  assert.equal(n?.text, '📷 Camera 1 (lower left) and Camera 2 (right) are too far off — scoring uses 1 camera. '
    + 'Check the calibration page.')
})

test('a camera far off its rings without Step 3 serving says scores may be wrong', () => {
  const n = severeNotice(severe({ moved: [0], severe: [0] }, { '0': { moved: true, severe: 'far_off', score: 0.05 } }), true, none)
  assert.equal(n?.text, '📷 Camera 1 (lower left) is too far off — scores may be wrong. Check the calibration page.')
})

test('hidden is per game, and the mild notice being closed does not hide it', () => {
  const f = severe({ moved: [0], severe: [0] }, { '0': out0 })
  const n = severeNotice(f, true, none)
  assert.ok(n)
  const hidden = new Set([n.key])
  assert.equal(severeNotice(f, true, k => hidden.has(k)), null)
  const mildClosed = new Set(['moved:calA:0'])
  assert.ok(severeNotice(f, true, k => mildClosed.has(k)))
})

test('the Cameras pane says since when a camera is out of scoring, how far off, and what to do', () => {
  const since = new Date(1000 * 1000)
  const hhmm = String(since.getHours()).padStart(2, '0') + ':' + String(since.getMinutes()).padStart(2, '0')
  // the status cell says since when the camera is unused and the steps to take; the camera's own feed says how far off
  assert.equal(cameraFitLine(cam({ ...out0, last_judged_ts: 1000 }), 1030),
    '⛔ rings about 45 mm off · ring fit 6 % (69 % when calibrated)')
  assert.equal(cameraFitLine(cam({ moved: true, severe: 'far_off', shift_mm: 45, score: 0.05, base: null }), 1030),
    '⛔ rings about 45 mm off · ring fit 5 %')
  const b = severeBanner(severe({ moved: [0, 1], severe: [0] }, { '0': out0 }), 1030)
  assert.equal(b?.title, 'Camera 1 (lower left) is not used for scoring since ' + hhmm + ' (5 darts).')
  assert.equal(severeBanner(severe({ moved: [0], severe: [0] }, { '0': { moved: true, severe: 'far_off', shift_mm: 45 } }), 1030)?.title,
    'Camera 1 (lower left) is too far off its calibration.')
  assert.deepEqual(b?.steps, ['Check its mount: loose, knocked or turned? Set it back firmly.',
    'Tap 🎯 Recalibrate, then find the 20.'])
  assert.equal(severeBanner(severe({ moved: [1] }, { '1': { moved: true } }), 1030), null)
  // the pane's one status cell carries it, with the steps; the mild moved line stands aside
  const v = camerasPane(severe({ moved: [0, 1], severe: [0] }, { '0': out0, '1': { moved: true, shift_mm: 9 } }),
    { 0: { cal: 'saved' }, 1: { cal: 'saved' }, 2: { cal: 'saved' } }, 1030)
  assert.equal(v.status.line, b?.title)
  assert.deepEqual(v.status.steps, b?.steps)
  assert.equal(v.cams[0].tone, 'severe')
})

test('since when names the day once it is not today', () => {
  const ts = new Date(2026, 11, 12, 0, 28).getTime() / 1000
  assert.equal(sinceWhen(ts, ts + 600), '00:28')
  assert.equal(sinceWhen(ts, ts + 2 * 86400), '12 Dec 00:28')
})

test('a board that runs without cameras says so instead of an error for each picture', () => {
  const failed = { cal: null, down: 'no picture (error 404)' }
  const v = camerasPane(null, { 0: failed, 1: failed, 2: failed }, 1030, false)
  assert.equal(v.status.line, 'This board runs without cameras')
  assert.equal(v.status.note, 'Enter each dart yourself: tap where it landed on the board.')
  assert.equal(v.status.tone, 'info')
  for (const c of [0, 1, 2]) assert.deepEqual([v.cams[c].text, v.cams[c].tone], ['', 'muted'])
})

test('cameras that sleep or start say so, never "camera down"', () => {
  const none = { cal: null, down: 'no picture — camera down?' }
  for (const power of ['asleep', 'waking'] as const) {
    const v = camerasPane(fit(), { 0: { ...none, power }, 1: { ...none, power }, 2: { ...none, power } }, 1030)
    assert.equal(v.status.line, 'Cameras starting…')
    assert.equal(v.status.tone, 'info')
    for (const c of [0, 1, 2]) assert.deepEqual([v.cams[c].text, v.cams[c].tone], ['starting…', 'muted'])
  }
  // the first picture is here: only the others still start
  const v = camerasPane(fit(), { ...saved, 2: { ...none, power: 'waking' } }, 1030)
  assert.equal(v.cams[2].text, 'starting…')
  assert.notEqual(v.cams[0].text, 'starting…')
})

test('a camera that did not start is named, with what to do', () => {
  const v = camerasPane(fit(), { ...saved, 1: { cal: null, down: 'no picture — camera down?', power: 'failed' } }, 1030)
  assert.equal(v.status.tone, 'warn')
  assert.equal(v.status.line, 'Camera 2 (lower left) did not start')
  assert.equal(v.status.note, 'Check its cable at both ends, then open this page again.')
  assert.equal(v.cams[1].text, 'did not start')
})
