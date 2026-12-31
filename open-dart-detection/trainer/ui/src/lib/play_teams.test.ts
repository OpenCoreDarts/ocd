/**
 * 2v2 Teams pairing + scorecard HTML.
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  teamsFromLineup,
  canPairUp,
  formatNames,
  throwOrderFromTeams,
  swapPartners,
  randomTeams,
  modesSupportTeams,
  withTeamsConfig,
  teamWinLabel,
  teamSideLabel,
  paintTeamsX01Html,
  paintTeamsCricketHtml,
  teamScorecardHtml,
  cricketVariantAllowedUnderTeams,
  coerceCricketVariantForTeams,
  filterCricketVariantChoices,
  type Teams,
} from './play_teams.ts'

const LINEUP = ['Ann', 'Bob', 'Cat', 'Dan']
const TEAMS: Teams = [['Ann', 'Cat'], ['Bob', 'Dan']]

test('teamsFromLineup: alternating seats → [[A1,A2],[B1,B2]]', () => {
  assert.deepEqual(teamsFromLineup(LINEUP), TEAMS)
  assert.equal(teamsFromLineup(['Ann', 'Bob', 'Cat']), null)
  assert.equal(teamsFromLineup(['Ann', 'Bob', 'Cat', 'Ann']), null)
})

test('throwOrderFromTeams is A1→B1→A2→B2', () => {
  assert.deepEqual(throwOrderFromTeams(TEAMS), ['Ann', 'Bob', 'Cat', 'Dan'])
})

test('swapPartners visits all three pairings with A1 fixed', () => {
  const t1 = swapPartners(TEAMS)
  assert.deepEqual(t1, [['Ann', 'Bob'], ['Dan', 'Cat']])
  const t2 = swapPartners(t1)
  assert.deepEqual(t2, [['Ann', 'Dan'], ['Cat', 'Bob']])
  const t3 = swapPartners(t2)
  assert.deepEqual(t3, TEAMS)
  // Membership of each side is what matters for "distinct pairing"
  const key = (t: Teams) => JSON.stringify([
    [...t[0]].sort(), [...t[1]].sort(),
  ].sort((a, b) => a[0].localeCompare(b[0])))
  assert.equal(new Set([key(TEAMS), key(t1), key(t2)]).size, 3)
})

const SIX = ['Ann', 'Bob', 'Cat', 'Dan', 'Eve', 'Kim']

test('six, eight and ten players make three to five pairs, in throw order', () => {
  const three = teamsFromLineup(SIX)!
  assert.deepEqual(three, [['Ann', 'Dan'], ['Bob', 'Eve'], ['Cat', 'Kim']])
  assert.deepEqual(throwOrderFromTeams(three), SIX)
  assert.deepEqual([2, 3, 4, 5, 6, 8, 10, 12].filter(canPairUp), [4, 6, 8, 10])
  assert.deepEqual(formatNames(4), { alone: '4 Players', teams: '2v2 Teams' })
  assert.deepEqual(formatNames(8), { alone: '8 Players', teams: '4 Pairs' })
  assert.deepEqual(withTeamsConfig({ start: 501 }, three).teams, three)
  assert.equal(modesSupportTeams('party501', 6), true)
  assert.equal(modesSupportTeams('x01', 6), false)
  assert.equal(teamSideLabel(4), 'Team E')
})

test('swapPartners gives everybody each other partner once before one comes back', () => {
  for (const names of [SIX, [...SIX, 'Alex', 'Sam']]) {
    let teams = teamsFromLineup(names)!
    const met = new Set<string>()
    for (let i = 0; i < names.length - 1; i++) {
      assert.deepEqual(teams.flat().sort(), [...names].sort())
      assert.equal(teams[0][0], 'Ann')
      for (const pair of teams) met.add([...pair].sort().join('+'))
      teams = swapPartners(teams)
    }
    assert.equal(met.size, names.length * (names.length - 1) / 2)
    assert.deepEqual(teams, teamsFromLineup(names))
  }
})

test('randomTeams shuffles then pairs; membership preserved', () => {
  // rng always 0 → reverse via Fisher–Yates
  const t = randomTeams(LINEUP, () => 0)
  assert.ok(t)
  const names = [...t[0], ...t[1]].sort()
  assert.deepEqual(names, [...LINEUP].sort())
  assert.equal(modesSupportTeams('x01'), true)
  assert.equal(modesSupportTeams('cricket'), true)
  assert.equal(modesSupportTeams('match501'), true)
  assert.equal(modesSupportTeams('tictactoe'), true)
  assert.equal(modesSupportTeams('scram'), true)
  assert.equal(modesSupportTeams('shanghai'), false)
  assert.equal(modesSupportTeams('killer'), false)
  assert.equal(modesSupportTeams('beat_score'), false)
})

test('withTeamsConfig sets teams + throw order and clears ranked', () => {
  const cfg = withTeamsConfig({ players: LINEUP, start: 501, ranked: true }, TEAMS)
  assert.deepEqual(cfg.teams, TEAMS)
  assert.deepEqual(cfg.players, ['Ann', 'Bob', 'Cat', 'Dan'])
  assert.equal(cfg.ranked, false)
  assert.equal(cfg.start, 501)
})

test('teamWinLabel names both partners', () => {
  assert.equal(teamWinLabel(TEAMS, 0), 'Ann + Cat')
  assert.equal(teamWinLabel(TEAMS, 1, 'Bob'), 'Bob + Dan')
  assert.equal(teamWinLabel(null, 0, 'Ann'), 'Ann')
  assert.equal(teamSideLabel(0), 'Team A')
  assert.equal(teamSideLabel(1), 'Team B')
})

test('a team card names both, the thrower in full ink', () => {
  const html = teamScorecardHtml({
    players: ['Ann', 'Cat'],
    score: 501,
    active: true,
    thrower: 'Ann',
    accent: 'rgb(1,2,3)',
    ink: 'rgb(0,0,0)',
    visitPts: 60,
  })
  assert.match(html, /<span>Ann<\/span> <span class="sc-partner">\+ Cat<\/span>/)
  assert.doesNotMatch(html, /Team A/)
  assert.match(html, /is-turn/)
  assert.match(html, /pcard-score[^>]*>501/)
  assert.match(html, /sc-visit">60</)            // no minus in front
})

test('paintTeamsX01Html: two pair cards, the ones waiting in one ink', () => {
  const html = paintTeamsX01Html({
    teams: TEAMS,
    remaining: [401, 501],
    displayTeam: 0,
    displayPlayer: 'Ann',
    isOver: false,
    accents: ['#a', '#b'],
    inks: ['#0', '#1'],
    legsToWin: 2,
  })
  assert.match(html, /pcards" data-n="2" data-pairs="1"/)
  assert.match(html, /<span>Bob<\/span> <span>\+ Dan<\/span>/)
  // the turn is the status cell's and the card's: no line under
  // the cards, and the format only before the first dart
  assert.doesNotMatch(html, /to throw/)
  assert.doesNotMatch(html, /first to 2/)
  assert.equal((html.match(/class="pcard /g) || []).length, 2)
  const fresh = paintTeamsX01Html({ teams: TEAMS, remaining: [501, 501], displayTeam: 0, displayPlayer: 'Ann',
    isOver: false, accents: ['#a', '#b'], inks: ['#0', '#1'], legsToWin: 2, fresh: true })
  assert.match(fresh, /first to 2/)
  assert.doesNotMatch(fresh, /to throw/)
})

test('paintTeamsX01Html over: winning team both names', () => {
  const html = paintTeamsX01Html({
    teams: TEAMS,
    remaining: [0, 120],
    legs: [2, 1],
    displayTeam: null,
    displayPlayer: null,
    isOver: true,
    winnerTeam: 0,
    accents: ['#a', '#b'],
    inks: ['#0', '#1'],
  })
  assert.match(html, /Ann \+ Cat wins 2–1/)
  const second = paintTeamsX01Html({ teams: TEAMS, remaining: [120, 0], legs: [1, 2], displayTeam: null,
    displayPlayer: null, isOver: true, winnerTeam: 1, accents: ['#a', '#b'], inks: ['#0', '#1'] })
  assert.match(second, /Bob \+ Dan wins 2–1/, 'the winners’ legs come first, whichever side they are')
})

test('2v2 Cricket opts hide Cut-throat and coerce stored cutthroat → score', () => {
  const choices = [
    { v: 'score', label: 'Score' },
    { v: 'noscore', label: 'No score' },
    { v: 'cutthroat', label: 'Cut-throat' },
  ]
  assert.equal(cricketVariantAllowedUnderTeams('cutthroat', true), false)
  assert.equal(cricketVariantAllowedUnderTeams('score', true), true)
  assert.equal(cricketVariantAllowedUnderTeams('noscore', true), true)
  assert.equal(cricketVariantAllowedUnderTeams('cutthroat', false), true)
  assert.deepEqual(
    filterCricketVariantChoices(choices, true).map(c => c.v),
    ['score', 'noscore'],
  )
  assert.equal(filterCricketVariantChoices(choices, false).length, 3)
  assert.equal(coerceCricketVariantForTeams('cutthroat', true), 'score')
  assert.equal(coerceCricketVariantForTeams('noscore', true), 'noscore')
  assert.equal(coerceCricketVariantForTeams('cutthroat', false), 'cutthroat')
})

test('paintTeamsCricketHtml: two rows, active thrower highlighted', () => {
  const html = paintTeamsCricketHtml({
    teams: TEAMS,
    targets: ['20', '19', 'Bull'],
    perTeam: [
      { marks: [3, 0, 0], closed: [true, false, false], points: 40, closed_count: 1 },
      { marks: [0, 0, 0], closed: [false, false, false], points: 0, closed_count: 0 },
    ],
    variant: 'score',
    displayTeam: 0,
    displayPlayer: 'Cat',
    isOver: false,
    accents: ['#a', '#b'],
    inks: ['#0', '#1'],
    hairlines: ['rgba(0,0,0,.3)', 'rgba(0,0,0,.3)'],
    markCell: (m, c) => (c ? '⊗' : String(m)),
  })
  assert.match(html, /<span class="sc-partner">Ann<\/span> <span>\+ Cat<\/span>/)
  assert.match(html, /<span>Bob<\/span> <span>\+ Dan<\/span>/)
  // whose turn is the row's bold name (and the status cell's), the marks are in the ? rules
  assert.doesNotMatch(html, /to throw|⊗ closed/)
  assert.equal((html.match(/<tr/g) || []).length, 3) // head + 2 body via tr in thead/tbody — thead has 1, body 2
})
