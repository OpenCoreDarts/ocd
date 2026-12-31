import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createCropStrip, type CropMeta } from './dart_crops.ts'

const ME = 0, OPP = 1
const D = (score: string, x = 0) => ({ score, ring: 'single', sector: 20, x, y: 50 })
const meta = (idx: number, over: Partial<CropMeta> = {}): CropMeta =>
  ({ visit: 'm1:4', idx, from: 'board-opp', ...over })

function strip() {
  const revoked: string[] = []
  const s = createCropStrip({ ownBoard: 'board-me', revoke: (u) => { revoked.push(u) } })
  return { s, revoked }
}
/** The opponent's standing visit, as the bridge's online.open_visit carries it. */
const opp = (...darts: unknown[]) => ({ slot: ME, is_my_turn: false, open_visit: { seat: OPP, darts } })
const mine = (...darts: unknown[]) => ({ slot: ME, is_my_turn: true, open_visit: { seat: ME, darts } })
/** Between visits: nobody's darts in the journal yet. */
const idle = (myTurn: boolean) => ({ slot: ME, is_my_turn: myTurn, open_visit: { seat: null, darts: [] } })

test('tiles follow open_visit; a crop fills the tile at its index', () => {
  const { s } = strip()
  s.onOnline(opp(D('T20'), D('20')))
  assert.equal(s.onCrop(meta(1), 'u1'), true)
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: null }, { score: '20', url: 'u1' }])
})

test('a crop before its journal entry shows with an empty caption', () => {
  const { s } = strip()
  s.onOnline(opp(D('T20')))
  assert.equal(s.onCrop(meta(1), 'u1'), true)
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: null }, { score: null, url: 'u1' }])
  s.onOnline(opp(D('T20'), D('5')))
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: null }, { score: '5', url: 'u1' }])
})

test('the first dart\'s crop arrives before the journal names a seat: shown while it is not my turn', () => {
  // The picture channel is faster than board -> hub -> board -> page. Without this the first dart of
  // every visit would lose its picture.
  const { s } = strip()
  s.onOnline(idle(false))
  assert.equal(s.tiles(), null)
  assert.equal(s.onCrop(meta(0), 'u0'), true)
  assert.deepEqual(s.tiles(), [{ score: null, url: 'u0' }])
  s.onOnline(opp(D('T20')))
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: 'u0' }])
})

test('a corrected score changes the caption and keeps the picture', () => {
  const { s, revoked } = strip()
  s.onOnline(opp(D('20', 1), D('5', 2)))
  s.onCrop(meta(0), 'u0'); s.onCrop(meta(1), 'u1')
  s.onOnline(opp({ ...D('T20', 1), ring: 'triple', y: 103 }, D('5', 2)))
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: 'u0' }, { score: '5', url: 'u1' }])
  assert.deepEqual(revoked, [])
})

test('a dart with no crop stays an empty tile', () => {
  const { s } = strip()
  s.onOnline(opp(D('T20'), D('MISS'), D('1')))
  s.onCrop(meta(0), 'u0'); s.onCrop(meta(2), 'u2')
  assert.deepEqual(s.tiles(), [
    { score: 'T20', url: 'u0' }, { score: 'MISS', url: null }, { score: '1', url: 'u2' }])
})

test('own visit: tiles() is null and a crop is refused', () => {
  const { s } = strip()
  s.onOnline(mine(D('T20')))
  assert.equal(s.tiles(), null)
  assert.equal(s.onCrop(meta(0, { from: '' }), 'u0'), false)
  assert.equal(s.onCrop(meta(0), 'u0'), false)
  assert.equal(s.tiles(), null)
})

test('my turn, nothing in the journal yet: a crop is refused', () => {
  const { s } = strip()
  s.onOnline(idle(true))
  assert.equal(s.onCrop(meta(0, { from: '' }), 'u0'), false)
  assert.equal(s.tiles(), null)
})

test('before any online envelope a crop is refused', () => {
  const { s } = strip()
  assert.equal(s.onCrop(meta(0), 'u0'), false)
  s.onOnline(null)
  assert.equal(s.onCrop(meta(0), 'u0'), false)
  assert.equal(s.tiles(), null)
})

test('a crop from this page\'s own board is refused even in the opponent\'s visit', () => {
  const { s } = strip()
  s.onOnline(opp(D('T20')))
  assert.equal(s.onCrop(meta(0, { from: 'board-me' }), 'u0'), false)
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: null }])
})

test('a crop with no identity is accepted only during the opponent\'s visit', () => {
  const { s } = strip()
  s.onOnline(opp(D('T20')))
  assert.equal(s.onCrop(meta(0, { from: '' }), 'u0'), true)
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: 'u0' }])
})

test('the pull hides the strip and keeps the pictures for previous-visit review', () => {
  const { s, revoked } = strip()
  s.onOnline(opp(D('T20'), D('20')))
  s.onCrop(meta(0), 'u0'); s.onCrop(meta(1), 'u1')
  s.onOnline(idle(true))
  assert.equal(s.tiles(), null)
  assert.deepEqual(revoked, [])
  assert.deepEqual(s.previous()!.tiles.map((t) => t.url), ['u0', 'u1'])
  s.onOnline(null)
  assert.deepEqual(revoked.sort(), ['u0', 'u1'])
  assert.equal(s.previous(), null)
})

