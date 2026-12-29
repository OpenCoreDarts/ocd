/**
 * The calibration flow's words.
 *
 * Leaf module (lib/ rule): data in, words out. The result page and the orientation screen both
 * name a camera by where it sits — the same label the moved-camera notice uses — and the
 * result page says one of three things: rejected, calibrated but the orientation still to confirm,
 * or done. "Done" is read from the board each time the page opens, never from the cached
 * /calibrate answer: that answer said "unconfirmed" forever, and the page kept asking the player
 * to confirm an orientation they had just confirmed.
*/

export type CamLabels = Record<string, string>

type FitView = {
  calibration?: { camera_fit?: { cams?: Record<string, { label?: string } | undefined> | null } | null } | null
} | null | undefined

/** "Camera 2 (lower left)" when the board knows where it sits, else "Camera 2" (people count from one).*/
export function camLabel(labels: CamLabels | null | undefined, cam: string | number): string {
  const k = String(cam)
  const known = labels && labels[k]
  if (known) return known
  const n = Number(k)
  return Number.isFinite(n) ? 'Camera ' + (n + 1) : 'Camera ' + k
}

/** The labels /status carries (calibration.camera_fit.cams[cam].label); empty on an older board.*/
export function camLabelsFrom(view: FitView): CamLabels {
  const cams = view?.calibration?.camera_fit?.cams || {}
  const out: CamLabels = {}
  for (const k of Object.keys(cams)) {
    const l = cams[k]?.label
    if (l) out[k] = l
  }
  return out
}

export type CalibPhase = 'rejected' | 'confirm' | 'done'

/** Which of the three states the result page is in. A rejected fit stays rejected whatever the
 *  orientation says; a success is done only once the board says its orientation is confirmed.*/
export function calibPhase(rejected: boolean, orientationConfirmed: boolean | null | undefined): CalibPhase {
  if (rejected) return 'rejected'
  return orientationConfirmed === true ? 'done' : 'confirm'
}

// --- why a camera failed ---

type Trouble = { what: string, todo: string }

const TROUBLE: Record<string, Trouble> = {
  no_picture: { what: 'no picture', todo: "Check this camera's cable at both ends, then try again." },
  no_board: { what: 'board not found',
    todo: 'Point it so the whole board is in the picture, from edge to edge, and switch the board light on.' },
  no_double_ring: { what: 'outer ring not found',
    todo: 'The double ring has to be in the picture all the way round, and evenly lit.' },
  reproj: { what: 'does not fit the board',
    todo: 'What it found does not look like a dartboard. Check that the whole board is in the picture, sharp and evenly lit.' },
  rings: { what: 'the rings lie beside the wires',
    todo: 'Check that the camera sits tight and its picture is sharp, then try again.' },
}
const OTHER: Trouble = { what: 'could not be calibrated',
  todo: 'Check that the whole board is in the picture, sharp and evenly lit, then try again.' }
const WIRES = 'Turn the lens until the wires look sharp, light the board evenly and take away what hides a wire. '
  + 'The other cameras cannot fill them in.'

/** The board measured this in the picture, so it comes before the general advice.*/
const HINT: Record<string, string> = {
  dark: 'The picture is too dark: switch the board light on, or make it brighter.',
  bright: 'The picture is washed out: turn the light down, or keep lamps and windows from shining into the camera.',
  blurred: 'The picture is blurred: turn the lens until the wires look sharp.',
}

/** What is wrong with a camera and what to do about it. A code this page does not know (a newer board, or an older
 *  one that only said "failed") gets the general advice, never the engine's own words.*/
export function cameraTrouble(r: { code?: string, hint?: string, wires?: number | string }, needed?: number): Trouble {
  const code = r.code || ''
  let t = TROUBLE[code] || OTHER
  if (code === 'wires' || code === 'few_wires' || code === 'interp') {
    const n = r.wires === undefined || r.wires === '' || code === 'interp' ? NaN : Number(r.wires)
    t = { what: Number.isFinite(n) ? 'only ' + n + ' of the 20 wires found' + (needed ? ', ' + needed + ' are needed' : '')
      : 'too few wires found', todo: WIRES }
  } else if (code.startsWith('ring_') || code === 'no_ring_report') t = TROUBLE.rings
  const hint = code === 'no_picture' ? '' : HINT[r.hint || '']
  return hint ? { what: t.what, todo: hint } : t
}

/** How far a rejected attempt got.*/
export function attemptLine(labels: CamLabels | null | undefined,
  cams: { cam: string | number, ok?: boolean, why?: unknown }[]): string {
  const left = cams.filter(c => c.why || !c.ok)
  const done = cams.length - left.length
  if (!done) return 'No camera is done yet.'
  return done + ' of ' + cams.length + ' cameras ' + (done === 1 ? 'is' : 'are') + ' done. Still to do: '
    + left.map(c => camLabel(labels, c.cam)).join(', ') + '.'
}

/** The live view's status cell: when to stop adjusting, else what is still wrong and what to do.*/
export function liveLine(name: string, r: { ok: boolean, why?: string | null, hint?: string | null,
  wires?: string | null, reproj?: string | null, rings?: string | null }): { line: string, note: string, ok: boolean } {
  if (r.ok) return { line: '✓ ' + name + ' fits', note: 'Leave it just like that.', ok: true }
  if (!r.why && r.reproj) return { line: 'Not yet: ' + r.reproj + ' mm · ' + (r.rings || ''), note: OTHER.todo, ok: false }
  const t = cameraTrouble({ code: r.why || 'no_board', hint: r.hint || undefined, wires: r.wires || undefined })
  return { line: t.what.charAt(0).toUpperCase() + t.what.slice(1), note: t.todo, ok: false }
}

/** The words around the Send feedback link, once the board was refused twice with nothing saved in between. */
export function stuckHint(rejects: number): { lead: string, action: string, tail: string } | null {
  return rejects < 2 ? null : { lead: 'Still not working?', action: 'Send feedback', tail: 'so we can help.' }
}
