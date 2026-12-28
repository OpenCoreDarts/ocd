import { test } from 'node:test'
import assert from 'node:assert/strict'
import { GROUPS, homeModel, type RecentResponse } from './home_model.ts'

const ALL = ['count_up', 'hs3', 'treble20', 'treble20_until', 'shanghai', 'jdc', 'bobs_27', 'checkout',
  'finishing50', 'checkout_routes', 'around_the_clock', 'around_the_world', 'x01', 'match501', 'cricket',
  'cricket_noscore', 'bermuda', 'group_builder']
const NOW = Date.parse('2026-11-17T18:00:00Z')
const day = (n: number) => (NOW - n * 86400_000) / 1000

const recent = (over: Partial<RecentResponse> = {}): RecentResponse => ({
  player: 'carla', x01_avg: 54.2, x01_n: 10,
  recent: [
    { mode: 'x01', key: 'x01:301_do', label: '301 · double-out', ended_ts: day(0), with: [], last: { kind: 'value', value: 21 },
      best: 18, lower_better: true, config: { start: 301, players: ['carla'] } },
    { mode: 'bobs_27', key: 'bobs_27', label: "Bob's 27", ended_ts: day(1), with: [], last: { kind: 'value', value: 412 },
      best: 655, lower_better: false, config: {} },
    { mode: 'cricket', key: 'cricket', label: 'Cricket', ended_ts: day(3), with: [], last: { kind: 'value', value: 31 },
      best: 28, lower_better: true, config: {} },
  ],
  ...over,
})
const base = { games: ALL, player: 'carla', resumable: null, lastGame: null, calibrated: true, now: NOW }

test('first run shows the steps, no Play again', () => {
  const v = homeModel({ ...base, recent: recent({ recent: [], x01_avg: null, x01_n: 0 }) })
  assert.equal(v.quick.kind, 'first-run')
  assert.deepEqual(v.recents, [])
  assert.equal(v.who.line, null)
})

test('a resumable game wins over Play again', () => {
  const v = homeModel({ ...base, recent: recent(), resumable: { label: '501 · double-out · carla', left: 187 },
    lastGame: { mode: 'x01', players: ['carla'], cfg: { start: 301 } } })
  assert.equal(v.quick.kind, 'resume')
  if (v.quick.kind === 'resume') assert.equal(v.quick.left, 187)
})

test('Play again reads the past, the other recents take three lines', () => {
  const v = homeModel({ ...base, recent: recent(), lastGame: { mode: 'x01', players: ['carla'], cfg: { start: 301 } } })
  assert.equal(v.quick.kind, 'again')
  if (v.quick.kind === 'again') {
    assert.equal(v.quick.title, '301 · double-out')
    assert.match(v.quick.past, /^last time 21 /)
  }
  assert.equal(v.recents.length, 2, 'the first recent is the Play again tile')
  assert.deepEqual(v.recents[0], { mode: 'bobs_27', title: "Bob's 27", when: 'yesterday · solo', last: '412', extra: 'best 655', config: {} })
  assert.equal(v.recents[1].when, 'Saturday · solo')
  assert.equal(v.recents[1].last, '31')
  assert.equal(v.who.line, '501 average 54.2 · last 10 games')
})

test('a mode no group lists lands in More, aliases never show', () => {
  const v = homeModel({ ...base, games: [...ALL, 'brand_new_mode'], recent: null })
  const more = v.groups.find(g => g.name === 'More')
  assert.ok(more && more.modes.includes('brand_new_mode'))
  const shown = v.groups.flatMap(g => g.modes)
  assert.ok(!shown.includes('match501') && !shown.includes('cricket_noscore'))
  assert.equal(new Set(shown).size, shown.length, 'no mode twice')
})

test('groups of two or fewer are columns, and only modes the board offers appear', () => {
  const v = homeModel({ ...base, games: ['count_up', 'x01', 'cricket', 'bermuda'], recent: null })
  assert.deepEqual(v.groups.map(g => [g.name, g.modes.length, g.column]),
    [['Scoring drills', 1, true], ['501 & Cricket', 2, true], ['Specialty', 1, true]])
  assert.equal(GROUPS.length, 5)
})

test('calibrate says needed only when the board is not calibrated', () => {
  assert.equal(homeModel({ ...base, recent: null }).calibrate, 'ok')
  assert.equal(homeModel({ ...base, recent: null, calibrated: false }).calibrate, 'needed')
})

test("the tablet's last game is only used when it is this player's newest game", () => {
  const v = homeModel({ ...base, recent: recent(), lastGame: { mode: 'cricket', players: ['someone', 'else'], cfg: {} } })
  assert.equal(v.quick.kind, 'again')
  if (v.quick.kind === 'again') {
    assert.equal(v.quick.last.mode, 'x01', 'built from the player’s own newest game')
    assert.deepEqual(v.quick.last.players, ['carla'])
  }
})

test("another player's last game on this tablet is never replayed", () => {
  const v = homeModel({ ...base, recent: recent(), lastGame: { mode: 'x01', players: ['ned'], cfg: { start: 301 } } })
  if (v.quick.kind !== 'again') throw new Error('expected again')
  assert.deepEqual(v.quick.last?.players, ['carla'])
})

test('a stored game of another variant (501 vs the recent 301) is not replayed as that recent', () => {
  const v = homeModel({ ...base, recent: recent(), lastGame: { mode: 'x01', players: ['carla'], cfg: { start: 501 } } })
  if (v.quick.kind !== 'again') throw new Error('expected again')
  assert.equal(v.quick.last?.cfg?.start, 301)
})