test('a late crop for a visit cleared at the pull is refused', () => {
  const { s } = strip()
  s.onOnline(opp(D('T20')))
  s.onCrop(meta(0), 'u0')
  s.onOnline(idle(false))                       // pulled; still not my turn (e.g. syncing)
  assert.equal(s.onCrop(meta(2), 'late'), false)
  assert.equal(s.tiles(), null)
  // ... and it must not come back when the opponent's NEXT visit opens
  s.onOnline(opp(D('5')))
  assert.equal(s.onCrop(meta(2), 'late'), false)
  assert.deepEqual(s.tiles(), [{ score: '5', url: null }])
})

test('the next visit of the same opponent starts clean under its own key', () => {
  const { s } = strip()
  s.onOnline(opp(D('T20')))
  s.onCrop(meta(0), 'u0')
  s.onOnline(idle(false))
  assert.equal(s.onCrop(meta(0, { visit: 'm1:6' }), 'n0'), true)
  assert.deepEqual(s.tiles(), [{ score: null, url: 'n0' }])
})

test('a crop keyed to an OLDER visit during this one is refused', () => {
  const { s } = strip()
  s.onOnline(opp(D('T20')))
  assert.equal(s.onCrop(meta(0), 'u0'), true)
  assert.equal(s.onCrop(meta(1, { visit: 'm1:2' }), 'x'), false)
  assert.equal(s.onCrop(meta(1, { visit: 'm2:9' }), 'y'), false)      // another match entirely
  assert.equal(s.onCrop(meta(1, { visit: 'garbage' }), 'z'), false)
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: 'u0' }])
})

test('a void (shrink) empties the tiles until the pull and refuses new crops', () => {
  const { s, revoked } = strip()
  s.onOnline(opp(D('T20', 1), D('20', 2)))
  s.onCrop(meta(0), 'u0'); s.onCrop(meta(1), 'u1')
  s.onOnline(opp(D('20', 2)))
  assert.deepEqual(s.tiles(), [{ score: '20', url: null }])
  assert.deepEqual(revoked.sort(), ['u0', 'u1'])
  assert.equal(s.onCrop(meta(1), 'u1b'), false)
  s.onOnline(opp(D('20', 2), D('1', 3)))
  assert.deepEqual(s.tiles(), [{ score: '20', url: null }, { score: '1', url: null }])
  // the pull ends it: the next visit takes pictures again
  s.onOnline(idle(true)); s.onOnline(idle(false))
  assert.equal(s.onCrop(meta(0, { visit: 'm1:6' }), 'n0'), true)
})

test('a middle insert empties the tiles until the pull', () => {
  const { s, revoked } = strip()
  s.onOnline(opp(D('T20', 1), D('20', 2)))
  s.onCrop(meta(0), 'u0'); s.onCrop(meta(1), 'u1')
  s.onOnline(opp(D('T20', 1), D('BULL', 9), D('20', 2)))
  assert.deepEqual(s.tiles(), [
    { score: 'T20', url: null }, { score: 'BULL', url: null }, { score: '20', url: null }])
  assert.deepEqual(revoked.sort(), ['u0', 'u1'])
})

test('a tail append keeps the pictures', () => {
  const { s, revoked } = strip()
  s.onOnline(opp(D('T20', 1)))
  s.onCrop(meta(0), 'u0')
  s.onOnline(opp(D('T20', 1), D('20', 2)))
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: 'u0' }, { score: '20', url: null }])
  assert.deepEqual(revoked, [])
})

test('same length, two indices changed: not a correction, the pictures go', () => {
  // [A, B] -> void A, throw C -> [B, C] between two reads
  const { s } = strip()
  s.onOnline(opp(D('T20', 1), D('20', 2)))
  s.onCrop(meta(0), 'u0'); s.onCrop(meta(1), 'u1')
  s.onOnline(opp(D('20', 2), D('5', 3)))
  assert.deepEqual(s.tiles(), [{ score: '20', url: null }, { score: '5', url: null }])
})

test('a new crop for a filled index replaces the picture', () => {
  // Review Focus 1: [A] -> void, re-throw -> [C] looks like a correction; C's crop wins
  const { s, revoked } = strip()
  s.onOnline(opp(D('T20', 1)))
  s.onCrop(meta(0), 'a')
  s.onOnline(opp(D('5', 7)))
  assert.equal(s.onCrop(meta(0), 'c'), true)
  assert.deepEqual(s.tiles(), [{ score: '5', url: 'c' }])
  assert.deepEqual(revoked, ['a'])
})

test('never more than three tiles, and an index outside 0..2 is refused', () => {
  const { s } = strip()
  s.onOnline(opp(D('1'), D('2'), D('3'), D('4')))
  assert.equal(s.tiles()!.length, 3)
  assert.equal(s.onCrop(meta(3), 'u3'), false)
  assert.equal(s.onCrop(meta(-1), 'u'), false)
  assert.equal(s.onCrop(meta(Number.NaN), 'u'), false)
})

