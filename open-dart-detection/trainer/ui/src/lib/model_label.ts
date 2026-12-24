// The field part of a model's line in Settings → Models. Pure; panes/models.ts builds the line.

/** A model-picker share with one decimal ("18.3%"), or the dash. */
export function modelPct(v?: number | null): string {
  return typeof v === 'number' && isFinite(v) ? (100 * v).toFixed(1) + '%' : '—'
}

/** A model-picker millimetre figure with two decimals ("12.34mm"), or the dash. */
export function modelMm(v?: number | null): string {
  return typeof v === 'number' && isFinite(v) ? v.toFixed(2) + 'mm' : '—'
}

/** "1200 darts · 18.3% wrong score", or null when the model has no field darts yet.
 *  `correction_rate` is the share of darts where the model's own score was wrong, over all darts
 *  (central's /v1/models) — hence "wrong score", not "corrected".*/
export function fieldBit(fl?: { throws?: number; correction_rate?: number | null } | null): string | null {
  if (!fl || !fl.throws) return null
  return fl.throws + ' darts · ' + modelPct(fl.correction_rate) + ' wrong score'
}
