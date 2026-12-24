/**
 * Guest-lock gates for Calibration / cameras / arm landing.
 *
 * Explicit `.ts` extensions so node --test can import this graph without walking
 * the panes' extensionless Vite imports.
*/
import { requestUnlock } from './guest_lock.ts'

/** Status-line / `window.openCameras` entry — PIN first when Guest-locked.*/
export function openCamerasGated(
  open: (focus?: number) => void,
  focus?: number,
): void {
  requestUnlock('calib', () => open(focus))
}

/** In-pane Recalibrate — PIN first (cameras may already be open when lock arms).*/
export function recalibrateGated(run: () => void): void {
  requestUnlock('calib', run)
}

/**
 * After a successful arm from Settings: close admin panes, then stay on Play.
 * Injected so unit tests never import settings.ts / views.ts.
*/
export function landOnLockedPlay(
  closeAdmin: () => void,
  goPlay: () => void,
): void {
  closeAdmin()
  goPlay()
}