test('the seat turning over without an empty read ends the visit too', () => {
  const { s, revoked } = strip()
  s.onOnline(opp(D('T20')))
  s.onCrop(meta(0), 'u0')
  s.onOnline(mine(D('1')))
  assert.equal(s.tiles(), null)
  assert.deepEqual(revoked, [])
  assert.equal(s.previous()!.tiles[0]!.url, 'u0')
})

test('an unknown own slot refuses everything: it cannot tell whose darts these are', () => {
  const { s } = strip()
  s.onOnline({ slot: null, is_my_turn: false, open_visit: { seat: OPP, darts: [D('1')] } })
  assert.equal(s.tiles(), null)
  assert.equal(s.onCrop(meta(0), 'u0'), false)
})

test('a lean envelope without open_visit changes nothing', () => {
  const { s } = strip()
  s.onOnline(opp(D('T20')))
  s.onCrop(meta(0), 'u0')
  s.onOnline(undefined)
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: 'u0' }])
})

// ---- the crop names its thrower's seat (bridge >= 0.2.28) ----------------------------

test('a crop naming this page\'s own seat is refused: no identity, in the gap, turn says "not mine"', () => {
  // the worst case for the thrower-sees-own-darts rule: every OTHER signal is wrong or absent
  const { s } = strip()
  s.onOnline(idle(false))
  assert.equal(s.onCrop(meta(0, { from: '', seat: ME }), 'u0'), false)
  assert.equal(s.tiles(), null)
})

test('a crop naming this page\'s own seat is refused during the opponent\'s visit too', () => {
  const { s } = strip()
  s.onOnline(opp(D('T20')))
  assert.equal(s.onCrop(meta(0, { from: '', seat: ME }), 'u0'), false)
})

test('a crop naming the opponent\'s seat is taken in the gap even when the turn is unknown', () => {
  const { s } = strip()
  const gap = { slot: ME, is_my_turn: null, open_visit: { seat: null, darts: [] } }
  s.onOnline(gap)
  assert.equal(s.onCrop(meta(0, { from: '', seat: OPP }), 'u0'), true)
  s.onOnline(gap)                                   // still no journal, still no turn: it stays
  assert.deepEqual(s.tiles(), [{ score: null, url: 'u0' }])
  s.onOnline(opp(D('T20')))
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: 'u0' }])
})

test('in the gap on MY turn, a crop of the opponent\'s is stale and refused', () => {
  const { s } = strip()
  s.onOnline(idle(true))
  assert.equal(s.onCrop(meta(2, { seat: OPP }), 'late'), false)
})

test('without a seat on the crop and without a known turn, the gap refuses it', () => {
  const { s } = strip()
  s.onOnline({ slot: ME, is_my_turn: null, open_visit: { seat: null, darts: [] } })
  assert.equal(s.onCrop(meta(0, { from: '' }), 'u0'), false)
})

test('a picture that beat the journal goes when the turn becomes mine', () => {
  const { s, revoked } = strip()
  s.onOnline(idle(false))
  s.onCrop(meta(0, { seat: OPP }), 'u0')
  s.onOnline(idle(true))
  assert.equal(s.tiles(), null)
  assert.deepEqual(revoked, [])
  assert.equal(s.previous()!.tiles[0]!.url, 'u0')
})

// ---- a gap picture must not outlive its visit ----------------------

test('a gap picture of ANOTHER visit gives way to the new visit\'s crop', () => {
  // A late crop of a pulled visit, taken in the gap (its key was never learned, so it is
  // not on the cleared list), then the same opponent throws again: the new crop must win,
  // and the old picture must never sit under the new visit's score.
  const { s, revoked } = strip()
  s.onOnline(idle(false))
  assert.equal(s.onCrop(meta(2, { visit: 'm1:4', seat: OPP }), 'late'), true)
  assert.equal(s.onCrop(meta(0, { visit: 'm1:5', seat: OPP }), 'next'), true)
  assert.deepEqual(revoked, ['late'])
  s.onOnline(opp(D('T20')))
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: 'next' }])
  // ... and the old visit is now known to be over
  assert.equal(s.onCrop(meta(1, { visit: 'm1:4', seat: OPP }), 'later'), false)
})

test('a late picture adopted by the journal\'s NEXT visit gives way to that visit\'s first crop', () => {
  // late crop of visit 4 taken in the gap; the journal then shows visit 5 before any of
  // its crops arrive. Visit numbers only grow: the newer visit's crop wins.
  const { s, revoked } = strip()
  s.onOnline(idle(false))
  s.onCrop(meta(2, { visit: 'm1:4', seat: OPP }), 'late')
  s.onOnline(opp(D('T20')))
  assert.equal(s.onCrop(meta(0, { visit: 'm1:5', seat: OPP }), 'd0'), true)
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: 'd0' }])
  assert.deepEqual(revoked, ['late'])
  assert.equal(s.onCrop(meta(1, { visit: 'm1:4', seat: OPP }), 'older'), false)
})

