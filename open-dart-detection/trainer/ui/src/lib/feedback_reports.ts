/**
 * Finishing a report on a PC (add the words later). No DOM.
 *
 * A quick snap sends the screen from the tablet with no words. The board keeps its last reports;
 * a PC on the same Wi-Fi opens the board's page at #feedback and adds the words there. The board
 * sends them to the feedback server with its own key.
*/

/** The hash that opens "Your reports".*/
export const REPORTS_HASH = '#feedback'

/** One report as GET /feedback/recent gives it.*/
export interface Report {
  ref: string
  ts: number
  player: string
  note: string
  status: 'queued' | 'sent' | 'refused' | string
  note_pending: boolean
  detail: string
  shot: string | null
  has_audio: boolean
  /** Delivered, but the server did not keep the voice note (one from before voice notes).*/
  audio_lost?: boolean
}

/** Where to finish a report: this board's page, as the tablet reaches it, at #feedback.*/
export function finishLink(origin: string): string {
  return origin.replace(/\/+$/, '') + '/' + REPORTS_HASH
}

/** Whether the page was opened to finish reports.*/
export function opensReports(hash: string): boolean {
  return hash === REPORTS_HASH
}

/** One line under a report: where its words are. Never claims the server has words it does not.*/
export function reportState(r: Pick<Report, 'status' | 'note_pending' | 'note' | 'detail' | 'audio_lost'>): { text: string, bad: boolean } {
  if (r.status === 'sent' && r.audio_lost) {
    const base = r.note_pending ? 'Sent; your words are on their way' : 'Sent'
    return { text: base + ', but the voice note was not kept — the feedback server may need an update.', bad: true }
  }
  if (r.status === 'refused') {
    return { text: (r.detail || 'The feedback server refused it') + ' — saved on this board only.', bad: true }
  }
  if (r.status !== 'sent') {
    return { text: r.note ? 'Waiting to send. Your words go with it.' : 'Waiting to send.', bad: false }
  }
  if (r.note_pending) return { text: 'Saved on this board, sending…', bad: false }
  return { text: r.note ? 'Sent, with your words.' : 'Sent, no words yet.', bad: false }
}

/** "Sun 14:05" for a report from this week, "3 Dec 14:05" for an older one.*/
export function reportWhen(ts: number, now: number = Date.now() / 1000): string {
  const d = new Date(ts * 1000)
  const hm = d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  if (now - ts < 6 * 86400) return d.toLocaleDateString('en-GB', { weekday: 'short' }) + ' ' + hm
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) + ' ' + hm
}
