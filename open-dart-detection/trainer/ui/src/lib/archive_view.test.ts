import { test } from 'node:test'
import assert from 'node:assert/strict'
import * as archiveView from './archive_view.ts'
import {
  ARCHIVE_CODES, FOREIGN_NOTE, WORDS_WARN, archiveFields, archiveSentence, exportDone, keyHeld,
  showsArchive, unownedLine,
} from './archive_view.ts'

test('personal archive is a more row and never the primary', () => {
  // The row's place in the folded list is claim_view. This holds who it is for.
  for (const state of ['made', 'made_backed', 'key', 'closed', 'household'])
    assert.equal(showsArchive(state), true, state)
  for (const state of ['none', 'guest', 'ended_guest', 'unknown'])
    assert.equal(showsArchive(state), false, state)
  assert.equal(keyHeld('key'), true)
  assert.equal(keyHeld('made'), true)
  assert.equal(keyHeld('made_backed'), true)
  assert.equal(keyHeld('closed'), false)
  assert.equal(keyHeld('household'), false)
})

test('a board that holds the key asks for nothing else; a foreign board asks for the archive key first and the words only after the warning', () => {
  const own = archiveFields(false, true, 'key')
  assert.equal(own.file, true)
  assert.equal(own.exportPassphrase, false)
  assert.equal(own.archiveKey, false)
  assert.equal(own.words, false)
  assert.equal(own.wordsLink, false)

  const foreign = archiveFields(false, false, 'key', true)
  assert.equal(foreign.archiveKey, true)
  assert.equal(foreign.playerId, false, 'closed and household already have a Player ID on this board')
  assert.equal(foreign.exportPassphrase, true)
  const unknown = archiveFields(false, false, 'key', false)
  assert.equal(unknown.playerId, true, 'a board that does not know it still asks')
  assert.equal(unknown.archiveKey, true)
  assert.equal(foreign.words, false)
  assert.equal(foreign.wordsLink, true)
  assert.equal(foreign.warning, false)

  const warn = archiveFields(false, false, 'words-warn')
  assert.equal(warn.warning, true)
  assert.equal(warn.words, false, 'the words field does not exist until the warning is confirmed')
  assert.equal(warn.wordsLink, false, 'the warning replaces the link; the field needs its own confirm')
  assert.equal(warn.archiveKey, true)

  const words = archiveFields(false, false, 'words')
  assert.equal(words.words, true)
  assert.equal(words.archiveKey, false)
  assert.equal(words.warning, false)

  const hosted = archiveFields(true, false, 'key')
  for (const k of Object.keys(hosted) as (keyof typeof hosted)[])
    assert.equal(hosted[k], false, k)
})

test('the hosted page has no archive field', () => {
  const hosted = archiveFields(true, true, 'words')
  assert.equal(hosted.words, false)
  assert.equal(hosted.archiveKey, false)
  assert.equal(hosted.exportPassphrase, false)
  assert.equal(hosted.file, false)
})

test('each archive refusal is a plain sentence', () => {
  const expect: Record<string, string> = {
    game_in_progress: 'A game is in progress.',
    resumable_game_pending: 'A game is waiting to be resumed.',
    invalid_key_or_corrupt_archive: 'That was the wrong key, or the file is damaged.',
    invalid_archive: 'That file could not be read.',
    archive_too_large: 'That file is too large.',
    admin_pin: 'This needs the board admin.',
    admin_required: 'This needs the board admin.',
    at_board: 'Change this at the board.',
    player_ids_unavailable: 'Player IDs are not available on this board.',
    archive_failed: 'That did not work. Try again.',
    no_key_here: 'This board does not keep an archive key for this player.',
    name_bound: 'That name belongs to a different Player ID on this board.',
  }
  for (const code of ARCHIVE_CODES) assert.equal(archiveSentence(code), expect[code], code)
  assert.equal(archiveSentence('nope'), 'That did not work. Try again.')
  assert.equal(archiveSentence('no_key_here'), 'This board does not keep an archive key for this player.')
  for (const sentence of Object.values(expect)) {
    assert.equal(sentence.includes('npub'), false)
    assert.equal(sentence.includes('nsec'), false)
    assert.equal(sentence.includes('ocdak'), false)
    assert.equal(sentence.includes('kdf'), false)
  }
})

test('older games left out are said only when there are some', () => {
  assert.equal(exportDone(0), 'Your archive is saved.')
  assert.equal(exportDone(1), 'Your archive is saved. ' + unownedLine(1))
  assert.equal(unownedLine(1), '1 older game on this board is not linked to your Player ID and was not included.')
  assert.equal(unownedLine(3), '3 older games on this board are not linked to your Player ID and were not included.')
  assert.equal(WORDS_WARN, 'Your 12 words can do anything as you. Only type them on a board you trust. Your archive key is safer and is enough to restore.')
})

test('Show my archive key is only on a board that holds the key', () => {
  const bag = archiveView as Record<string, unknown>
  const show = bag.showArchiveKey as ((hosted: boolean, held: boolean) => boolean) | undefined
  assert.equal(typeof show, 'function')
  assert.equal(show!(false, true), true)
  assert.equal(show!(false, false), false)
  assert.equal(show!(true, true), false)
  for (const state of ['made', 'made_backed', 'key']) assert.equal(show!(false, keyHeld(state)), true, state)
  for (const state of ['closed', 'household', 'guest', 'ended_guest', 'none'])
    assert.equal(show!(false, keyHeld(state)), false, state)
  assert.equal(bag.SHOW_ARCHIVE_KEY, 'Show my archive key')
  assert.equal(
    bag.KEY_PURPOSE,
    'This opens your saved archive files on another board. It cannot be used to play as you.',
  )
  assert.equal(
    FOREIGN_NOTE,
    'This board does not have your Player ID. An archive key restores the file. '
      + 'On your own board: Personal archive, then Show my archive key.',
  )
  assert.equal(FOREIGN_NOTE.includes('phone'), false)
})