test('the bull-off takes no pictures, and none of it reaches leg 1', () => {
  // I threw my bull first: is_my_turn is false and open_visit is empty — the gap, exactly.
  const bull = { slot: ME, is_my_turn: false, bull: { round: 1, mine_in: true, opponent_in: false },
                 open_visit: { seat: null, darts: [] } }
  const { s } = strip()
  s.onOnline(bull)
  assert.equal(s.onCrop(meta(0, { visit: 'm1:0', seat: OPP }), 'bull'), false)
  assert.equal(s.tiles(), null)
  // the opponent won the bull and opens leg 1
  s.onOnline(idle(false))
  assert.equal(s.onCrop(meta(0, { visit: 'm1:1', seat: OPP }), 'd0'), true)
  s.onOnline(opp(D('T20')))
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: 'd0' }])
})

test('entering the bull phase lets go of any picture', () => {
  const { s, revoked } = strip()
  s.onOnline(idle(false))
  s.onCrop(meta(0, { seat: OPP }), 'u0')
  s.onOnline({ slot: ME, is_my_turn: false, bull: { round: 2 }, open_visit: { seat: null, darts: [] } })
  assert.equal(s.tiles(), null)
  assert.deepEqual(revoked, ['u0'])
})

test('a sender that is not a board is refused; a missing identity still fails open', () => {
  // any room participant can publish on the topic: a tablet or a spectator must not be
  // able to put a picture over this player's board
  const { s } = strip()
  s.onOnline(opp(D('T20')))
  assert.equal(s.onCrop(meta(0, { from: 'npub1aaa.tab', seat: OPP }), 'x'), false)
  assert.equal(s.onCrop(meta(0, { from: 'spec.conn9', seat: OPP }), 'y'), false)
  assert.equal(s.onCrop(meta(0, { from: '', seat: OPP }), 'ok'), true)
  assert.equal(s.onCrop(meta(1, { from: 'board-rigZ', seat: OPP }), 'ok2'), true)
})

// ---- the board's own score travels with the picture (bridge >= 0.2.30) -------------------

test('a crop that says its score captions the tile before the journal has the dart', () => {
  const { s } = strip()
  s.onOnline(idle(false))
  assert.equal(s.onCrop(meta(0, { score: 'T20' }), 'u0'), true)
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: 'u0', provisional: true }])
})

test('the journal overrules the score the board said', () => {
  const { s } = strip()
  s.onOnline(idle(false))
  s.onCrop(meta(0, { score: 'T20' }), 'u0')
  s.onOnline(opp(D('S20')))                       // corrected before this page ever read it
  assert.deepEqual(s.tiles(), [{ score: 'S20', url: 'u0' }])
})

test('a renumbered visit drops the said scores with the pictures', () => {
  const { s } = strip()
  s.onOnline(opp(D('T20', 1), D('S5', 2)))
  s.onCrop(meta(2, { score: 'S1' }), 'u2')        // dart 3 beat the journal
  s.onOnline(opp(D('S5', 2)))                     // dart 1 voided: the journal renumbered
  assert.deepEqual(s.tiles(), [{ score: 'S5', url: null }])
})

test('the pull lets go of the said scores', () => {
  const { s } = strip()
  s.onOnline(idle(false))
  s.onCrop(meta(1, { score: 'S5' }), 'u1')
  s.onOnline(idle(true))                          // my throw now: their visit is over
  assert.equal(s.tiles(), null)
  s.onOnline(idle(false))
  assert.equal(s.onCrop(meta(0, { visit: 'm1:5' }), 'v0'), true)
  assert.deepEqual(s.tiles(), [{ score: null, url: 'v0' }])
})

test('a refused crop leaves no score behind', () => {
  const { s } = strip()
  s.onOnline(mine(D('T20')))
  assert.equal(s.onCrop(meta(1, { score: 'S5', from: 'board-me' }), 'u1'), false)
  s.onOnline(opp(D('S1')))
  assert.deepEqual(s.tiles(), [{ score: 'S1', url: null }])
})

// ---- the race behind the lost close-ups ---------------------------
// A close-up goes board -> page on the picture channel; the turn change goes board -> hub -> board ->
// page. When the opponent throws right after this page's own pull, their first close-up
// arrives while this page still shows its OWN visit — it was refused as "not their visit"
// and never shown, nor any other of that visit's pictures until a reload.

test('the opponent\'s first close-up, arriving while my pulled visit still shows, is kept for their visit', () => {
  const { s } = strip()
  s.onOnline(mine(D('S1'), D('S1'), D('S1')))             // my visit, pulled — the journal lags
  assert.equal(s.onCrop(meta(0, { visit: 'm1:5', seat: OPP }), 'u0'), true,
    'a picture that names the opponent\'s seat was refused')
  assert.equal(s.tiles(), null, 'it must not cover my own visit')
  s.onOnline(idle(false))                                   // the turn change arrives
  assert.deepEqual(s.tiles(), [{ score: null, url: 'u0' }])
  s.onOnline(opp(D('S1')))
  assert.deepEqual(s.tiles(), [{ score: 'S1', url: 'u0' }])
})

