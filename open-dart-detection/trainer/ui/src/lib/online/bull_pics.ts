/**
 * Both players' bull-off close-ups, kept by round and seat until the hub reveals that round
 * (`bull_screen.ts` asks for them only then). This board's own picture is kept too — the
 * reveal shows both darts side by side. Pure: the caller makes and
 * revokes the blobs.
 *
 * A bull dart's picture says which round it was thrown in (`bull`, bridge >= 0.2.32). The
 * leg's strip (`dart_crops.ts`) never takes one: a bull picture used to be able to land
 * under the first score of leg 1.
*/
export type BullCropMeta = {
  /** The bull-off round the dart was thrown in; absent on a leg dart.*/
  bull?: number | null
  /** The THROWER's seat, said by the board itself.*/
  seat?: number | null
  /** Sender's participant identity; '' when the SDK gave none.*/
  from?: string
}

export type BullPics = {
  /** This board's seat, of a match of `nSeats` (two unless said; three online).*/
  setSeat(slot: number | null, nSeats?: number): void
  /** True when the picture was taken (the store now owns `url`).*/
  onCrop(meta: BullCropMeta, url: string): boolean
  get(round: number, seat: number): string | null
  clear(): void
}

/** A tied round and the open one are on screen at most; one more for a late correction.*/
const ROUNDS_KEPT = 3

export function isBullCrop(meta: { bull?: number | null } | null | undefined): boolean {
  const r = meta?.bull
  return typeof r === 'number' && Number.isInteger(r) && r >= 1
}

export function createBullPics(deps: { ownBoard: string; revoke: (url: string) => void }): BullPics {
  let mySlot: number | null = null
  let n = 2
  const byKey = new Map<string, string>()
  const key = (round: number, seat: number) => round + ':' + seat

  return {
    setSeat(slot, nSeats = 2) {
      n = typeof nSeats === 'number' && Number.isInteger(nSeats) && nSeats > 2 ? nSeats : 2
      mySlot = typeof slot === 'number' && Number.isInteger(slot) && slot >= 0 && slot < n ? slot : null
    },
    onCrop(meta, url) {
      if (!isBullCrop(meta) || mySlot === null) return false
      const said = typeof meta.seat === 'number' && Number.isInteger(meta.seat) ? meta.seat : null
      // The live link can hand a picture over with NO sender name (relay_boot's fail-open
      // note). Then the seat the board wrote on it is all there is: this page's seat means this
      // page's board. Before, such a picture of my own dart was refused, and the reveal showed
      // only the opponent's.
      const own = meta.from ? meta.from === deps.ownBoard : said === mySlot
      if (meta.from && !own && !meta.from.startsWith('board-')) return false
      // My own board's picture is mine whatever it says; another board's must not claim my seat.
      let seat: number
      if (n === 2) {
        seat = own ? mySlot : (said === null ? 1 - mySlot : said)
        if (!own && seat !== 1 - mySlot) return false
      } else {
        // More seats: another board's picture goes under the seat it names — one that names none
        // (or my seat, or no seat of this match) is dropped, never guessed onto a player.
        if (own) seat = mySlot
        else if (said === null || said === mySlot || said < 0 || said >= n) return false
        else seat = said
      }
      const round = meta.bull as number
      const k = key(round, seat)
      const old = byKey.get(k)
      if (old) deps.revoke(old)
      byKey.set(k, url)
      const rounds = [...new Set([...byKey.keys()].map((x) => Number(x.split(':')[0])))].sort((a, b) => a - b)
      while (rounds.length > ROUNDS_KEPT) {
        const r = rounds.shift()!
        for (let s = 0; s < n; s++) {
          const u = byKey.get(key(r, s))
          if (u) { deps.revoke(u); byKey.delete(key(r, s)) }
        }
      }
      return true
    },
    get(round, seat) {
      if (mySlot === null) return null
      return byKey.get(key(round, seat)) ?? null
    },
    clear() {
      for (const u of byKey.values()) deps.revoke(u)
      byKey.clear()
    },
  }
}
