// The static board shapes are fill-only. Element opacity on them left a line
// across the Vector board on some tablets. fill-opacity is
// the same pixels. This cannot see the tablet; it only pins the attributes.
// draw.ts is not importable here: its imports have no extension, and this runner
// does not rewrite them. The function body is the contract.
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import assert from 'node:assert/strict'

const src = readFileSync(new URL('./draw.ts', import.meta.url), 'utf8')
const start = src.indexOf('export function drawSegments()')
const end = src.indexOf('export function draw()')
const body = src.slice(start, end)

test('static board shapes use fill-opacity, not element opacity', () => {
  assert.ok(start >= 0 && end > start, 'drawSegments() is present')
  assert.equal(body.includes("setAttribute('opacity'"), false)
  assert.equal(body.includes('setAttribute("opacity"'), false)
  assert.equal(count(body, "fill-opacity','0.14'"), 1, 'the light beds')
  assert.equal(count(body, "fill-opacity','0.25'"), 1, 'the double and triple rings')
  assert.equal(count(body, "fill-opacity','0.3'"), 1, 'the 25-ring')
  assert.equal(count(body, "fill-opacity','0.4'"), 2, 'the inner bull and the in-bed labels')
  assert.ok(body.includes("themeColor('board-bed-light')"))
  assert.ok(body.includes("themeColor('board-bed-green')"))
  assert.ok(body.includes("themeColor('board-bed-red')"))
  assert.ok(body.includes("themeColor('board-label')"))
})

function count(s: string, needle: string): number {
  let n = 0
  let i = 0
  while ((i = s.indexOf(needle, i)) >= 0) { n++; i += needle.length }
  return n
}