test('...and the journal can skip the idle step: their visit straight after mine', () => {
  const { s } = strip()
  s.onOnline(mine(D('S1'), D('S1'), D('S1')))
  assert.equal(s.onCrop(meta(0, { visit: 'm1:5', seat: OPP }), 'u0'), true)
  s.onOnline(opp(D('T20')))
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: 'u0' }])
})

test('a picture naming MY seat during my visit is still refused', () => {
  const { s } = strip()
  s.onOnline(mine(D('S1')))
  assert.equal(s.onCrop(meta(0, { visit: 'm1:5', seat: ME }), 'u0'), false)
  s.onOnline(idle(false))
  assert.equal(s.tiles(), null)
})

test('a late picture of the opponent\'s FINISHED visit is not brought back by my visit ending', () => {
  const { s } = strip()
  s.onOnline(opp(D('S1')))
  s.onCrop(meta(0, { visit: 'm1:4', seat: OPP }), 'u0')
  s.onOnline(mine(D('T20')))                                // their visit ended: m1:4 cleared
  assert.equal(s.onCrop(meta(1, { visit: 'm1:4', seat: OPP }), 'u1'), false)
  s.onOnline(idle(false))
  assert.equal(s.tiles(), null)
})

test('...and while the page still believes it is my turn, after my visit left the journal', () => {
  // phase none, my_turn true, the picture names the opponent's seat
  const { s } = strip()
  s.onOnline(mine(D('S1'), D('S1'), D('S1')))
  s.onOnline(idle(true))                                    // my visit gone, the turn not yet moved
  assert.equal(s.onCrop(meta(0, { visit: 'm1:5', seat: OPP }), 'u0'), true)
  assert.equal(s.tiles(), null)
  s.onOnline(opp(D('S1')))
  assert.deepEqual(s.tiles(), [{ score: 'S1', url: 'u0' }])
})

test('my turn and a picture with NO seat is still refused (nothing says it is theirs)', () => {
  const { s } = strip()
  s.onOnline(idle(true))
  assert.equal(s.onCrop(meta(0, { visit: 'm1:5' }), 'u0'), false)
})

test('an OLDER envelope arriving late does not end the opponent\'s visit (two-board proof, Firefox)', () => {
  // Their first dart was kept; then an envelope from before it — still showing my finished
  // visit — arrived out of order, "ended" their visit, and every later picture of it was
  // refused as visit_cleared.
  const { s } = strip()
  s.onOnline({ ...mine(D('S1'), D('S1'), D('S1')), last_seq: 40 })
  s.onOnline({ ...idle(false), last_seq: 42 })
  assert.equal(s.onCrop(meta(0, { visit: 'm1:14', seat: OPP }), 'u0'), true)
  s.onOnline({ ...mine(D('S1'), D('S1'), D('S1')), last_seq: 40 })    // stale, out of order
  assert.equal(s.onCrop(meta(1, { visit: 'm1:14', seat: OPP }), 'u1'), true,
    'a picture of their running visit was refused after a stale envelope')
  s.onOnline({ ...opp(D('S1'), D('S1')), last_seq: 44 })
  assert.deepEqual(s.tiles(), [{ score: 'S1', url: 'u0' }, { score: 'S1', url: 'u1' }])
})

test('envelopes without a journal position are taken as they come (older boards)', () => {
  const { s } = strip()
  s.onOnline(opp(D('S1')))
  s.onCrop(meta(0, { visit: 'm1:4', seat: OPP }), 'u0')
  s.onOnline(mine(D('T20')))
  assert.equal(s.tiles(), null)
})

test('a close-up of their NEXT visit while the page still holds their last visit\'s scores', () => {
  // Firefox: envelopes ~1/s, a whole turn faster than that — the
  // page jumped from one of their visits to the next without seeing mine. The new close-up
  // was put under the OLD visit's three scores (shown as a finished visit), and the next
  // envelope's one dart read as a renumbering that dropped it.
  const { s } = strip()
  s.onOnline({ ...opp(D('S1'), D('S1'), D('S1')), last_seq: 20 })
  s.onCrop(meta(0, { visit: 'm1:4', seat: OPP }), 'old0')
  assert.equal(s.onCrop(meta(0, { visit: 'm1:5', seat: OPP }), 'new0'), true)
  assert.deepEqual(s.tiles(), [{ score: null, url: 'new0' }], 'the old visit\'s scores stayed under the new picture')
  s.onOnline({ ...opp(D('T20')), last_seq: 26 })
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: 'new0' }], 'the new visit\'s first dart dropped its picture')
})

test('their next visit\'s first close-up, then an envelope with no visit yet: the visit is NOT over', () => {
  // Release gate (Firefox): the switch to the new visit kept "the journal had this
  // visit" from the OLD one, so the next envelope — the new dart not in the journal yet — read
  // as "their visit ended", cleared the brand-new key and refused its second picture.
  const { s } = strip()
  s.onOnline({ ...opp(D('S1')), last_seq: 65 })
  s.onCrop(meta(0, { visit: 'm1:22', seat: OPP }), 'a0')
  assert.equal(s.onCrop(meta(0, { visit: 'm1:23', seat: OPP }), 'b0'), true)
  s.onOnline({ ...idle(false), last_seq: 72 })
  assert.equal(s.onCrop(meta(1, { visit: 'm1:23', seat: OPP }), 'b1'), true,
    'the new visit was taken for over before its first dart reached the journal')
  s.onOnline({ ...opp(D('S1'), D('S1')), last_seq: 74 })
  assert.deepEqual(s.tiles(), [{ score: 'S1', url: 'b0' }, { score: 'S1', url: 'b1' }])
})

