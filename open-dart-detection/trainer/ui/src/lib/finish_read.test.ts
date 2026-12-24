import { test } from 'node:test'
import assert from 'node:assert/strict'
import { heroUnderHtml, matchFinishHtml } from './finish_read.ts'

test('the finish is a bold line under the average, and the faint dart count goes', () => {
  const html = heroUnderHtml({
    label: '3-dart avg', darts: 9, finish_read: ['9 darts · perfect'],
  })
  assert.ok(html.includes('text-sm font-bold'), html)
  assert.ok(html.includes('9 darts · perfect'), html)
  assert.ok(html.includes('3-dart avg'), html)
  assert.ok(!html.includes('3-dart avg · 9'), html)
  // a result with no sentence keeps the faint count (treble-until's headline is the count,
  // and that hero carries no finish_read)
  const plain = heroUnderHtml({ label: '3-dart avg', darts: 41 })
  assert.ok(plain.includes('3-dart avg · 41 darts'), plain)
  assert.ok(!plain.includes('font-bold'), plain)
})

test('a match says each leg under the head', () => {
  const html = matchFinishHtml([
    { legs_read: ['Leg 1 · 18 darts · very good for an amateur', 'Leg 2 · 9 darts'] },
    { legs_read: ['Leg 1 · 21 darts'] },
  ])
  assert.ok(html.includes('Leg 1 · 18 darts · very good for an amateur'), html)
  assert.ok(html.includes('Leg 2 · 9 darts'), html)
  assert.ok(html.includes('font-bold'), html)
  assert.equal(matchFinishHtml([{}, {}]), '')
  assert.equal(matchFinishHtml(null), '')
  // older lines still sit in one table: both players' Leg 1 share a row, Leg 2 is the next band
  assert.match(html, /class="mr-legs mb-2" data-seats="2" data-legs="2"/)
  const reads = cells(html, 'leg-read')
  const l1 = reads.filter(c => c.leg === '1')
  assert.equal(l1.length, 2, html)
  assert.equal(l1[0]!.row, l1[1]!.row, html)
  assert.equal(reads.find(c => c.leg === '2' && c.col === '1')!.text, 'Leg 2 · 9 darts')
  assert.equal(reads.find(c => c.leg === '2' && c.col === '3')!.text, '', html)
})

// The leg list sets a lost leg apart. The rows
// are the board's `leg_rows`; this is the field match's leg 5 (ann won in 27, bob lost with 74 left).
const ANN = [
  { leg: 1, result: 'won', darts: 29, avg: 51.8, hit: 1, at: 1, read: 'Leg 1 · won in 29 darts' },
  { leg: 3, result: 'lost', left: 20, avg: 46.5, hit: 0, at: 9, read: 'Leg 3 · lost · 20 left' },
]
const BOB = [
  { leg: 1, result: 'lost', left: 32, avg: 54.6, hit: 0, at: 5, read: 'Leg 1 · lost · 32 left' },
  { leg: 5, result: 'lost', left: 74, avg: 53.4, hit: 0, at: 0, read: 'Leg 5 · lost · 74 left' },
]

type Cell = {
  cls: string; col: string; row: string; attrs: string; text: string
  result: string | null; leg: string | null; band: string | null
}

