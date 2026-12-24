/** What the board's screen says when a guest's reply code is refused.
 * Two real codes were refused as "bad_answer" with no clue; the board now answers with the real
 * refusal code, docs/SIGNER_CONTRACT.md §8. `detail` is the board's own sentence, used where it
 * has one for people (a name the board cannot show).*/
export function replyRefusedText(code: string | undefined, how: 'live' | 'photo', detail?: string): string {
  switch (code) {
    case 'bad_expiry':
    case 'expired':
    case 'bad_created':
      return 'The phone’s clock looks wrong — check its time, then approve again.'
    case 'wrong_venue':
    case 'wrong_guest':
    case 'wrong_nonce':
    case 'wrong_grant':
      return 'That reply was made for another board or another code — scan this board’s code on the phone again.'
    case 'unknown_challenge':
      return 'This code has expired — tap New code and scan it on the phone again.'
    case 'already_answered':
      return 'A reply for this code already arrived.'
    case 'bad_event':
      return 'The reply’s signature does not check out — approve again on the phone.'
    case 'name_too_long':
    case 'name_chars':
    case 'empty_name':
      return detail || 'The name in that reply cannot be shown on this board — change it on the phone.'
    case 'wrong_length':
    case 'length_not_offered':
      return 'That reply is for the other kind of pass — approve again on the phone.'
  }
  return how === 'photo' ? 'That picture did not hold a guest pass reply — try again closer.'
    : 'That code did not hold a guest pass reply — scan the reply code on the phone.'
}