test('their NEXT visit\'s pictures, then a late envelope of MY earlier visit: held, not dropped', () => {
  // Stress run (Chromium): the page saw nothing from the start until seq 7 (my
  // visit), but the opponent's visit-2 pictures (newer than their visit 1, already switched
  // past) came first — the "my visit" envelope dropped them as if their visit were over.
  const { s, revoked } = strip()
  s.onOnline({ ...idle(false), last_seq: 0 })
  s.onCrop(meta(0, { visit: 'm1:0', seat: OPP }), 'v1')
  s.onCrop(meta(0, { visit: 'm1:1', seat: OPP }), 'v2a')       // newer: :0 is over
  s.onCrop(meta(1, { visit: 'm1:1', seat: OPP }), 'v2b')
  s.onOnline({ ...mine(D('S1'), D('S1'), D('S1')), last_seq: 7 })
  assert.equal(s.tiles(), null, 'their pictures must not cover my visit')
  assert.ok(!revoked.includes('v2a') && !revoked.includes('v2b'), 'their running visit was thrown away')
  s.onOnline({ ...opp(D('S1'), D('S1')), last_seq: 10 })
  assert.deepEqual(s.tiles(), [{ score: 'S1', url: 'v2a' }, { score: 'S1', url: 'v2b' }])
})

test('their next visit\'s pictures, then an envelope that still shows their last visit: all kept', () => {
  // A slow page never saw my turn in between. The score list it reads next is still the one of
  // their last visit, and the list after that is shorter: another visit, not a renumbered one.
  const { s, revoked } = strip()
  s.onOnline({ ...opp(D('S1'), D('S1'), D('S1')), last_seq: 11 })
  s.onCrop(meta(2, { visit: 'm1:1', seat: OPP }), 'old2')
  s.onCrop(meta(0, { visit: 'm1:2', seat: OPP }), 'new0')
  s.onCrop(meta(1, { visit: 'm1:2', seat: OPP }), 'new1')
  s.onOnline({ ...opp(D('S1'), D('S1'), D('S1')), last_seq: 11 })
  assert.deepEqual(s.tiles(), [{ score: null, url: 'new0' }, { score: null, url: 'new1' }],
    'the last visit\'s scores came back over the new pictures')
  s.onOnline({ ...opp(D('S1'), D('S1')), last_seq: 18 })
  assert.deepEqual(s.tiles(), [{ score: 'S1', url: 'new0' }, { score: 'S1', url: 'new1' }])
  assert.equal(s.onCrop(meta(2, { visit: 'm1:2', seat: OPP }), 'new2'), true)
  assert.ok(!revoked.some((u) => u.startsWith('new')))
})

test('...also when the page had only seen the first dart of their last visit', () => {
  const { s, revoked } = strip()
  s.onOnline({ ...opp(D('S1')), last_seq: 9 })
  s.onCrop(meta(0, { visit: 'm1:1', seat: OPP }), 'old0')
  s.onCrop(meta(0, { visit: 'm1:2', seat: OPP }), 'new0')
  s.onCrop(meta(1, { visit: 'm1:2', seat: OPP }), 'new1')
  s.onOnline({ ...opp(D('S1'), D('S1'), D('S1')), last_seq: 11 })
  s.onOnline({ ...opp(D('S1'), D('S1')), last_seq: 18 })
  assert.deepEqual(s.tiles(), [{ score: 'S1', url: 'new0' }, { score: 'S1', url: 'new1' }])
  assert.equal(s.onCrop(meta(2, { visit: 'm1:2', seat: OPP }), 'new2'), true)
  assert.ok(!revoked.some((u) => u.startsWith('new')))
})

test('...and when the new visit\'s scores come before its first picture', () => {
  const { s } = strip()
  s.onOnline({ ...opp(D('S1'), D('S1'), D('S1')), last_seq: 11 })
  s.onCrop(meta(2, { visit: 'm1:1', seat: OPP }), 'old2')
  s.onOnline({ ...opp(D('T20')), last_seq: 17 })
  assert.equal(s.onCrop(meta(0, { visit: 'm1:2', seat: OPP }), 'new0'), true, 'refused for their last visit')
  assert.deepEqual(s.tiles(), [{ score: 'T20', url: 'new0' }])
})

