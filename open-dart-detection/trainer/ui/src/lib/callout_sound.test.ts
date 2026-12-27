import { test } from 'node:test'
import assert from 'node:assert/strict'
import { base64, calloutWav, RATE } from './callout_sound.ts'

const quiet = (s: number) => new Float32Array(Math.round(s * RATE))
function tone(s: number, level: number): Float32Array {
  const out = new Float32Array(Math.round(s * RATE))
  for (let i = 0; i < out.length; i++) out[i] = level * Math.sin(2 * Math.PI * 220 * i / RATE)
  return out
}
function join(...parts: Float32Array[]): Float32Array {
  const out = new Float32Array(parts.reduce((n, p) => n + p.length, 0))
  let at = 0
  for (const p of parts) { out.set(p, at); at += p.length }
  return out
}
function samples(wav: Uint8Array): Float32Array {
  const v = new DataView(wav.buffer)
  const out = new Float32Array((wav.length - 44) / 2)
  for (let i = 0; i < out.length; i++) out[i] = v.getInt16(44 + 2 * i, true) / 32768
  return out
}
const peak = (x: Float32Array) => x.reduce((m, v) => Math.max(m, Math.abs(v)), 0)
const rms = (x: Float32Array) => Math.sqrt(x.reduce((m, v) => m + v * v, 0) / x.length)
const db = (v: number) => 20 * Math.log10(v)

test('the file is a 16-bit mono WAV at the rate the board takes', () => {
  const wav = calloutWav(tone(1, 0.2))!
  const v = new DataView(wav.buffer)
  const text = (at: number) => String.fromCharCode(...wav.slice(at, at + 4))
  assert.deepEqual([text(0), text(8), text(12), text(36)], ['RIFF', 'WAVE', 'fmt ', 'data'])
  assert.equal(v.getUint32(4, true), wav.length - 8)
  assert.deepEqual([v.getUint16(20, true), v.getUint16(22, true), v.getUint32(24, true)], [1, 1, RATE])
  assert.deepEqual([v.getUint32(28, true), v.getUint16(32, true), v.getUint16(34, true)], [RATE * 2, 2, 16])
  assert.equal(v.getUint32(40, true), wav.length - 44)
})

test('the silence before and after the words is cut, with a little air kept', () => {
  const s = samples(calloutWav(join(quiet(1), tone(0.8, 0.2), quiet(1.2)))!).length / RATE
  assert.ok(s >= 0.8 && s <= 1.1, String(s))
})

test('a room that is not quiet is cut as well: the callout must not come a second late', () => {
  const s = samples(calloutWav(join(tone(1, 0.03), tone(1, 0.2), tone(0.8, 0.045)))!).length / RATE
  assert.ok(s >= 1 && s <= 1.65, String(s))
})

test('a soft sound that belongs to the word stays: the S of a name', () => {
  const soft = 0.02
  const s = samples(calloutWav(join(quiet(1), tone(0.15, soft), tone(0.5, 0.2), tone(0.2, soft), quiet(1)))!).length / RATE
  assert.ok(s >= 0.85, String(s))
})

test('a pause between two words stays', () => {
  const s = samples(calloutWav(join(quiet(0.5), tone(0.4, 0.2), quiet(0.6), tone(0.4, 0.2), quiet(0.5)))!).length / RATE
  assert.ok(s >= 1.4 && s <= 1.7, String(s))
})

test('a quiet and a loud player come out equally loud, at the caller\'s level', () => {
  const low = heard(samples(calloutWav(tone(1, 0.02))!))
  const high = heard(samples(calloutWav(tone(1, 0.9))!))
  assert.ok(Math.abs(low - high) < 0.5, low + ' ' + high)
  assert.ok(Math.abs(high - -19) < 1, String(high))
})

/** The loudest 0.4 s, silence included when the sound is shorter: what a short sound is heard by.*/
function heard(x: Float32Array): number {
  let best = 0
  for (let at = 0; at < x.length; at += RATE / 50) {
    best = Math.max(best, x.subarray(at, at + 0.4 * RATE).reduce((m, v) => m + v * v, 0) / (0.4 * RATE))
  }
  return db(Math.sqrt(best))
}

test('a short shout and a long word come out equally loud', () => {
  const all = [0.14, 0.4, 1.5].map(s => heard(samples(calloutWav(join(quiet(0.5), tone(s, 0.1), quiet(0.5)))!)))
  assert.ok(Math.max(...all) - Math.min(...all) < 1.5, all.map(v => v.toFixed(1)).join(' '))
  assert.ok(Math.abs(all[1]! - -19) < 1, String(all[1]))
})

test('a noisy room does not make a callout louder than one from a quiet room', () => {
  const word = tone(0.4, 0.2)
  const middle = (wav: Uint8Array) => { const x = samples(wav), at = x.findIndex(v => Math.abs(v) > 0.08); return db(rms(x.subarray(at, at + RATE / 5))) }
  const still = middle(calloutWav(join(quiet(1.2), word, quiet(1.2)))!)
  const party = middle(calloutWav(join(tone(1.2, 0.04), word, tone(1.2, 0.04)))!)
  assert.ok(Math.abs(still - party) < 1.5, still + ' ' + party)
})

test('one bang does not clip and does not stay above the rest', () => {
  const bang = tone(0.01, 1)
  const out = samples(calloutWav(join(tone(0.5, 0.01), bang, tone(0.5, 0.01)))!)
  assert.ok(peak(out) <= 0.9, String(peak(out)))
})

test('silence and the hiss of an empty room are no callout', () => {
  assert.equal(calloutWav(quiet(3)), null)
  assert.equal(calloutWav(new Float32Array(0)), null)
  const hiss = Float32Array.from({ length: 3 * RATE }, (_, i) => 0.0008 * Math.sin(i * 1.7))
  assert.equal(calloutWav(hiss), null)
})

test('it is never longer than the board takes, and starts and ends without a click', () => {
  const out = samples(calloutWav(tone(4, 0.3))!)
  assert.ok(out.length / RATE <= 3.1)
  assert.ok(Math.abs(out[0]!) < 0.001 && Math.abs(out[out.length - 1]!) < 0.001)
})

test('base64 of a whole clip, also with an odd length', () => {
  const bytes = Uint8Array.from({ length: 70001 }, (_, i) => i * 7 & 255)
  assert.equal(base64(bytes), Buffer.from(bytes).toString('base64'))
})
