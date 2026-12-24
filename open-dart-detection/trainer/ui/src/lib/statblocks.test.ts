import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  renderBlock, offsetSentence, trebleWords, type BoardBlock, type BoardOverlay, type HistogramBlock, type TableBlock,
} from './statblocks.ts'

/** statblocks reads board colours through themeColor (getComputedStyle); node --test has no DOM. */
const g = globalThis as any
g.document = { documentElement: { dataset: {} } }
g.getComputedStyle = () => ({ getPropertyValue: () => '#000' })

const t14: BoardOverlay = {
  centroid: { x: -95, y: 20 }, target: { x: -98, y: 31.8 }, target_label: 'T14',
  offset: { dx: 3.0, dy: -11.8 }, distance_mm: 12.2, radius_mm: 28.4,
}

test('the offset sentence names the treble the darts were read at', () => {
  const s = offsetSentence(t14)
  assert.match(s, /12\.2 mm<\/b> low &amp; right of the treble 14 centre/)
  assert.doesNotMatch(s, /treble 20/)
})

test('an old server without a label keeps the old words', () => {
  const { target_label: _drop, ...old } = t14
  assert.match(offsetSentence(old as BoardOverlay), /of the treble centre/)
  assert.equal(trebleWords(undefined), 'treble')
  assert.equal(trebleWords('T20'), 'treble 20')
})

test('the aim line starts at the home treble and its number is named on the rim', () => {
  const b: BoardBlock = { kind: 'board', points: [{ x: -95, y: 20, ring: 'single' }], overlay: t14,
    aim: { status: 'clear', inferred: true, of: 60, share: 0.53, label: 'T14', number: 14 } }
  const html = renderBlock(b)
  assert.match(html, /<line x1="-98" y1="-31.8" x2="-95" y2="-20"/)
  assert.match(html, />14<\/text>/)
  assert.match(html, /treble 14 centre/)
})

