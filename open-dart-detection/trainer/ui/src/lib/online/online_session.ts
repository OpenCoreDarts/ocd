/** New game / Repeat are LAN-only. Online, those two slots become End match.
 *  The hosted board page keeps one exit slot after the hub unbinds too —
 *  LAN New game + Repeat would open the trainer picker.*/
export function onlineSessionControls(bound: boolean, hosted = false): {
  newGameLabel: string
  repeatHidden: boolean
  newGameColSpan: 3 | 4
  endBarHidden: boolean
} {
  if (bound) {
    return { newGameLabel: 'End match', repeatHidden: true, newGameColSpan: 4, endBarHidden: true }
  }
  if (hosted) {
    return { newGameLabel: 'Back to room', repeatHidden: true, newGameColSpan: 4, endBarHidden: true }
  }
  return { newGameLabel: 'New game', repeatHidden: false, newGameColSpan: 3, endBarHidden: true }
}

export type NewGameAction = 'end-match' | 'room' | 'start-picker'

export function newGameAction(bound: boolean, hosted = false): NewGameAction {
  if (bound) return 'end-match'
  if (hosted) return 'room'
  return 'start-picker'
}
