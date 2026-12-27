import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  SETUPS, setupFor, allOpts, OWN_TURN_ORDER, initialValues, shown, playerRows, coerce, parseRoutes, presetValues, presetSeats, openAs,
  seatOpts, seatAnswers, seatChoices, shownChoices, recallSeats, rememberSeats,
} from './setup_schema.ts'
import type { Ctx, SeatValues } from './setup_schema.ts'

const none = () => null
const vals = (mode: string, over = {}) => ({ ...initialValues(setupFor(mode), none), ...over })
const build = (mode: string, players: string[], over = {}, finish: boolean[] = []) =>
  setupFor(mode).build(mode, players, { n: players.length, values: vals(mode, over), signedIn: true }, finish)

// ── the configs the hand-written start handler sent, mode by mode (pinned before the rewrite) ──
test('x01 solo sends the start, and straight-out as a bare false', () => {
  assert.deepEqual(build('x01', ['ann']), { mode: 'x01', cfg: { players: ['ann'], start: 501 } })
  assert.deepEqual(build('x01', ['ann'], { start: 301 }, [false]),
    { mode: 'x01', cfg: { players: ['ann'], start: 301, double_out: false } })
})

test('Double-In is stamped only when switched on, and never on a ranked match', () => {
  assert.deepEqual(build('x01', ['ann'], { double_in: true }),
    { mode: 'x01', cfg: { players: ['ann'], start: 501, double_in: true } })
  assert.deepEqual(build('x01', ['ann', 'bob'], { ranked: false, double_in: true }),
    { mode: 'x01', cfg: { players: ['ann', 'bob'], start: 501, catch_up: false, double_in: true } })
  assert.deepEqual(build('x01', ['ann', 'bob'], { ranked: false, match_legs: 3, double_in: true }),
    { mode: 'match501', cfg: { players: ['ann', 'bob'], legs: 3, ranked: false, starter_mode: 'off', double_in: true } })
  const ranked = build('x01', ['ann', 'bob'], { legs: 5, starter: 'random', double_in: true }) as any
  assert.equal(ranked.cfg.double_in, undefined, 'ranked stays straight-in')
  assert.equal(presetValues(setupFor('x01'), { start: 501, double_in: true }).double_in, true)
  assert.equal(presetValues(setupFor('x01'), { start: 501 }).double_in, undefined)
})

test('x01 with several players sends double_out per player only when someone differs', () => {
  assert.deepEqual(build('x01', ['ann', 'bob', 'cy']), { mode: 'x01', cfg: { players: ['ann', 'bob', 'cy'], start: 501, catch_up: false } })
  assert.deepEqual(build('x01', ['ann', 'bob'], { ranked: false }, [true, false]),
    { mode: 'x01', cfg: { players: ['ann', 'bob'], start: 501, double_out: [true, false], catch_up: false } })
})

test('two-player x01 with Ranked on becomes a 501 match', () => {
  assert.deepEqual(build('x01', ['ann', 'bob'], { legs: 5, starter: 'bulloff_official' }),
    { mode: 'match501', cfg: { players: ['ann', 'bob'], legs: 5, ranked: true, starter_mode: 'bulloff_official' } })
  // Ranked is only a two-player thing: three players stay a plain x01 whatever the toggle says
  assert.equal((build('x01', ['a', 'b', 'c'], { ranked: true }) as any).mode, 'x01')
})

test('match501, cricket, clock, treble-until send what they always sent', () => {
  assert.deepEqual(build('match501', ['ann', 'bob']),
    { mode: 'match501', cfg: { players: ['ann', 'bob'], legs: 3, ranked: true, starter_mode: 'bulloff_nearest' } })
  assert.deepEqual(build('cricket', ['ann', 'bob'], { variant: 'cutthroat' }),
    { mode: 'cricket', cfg: { players: ['ann', 'bob'], variant: 'cutthroat' } })
  assert.deepEqual(build('cricket', ['ann', 'bob'], { variant: 'score', targets_mode: 'random' }),
    { mode: 'cricket', cfg: { players: ['ann', 'bob'], variant: 'score', targets_mode: 'random' } })
  assert.deepEqual(build('cricket', ['ann', 'bob'], { variant: 'noscore', targets_mode: 'hidden' }),
    { mode: 'cricket', cfg: { players: ['ann', 'bob'], variant: 'noscore', targets_mode: 'hidden' } })
  assert.deepEqual(build('cricket', ['ann', 'bob'], { variant: 'score', targets_mode: 'standard' }),
    { mode: 'cricket', cfg: { players: ['ann', 'bob'], variant: 'score' } })
  assert.deepEqual(build('around_the_clock', ['ann'], { variant: 'doubles' }),
    { mode: 'around_the_clock', cfg: { players: ['ann'], variant: 'doubles' } })
  assert.deepEqual(build('treble20_until', ['ann'], { hits: 10 }),
    { mode: 'treble20_until', cfg: { players: ['ann'], hits: 10 } })
  assert.deepEqual(build('treble20', ['ann']),
    { mode: 'treble20', cfg: { players: ['ann'] } })
  assert.deepEqual(build('treble20', ['ann'], { target: 14 }),
    { mode: 'treble20', cfg: { players: ['ann'], target: 14 } })
  assert.deepEqual(build('group_builder', ['ann']),
    { mode: 'group_builder', cfg: { players: ['ann'] } })
  assert.deepEqual(build('group_builder', ['ann'], { target: 19 }),
    { mode: 'group_builder', cfg: { players: ['ann'], target: 19 } })
})

