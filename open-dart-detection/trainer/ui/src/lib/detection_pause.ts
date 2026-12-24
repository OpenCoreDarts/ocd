/**
 * Pause detection on the trainer screen (trainer/pipeline/pause.py).
 *
 * Leaf module (lib/ rule): the board's /status in, what to paint out. A hand at the board on purpose
 * (straightening the number ring, wiping the board) scores nothing while detection is paused. The
 * status cell says so in one plain line with how long it has been paused; Resume takes the primary
 * slot. The board never resumes by itself.
*/

export type DetectionPause = {
  state: 'paused' | 'checking'
  /** What the last Resume could not do: the board kept moving, or it cannot tell a moved ring from a dart.*/
  ask?: 'not_still' | 'clear_board' | 'pull_darts' | 'error' | null
  /** Seconds paused when the board sent this view.*/
  paused_s: number
  darts_down?: number
}

export type PauseView = {
  /** The board has the key at all (a hosted page can be newer than the board's trainer).*/
  pause_detection?: boolean
  /** The board detects darts by itself (a manual board has nothing to pause).*/
  auto?: boolean
  detection_pause?: DetectionPause | null
  state?: unknown
  is_over?: boolean
}

/** 0:42, 3:07, 1:02:05.*/
export function fmtPaused(s: number): string {
  const t = Math.max(0, Math.floor(s))
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), sec = t % 60
  const ss = String(sec).padStart(2, '0')
  return h ? h + ':' + String(m).padStart(2, '0') + ':' + ss : m + ':' + ss
}

/** The ⏸ key in the menu row: a board that has it and detects darts, a game in play, detection running.*/
export function pauseKeyShown(v: PauseView | null | undefined): boolean {
  return !!(v && v.pause_detection && v.auto && v.state && !v.is_over && !v.detection_pause)
}

/**
 * The status cell's line while paused, or null while detection runs. `elapsedS` is the seconds since
 * this view arrived (the tablet ticks the clock on; the board sent `paused_s`).
*/
export function pauseLine(v: PauseView | null | undefined, elapsedS = 0): string | null {
  const p = v && v.detection_pause
  if (!p) return null
  const t = fmtPaused(p.paused_s + Math.max(0, elapsedS))
  if (p.state === 'checking') return 'Checking the board… keep it still'
  switch (p.ask) {
    case 'not_still': return '⏸ Paused ' + t + ' — the board kept moving. Tap Resume when it is still'
    case 'clear_board': return '⏸ Paused ' + t + ' — the board changed. Take out any dart, then tap Resume'
    case 'pull_darts': return '⏸ Paused ' + t + ' — the board changed. Pull your darts, then tap Resume'
    default: return '⏸ Detection paused ' + t + ' — tap Resume when the board is clear'
  }
}