function cells(html: string, kind: 'leg-read' | 'leg-meta' | 'mr-legs-n'): Cell[] {
  const re = /<div class="([^"]*)" style="grid-column:(\d+);grid-row:([^"]+)"([^>]*)>(.*?)<\/div>/g
  return [...html.matchAll(re)].filter(m => m[1]!.split(' ').includes(kind)).map(m => ({
    cls: m[1]!, col: m[2]!, row: m[3]!, attrs: m[4]!, text: m[5]!,
    result: /data-leg-result="(\w+)"/.exec(m[4]!)?.[1] ?? null,
    leg: /data-leg="(\d+)"/.exec(m[4]!)?.[1] ?? null,
    band: /data-band="(\d+)"/.exec(m[4]!)?.[1] ?? null,
  }))
}

test('a won leg says the darts its finish took; a lost leg is quiet and has no dart count', () => {
  const html = matchFinishHtml([
    { leg_rows: ANN, legs_read: ['Leg 1 · 29 darts', 'Leg 3 · 31 darts'] },
    { leg_rows: BOB, legs_read: ['Leg 1 · 23 darts', 'Leg 5 · 24 darts'] },
  ])
  const reads = cells(html, 'leg-read')
  const metas = cells(html, 'leg-meta')
  const labels = cells(html, 'mr-legs-n')
  assert.equal(reads.filter(c => c.result).length, 4, html)
  const won = reads.find(c => c.result === 'won')!
  const lost = reads.find(c => c.result === 'lost' && c.leg === '3')!
  assert.match(won.cls, /font-bold/)
  assert.match(won.cls, /text-ink/)
  assert.equal(won.text, 'Leg 1 · won in 29 darts')
  assert.match(lost.cls, /text-ink-muted/)
  assert.doesNotMatch(lost.cls, /font-bold/)
  assert.equal(lost.text, 'Leg 3 · lost · 20 left')
  assert.doesNotMatch(lost.text, /darts/)
  // the loser's thrown darts never appear as a finish: 23 and 24 are nowhere
  assert.doesNotMatch(html, /\b2[34] darts\b/)
  // quieter tail sits on the next row of the same column, not inside the result cell
  assert.equal(metas.find(c => c.leg === '1' && c.col === won.col)!.text, 'Ø\u00a051.8 · checkout\u00a01\u00a0of\u00a01')
  assert.equal(metas.find(c => c.leg === '3' && c.col === lost.col)!.text, 'Ø\u00a046.5 · checkout\u00a00\u00a0of\u00a09')
  // no dart at a double: no "checkout 0 of 0"
  assert.equal(metas.find(c => c.leg === '5' && c.col === '3')!.text, 'Ø\u00a053.4')
  assert.doesNotMatch(html, /checkout 0 of 0/)
  // one table: every leg is two shared rows, both players on the same lines
  assert.match(html, /data-label="center"/)
  assert.equal(labels.map(c => c.text).join(','), 'Leg 1,Leg 3,Leg 5')
  for (const leg of ['1', '3', '5']) {
    const pair = reads.filter(c => c.leg === leg)
    assert.equal(pair.length, 2, html)
    assert.equal(pair[0]!.row, pair[1]!.row, html)
    assert.equal(metas.filter(c => c.leg === leg)[0]!.row, String(Number(pair[0]!.row) + 1), html)
    assert.equal(labels.find(c => c.leg === leg)!.row, pair[0]!.row + ' / span 2')
  }
  // won beside lost on Leg 1: left player column 1, right player column 3, label in the middle
  const leg1 = reads.filter(c => c.leg === '1')
  assert.equal(leg1.find(c => c.col === '1')!.result, 'won')
  assert.equal(leg1.find(c => c.col === '3')!.result, 'lost')
  assert.equal(labels.find(c => c.leg === '1')!.col, '2')
  assert.match(leg1.find(c => c.col === '1')!.cls, /\bleg-a\b/)
  assert.match(leg1.find(c => c.col === '3')!.cls, /\bleg-b\b/)
  // a player who did not throw that leg has an empty cell, so later legs stay aligned
  const ann3 = reads.find(c => c.leg === '3' && c.col === '1')!
  const bob3 = reads.find(c => c.leg === '3' && c.col === '3')!
  assert.equal(ann3.result, 'lost')
  assert.equal(bob3.text, '')
  assert.equal(bob3.result, null)
  const ann5 = reads.find(c => c.leg === '5' && c.col === '1')!
  const bob5 = reads.find(c => c.leg === '5' && c.col === '3')!
  assert.equal(ann5.text, '')
  assert.equal(ann5.result, null)
  assert.equal(bob5.result, 'lost')
  assert.equal(bob5.text, 'Leg 5 · lost · 74 left')
})

test('an older board without leg rows still shows its lines', () => {
  const html = matchFinishHtml([{ legs_read: ['Leg 1 · 29 darts'] }, { leg_rows: BOB }])
  assert.match(html, /Leg 1 · 29 darts/)
  assert.match(html, /data-leg-result="lost"/)
  const reads = cells(html, 'leg-read')
  const l1 = reads.filter(c => c.leg === '1')
  assert.equal(l1[0]!.row, l1[1]!.row, html)
  assert.equal(l1.find(c => c.col === '1')!.result, null)
  assert.equal(l1.find(c => c.col === '3')!.result, 'lost')
})

test('the hero lists the same rows under the average', () => {
  const html = heroUnderHtml({ label: '3-dart avg', darts: 47, finish_read: ['Leg 1 · 24 darts'], leg_rows: BOB })
  assert.match(html, /data-leg-result="lost"><span class="leg-read">Leg 1 · lost · 32 left<\/span>/)
  assert.match(html, /<span class="leg-meta font-normal text-ink-muted">Ø\u00a054\.6 · checkout\u00a00\u00a0of\u00a05<\/span>/)
  assert.match(html, /data-leg-result="lost"><span class="leg-read">Leg 5 · lost · 74 left<\/span>/)
  assert.match(html, /<span class="leg-meta font-normal text-ink-muted">Ø\u00a053\.4<\/span>/)
  assert.doesNotMatch(html, /24 darts/)
  assert.doesNotMatch(html, /checkout 0 of 0/)
  assert.ok(html.includes('3-dart avg'), html)
  assert.ok(!html.includes('3-dart avg · 47'), html)
})

test('with the match table shown, THIS GAME shows the average only', () => {
  const html = heroUnderHtml(
    { label: '3-dart avg', darts: 47, finish_read: ['Leg 1 · 24 darts'], leg_rows: BOB },
    { matchTable: true },
  )
  assert.ok(html.includes('3-dart avg'), html)
  assert.doesNotMatch(html, /Leg /)
  assert.doesNotMatch(html, /leg-row/)
  assert.doesNotMatch(html, /won in/)
  assert.doesNotMatch(html, /lost ·/)
  assert.doesNotMatch(html, /Ø/)
  assert.doesNotMatch(html, /checkout/)
  assert.ok(!html.includes('3-dart avg · 47'), html)
})

test('without a match table, THIS GAME keeps its per-leg lines', () => {
  const html = heroUnderHtml(
    { label: '3-dart avg', darts: 47, finish_read: ['Leg 1 · 24 darts'], leg_rows: BOB },
    { matchTable: false },
  )
  assert.match(html, /data-leg-result="lost"><span class="leg-read">Leg 1 · lost · 32 left<\/span>/)
  assert.match(html, /data-leg-result="lost"><span class="leg-read">Leg 5 · lost · 74 left<\/span>/)
  assert.ok(html.includes('3-dart avg'), html)
})

test('three players keep the leg name first and share each leg row', () => {
  const html = matchFinishHtml([
    { leg_rows: ANN },
    { leg_rows: BOB },
    { leg_rows: [{ leg: 1, result: 'lost', left: 10, avg: 40, hit: 0, at: 2, read: 'Leg 1 · lost · 10 left' }] },
  ], { columns: 'grid-template-columns:minmax(6.5rem,auto) repeat(3,minmax(0,1fr))', label: 'first' })
  assert.match(html, /data-seats="3" data-legs="3" data-label="first"/)
  assert.match(html, /grid-template-columns:minmax\(6\.5rem,auto\) repeat\(3,minmax\(0,1fr\)\)/)
  const labels = cells(html, 'mr-legs-n')
  const reads = cells(html, 'leg-read')
  assert.equal(labels[0]!.col, '1')
  const l1 = reads.filter(c => c.leg === '1')
  assert.equal(l1.length, 3, html)
  assert.equal(new Set(l1.map(c => c.row)).size, 1, html)
  assert.deepEqual(l1.map(c => c.col), ['2', '3', '4'])
  assert.ok(l1.every(c => /\bleg-p\b/.test(c.cls)), html)
  assert.equal(reads.find(c => c.leg === '5' && c.col === '2')!.text, '')
  assert.equal(reads.find(c => c.leg === '5' && c.col === '3')!.result, 'lost')
  assert.equal(reads.find(c => c.leg === '5' && c.col === '4')!.text, '')
})