test('checkout routes: rounds always, routes only when typed, a typo is a message', () => {
  assert.deepEqual(build('checkout_routes', ['ann']), { mode: 'checkout_routes', cfg: { players: ['ann'], rounds: 3 } })
  assert.deepEqual(build('checkout_routes', ['ann'], { rounds: 10, routes: 'D16,D8,D4; D20,D10,D5' }),
    { mode: 'checkout_routes', cfg: { players: ['ann'], rounds: 10, routes: [[16, 8, 4], [20, 10, 5]] } })
  assert.match((build('checkout_routes', ['ann'], { routes: 'D25' }) as any).error, /routes: 1–3 doubles/)
  assert.equal(parseRoutes('D16,D8,D4,D2'), null)
})

test('a mode without an entry asks for players only', () => {
  assert.deepEqual(build('shanghai', ['ann']), { mode: 'shanghai', cfg: { players: ['ann'] } })
  // alone: nothing to answer; with others, only who throws first 
  assert.equal(shown(allOpts(setupFor('shanghai')), { n: 1, values: vals('shanghai') }).length, 0)
  assert.deepEqual(shown(allOpts(setupFor('shanghai')), { n: 2, values: vals('shanghai') }).map((o) => o.id), ['match_starter'])
})

// ── what is on the screen ──
test('x01: start and finish give way to legs and starter when a two-player match is ranked', () => {
  const s = setupFor('x01')
  const ids = (n: number, over = {}, signedIn = true) => shown(allOpts(s), { n, values: vals('x01', over), signedIn }).map((o) => o.id)
  assert.deepEqual(ids(1), ['start', 'double_in'])
  assert.deepEqual(ids(2), ['ranked', 'legs', 'starter'])
  // One Finish for everyone, and Handicap
  assert.deepEqual(ids(2, { ranked: false }), ['start', 'finish', 'handicap', 'double_in', 'ranked', 'match_legs', 'catch_up', 'match_starter'])
  assert.deepEqual(ids(3), ['start', 'finish', 'handicap', 'double_in', 'match_legs', 'catch_up', 'match_starter'])
  assert.deepEqual(ids(3, { match_legs: 3 }), ['handicap', 'double_in', 'match_legs', 'match_starter'])   // 501 double-out: no start
  assert.deepEqual(playerRows(s, { n: 3, values: vals('x01', { match_legs: 3 }) }), ['checkout'])
  assert.deepEqual(playerRows(s, { n: 2, values: vals('x01'), signedIn: true }), ['checkout'])
  assert.deepEqual(playerRows(s, { n: 1, values: vals('x01') }), ['finish', 'checkout'])
  assert.equal(s.ranked({ n: 2, values: vals('x01'), signedIn: true }), true)
  assert.equal(s.ranked({ n: 1, values: vals('x01') }), false)
})

test('notes and titles follow the answers', () => {
  const st = allOpts(setupFor('match501')).find((o) => o.id === 'starter')! as any
  assert.deepEqual(st.choices.map((c: any) => c.v), ['random', 'bulloff_nearest', 'bulloff_official'],
    'no "Player 1": a ranked start never honours it')
  const r = allOpts(setupFor('checkout_routes')).find((o) => o.id === 'rounds')!
  assert.equal(r.note!({ n: 1, values: { rounds: 3 } }), '')
  assert.match(r.note!({ n: 1, values: { rounds: 4 } }), /not ranked there/)
  const t = setupFor('x01').title!
  assert.equal(t({ n: 1, values: vals('x01') }, []), '501 · double-out')
  assert.equal(t({ n: 1, values: vals('x01', { start: 301 }) }, [false]), '301 · straight-out')
  assert.equal(t({ n: 2, values: vals('x01'), signedIn: false }, [true, false]), '501 · mixed finish')
  assert.equal(t({ n: 2, values: vals('x01'), signedIn: true }, []), '501 · double-out · ranked match')
  assert.equal(setupFor('cricket').title, undefined)
})

test('a target other than 20 says its scores go to a separate leaderboard', () => {
  for (const [mode, _target, want] of [
    ['treble20', 'T19', 'scores go to a separate leaderboard for T19'],
    ['treble20_until', 'T19', 'scores go to a separate leaderboard for T19'],
    ['group_builder', '19', 'scores go to a separate leaderboard for 19'],
  ] as const) {
    const opt = allOpts(setupFor(mode)).find((o) => o.id === 'target')! as any
    assert.equal(opt.note!({ n: 1, values: vals(mode, { target: 20 }) }), '')
    const note = opt.note!({ n: 1, values: vals(mode, { target: 19 }) })
    assert.equal(note, want)
    assert.doesNotMatch(note, /own board/)
  }
})

test('answers are coerced: remembered values, clamps, and unknown choices fall back', () => {
  const s = setupFor('checkout_routes')
  const stored = (k: string) => ({ dt_route_rounds: '40', dt_routes: 'D16,D8' } as Record<string, string>)[k] ?? null
  assert.deepEqual(initialValues(s, stored), { rounds: 20, routes: 'D16,D8', match_starter: 'off' })
  assert.deepEqual(initialValues(setupFor('x01'), none, { starter: 'bulloff_nearest' }).starter, 'bulloff_nearest')
  assert.deepEqual(initialValues(setupFor('x01'), none, { starter: 'off' }).starter, 'bulloff_nearest', 'a Settings default of "off" opens on Bull-off · nearest dart')
  const seg = allOpts(setupFor('x01')).find((o) => o.id === 'start')!
  assert.equal(coerce(seg, '301'), 301, 'a DOM string maps back to the typed choice')
})

