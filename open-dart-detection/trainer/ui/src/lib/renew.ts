// Renew is its own action, never "a new guest". A Renew code is bound to that row's Player ID on the board
// (/guest/open {"for": name}); another ID scanning it is refused (`wrong_person`), and the pass
// that arrives renews the same row under the same name — no name question, no "guest added".


/** The screen's title for a Renew code.*/
export const renewTitle = (name: string): string => '🔄 Renew ' + name + '’s pass'

/** What the board says once the pass is on: the same row, renewed.*/
export const renewedLine = (name: string): string => '✓ ' + name + '’s pass renewed'

/** Another Player ID scanned the Renew code (the board's side of `wrong_person`).*/
export const wrongPersonLine = (name: string): string =>
  'That was a different Player ID than ' + name + '’s.'

/** The host's yes on a Renew arrival: not "Add" — nobody new is added.*/
export const RENEW_BUTTON = 'Renew'
