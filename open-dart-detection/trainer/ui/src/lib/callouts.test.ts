import { test } from 'node:test'
import assert from 'node:assert/strict'
import { calloutRows, recorderPlace, recorderUrl } from './callouts.ts'

const CHROME = 'Mozilla/5.0 (Linux; Android 14; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36'

test('the recorder opens beside a browser\'s page, in a browser from an older app, in the app since 0.1.26', () => {
  assert.equal(recorderPlace(CHROME), 'page')
  for (const old of ['0.1.9', '0.1.25', 'dev']) assert.equal(recorderPlace(CHROME + ' OCDBoard/' + old), 'browser')
  for (const now of ['0.1.26', '0.1.100', '0.2.0', '1.0.0']) assert.equal(recorderPlace(CHROME + ' OCDBoard/' + now), 'app')
})

test('the checked players come first, in throw order, then everybody else', () => {
  const rows = calloutRows(['Cat', 'ann'], ['Ann', 'Bob', 'Cat'], [{ name: 'Bob', clip: 'b' }, { name: 'Ann', clip: 'a' }])
  assert.deepEqual(rows, [
    { name: 'Cat', clip: null }, { name: 'Ann', clip: 'a' }, { name: 'Bob', clip: 'b' }])
})

test('a recording of somebody who left the list still shows, so it can be deleted', () => {
  assert.deepEqual(calloutRows([], ['Ann'], [{ name: 'Dan', clip: 'd' }]),
    [{ name: 'Ann', clip: null }, { name: 'Dan', clip: 'd', gone: true }])
})

test('the window\'s address: https on this board, with the key for the board and the name for its title', () => {
  assert.equal(recorderUrl('192.168.0.10', { port: 8789, key: 'a-b_c' }, 'Ann & Bob'),
    'https://192.168.0.10:8789/?k=a-b_c#Ann%20%26%20Bob')
})