test('an unclear aim draws no line and says what it needs where the sentence would be', () => {
  const needs = 'Aim not clear yet: no treble\'s area holds 45% of your scoring darts (closest: treble 16, 36% of 87).'
  const b: BoardBlock = { kind: 'board', points: [{ x: -40, y: -30, ring: 'single' }], overlay: null,
    aim: { status: 'unclear', inferred: true, of: 87, share: 0.36, reason: 'spread', needs } }
  const html = renderBlock(b)
  assert.doesNotMatch(html, /<line x1="[^0]/)          // only the 20 spokes, no aim line
  assert.doesNotMatch(html, /Group sits/)
  assert.match(html, /Aim not clear yet: no treble&#39;s area holds 45%/)
})

test('two home trebles: a line and a sentence for each, against its own centre', () => {
  const t20: BoardOverlay = { centroid: { x: -2, y: 98 }, target: { x: 0, y: 103 }, target_label: 'T20',
    offset: { dx: -2, dy: -5 }, distance_mm: 5.4, radius_mm: 14 }
  const t19: BoardOverlay = { centroid: { x: -30, y: -95 }, target: { x: -31.8, y: -98 }, target_label: 'T19',
    offset: { dx: 1.8, dy: 3 }, distance_mm: 3.5, radius_mm: 15 }
  const b: BoardBlock = { kind: 'board', points: [], overlay: t20, overlays: [t20, t19],
    aim: { status: 'clear', inferred: true, of: 60, homes: [] } }
  const html = renderBlock(b)
  assert.match(html, /<line x1="0" y1="-103" x2="-2" y2="-98"/)
  assert.match(html, /<line x1="-31.8" y1="98" x2="-30" y2="95"/)
  assert.match(html, /Treble 20: group sits <b class="text-ok-text">5\.4 mm<\/b> low &amp; left of the centre/)
  assert.match(html, /Treble 19: group sits <b class="text-ok-text">3\.5 mm<\/b> high &amp; right of the centre/)
  assert.match(html, />19<\/text>/)
})

const targets: TableBlock = {
  kind: 'table', wide: true, widest: 6,
  cols: ['Target', 'Darts', 'Hit %', 'vs before', 'Miss', 'vs before', 'Misses go'],
  rows: [
    ['D16', '60', { v: '40%', sub: '24/60' }, { v: '▲ 30', sub: '60 v 60', tone: 'up' },
      { v: '3.5 mm', sub: '31 measured' }, { v: '▼ 2.4 mm', sub: 'further · 31 v 40', tone: 'down' },
      { v: 'in 25% · out 58% · wrong 17%', sub: 'of 31 · wrong mostly 8' }],
    ['D4', '4', { v: null, sub: '0/4' }, { v: null, sub: '4 v 0' }, { v: null, sub: '4 measured' },
      { v: null, sub: '4 v 0' }, { v: null, sub: null }],
  ],
}

test('a targets row shows every figure with the count it rests on under it', () => {
  const html = renderBlock(targets)
  assert.match(html, /data-row="D16"/)
  assert.match(html, />40%<\/span><span class="block text-xs text-ink-faint">24\/60<\/span>/)
  assert.match(html, />3\.5 mm<\/span><span class="block text-xs text-ink-faint">31 measured<\/span>/)
  assert.match(html, /of 31 · wrong mostly 8/)
  assert.match(html, /text-ok-text font-bold">▲ 30<\/span><span class="block text-xs text-ink-faint">60 v 60/)
})

test('the miss arrow gives the change in mm, the word for its direction and the misses of both sides', () => {
  const html = renderBlock(targets)
  assert.match(html, /text-danger-text font-bold">▼ 2\.4 mm<\/span><span class="block text-xs text-ink-faint">further · 31 v 40/)
  // the column that says where the misses go is the one with twice the room
  assert.match(html, /flex-\[2\] min-w-0 text-right">Misses go</)
})

test('the board can share the room between the columns by what each has to hold', () => {
  const html = renderBlock({ ...targets, grow: [0, 0, 6, 7, 8, 11, 20] })
  assert.match(html, /min-w-0 text-right" style="flex:11 1 0%;min-width:max-content"><span class="block text-danger-text font-bold">▼ 2\.4 mm/)
  assert.match(html, /min-w-0 text-right" style="flex:20 1 0%">Misses go</)
  // the wrapping column gives way; the short number columns never go below their own text (0.11.51)
  assert.doesNotMatch(html, /flex:20 1 0%;min-width/)
  assert.doesNotMatch(html, /font-bold" style="flex/)              // the name and the darts keep their width
  assert.doesNotMatch(renderBlock(targets), /style="flex/)
})

test('a cell without enough darts is a dash with its count, never a zero', () => {
  const row = renderBlock(targets).split('data-row="D4"')[1]
  assert.match(row, />—<\/span><span class="block text-xs text-ink-faint">0\/4<\/span>/)
  assert.match(row, />—<\/span><span class="block text-xs text-ink-faint">4 v 0<\/span>/)
  assert.doesNotMatch(row, />0%?</)
  assert.doesNotMatch(row, /text-ok-text|text-danger-text/)
})

test('a plain table still renders its cells as before', () => {
  const html = renderBlock({ kind: 'table', cols: ['Number', 'Darts per hit'], rows: [['D1', 2], ['D2', null]] })
  assert.match(html, />2\.0<\/span>/)
  assert.match(html, />—<\/span>/)
  assert.doesNotMatch(html, /data-table="wide"/)
})

test('the week chart draws the rate against its best week, the darts under each week, and a thin week hollow', () => {
  const b: HistogramBlock = { kind: 'histogram', caption: 'Hit rate per week', bins: [
    { label: '2 Nov', count: 40, hot: true, hollow: false, pct: 25, top: '25%' },
    { label: '9 Nov', count: 5, hot: false, hollow: true, pct: null, top: null },
    { label: '16 Nov', count: 12, hot: false, hollow: true, pct: 50, top: '50%' },
  ] }
  const html = renderBlock(b)
  const bars = html.split('flex-col').slice(1)
  assert.equal(bars.length, 3)
  assert.match(bars[0], />25%<.*bg-accent" style="height:50%"><\/div>.*>2 Nov<.*>40</)
  assert.doesNotMatch(bars[0], /data-hollow/)
  assert.doesNotMatch(bars[1], /style="height/)            // under 10 darts: no bar, the dash and the count
  assert.match(bars[1], />—<.*>9 Nov<.*>5</)
  assert.match(bars[2], /border border-ink-faint" style="height:100%" data-hollow="1"/)
})

test('the miss chart is its own chart: mm over each bar, the measured misses under each week', () => {
  const b: HistogramBlock = { kind: 'histogram', chart: 'miss', caption: 'Median miss per week in mm', bins: [
    { label: '2 Nov', count: 30, hot: true, hollow: false, pct: 6, top: '6.0' },
    { label: '9 Nov', count: 4, hot: false, hollow: true, pct: null, top: null },
    { label: '16 Nov', count: 12, hot: false, hollow: true, pct: 3, top: '3.0' },
  ] }
  const html = renderBlock(b)
  assert.match(html, /data-chart="miss"/)
  assert.doesNotMatch(html, /data-chart="rate"/)
  const bars = html.split('flex-col').slice(1)
  assert.match(bars[0], />6\.0<.*bg-accent" style="height:100%"><\/div>.*>2 Nov<.*>30</)
  assert.doesNotMatch(bars[1], /style="height/)
  assert.match(bars[1], />—<.*>9 Nov<.*>4</)
  assert.match(bars[2], /border border-ink-faint" style="height:50%" data-hollow="1"/)
})

test('a count histogram is drawn as before', () => {
  const html = renderBlock({ kind: 'histogram', caption: null, bins: [{ label: '60+', count: 3, hot: true }] })
  assert.doesNotMatch(html, /data-chart="rate"/)
  assert.match(html, /height:100%/)
})

test('a note with more keeps its line and puts the rest behind How it is counted', () => {
  const html = renderBlock({ kind: 'note', text: 'Hit %: by the rule.', more: 'The <long> method.' })
  assert.ok(html.startsWith('<p class="text-xs text-ink-faint">Hit %: by the rule.</p>'))
  assert.ok(html.includes('<details') && html.includes('How it is counted') && html.includes('The &lt;long&gt; method.'))
  assert.ok(!renderBlock({ kind: 'note', text: 'x' }).includes('<details'))
})
