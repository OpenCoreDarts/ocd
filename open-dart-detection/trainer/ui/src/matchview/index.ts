/**
 * The open MatchView: the host-agnostic 501 match model and its one renderer.
 *
 * The trainer imports it through the `@ocd/matchview` alias (vite.config.ts, tsconfig.json).
 * The hosted match page compiles the same files from its own (proprietary)
 * package, which depends on this directory — never the reverse. Only the modules the
 * trainer uses are re-exported here.
*/
export type { LegHistory, MatchStatus, MatchView, Seat, SeatBoard, VisitDart, VisitRow } from "./types.js";
export { asSeat, toVisitDart } from "./types.js";
export { matchViewFromTrainer } from "./from_trainer.js";
export type { TrainerGameViewLike } from "./from_trainer.js";
export { first9, legAvgs, scorePoints, visitPoints } from "./match_stats.js";
export { renderMatchView } from "./dom_render.js";
export { visitText } from "./visit_text.js";
export { hasCheckout, placeSheet, sheetDart, sheetFromChalk, sheetFromHistory, sheetHtml, unjoinCard } from "./visits_sheet.js";
export type { SheetData, SheetRow } from "./visits_sheet.js";
export { shouldShowEndMatch } from "./end_match.js";
export { PHASE, PHASE_NAMES, lookupPhase, phaseFromView, seatWithOpenVisit } from "./phase.js";
export type { Phase, PhaseSpec } from "./phase.js";
export { reviewHint } from "./review_hint.js";
export { attrNum, parseCropAttrs, splitVisitKey, visitKey } from "./crop_wire.js";
export type { CropAttrs } from "./crop_wire.js";