test('Play FFA ceiling is 4; ranked match501 stays at 2; Party 501 has no limit', () => {
  assert.equal(setupFor('x01').players.max, 4)
  assert.equal(setupFor('cricket').players.max, 4)
  assert.equal(setupFor('match501').players.max, 2)
  assert.equal(setupFor('party501').players.max, Infinity)
  assert.equal(setupFor('party501').players.min, 2)
  assert.deepEqual(build('party501', ['ann', 'bob', 'cat', 'dan', 'eve']),
    { mode: 'party501', cfg: { players: ['ann', 'bob', 'cat', 'dan', 'eve'], start: 501, places: false, catch_up: true, skip: true } })
})

const party = setupFor('party501')
const pc = (n: number, seats: SeatValues = {}, over = {}): Ctx => ({ n, values: vals('party501', over), seats })
const partyCfg = (players: string[], c: Ctx) => (party.build('party501', players, c) as any).cfg

test('Party 501: each player has their own 301 or 501, double in and double out', () => {
  const c = pc(3, { start: [501, 301, 301], double_in: ['off', 'on', 'off'], double_out: ['on', 'on', 'off'] })
  assert.deepEqual(seatOpts(party, c).map((o) => [o.id, o.kind]),
    [['start', 'seg'], ['double_in', 'toggle'], ['double_out', 'toggle']])
  assert.deepEqual(seatOpts(party, c)[0].choices.map((ch) => ch.v), [301, 501])
  assert.deepEqual(shown(allOpts(party), c).map((o) => o.id), ['catch_up', 'places', 'handicap', 'skip'])
  assert.deepEqual(partyCfg(['ann', 'bob', 'cat'], c), {
    players: ['ann', 'bob', 'cat'], start: [501, 301, 301], double_in: [false, true, false],
    double_out: [true, true, false], places: false, catch_up: true, skip: true })
})

test('Party 501: what everybody plays the same is one value, and nobody has to choose anything', () => {
  assert.deepEqual(partyCfg(['ann', 'bob'], pc(2)), { players: ['ann', 'bob'], start: 501, catch_up: true, skip: true })
  assert.deepEqual(partyCfg(['ann', 'bob'], pc(2, { start: [301, 301], double_out: ['off', 'off'] })),
    { players: ['ann', 'bob'], start: 301, double_out: false, catch_up: true, skip: true })
})

test('Party 501 without Handicap: one start, double in and double out for everybody', () => {
  const seats = { start: [301, 301], double_in: ['on', 'on'] }
  const c = pc(2, seats, { handicap: false, double_out: false })
  assert.deepEqual(seatOpts(party, c), [])
  assert.deepEqual(shown(allOpts(party), c).map((o) => o.id), ['catch_up', 'start', 'double_in', 'double_out', 'handicap', 'skip'])
  assert.deepEqual(partyCfg(['ann', 'bob'], c), { players: ['ann', 'bob'], start: 501, double_out: false, catch_up: true, skip: true })
  // switched on again, everybody opens on what was chosen for all
  const on = pc(2, {}, { handicap: true, start: 301, double_in: true, double_out: false })
  assert.deepEqual(seatAnswers(party, on), { start: [301, 301], double_in: ['on', 'on'], double_out: ['off', 'off'] })
})

test('Party 501: the catch-up round is the first switch, on unless somebody switches it off', () => {
  const sw = party.game[0]
  assert.equal(sw.id, 'catch_up')
  for (const handicap of [true, false]) assert.equal(shown(allOpts(party), pc(6, {}, { handicap }))[0], sw)
  assert.equal(initialValues(party, () => null).catch_up, true)
  assert.match(sw.note!(pc(2)), /still gets their turn/)
  const off = pc(2, {}, { catch_up: false })
  assert.match(sw.note!(off), /ends on the first finish/)
  assert.equal(partyCfg(['ann', 'bob'], off).catch_up, false)
  // a game played without it opens without it; one from before the switch opens like a new game
  assert.equal(presetValues(party, { players: ['ann', 'bob'], catch_up: false }).catch_up, false)
  assert.ok(!('catch_up' in presetValues(party, { players: ['ann', 'bob'] })))
})

test('Party 501: playing for 2nd and 3rd place is a switch of its own, off, from three players on', () => {
  const sw = party.game[1]
  assert.deepEqual([sw.id, sw.label], ['places', 'Play for 2nd and 3rd place'])
  assert.equal(initialValues(party, () => null).places, false)
  assert.ok(!shown(allOpts(party), pc(2)).includes(sw))
  for (const n of [3, 8]) assert.ok(shown(allOpts(party), pc(n)).includes(sw))
  const on = pc(3, {}, { places: true })
  assert.match(sw.note!(on), /at most 3 rounds/)
  assert.equal(partyCfg(['ann', 'bob', 'cat'], on).places, true)
  assert.equal(partyCfg(['ann', 'bob', 'cat'], pc(3)).places, false)
  // with two players there is nothing to choose, so nothing is sent
  assert.ok(!('places' in partyCfg(['ann', 'bob'], pc(2, {}, { places: true }))))
  assert.equal(presetValues(party, { players: ['ann', 'bob', 'cat'], places: true }).places, true)
})

