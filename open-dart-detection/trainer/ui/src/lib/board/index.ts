/**
 * Barrel for the board modules. During a drag, only lib/board writes the board subtree.
 *
 * Shared app fields: st (lib/state.ts).
 * Board-owned fields: bd (/owned.ts).
*/
export * from './geometry'
export * from './draw'
// wireDrawHooks, numNodes via draw
export * from './crosshair'
export * from './pan'
export * from './raster'
export { bd, NS, ZOOM_HOLD_MS, isDragBlocking, noteFmPoll, type CrosshairEdit } from './owned'
