/**
 * Camera standby on the trainer screen.
 *
 * Leaf module (lib/ rule): the board's /status in, one line out. The start screen shows it when the
 * cameras are off; the status bar shows it while they start or when one did not. A tap wakes them
 * (also "try again" after a failed start). Nothing here may look throw-ready before the cameras are.
*/

export type CameraStandbyView = {
  camera_state?: string | null
  camera_failed?: string[] | null
  calibration?: { camera_fit?: { cams?: Record<string, { label?: string } | undefined> | null } | null } | null
}

export type CameraLine = { text: string; wake: boolean; tone: 'muted' | 'warn' | 'danger' }

/** A camera by where it sits when the board knows ('s label), else by its number.*/
function camName(v: CameraStandbyView, cam: string): string {
  const label = v.calibration?.camera_fit?.cams?.[cam]?.label
  return label || 'Camera ' + cam
}

/** The line to show, or null when the cameras are on (or the board predates camera standby).*/
export function cameraStandbyLine(v: CameraStandbyView | null | undefined): CameraLine | null {
  switch (v?.camera_state) {
    case 'asleep':
      return { text: '📷 Cameras off · tap to wake', wake: true, tone: 'muted' }
    case 'waking':
      return { text: '📷 Cameras starting…', wake: false, tone: 'warn' }
    case 'failed': {
      const cams = (v.camera_failed || []).map(c => camName(v, c))
      const who = cams.length ? cams.join(', ') + ' did' : 'A camera did'
      return { text: '📷 ' + who + ' not start · tap to try again', wake: true, tone: 'danger' }
    }
    default:
      return null
  }
}