test("each player's answers are remembered under their name, wherever they sit next time", () => {
  const c = pc(2, { start: [301, 501], double_in: ['on', 'off'] })
  const kept = rememberSeats({ by: { zoe: { start: 301 } } }, party, c, ['Ann', 'bob'])
  assert.deepEqual(kept, { by: { zoe: { start: 301 }, ann: { start: 301, double_in: 'on', double_out: 'on' },
    bob: { start: 501, double_in: 'off', double_out: 'on' } } })
  const again = recallSeats(kept, party, ['bob', 'cat', 'ann'])
  assert.deepEqual(seatAnswers(party, { ...c, n: 3, seats: again }),
    { start: [501, 501, 301], double_in: ['off', 'off', 'on'], double_out: ['on', 'on', 'on'] })
  // what a tablet kept before: one list per option, by seat
  assert.deepEqual(recallSeats({ number: [20, 7] }, setupFor('killer'), ['ann', 'bob']), { number: [20, 7] })
  assert.deepEqual(recallSeats(null, party, ['ann']), {})
})

// ── conformance: every entry is well-formed ──
test('every setup entry is well-formed', () => {
  for (const [mode, s] of Object.entries(SETUPS)) {
    assert.ok(s.players.min >= 1 && s.players.min <= s.players.def && s.players.def <= s.players.max, mode)
    assert.ok(mode === 'party501' ? s.players.max > 4 : s.players.max <= 4, mode)
    const seen = new Set<string>()
    for (const o of allOpts(s)) {
      assert.ok(!seen.has(o.id), `${mode}: option id ${o.id} twice`); seen.add(o.id)
      assert.ok(o.label, `${mode}.${o.id} has no label`)
      assert.equal(coerce(o, o.def), o.def, `${mode}.${o.id}: default is not a valid answer`)
      if (o.kind === 'seg') assert.ok(o.choices.length >= 2 && o.choices.length <= 4, `${mode}.${o.id}: 2–4 choices fit a row`)
    }
    const players = Array.from({ length: s.players.def }, (_x, i) => 'p' + i)
    const b = s.build(mode, players, { n: players.length, values: initialValues(s, none) }, [])
    assert.ok('cfg' in b && Array.isArray((b.cfg as any).players), `${mode}: defaults must build a start`)
  }
})

test('ranked only exists between signed-in players', () => {
  const s = setupFor('x01')
  const c = { n: 2, values: vals('x01'), signedIn: false }          // the wish is on, nobody signed in
  assert.equal(s.ranked(c), false)
  const sw = allOpts(s).find((o) => o.id === 'ranked')!
  assert.equal(sw.enabled!(c), false)
  assert.match(sw.note!(c), /needs a Player ID for both players/)
  assert.equal(sw.note!({ ...c, signedIn: true }), '')
  // the screen is a plain two-player game: start + finish, no legs, the unranked "Who throws
  // first", not the ranked starter. The finish is one answer for both,
  // per player only under Handicap.
  assert.deepEqual(shown(allOpts(s), c).map((o) => o.id), ['start', 'finish', 'handicap', 'double_in', 'ranked', 'match_legs', 'catch_up', 'match_starter'])
  assert.deepEqual(playerRows(s, c), ['checkout'])
  assert.deepEqual(s.build('x01', ['ann', 'bob'], c, []), { mode: 'x01', cfg: { players: ['ann', 'bob'], start: 501, catch_up: false } })
  // a direct 501 match has no switch: it stays a ranked start and is blocked at Start instead
  assert.equal(setupFor('match501').ranked({ n: 2, values: vals('match501'), signedIn: false }), true)
})

test('a recent game\'s settings preselect only the options the mode has', () => {
  const s = setupFor('around_the_clock')
  assert.deepEqual(presetValues(s, { variant: 'doubles', players: ['carla'], start: 501 }), { variant: 'doubles' })
  assert.equal(initialValues(s, () => null, presetValues(s, { variant: 'doubles' })).variant, 'doubles')
  assert.deepEqual(presetValues(s, { variant: 'nonsense' }), {}, 'a value the option does not offer is ignored')
  assert.deepEqual(presetValues(s, undefined), {})
})

// ── legs and catch-up for 2–4 players ──────────────────────
const ctxOf = (n: number, over = {}, signedIn = false) => ({ n, values: vals('x01', over), signedIn })
const ids = (n: number, over = {}, signedIn = false) => shown(setupFor('x01').match, ctxOf(n, over, signedIn)).map((o) => o.id)

test('x01 offers legs and catch-up to 2, 3 and 4 players, never to 1', () => {
  assert.deepEqual(ids(1), [])
  assert.ok(ids(2).includes('match_legs') && ids(3).includes('match_legs') && ids(4).includes('match_legs'))
  assert.ok(ids(4).includes('catch_up') && ids(4, { match_legs: 3 }).includes('match_starter'))
  assert.ok(ids(3).includes('catch_up'))                      // one game: the catch-up round is a choice
  assert.ok(!ids(3, { match_legs: 3 }).includes('catch_up'))  // legs end on the winning dart
  assert.ok(ids(3, { match_legs: 3 }).includes('match_starter'))
})

