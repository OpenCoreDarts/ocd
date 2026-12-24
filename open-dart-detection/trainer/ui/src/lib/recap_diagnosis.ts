/**
 * The result at once, its diagnosis line after.
 *
 * The diagnosis reads the player's newest 200 X01 games: most of a second on a Pi. The page asks
 * for the result with `diagnosis=later`; a board that knows the parameter answers without the
 * line and marks each block that can still get one `diagnosis_pending: true`, then
 * GET /stats/diagnosis/<run> brings the lines. The marker is the capability flag: a board from
 * before ignores the parameter and sends the line inline with no marker, which shows as it
 * always did. A failed second call is no line, never an error.
*/

/** The text of the quiet placeholder while the line is on its way.*/
export const DIAGNOSIS_PLACEHOLDER = '…'

export function recapUrl(runId: string, hosted: boolean): string {
  return '/stats/run/' + encodeURIComponent(runId) + '?' + (hosted ? 'part=stats&' : '') + 'diagnosis=later'
}

export function diagnosisUrl(runId: string): string {
  return '/stats/diagnosis/' + encodeURIComponent(runId)
}

function blocks(body: any): [string, any][] {
  const bp = body && body.by_player
  return bp && typeof bp === 'object' ? Object.entries(bp).filter(([, b]) => b && typeof b === 'object') : []
}

/** True when some block still waits for its line.*/
export function diagnosisPending(body: any): boolean {
  return blocks(body).some(([, b]) => b.diagnosis_pending === true)
}

/** Fill in the lines the diagnosis route sent (`null` when the call failed: no line).*/
export function applyDiagnosis(body: any, got: { by_player?: Record<string, any> } | null): void {
  const lines = got && got.by_player && typeof got.by_player === 'object' ? got.by_player : null
  for (const [who, b] of blocks(body)) {
    if (b.diagnosis_pending !== true) continue
    const line = lines ? lines[who] : null
    b.diagnosis = line && typeof line === 'object' ? line : null
    b.diagnosis_pending = false
  }
}

/** A fresh copy of the same run's result (the rating poll) keeps the lines already filled in.*/
export function carryDiagnosis(from: any, to: any): void {
  if (!from || !to || from.run_id !== to.run_id) return
  const was = new Map(blocks(from))
  for (const [who, b] of blocks(to)) {
    const old = was.get(who)
    if (b.diagnosis_pending === true && old && old.diagnosis_pending !== true) {
      b.diagnosis = old.diagnosis ?? null
      b.diagnosis_pending = false
    }
  }
}

/** What the line shows for one block: the placeholder while pending, else the board's words.*/
export function diagnosisView(blk: any): { text: string; pending: boolean } {
  if (blk && blk.diagnosis_pending === true) return { text: DIAGNOSIS_PLACEHOLDER, pending: true }
  const d = blk && blk.diagnosis
  return { text: (d && typeof d.text === 'string' && d.text) || '', pending: false }
}
