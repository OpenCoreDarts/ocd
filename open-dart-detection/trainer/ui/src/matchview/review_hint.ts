/**
 * The review strip's sentence — identical on the tablet (visit.ts batchMsg) and on
 * the hosted match page (hub_bootstrap paintReview). Returns null when there is nothing
 * review-specific to say, so each caller falls back to its own idle/status line.
 * Contextual prose lives here, not in the PHASE table (phase.ts).
*/
export function reviewHint(a: {
  selectedIdx: number | null;
  heldCount: number;
  cap?: number;
  awaitingPull?: boolean;
  addArmed?: boolean;
}): string | null {
  const cap = a.cap ?? 3;
  if (a.addArmed) return "tap the board to add a dart";
  if (a.selectedIdx != null) {
    return a.selectedIdx < a.heldCount
      ? `dart ${a.selectedIdx + 1} picked — tap the board to move it`
      : `dart ${a.selectedIdx + 1} picked — tap the board where it landed`;
  }
  if (a.heldCount >= cap) return "all good? just pull. wrong? tap the dart";
  if (a.awaitingPull) return "pull the darts off the board, then throw";
  return null;
}
