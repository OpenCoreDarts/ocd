/** DOM helpers. $ is the app-wide getElementById shorthand.*/
export const $ = (id: string): HTMLElement | null => document.getElementById(id)

/** Per-frame safe: writing textContent unconditionally reflows on the SM-T510
 *  (~130ms once per bed crossing, measured). Write only on change.*/
export function setText(el: HTMLElement | null, s: string): void {
  if (!el) return
  if (el.textContent !== s) el.textContent = s
}

/** HTML-escape anything that is interpolated into innerHTML. The ONE escaper: player names are
 *  free text and reach this UI from other rigs (Global/group leaderboards via central) and from
 *  the online opponent (ocdarts.com), so an unescaped name is stored XSS on every tablet that
 *  shows it. Escapes all five HTML-significant characters, so it is safe in text AND in quoted
 *  attribute values. Prefer textContent when no markup is needed.*/
export function esc(s: unknown): string {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;')
}
