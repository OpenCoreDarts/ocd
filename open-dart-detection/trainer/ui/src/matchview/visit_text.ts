/**
 * The small "this visit" number on every score display — a leaf with no imports, so the trainer's
 * pure helpers (lib/play_teams, node-tested) and the shared card (card_text) read the same writer.
*/

/** The small "this visit" number on every score card: the
 *  points as a plain number — "60", never "-60". A busted visit reads BUST (it scored nothing), a
 *  bull-off dart and an empty visit read nothing. One writer for every score display.*/
export function visitText(pts: number, o: { busted?: boolean; inBull?: boolean } = {}): string {
  if (o.inBull) return "";
  if (o.busted) return "BUST";
  return pts > 0 ? String(pts) : "";
}
