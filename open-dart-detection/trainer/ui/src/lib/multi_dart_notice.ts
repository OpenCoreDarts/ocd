/**
 * The two-darts hint: what the status line says when the board judged that one
 * detection of this visit very likely held two new darts (server `multi_dart_hint`,
 * trainer/multi_dart.py). The board never guesses the second dart; ➕ Dart adds it.
 *
 * Leaf module (lib/ rule): data in, a string out. The server ends it: the flag is derived from the
 * visit's held darts, so it is gone once the visit is committed or a dart was added by hand.
*/
export const MULTI_DART_TEXT = 'Two darts may have landed together. Check this visit: one may be missing.'

/** The hint to show, or null. A board before this build sends no flag: null.*/
export function multiDartNotice(v: { multi_dart_hint?: boolean } | null | undefined): string | null {
  return v && v.multi_dart_hint === true ? '⚠ ' + MULTI_DART_TEXT : null
}
