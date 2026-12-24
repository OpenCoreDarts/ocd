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
