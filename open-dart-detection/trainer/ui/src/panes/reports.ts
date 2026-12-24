/**
 * "Your reports" (#feedback): this board's last reports, finished on a PC.
 * The words a person types here are set with textContent and value, never as markup.
*/
import { $ } from '../lib/dom'
import { boardJson, boardPost } from '../lib/api'
import { hideScreen, showScreen } from '../app/panes'
import { isHostedSession } from '../lib/online/hosted_player'
import { opensReports, reportState, reportWhen, type Report } from '../lib/feedback_reports'

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls = '', text = ''): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag)
  if (cls) e.className = cls
  if (text) e.textContent = text
  return e
}

function card(r: Report): HTMLElement {
  const c = el('div', 'su-card rep-card')
  c.dataset.ref = r.ref
  const meta = el('div', 'rep-meta')
  meta.append(el('span', 'rep-ref', '#' + r.ref), el('span', 'rep-state', reportWhen(r.ts)))
  if (r.player) meta.append(el('span', 'rep-state', r.player))
  if (r.has_audio) meta.append(el('span', 'rep-state', '🎙️ voice note'))
  c.append(meta)
  if (r.shot) {
    const img = el('img')
    img.src = r.shot
    img.alt = 'The screen when report #' + r.ref + ' was sent'
    c.append(img)
  }
  const ta = el('textarea', 'w-full rounded-theme bg-surface-2 p-3 outline-none text-base')
  ta.rows = 3
  ta.value = r.note
  ta.placeholder = 'What went wrong?'
  ta.setAttribute('aria-label', 'What went wrong, report #' + r.ref)
  const state = el('p', 'rep-state')
  const paint = (x: Report) => {
    const s = reportState(x)
    state.textContent = s.text
    state.classList.toggle('bad', s.bad)
  }
  paint(r)
  const save = el('button', 'self-end px-6 py-3 rounded-theme bg-feedback text-feedback-contrast font-bold', 'Save')
  save.type = 'button'
  save.onclick = async () => {
    save.disabled = true
    const out = await boardPost<Report>('/feedback/' + encodeURIComponent(r.ref) + '/note', { note: ta.value })
    save.disabled = false
    if (out.ok && out.body) paint(out.body)
    else { state.textContent = out.detail || 'Could not save — is the board still on?'; state.classList.add('bad') }
  }
  c.append(ta, state, save)
  return c
}

export async function openReports(): Promise<void> {
  const list = $('reports-list')
  list.textContent = 'Loading…'
  showScreen('reports-pane')
  const out = await boardJson<{ reports?: Report[], connected?: boolean }>('/feedback/recent')
  list.textContent = ''
  const reports = (out.ok && out.body && out.body.reports) || []
  if (!out.ok) list.append(el('p', 'su-note', 'Could not read this board’s reports.'))
  else if (!reports.length) list.append(el('p', 'su-note', 'No reports from this board yet.'))
  for (const r of reports) list.append(card(r))
}

export function init(): void {
  $('reports-close').onclick = () => {
    hideScreen('reports-pane')
    if (opensReports(location.hash)) history.replaceState(null, '', location.pathname + location.search)
  }
  if (isHostedSession()) return
  if (opensReports(location.hash)) void openReports()
  // The link the feedback screen shows, tapped on this page or pasted into a tab already on it,
  // changes only the hash: open the reports then too.
  window.addEventListener('hashchange', () => { if (opensReports(location.hash)) void openReports() })
}