// ── Who throws first in ONE unranked game too (an unranked match
// offers who throws first, including a bull-off) — one shared option, the server test
// trainer/tests/test_starter_unranked_games.py proves each covered mode honours every value ──
const starterShown = (mode: string, c: Ctx) => shown(allOpts(setupFor(mode)), c).some((o) => o.id === 'match_starter')
const xc = (n: number, over = {}, extra = {}) => ({ n, values: vals('x01', over), signedIn: false, ...extra })

test('"Who throws first" is offered to 2–4 unranked players in one game, in legs and with handicap — never to 1', () => {
  for (const n of [2, 3, 4]) {
    assert.ok(starterShown('x01', xc(n)), `one game, ${n} players`)
    assert.ok(starterShown('x01', xc(n, { match_legs: 3 })), `legs, ${n} players`)
    assert.ok(starterShown('x01', xc(n, { handicap: true })), `handicap, ${n} players`)
  }
  assert.ok(!starterShown('x01', xc(1)))
  assert.ok(!starterShown('x01', { n: 2, values: vals('x01'), signedIn: true }), 'a ranked match has its own row')
  // 2v2 shares a score per team: the one-game seat order is not offered (the legged match keeps its row)
  assert.ok(!starterShown('x01', xc(4, {}, { teams: true })))
  assert.ok(starterShown('x01', xc(4, { match_legs: 3 }, { teams: true })))
  const opt = allOpts(setupFor('x01')).find((o) => o.id === 'match_starter') as any
  assert.equal(opt.label, 'Who throws first')
  assert.deepEqual(opt.choices.map((c: any) => c.v), ['off', 'random', 'bulloff_nearest', 'bulloff_official'])
  assert.deepEqual(opt.choices.map((c: any) => c.label), ['Player 1', 'Random', 'Bull-off · nearest dart', 'Bull-off · official'])
  assert.equal(initialValues(setupFor('x01'), none).match_starter, 'off', 'default stays: player 1 starts')
})

test('"Who throws first" is offered for every mode but the ones with their own turn order', () => {
  const offered = (m: string) => [2, 3, 4].some((n) =>
    n >= setupFor(m).players.min && n <= setupFor(m).players.max
    && starterShown(m, { n, values: { ...vals(m), ranked: false }, signedIn: false }))
  // the server's side: games/registry.py honours_start_seat — pinned to OWN_TURN_ORDER by
  // trainer/tests/test_starter_unranked_games.py::test_the_setup_screen_and_the_board_agree_on_which_modes
  const notOffered = Object.keys(SETUPS).filter((m) => !offered(m)).sort()
  assert.deepEqual(notOffered, [...OWN_TURN_ORDER, 'match501'].sort())
  for (const m of ['x01', 'cricket', 'golf', 'around_the_clock', 'shanghai', 'bermuda']) assert.ok(offered(m), m)
  assert.ok(!starterShown('cricket', { n: 1, values: vals('cricket') }))
  assert.ok(starterShown('cricket', { n: 2, values: vals('cricket') }))
  assert.ok(!starterShown('cricket', { n: 4, values: vals('cricket'), teams: true }))
})

test('the chosen starter goes into the one game\'s config; Player 1 sends what it always sent', () => {
  const b = (over: object, n = 3) => setupFor('x01').build('x01', ['a', 'b', 'c'].slice(0, n), ctxOf(n, over), [])
  assert.deepEqual(b({ match_starter: 'bulloff_nearest' }),
    { mode: 'x01', cfg: { players: ['a', 'b', 'c'], start: 501, catch_up: false, starter_mode: 'bulloff_nearest' } })
  assert.deepEqual(b({ match_starter: 'random' }, 2),
    { mode: 'x01', cfg: { players: ['a', 'b'], start: 501, catch_up: false, starter_mode: 'random' } })
  assert.deepEqual(b({ match_starter: 'off' }), { mode: 'x01', cfg: { players: ['a', 'b', 'c'], start: 501, catch_up: false } })
  const h = b({ handicap: true, match_starter: 'bulloff_official' }, 2) as any
  assert.equal(h.cfg.starter_mode, 'bulloff_official')
  assert.deepEqual(build('cricket', ['ann', 'bob'], { match_starter: 'bulloff_official' }),
    { mode: 'cricket', cfg: { players: ['ann', 'bob'], variant: 'score', starter_mode: 'bulloff_official' } })
  assert.deepEqual(build('cricket', ['ann', 'bob']), { mode: 'cricket', cfg: { players: ['ann', 'bob'], variant: 'score' } })
  assert.deepEqual(build('cricket', ['ann'], { match_starter: 'random' }), { mode: 'cricket', cfg: { players: ['ann'], variant: 'score' } })
  assert.deepEqual(build('around_the_clock', ['ann', 'bob'], { match_starter: 'random' }),
    { mode: 'around_the_clock', cfg: { players: ['ann', 'bob'], variant: 'any', starter_mode: 'random' } })
  assert.equal((build('golf', ['ann', 'bob'], { match_starter: 'bulloff_nearest' }) as { cfg: Record<string, unknown> }).cfg.starter_mode, 'bulloff_nearest')
  assert.equal((build('killer', ['ann', 'bob', 'cy'], { match_starter: 'random' }) as { cfg: Record<string, unknown> }).cfg.starter_mode, undefined)
})

test('a recent game reopens with the starter it was played with', () => {
  const o = openAs('x01', { players: ['a', 'b'], start: 501, catch_up: false, starter_mode: 'bulloff_nearest', leg_starter: 1 })
  assert.equal(presetValues(setupFor(o.mode), o.preset).match_starter, 'bulloff_nearest')
  assert.equal(presetValues(setupFor('cricket'), { variant: 'score', starter_mode: 'random' }).match_starter, 'random')
})