test('a game with several players is never a quick card', () => {
  const several: Partial<RecentResponse['recent'][number]>[] = [
    { with: ['Ned'], config: {} },                                      // named as played with
    { with: [], config: { players: ['carla', 'ned'], ranked: true } },  // listed in the config only
    { with: [], config: { teams: [['carla', 'ned'], ['dee', 'eve']] } },
    { with: ['Ned'], config: { players: ['carla', 'ned'], origin: 'trainer' } },
  ]
  for (const over of several) {
    const r = recent({ recent: [{ ...recent().recent[0], ...over }] })
    const v = homeModel({ ...base, recent: r })
    assert.equal(v.quick.kind, 'first-run', JSON.stringify(over))
    assert.deepEqual(v.recents, [], JSON.stringify(over))
  }
})

test('a stored game of two players never stands behind a one-player card', () => {
  // same mode, same first player, same start and finish: only the second player tells them apart
  const v = homeModel({ ...base, recent: recent(), lastGame: { mode: 'x01', players: ['carla', 'ned'], cfg: { start: 301, players: ['carla', 'ned'] } } })
  if (v.quick.kind !== 'again') throw new Error('expected again')
  assert.deepEqual(v.quick.last, { mode: 'x01', players: ['carla'], cfg: { start: 301, players: ['carla'] } })
})

test('no player picked: nobody else’s games, no average', () => {
  const v = homeModel({ ...base, player: '', recent: recent(), lastGame: { mode: 'x01', players: ['carla'], cfg: { start: 301 } } })
  assert.equal(v.quick.kind, 'first-run')
  assert.deepEqual(v.recents, [])
  assert.equal(v.who.line, null)
})

test('a recent card keeps the settings its game was played with', () => {
  const r = recent({ recent: [
    { mode: 'x01', key: 'x01', label: '501 · double-out', ended_ts: day(0), with: [], last: { kind: 'value', value: 24 },
      best: 24, lower_better: true, config: {} },
    { mode: 'around_the_clock', key: 'around_the_clock:doubles', label: 'Around the Clock · doubles', ended_ts: day(4),
      with: [], last: { kind: 'value', value: 348 }, best: 267, lower_better: true, config: { variant: 'doubles', players: ['carla'] } },
    { mode: 'around_the_clock', key: 'around_the_clock:any', label: 'Around the Clock · any', ended_ts: day(4),
      with: [], last: { kind: 'value', value: 66 }, best: 44, lower_better: true, config: { variant: 'any', players: ['carla'] } },
  ] })
  const v = homeModel({ ...base, recent: r })
  assert.deepEqual(v.recents.map(x => x.config.variant), ['doubles', 'any'])
})

const PRACTICE = {
  last7: [{ label: 'Scoring', n: 0 }, { label: 'Doubles', n: 2 }, { label: 'Around', n: 1 }, { label: 'Match', n: 5 }],
  focus: { kind: 'untouched', line: 'No scoring drill in the last 7 days.', drill: { mode: 'count_up', label: 'Play Count-Up', config: {} } },
}

test('the practice tile takes the second recent\'s place; without one, two recents', () => {
  const v = homeModel({ ...base, recent: recent({ practice: PRACTICE }) })
  assert.equal(v.recents.length, 1)
  assert.deepEqual(v.practice, {
    counts: 'Scoring 0 · Doubles 2 · Around 1 · Match 5',
    line: 'No scoring drill in the last 7 days.',
    drill: { mode: 'count_up', label: 'Play Count-Up', config: {} },
    plan: null,
  })
  const none = homeModel({ ...base, recent: recent({ practice: null }) })
  assert.equal(none.practice, null)
  assert.equal(none.recents.length, 2)
})

test('the unnamed player gets no practice tile', () => {
  const v = homeModel({ ...base, player: '', recent: recent({ practice: PRACTICE }) })
  assert.equal(v.practice, null)
})

test('the board\'s three session blocks reach the tile; anything but three is no session', () => {
  const plan = [
    { key: 'warmup', title: 'Warm-up', mode: 'group_builder', label: 'Group Builder', config: {} },
    { key: 'focus', title: 'Focus', mode: 'count_up', label: 'Play Count-Up', config: {} },
    { key: 'match', title: 'Match', mode: 'x01', label: '501', config: { start: 501, double_out: true } },
  ]
  const v = homeModel({ ...base, recent: recent({ practice: { ...PRACTICE, session_plan: plan } }) })
  assert.deepEqual(v.practice!.plan, plan)
  const two = homeModel({ ...base, recent: recent({ practice: { ...PRACTICE, session_plan: plan.slice(1) } }) })
  assert.equal(two.practice!.plan, null)
})

test('a Play game never fills Trainer\'s quick cards, even from an older board; a one-player Trainer game stays', () => {
  const e = (mode: string, config: Record<string, unknown>, d: number, played: string[] = []) => ({ mode, key: mode, label: mode,
    ended_ts: day(d), with: played, last: { kind: 'value' as const, value: 1 }, best: null, lower_better: false, config })
  const v = homeModel({ ...base, recent: recent({ recent: [
    e('killer', {}, 0), e('x01', { origin: 'play', start: 501 }, 0), e('golf', {}, 1), e('scram', {}, 3),
    e('match501', { start: 501 }, 2, ['Ned']), e('cricket', { origin: 'trainer' }, 3, ['Ned']),
    e('x01', { origin: 'trainer', start: 501 }, 3), e('cricket', {}, 4),
  ] }) })
  assert.equal(v.quick.kind === 'again' && v.quick.mode, 'x01')
  assert.deepEqual(v.recents.map(r => r.mode), ['cricket'])
})
