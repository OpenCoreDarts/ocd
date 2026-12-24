/**
 * Visibility for the creator/seat-token End match control.
 * Independent of open visit — the action-card hides when there are no darts,
 * which is exactly the stuck mid-match state this control must survive.
 *
 * v5 follow-up: seat tokens die with browser storage, so a logged-in creator
 * (isCreator — session npub equals the match's creator npub) also qualifies.
*/

import type { MatchView } from "./types.js";

export function shouldShowEndMatch(
  view: Pick<MatchView, "status" | "isOver"> & Partial<Pick<MatchView, "integrity">> | null,
  hasToken: boolean,
  isCreator = false,
): boolean {
  if (!hasToken && !isCreator) return false;
  if (!view) return true;
  // A diverged record is exactly when this control matters most: the scoreboard
  // is gone, every write 409s, and ending the match is the ONLY move left. It outranks
  // isOver — on a diverged state that flag is not the engine's answer, because no replay
  // produced one. Only a match that is already closed hides the button.
  if (view.status === "voided" || view.status === "done") return false;
  if (view.integrity === "diverged") return true;
  if (view.isOver) return false;
  return true;
}