test('legs 1 builds the race, with catch-up defaulting to off and opt-in on', () => {
  const b = (over: object) => setupFor('x01').build('x01', ['a', 'b', 'c'], ctxOf(3, over), [])
  assert.equal(initialValues(setupFor('x01'), none).catch_up, false)
  assert.deepEqual(b({}), { mode: 'x01', cfg: { players: ['a', 'b', 'c'], start: 501, catch_up: false } })
  assert.deepEqual(b({ catch_up: true }), { mode: 'x01', cfg: { players: ['a', 'b', 'c'], start: 501, catch_up: true } })
})

test('legs 3 builds an unranked match501 with the starter', () => {
  const b = setupFor('x01').build('x01', ['a', 'b', 'c'], ctxOf(3, { match_legs: 3, match_starter: 'bulloff_official' }), [])
  assert.deepEqual(b, { mode: 'match501', cfg: { players: ['a', 'b', 'c'], legs: 3, ranked: false, starter_mode: 'bulloff_official' } })
  const two = setupFor('x01').build('x01', ['a', 'b'], ctxOf(2, { match_legs: 2, match_starter: 'off' }), [])
  assert.deepEqual(two, { mode: 'match501', cfg: { players: ['a', 'b'], legs: 2, ranked: false, starter_mode: 'off' } })
})

test('three players are never offered Ranked', () => {
  assert.ok(!ids(3, {}, true).includes('ranked'))
  assert.ok(ids(2, {}, true).includes('ranked'))
  // a ranked pair keeps the ranked rows, not the unranked ones (never catch-up)
  assert.ok(!ids(2, { ranked: true }, true).includes('match_legs'))
  assert.ok(!ids(2, { ranked: true }, true).includes('catch_up'))
})

test('a recent unranked legged game reopens on the x01 tile as it was played', () => {
  assert.deepEqual(openAs('match501', { players: ['a', 'b', 'c'], legs: 3, ranked: false, starter_mode: 'bulloff_nearest' }),
    { mode: 'x01', preset: { ranked: false, match_legs: 3, match_starter: 'bulloff_nearest' } })
  assert.deepEqual(openAs('match501', { legs: 5, ranked: true }), { mode: 'match501', preset: { legs: 5, ranked: true } })
  assert.deepEqual(openAs('x01', { catch_up: true, start: 301 }), { mode: 'x01', preset: { catch_up: true, start: 301, ranked: false } })
  assert.deepEqual(presetValues(setupFor('x01'), { catch_up: true }), { catch_up: true })
})

test('a recent two-player friendly in legs reopens as a friendly, not ranked (review I1)', () => {
  for (const [mode, cfg] of [['match501', { players: ['a', 'b'], legs: 3, ranked: false, starter_mode: 'off' }],
    ['x01', { players: ['a', 'b'], start: 501, catch_up: false }]] as const) {
    const o = openAs(mode, cfg as any)
    const v = initialValues(setupFor(o.mode), none, presetValues(setupFor(o.mode), o.preset as any))
    const c = { n: 2, values: v, signedIn: true }                 // both players have a Player ID
    assert.equal(setupFor(o.mode).ranked(c), false, mode)
    assert.ok(shown(allOpts(setupFor(o.mode)), c).some((x) => x.id === 'match_legs'), mode)
  }
})

// ── party: Killer Numbers = Random | Weak-hand throw ─────────────────────────────
test('Killer opts offer Lives + Numbers (Random | Weak-hand throw | Pick by hand)', () => {
  const s = setupFor('killer')
  const opts = allOpts(s)
  assert.deepEqual(opts.map((o) => o.id), ['lives', 'assign'])
  const assign = opts.find((o) => o.id === 'assign')!
  assert.ok(assign.kind === 'seg')
  assert.deepEqual(assign.choices.map((c) => c.v), ['random', 'claim', 'pick'])
  assert.deepEqual(assign.choices.map((c) => c.label), ['Random', 'Weak-hand throw', 'Pick by hand'])
  assert.deepEqual(build('killer', ['ann', 'bob', 'cy']),
    { mode: 'killer', cfg: { players: ['ann', 'bob', 'cy'], lives: 3, assign: 'random' } })
  assert.deepEqual(build('killer', ['ann', 'bob', 'cy'], { lives: 5, assign: 'claim' }),
    { mode: 'killer', cfg: { players: ['ann', 'bob', 'cy'], lives: 5, assign: 'claim' } })
})

// ── Closest to the Pin: Rounds 5 | 9 ───────────────────────────────────────────────
test('pin_sniper opts offer Rounds 5 | 9', () => {
  const s = setupFor('pin_sniper')
  assert.deepEqual(s.players, { min: 2, max: 4, def: 2 })
  const opts = allOpts(s)
  assert.deepEqual(opts.map((o) => o.id), ['rounds'])
  const rounds = opts.find((o) => o.id === 'rounds')!
  assert.ok(rounds.kind === 'seg')
  assert.deepEqual(rounds.choices.map((c) => c.v), [5, 9])
  assert.deepEqual(build('pin_sniper', ['ann', 'bob']),
    { mode: 'pin_sniper', cfg: { players: ['ann', 'bob'], rounds: 5 } })
  assert.deepEqual(build('pin_sniper', ['ann', 'bob', 'cy'], { rounds: 9 }),
    { mode: 'pin_sniper', cfg: { players: ['ann', 'bob', 'cy'], rounds: 9 } })
})

