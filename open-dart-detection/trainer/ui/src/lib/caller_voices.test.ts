import { test } from 'node:test'
import assert from 'node:assert/strict'
import { aiLineFor } from './caller_voices.ts'

const LIST = [
  { key: 'ljspeech', label: 'LJSpeech', ai_label: null },
  { key: 'vd-british-mc-1', label: 'British MC 1 (AI)', ai_label: 'AI voice (synthetic, invented with Qwen3-TTS, Apache-2.0)' },
]

test('the chosen synthetic voice shows its pack\'s AI line; a recorded voice shows none', () => {
  assert.equal(aiLineFor(LIST, 'vd-british-mc-1'), 'AI voice (synthetic, invented with Qwen3-TTS, Apache-2.0)')
  assert.equal(aiLineFor(LIST, 'ljspeech'), '')
  assert.equal(aiLineFor(LIST, 'gone'), '')
  assert.equal(aiLineFor([], null), '')
})
