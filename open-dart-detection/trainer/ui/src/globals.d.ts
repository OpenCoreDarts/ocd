/** Injected by vite.config.ts `define: { __FE_BUILD__: … }` from packaging VERSION.*/
declare const __FE_BUILD__: string

/** Injected by vite.config.ts `define: { __DT_RELAY__: … }` — true for the hub
 * build (DT_UI_TARGET=hub), false for the LAN build. Selects relay boot vs. the
 * ordinary offline boot path in main.ts.*/
declare const __DT_RELAY__: boolean

declare module '*.css'

/** Targets of generated inline onclick="" attributes. Those resolve in GLOBAL scope, not
 * module scope, so the owning panes publish them here in their init(); guarded by
 * trainer/tests/ui/test_invariants.py::test_every_inline_onclick_target_is_reachable.*/
interface Window {
  calibrate?: () => Promise<void>
  hideCalib?: () => void
  zoomCalibShot?: (src: string) => void
  liveCalibCam?: (cam: number) => void
  openCameras?: (focus?: number) => void
  dismissCameraNotice?: (key: string) => void
  hideSevereCameraLine?: (key: string) => void
  dismissDatasetHint?: () => void
  wakeCameras?: () => void
  openOrient?: () => Promise<void>
  orot?: (c: string, delta: number) => Promise<void>
  orientNext?: () => void
  orientBack?: () => void
}