// ── Beat the Score (Lives 3 | 5) and Scram (15–20 + Bull | 1–20) ──────────────
test('beat_score opts offer Lives 3 | 5', () => {
  const s = setupFor('beat_score')
  assert.deepEqual(s.players, { min: 2, max: 4, def: 2 })
  const opts = allOpts(s)
  assert.deepEqual(opts.map((o) => o.id), ['lives'])
  const lives = opts[0]
  assert.ok(lives.kind === 'seg')
  assert.deepEqual(lives.choices.map((c) => c.v), [3, 5])
  assert.deepEqual(build('beat_score', ['ann', 'bob']),
    { mode: 'beat_score', cfg: { players: ['ann', 'bob'], lives: 3 } })
  assert.deepEqual(build('beat_score', ['ann', 'bob', 'cy', 'di'], { lives: 5 }),
    { mode: 'beat_score', cfg: { players: ['ann', 'bob', 'cy', 'di'], lives: 5 } })
})

test('scram opts offer Numbers 15–20 + Bull | 1–20', () => {
  const s = setupFor('scram')
  const opts = allOpts(s)
  assert.deepEqual(opts.map((o) => o.id), ['targets'])
  const tg = opts[0]
  assert.ok(tg.kind === 'seg')
  assert.deepEqual(tg.choices.map((c) => [c.v, c.label]), [['cricket', '15–20 + Bull'], ['all20', '1–20']])
  assert.deepEqual(build('scram', ['ann', 'bob']),
    { mode: 'scram', cfg: { players: ['ann', 'bob'], targets: 'cricket' } })
  assert.deepEqual(build('scram', ['ann', 'bob'], { targets: 'all20' }),
    { mode: 'scram', cfg: { players: ['ann', 'bob'], targets: 'all20' } })
})

// ── Handicap, the one Finish and per-player answers ─────────────
const x = setupFor('x01')
const hc = (n: number, seats: SeatValues = {}, over = {}, extra: Partial<Ctx> = {}): Ctx =>
  ({ n, values: vals('x01', { ranked: false, handicap: true, ...over }), signedIn: true, seats, ...extra })
const four = ['a', 'b', 'c', 'd']

test('handicap: each of 2–4 players sends their own start and finish; solo is not offered it', () => {
  assert.ok(!shown(allOpts(x), hc(1)).some((o) => o.id === 'handicap'), 'one player has nobody to handicap against')
  assert.deepEqual(x.build('x01', ['a'], hc(1)), { mode: 'x01', cfg: { players: ['a'], start: 501 } },
    'a stale Handicap wish never sends a one-player list of starts (the board cannot build it)')
  for (const n of [2, 3, 4]) {
    const p = four.slice(0, n)
    assert.deepEqual(seatOpts(x, hc(n)).map((o) => o.id), ['start', 'finish'], String(n))
    // no answers yet: every seat starts from the shared Starting score and Finish
    assert.deepEqual(x.build('x01', p, hc(n, {}, { start: 301 })),
      { mode: 'x01', cfg: { players: p, start: p.map(() => 301), catch_up: false } }, String(n))
  }
  assert.deepEqual(x.build('x01', four, hc(4, { start: [701, 501, 301, 170], finish: ['double', 'straight', 'double', 'straight'] }, { catch_up: true })),
    { mode: 'x01', cfg: { players: four, start: [701, 501, 301, 170], double_out: [true, false, true, false], catch_up: true } })
  assert.equal(x.title!(hc(3, { finish: ['double', 'straight', 'double'] })), 'handicap · mixed finish')
})

test('handicap locks Ranked with its why and is one game: no legs, no shared start or finish', () => {
  const c = hc(2, {}, { ranked: true, match_legs: 3 })
  assert.equal(x.ranked(c), false)
  assert.equal(allOpts(x).find((o) => o.id === 'ranked')!.note!(c), 'Ranked is played without handicap.')
  assert.deepEqual(shown(allOpts(x), c).map((o) => o.id), ['handicap', 'double_in', 'ranked', 'catch_up', 'match_starter'])
  assert.equal((x.build('x01', ['a', 'b'], c) as any).mode, 'x01')
  // a ranked pair is not offered Handicap at all: Ranked off first
  assert.ok(!shown(allOpts(x), { n: 2, values: vals('x01'), signedIn: true }).some((o) => o.id === 'handicap'))
})

test('2v2 teams: no handicap, no per-player rows, the one Finish stays', () => {
  const c = hc(4, {}, {}, { teams: true })
  const ids = shown(allOpts(x), c).map((o) => o.id)
  assert.ok(!ids.includes('handicap') && ids.includes('start') && ids.includes('finish'))
  assert.deepEqual(playerRows(x, c), ['checkout'])
  assert.deepEqual(x.build('x01', four, c), { mode: 'x01', cfg: { players: four, start: 501, catch_up: false } })
  const cr = allOpts(setupFor('cricket')).find((o) => o.id === 'variant')! as any
  assert.deepEqual(shownChoices(cr, c).map((ch) => ch.v), ['score', 'noscore'])
})