test('a dart taken out of their LAST visit does not cost the next one its pictures', () => {
  const { s } = strip()
  s.onOnline({ ...opp(D('S1')), last_seq: 9 })
  s.onCrop(meta(0, { visit: 'm1:1', seat: OPP }), 'old0')
  s.onCrop(meta(0, { visit: 'm1:2', seat: OPP }), 'new0')
  s.onOnline({ ...opp(D('S1'), D('T5'), D('T7')), last_seq: 11 })
  s.onOnline({ ...opp(D('T5'), D('T7')), last_seq: 12 })
  s.onOnline({ ...opp(D('S1')), last_seq: 18 })
  assert.equal(s.onCrop(meta(1, { visit: 'm1:2', seat: OPP }), 'new1'), true)
  s.onOnline({ ...opp(D('S1'), D('S1')), last_seq: 19 })
  assert.equal(s.tiles()?.[1]?.url, 'new1')
})

test('a dart taken out of their running visit still drops its pictures, right after a visit change too', () => {
  const { s } = strip()
  s.onOnline({ ...opp(D('S1'), D('S1'), D('S1')), last_seq: 11 })
  s.onCrop(meta(2, { visit: 'm1:1', seat: OPP }), 'old2')
  s.onCrop(meta(0, { visit: 'm1:2', seat: OPP }), 'new0')
  s.onCrop(meta(1, { visit: 'm1:2', seat: OPP }), 'new1')
  s.onOnline({ ...opp(D('T20', 1), D('T19', 2)), last_seq: 18 })
  s.onOnline({ ...opp(D('T19', 2)), last_seq: 19 })                  // the first dart was no dart
  assert.deepEqual(s.tiles(), [{ score: 'T19', url: null }])
  assert.equal(s.onCrop(meta(1, { visit: 'm1:2', seat: OPP }), 'late'), false)
})

test('the last dart was at a double: a checkout, a miss on the finish, a bust — not a scoring visit', async () => {
  const { lastDartAtDouble } = await import('./dart_crops.ts')
  assert.equal(lastDartAtDouble(0, ['S20', 'S4', 'D8']), true)          // 32 → 16 → D8 out
  assert.equal(lastDartAtDouble(16, ['MISS', 'S16', 'MISS']), true)    // on 32: missed D8 at the end
  assert.equal(lastDartAtDouble(40, ['S20', 'S19'], true), true)       // a bust on 40 (1 left): 20 before the last
  assert.equal(lastDartAtDouble(40, ['S20', 'S19'], false), false)     // the same darts from 79: 59 before the last
  assert.equal(lastDartAtDouble(321, ['T20', 'T20', 'T20']), false)    // 501 → 321: scoring
  assert.equal(lastDartAtDouble(null, ['T20']), null)
})

test('a newer opponent visit with pictures replaces the archived one and revokes it', () => {
  const { s, revoked } = strip()
  s.onOnline(opp(D('T20')))
  s.onCrop(meta(0), 'u0')
  s.onOnline(idle(true))
  s.onOnline(opp(D('5')))
  s.onCrop(meta(0, { visit: 'm1:6' }), 'n0')
  s.onOnline(idle(true))
  assert.deepEqual(revoked, ['u0'])
  assert.equal(s.previous()!.tiles[0]!.url, 'n0')
})

test('the visit viewer opens on dart 3; All follows unless the visit checked out', async () => {
  const {
    visitViewerOpenPos, visitViewerShouldAutoAll, visitIsCheckout, VISIT_VIEWER_HOLD_MS,
    VISIT_VIEWER_THIRD, VISIT_VIEWER_ALL,
  } = await import('./dart_crops.ts')
  assert.equal(VISIT_VIEWER_HOLD_MS, 1000)
  assert.equal(visitViewerOpenPos(), VISIT_VIEWER_THIRD)
  assert.equal(VISIT_VIEWER_ALL, 3)
  assert.equal(visitViewerShouldAutoAll({ checkout: false }), true)
  assert.equal(visitViewerShouldAutoAll({ checkout: true }), false)
  assert.equal(visitViewerShouldAutoAll({}), true)
  assert.equal(visitIsCheckout(0), true)
  assert.equal(visitIsCheckout(32), false)
  assert.equal(visitIsCheckout(null), false)
})

test('hold timer fires after 1 s, and cancel drops a pending switch', async () => {
  const { createHoldTimer, VISIT_VIEWER_HOLD_MS } = await import('./dart_crops.ts')
  const queued: Array<{ fn: () => void; ms: number; id: number }> = []
  let next = 1
  const timer = createHoldTimer({
    schedule: (fn, ms) => { const id = next++; queued.push({ fn, ms, id }); return id },
    cancel: (id) => { const i = queued.findIndex((q) => q.id === id); if (i >= 0) queued.splice(i, 1) },
  }, VISIT_VIEWER_HOLD_MS)
  let fired = 0
  timer.arm(() => { fired++ })
  assert.equal(timer.pending(), true)
  assert.equal(queued[0]!.ms, 1000)
  queued[0]!.fn(); queued.shift()
  assert.equal(fired, 1)
  assert.equal(timer.pending(), false)

  timer.arm(() => { fired++ })
  timer.cancel()
  assert.equal(timer.pending(), false)
  assert.equal(queued.length, 0, 'cancelled: the scheduled callback is gone')
  assert.equal(fired, 1)

  timer.arm(() => { fired++ })
  timer.arm(() => { fired += 10 })                 // re-arm replaces the first
  assert.equal(queued.length, 1)
  queued[0]!.fn()
  assert.equal(fired, 11)
})

