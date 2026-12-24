/**
 * Pause detection, painted (the decisions live in lib/detection_pause, the board's
 * side in trainer/pipeline/pause.py).
 *
 * Runs after renderView's own chain and the online turn (render.ts), so the paused line wins the
 * status cell over whatever they wrote: while paused nothing the board sees counts, and that is the
 * one thing to say. While paused the line is re-said once a second (the clock moves, and another
 * writer may have put its own sentence in the cell). Resume takes the primary slot; the
 * visit keys that photograph the board (Confirm/Save, Darts pulled / Clear visit, Detect now) step
 * aside — the board refuses them while paused anyway.
 *
 * Deliberately does not import app/render (render imports this): the ready cell is painted through
 * the setReady render hands in.
*/
import { $, setText } from '../lib/dom'
import { pauseKeyShown, pauseLine, type PauseView } from '../lib/detection_pause'

type SetReady = (state: string) => void

let view: PauseView | null = null
let shownAt = 0
let timer: ReturnType<typeof setInterval> | null = null
let ready: SetReady | null = null

function sayLine(): void {
  const line = pauseLine(view, (performance.now() - shownAt) / 1000)
  if (line === null) return
  setText($('msg'), line)
  if (ready) ready('busy')
}

/** Paint from a FULL view (one that says whether the board has the key); lean ticks leave it.*/
export function paintDetectionPause(v: (PauseView & Record<string, unknown>) | null | undefined,
                                    setReady: SetReady): void {
  if (!v || !('pause_detection' in v)) return
  ready = setReady
  const key = document.getElementById('pause-detection')
  if (key) key.classList.toggle('hidden', !pauseKeyShown(v))
  const paused = !!v.detection_pause && !v.is_over
  const resume = document.getElementById('resume-detection') as HTMLButtonElement | null
  if (resume) {
    resume.classList.toggle('hidden', !paused)
    resume.disabled = paused && v.detection_pause!.state === 'checking'
  }
  view = paused ? v : null
  shownAt = performance.now()
  if (!paused) {
    if (timer) { clearInterval(timer); timer = null }
    return
  }
  for (const id of ['save', 'visit', 'detect']) document.getElementById(id)?.classList.add('hidden')
  sayLine()
  if (!timer) timer = setInterval(sayLine, 1000)
}