test('the one Finish: uniform double or straight, solo on the player card', () => {
  const plain = (n: number, finish: string): Ctx => ({ n, values: vals('x01', { ranked: false, finish }), signedIn: true })
  assert.deepEqual(x.build('x01', ['a', 'b', 'c'], plain(3, 'straight')),
    { mode: 'x01', cfg: { players: ['a', 'b', 'c'], start: 501, double_out: [false, false, false], catch_up: false } })
  assert.deepEqual(x.build('x01', ['a', 'b'], plain(2, 'double')),
    { mode: 'x01', cfg: { players: ['a', 'b'], start: 501, catch_up: false } })
  // solo: the finish is a player-card answer, and a bare false on the wire
  assert.deepEqual(playerRows(x, plain(1, 'double')), ['finish', 'checkout'])
  assert.deepEqual(x.build('x01', ['a'], { ...plain(1, 'double'), seats: { finish: ['straight'] } }),
    { mode: 'x01', cfg: { players: ['a'], start: 501, double_out: false } })
  assert.equal(x.title!({ ...plain(1, 'double'), seats: { finish: ['straight'] } }), '501 · straight-out')
})

test('a recent handicap game reopens with every seat as it was played', () => {
  const played = [
    { players: ['a', 'b', 'c'], start: [501, 301, 701], double_out: [true, false, true], catch_up: true },
    { players: ['a', 'b'], start: [301, 301], catch_up: false },
    { players: ['a', 'b'], start: 501, double_out: [true, false], catch_up: false },   // a mixed finish from before Handicap
  ]
  for (const cfg of played) {
    const o = openAs('x01', cfg)
    const s = setupFor(o.mode)
    const c: Ctx = { n: cfg.players.length, values: initialValues(s, () => null, presetValues(s, o.preset)),
      signedIn: true, seats: presetSeats(s, o.preset) }
    const again = s.build(o.mode, cfg.players, c) as any
    const want: any = { ...cfg, start: Array.isArray(cfg.start) ? cfg.start : cfg.players.map(() => cfg.start) }
    assert.deepEqual(again, { mode: 'x01', cfg: want }, JSON.stringify(cfg))
  }
  // one out for everyone reopens as the shared Finish, not as a handicap
  const solo = openAs('x01', { players: ['a'], start: 301, double_out: false })
  assert.deepEqual(presetValues(x, solo.preset), { start: 301, finish: 'straight', ranked: false })
  assert.deepEqual(presetSeats(x, solo.preset), { finish: ['straight'] })
})

test('per-player options are well-formed, and a unique one never repeats', () => {
  for (const [mode, s] of Object.entries(SETUPS)) {
    for (const o of s.seat) {
      assert.ok(o.label && o.choices.length >= 2, `${mode}.${o.id}`)
      const c: Ctx = { n: s.players.max, values: initialValues(s, () => null) }
      assert.ok(o.choices.some((ch) => String(ch.v) === String(o.def(c))), `${mode}.${o.id}: default is not a choice`)
    }
  }
  const k = setupFor('killer')
  const c: Ctx = { n: 4, values: vals('killer', { assign: 'pick' }), seats: { number: [3, 3, 3, 3] } }
  const nums = seatAnswers(k, c).number
  assert.equal(new Set(nums).size, 4)
  assert.ok(!seatChoices(k.seat[0], nums, 1).some((ch) => ch.v === nums[0]), 'a taken number is not offered')
  assert.deepEqual(seatOpts(k, { ...c, values: vals('killer') }), [], 'Random asks no numbers')
})

// ── Pressure: a one-player switch on three drills ────────────
test('Pressure is offered to one player on Checkout 121, Around the Clock and Bob\'s 27, with its stake', () => {
  for (const [mode, stake] of [['checkout', /back to the start/], ['around_the_clock', /steps back one number/],
    ['bobs_27', /forfeit at your weakest double/]] as const) {
    const s = setupFor(mode)
    const p = allOpts(s).find((o) => o.id === 'pressure')!
    assert.ok(p && p.kind === 'toggle' && p.def === false, mode)
    assert.deepEqual(shown(s.game, { n: 1, values: vals(mode) }).map((o) => o.id).includes('pressure'), true, mode)
    assert.deepEqual(shown(s.game, { n: 2, values: vals(mode) }).map((o) => o.id).includes('pressure'), false, mode)
    assert.match(p.note!({ n: 1, values: vals(mode) }), stake)
  }
  assert.ok(!allOpts(setupFor('x01')).some((o) => o.id === 'pressure'))
})

test('Pressure on sends pressure: true; off, or with two players, the config is the plain one', () => {
  assert.deepEqual(build('checkout', ['ann']), { mode: 'checkout', cfg: { players: ['ann'] } })
  assert.deepEqual(build('checkout', ['ann'], { pressure: true }),
    { mode: 'checkout', cfg: { players: ['ann'], pressure: true } })
  assert.deepEqual(build('bobs_27', ['ann'], { pressure: true }),
    { mode: 'bobs_27', cfg: { players: ['ann'], pressure: true } })
  assert.deepEqual(build('around_the_clock', ['ann'], { pressure: true, variant: 'doubles' }),
    { mode: 'around_the_clock', cfg: { players: ['ann'], variant: 'doubles', pressure: true } })
  assert.deepEqual(build('around_the_clock', ['ann', 'bob'], { pressure: true }),
    { mode: 'around_the_clock', cfg: { players: ['ann', 'bob'], variant: 'any' } })
  // a recent Pressure game opens with the switch on
  assert.deepEqual(presetValues(setupFor('checkout'), { pressure: true, players: ['ann'] }), { pressure: true })
})