test('three darts thrown out of turn: their close-ups come as one burst before the turn changes, and all show', () => {
  // The opponent throws three darts while this player's visit still
  // stands. Their board parks them and plays all three in within a second when the turn comes,
  // so the three close-ups reach this page while it still shows its OWN visit.
  const { s } = strip()
  s.onOnline(opp(D('S1'), D('S1'), D('S1')))
  assert.equal(s.onCrop(meta(0, { visit: 'm1:3', seat: OPP }), 'p0'), true)
  s.onOnline(mine(D('T20'), D('T20'), D('T20')))          // my visit, darts standing
  for (const i of [0, 1, 2]) {
    assert.equal(s.onCrop(meta(i, { visit: 'm1:4', seat: OPP, score: 'S5' }), 'b' + i), true, 'burst dart ' + i)
  }
  s.onOnline(idle(false))
  s.onOnline(opp(D('S5'), D('S5'), D('S5')))
  assert.deepEqual(s.tiles(), [{ score: 'S5', url: 'b0' }, { score: 'S5', url: 'b1' }, { score: 'S5', url: 'b2' }])
  // ...and the visit after it is shown as always
  s.onOnline(mine(D('T20')))
  s.onOnline(idle(false))
  assert.equal(s.onCrop(meta(0, { visit: 'm1:5', seat: OPP }), 'n0'), true)
  s.onOnline(opp(D('S1')))
  assert.deepEqual(s.tiles(), [{ score: 'S1', url: 'n0' }])
})

test('an outage mid-visit, then three visits, then an out-of-turn burst', () => {
  // Visit 34's first close-up arrived, then this page
  // was cut off (darts 2 and 3 of that visit and every envelope lost); the first envelope back
  // was already past visit 34. Visits 35-37 follow as usual, then 38 comes as a burst.
  for (const back of [mine(D('T20')), idle(true), idle(false), opp(D('S10'))]) {
    const { s } = strip()
    const v = (n: number) => 'm1:' + n
    s.onOnline(opp(D('S1'), D('S1'), D('S1')))
    s.onCrop(meta(0, { visit: v(33), seat: OPP }), 'u33')
    s.onOnline(mine(D('T20')))
    s.onOnline(idle(false))
    assert.equal(s.onCrop(meta(0, { visit: v(34), seat: OPP }), 'u34'), true)
    s.onOnline(opp(D('S20')))
    // ...the outage: nothing reaches the page until `back`
    if (back.open_visit.seat === OPP) {
      // the first envelope back is already visit 35's first dart; its picture comes with it
      s.onCrop(meta(0, { visit: v(35), seat: OPP }), 'a35')
      s.onOnline(back)
      assert.deepEqual(s.tiles()?.map(t => t.url), ['a35'], 'visit 35 after the outage')
    } else {
      s.onOnline(back)
      s.onOnline(mine(D('T20'), D('T20'), D('T20')))
      s.onOnline(idle(false))
      s.onCrop(meta(0, { visit: v(35), seat: OPP }), 'a35')
      s.onOnline(opp(D('S10')))
    }
    for (const i of [1, 2]) s.onCrop(meta(i, { visit: v(35), seat: OPP }), 'b35-' + i)
    s.onOnline(opp(D('S10'), D('S5'), D('MISS')))
    assert.deepEqual(s.tiles()?.map(t => t.url), ['a35', 'b35-1', 'b35-2'], 'visit 35 (' + JSON.stringify(back) + ')')
    for (const n of [36, 37]) {
      s.onOnline(mine(D('T20')))
      s.onOnline(idle(false))
      for (const i of [0, 1, 2]) {
        s.onCrop(meta(i, { visit: v(n), seat: OPP }), n + '-' + i)
        s.onOnline(opp(...[0, 1, 2].slice(0, i + 1).map(() => D('S5'))))
      }
      assert.deepEqual(s.tiles()?.map(t => t.url), [n + '-0', n + '-1', n + '-2'], 'visit ' + n)
    }
    s.onOnline(mine(D('T20'), D('T20'), D('T20')))
    for (const i of [0, 1, 2]) s.onCrop(meta(i, { visit: v(38), seat: OPP }), '38-' + i)
    s.onOnline(idle(false))
    s.onOnline(opp(D('S5'), D('S5'), D('S5')))
    assert.deepEqual(s.tiles()?.map(t => t.url), ['38-0', '38-1', '38-2'], 'visit 38 (the burst)')
  }
})

test('the out-of-turn burst while the page still believes it is its own turn with nothing thrown', () => {
  const { s } = strip()
  s.onOnline(opp(D('S1')))
  s.onCrop(meta(0, { visit: 'm1:3', seat: OPP }), 'p0')
  s.onOnline(idle(true))
  for (const i of [0, 1, 2]) s.onCrop(meta(i, { visit: 'm1:4', seat: OPP }), 'b' + i)
  s.onOnline(opp(D('S5'), D('S5'), D('S5')))
  assert.deepEqual(s.tiles()?.map(t => t.url), ['b0', 'b1', 'b2'])
})
