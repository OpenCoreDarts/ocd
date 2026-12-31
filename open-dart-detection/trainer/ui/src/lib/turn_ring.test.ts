import { test } from 'node:test'
import assert from 'node:assert/strict'
import { cardPaint, turnRing } from './turn_ring.ts'

const rgb = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16))
const lum = (hex: string) => rgb(hex).map((v) => v / 255)
  .map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
  .reduce((t, v, i) => t + v * [0.2126, 0.7152, 0.0722][i]!, 0)
const contrast = (a: string, b: string) => {
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x) as [number, number]
  return (hi + 0.05) / (lo + 0.05)
}
const hue = (hex: string) => {
  const [r, g, b] = rgb(hex) as [number, number, number]
  return (Math.atan2(Math.sqrt(3) * (g - b), 2 * r - g - b) * 180 / Math.PI + 360) % 360
}
const HUES = ['#ff5200', '#80ff00', '#00ffff', '#ff0000', '#8000ff', '#0064ff', '#ff00c8', '#ffd000', '#00d4aa', '#000080', '#8b4513', '#ffc0cb']

test('the ring is the opposite of the player\'s colour', () => {
  assert.equal(turnRing('#ff0000'), '#00ffff')
  assert.equal(turnRing('#00FFFF'), '#ff0000')
  for (const c of HUES) {
    const apart = Math.abs(hue(c) - hue(turnRing(c)))
    assert.ok(Math.abs(apart - 180) < 8, `${c} ${turnRing(c)} ${apart}`)
  }
})

test('the ring shows on the dark panel, whatever the colour', () => {
  for (const c of HUES) assert.ok(contrast(turnRing(c), '#151b23') >= 3, `${c} ${turnRing(c)}`)
})

test('white and grey have no opposite, and what is no colour gets none', () => {
  for (const c of ['#ffffff', '#808080', '#000000', '#f4f4f0', '', 'red', '#12345', null, undefined]) {
    assert.equal(turnRing(c), '', String(c))
  }
})

test('a card is painted with its colour, its ink and its ring', () => {
  assert.equal(cardPaint('#ff0000', '#111111'), 'background:#ff0000;color:#111111;--turn-c:#00ffff')
  assert.equal(cardPaint('#ffffff', '#111111'), 'background:#ffffff;color:#111111')
})
