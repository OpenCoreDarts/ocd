/**
 * Player colors: picked colors live in the roster (server); unpicked
 * players get a deterministic slot default from the SAME palette the server resolves
 * for the LED bridge — scoreboard and LEDs must agree on every color.
*/
// Explicit .ts extensions: node --test (roster_ui etc.) has no extension guessing.
import { st } from './state.ts'
import { rosterPlayers } from './api.ts'
import { gameColorsFrom } from './game_colors.ts'
import { correctionMap } from './correction.ts'

export const PALETTE = ['#ff5200', '#80ff00', '#00ffff', '#ff0000', '#8000ff', '#ffffff',
  '#0064ff', '#ff00c8', '#ffd000', '#00d4aa'];
export const PICKER_COLORS = [...PALETTE];

/** The colour of a seat nobody picked one for; the list starts over after its last.*/
const slotColor = (slot: number): string => PALETTE[((slot % PALETTE.length) + PALETTE.length) % PALETTE.length]!;

/** THE normalization rule — mirrors trainer.identity.normalize_player.*/
export const normName = (n: string) => (n || '').trim().toLowerCase();

/** Picked color for a name, else the slot default — accent(name, slot_i).*/
export function accent(name: string, slot: number): string {
  return st.PLAYER_COLORS[normName(name)] || slotColor(slot);
}

/** The online match's per-seat colours (the hub's player_colors), held with the seat
 * list they belong to. Lean envelopes carry no `online` block, so the last full one's colours stay
 * until the match is left; they apply only to a game of exactly those seats.*/
let REMOTE: { players: string[]; colors: unknown[] } | null = null

export function setRemoteColors(players: ReadonlyArray<string> | null, colors: unknown): void {
  REMOTE = players && Array.isArray(colors) ? { players: players.map(p => String(p || '')), colors: [...colors] } : null
}

function remoteFor(players: ReadonlyArray<string | null | undefined>): unknown[] | null {
  if (!REMOTE || REMOTE.players.length !== players.length) return null
  return REMOTE.players.every((p, i) => normName(p) === normName(players[i] || '')) ? REMOTE.colors : null
}

/** Every player's color in ONE game — see lib/game_colors.ts for the rule. Online, each seat's
 *  colour is the one its player picked on their own board.*/
export function gameColors(players: ReadonlyArray<string | null | undefined>): string[] {
  return gameColorsFrom(st.PLAYER_COLORS, PALETTE, players, remoteFor(players))
}

/** accent() for a player IN a game — use this wherever the other players are known.*/
export function accentIn(players: ReadonlyArray<string | null | undefined> | null | undefined, slot: number): string {
  const list = players || []
  return gameColors(list)[slot] ?? slotColor(slot)
}

/** Readable text color ON a player-color background: dark ink over light colors
 *  (white, lime, cyan), light ink over dark ones. Perceived-luminance split.*/
export function inkFor(hex: string): string {
  const n = parseInt((hex || '#888888').slice(1), 16);
  const lum = 0.299 * ((n >> 16) & 255) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255);
  return lum > 150 ? '#111111' : '#ffffff';
}

/** The player color, dimmed toward black — used to JUDGE ink/hairline on a translucent
 *  background (an alpha color over the dark panel lands near this shade).*/
export function dimmed(hex: string, f = 0.75): string {
  const n = parseInt((hex || '#888888').slice(1), 16);
  const c = (x: number) => Math.round(x * f).toString(16).padStart(2, '0');
  return '#' + c((n >> 16) & 255) + c((n >> 8) & 255) + c(n & 255);
}

/** The player color at reduced alpha — the idle side of "whose turn" in the cricket
 *  table. Alpha, not a darker paint: the panel surface shows through, and the
 *  ✕ marks keep the full-contrast ink the table was rebuilt for.*/
export function translucent(hex: string, a = 0.67): string {
  const n = parseInt((hex || '#888888').slice(1), 16);
  return 'rgba(' + ((n >> 16) & 255) + ',' + ((n >> 8) & 255) + ',' + (n & 255) + ',' + a + ')';
}

/** A hairline ON a player-color background — the ink at low alpha, for cell borders in
 *  the cricket table. It lives here rather than in a theme token because the surface it
 *  sits on is USER data (the player's color), not chrome: the same token would vanish on
 *  half the palette. Pairs with inkFor, so it flips on the same luminance split.*/
export function hairline(hex: string): string {
  return inkFor(hex) === '#111111' ? 'rgba(0,0,0,.32)' : 'rgba(255,255,255,.32)';
}

/** Picked checkout style, else d20.*/
export function checkoutStyle(name: string): 'd20' | 'd16' | 'aggressive' {
  const s = st.PLAYER_CHECKOUT[normName(name)];
  return (s === 'd16' || s === 'aggressive') ? s : 'd20';
}

/** Refresh the name→color / checkout maps from the roster; tolerates the server being down.*/
export async function loadColors(): Promise<void> {
  try {
    const players = await rosterPlayers();
    if (!players) return;               // board down / refused: keep the maps we have
    const m: Record<string, string> = {};
    const c: Record<string, string> = {};
    for (const p of players) {
      if (p.color) m[normName(p.name)] = p.color;
      if (p.checkout === 'd16' || p.checkout === 'd20' || p.checkout === 'aggressive') {
        c[normName(p.name)] = p.checkout;
      }
    }
    st.PLAYER_COLORS = m;
    st.PLAYER_CHECKOUT = c;
    st.PLAYER_CORRECTION = correctionMap(players);
  } catch (e) { /* board unreachable: slot-default colours, as documented above*/ }
}
