/** The session line after a result's subtitle. The board writes the words and
 *  decides when there is one (20 minutes or more, trainer/stats/session.py); this only says
 *  whether this page shows it: not on the hosted page, whose recap is not this board's session.*/
export function sessionLine(session: unknown, hosted: boolean): string {
  const s = session as { text?: unknown } | null | undefined
  if (hosted || !s || typeof s.text !== 'string' || !s.text) return ''
  return ' · ' + s.text
}
