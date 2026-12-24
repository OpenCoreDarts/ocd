import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  BACKUP_LABEL, BACKUP_NOT_DONE, BACKUP_SCREEN_LINE, FREE_LABEL, OPEN_BOARD_PIN_NUDGE, PASS_GLOBAL, WORDS_GONE_LINE, addedLine, backupWarn, freeAsk,
  freeDone, givenAwayLine, needsBackup, onlyHereLine, openBoardPinNudge, removeFromListAsk,
  DAILY_NO_KEYS, IDS_NUDGE_TEXT, IDS_NUDGE_TITLE, idsNudgeShown, importAsk, importIdsLine,
} from './board_id.ts'
import { rosterIdBadge, statsGlobalState, idHelpOffered } from './roster_ui.ts'
import { canNudge, wordsCheckDue, NUDGE_HEAD, NUDGE_SAVE } from './id_nudge.ts'

test('a board-made ID that is not backed up asks to be backed up', () => {
  assert.equal(needsBackup({ claimed: true, made_here: true, backed_up: false }), true)
  assert.equal(needsBackup({ claimed: true, made_here: true, backed_up: true }), false)
  assert.equal(needsBackup({ claimed: true }), false)                    // words typed here: not the board's
  assert.equal(needsBackup({ claimed: false, guest: true }), false)
  assert.equal(needsBackup(null), false)
  assert.deepEqual(rosterIdBadge({ claimed: true, made_here: true, backed_up: false }),
    { kind: 'backup', label: BACKUP_LABEL, renew: false })
  assert.equal(BACKUP_LABEL, 'Back up ID')
  assert.equal(rosterIdBadge({ claimed: true, made_here: true, backed_up: true }).kind, 'id_ok')
  assert.equal(idHelpOffered(rosterIdBadge({ claimed: true, made_here: true }), false), true)
  assert.equal(idHelpOffered(rosterIdBadge({ claimed: true, made_here: true }), true), false)
})

test('a Player ID made on a board with no PIN suggests setting one', () => {
  assert.equal(openBoardPinNudge(false), OPEN_BOARD_PIN_NUDGE)
  assert.equal(openBoardPinNudge(true), '')
  assert.equal(openBoardPinNudge(null), '')
  assert.equal(openBoardPinNudge(undefined), '')
  assert.match(OPEN_BOARD_PIN_NUDGE, /Set a board PIN in Settings/)
  assert.match(OPEN_BOARD_PIN_NUDGE, /any device on your home network can ask for the 12 words and the archive key/)
  assert.match(addedLine('Ann', false), /Set a board PIN in Settings/)
  assert.doesNotMatch(addedLine('Ann'), /board PIN/)
  assert.doesNotMatch(addedLine('Ann', true), /board PIN/)
  assert.doesNotMatch(addedLine('Ann', null), /board PIN/)
  assert.doesNotMatch(addedLine('Player 3', false), /board PIN/)
  assert.doesNotMatch(OPEN_BOARD_PIN_NUDGE, /threat model|dart-room/i)
})

test('the words say the ID lives only on this board until it is backed up, in plain words', () => {
  assert.equal(onlyHereLine('Ann'), 'Ann’s Player ID lives only on this board until it is backed up: write down its 12 words.')
  assert.match(addedLine('Ann'), /^✓ <b>Ann<\/b> added, with a Player ID\. Tap <b>Back up ID<\/b>/)
  assert.match(addedLine('<x>'), /&lt;x&gt;/)
  assert.equal(addedLine('Player 3'), '✓ <b>Player 3</b> added. A seat name like this gets no Player ID.')
  assert.match(BACKUP_SCREEN_LINE, /live only on this board until backed up/)
  assert.match(backupWarn('Ann'), /never backed up/)
  assert.doesNotMatch(addedLine('Ann') + BACKUP_SCREEN_LINE + onlyHereLine('Ann'), /dart-room|Amber/i)
})

test('the nudges ask for a backup now, not a new ID', () => {
  assert.equal(NUDGE_HEAD, 'Keep this one: back up your Player ID (30 s)')
  assert.equal(NUDGE_SAVE, 'Back up ID')
  assert.equal(canNudge({ claimed: true, made_here: true, backed_up: false }), true)
  assert.equal(canNudge({ claimed: true, made_here: true, backed_up: true }), false)
  assert.equal(canNudge({ claimed: true, made_here: true, nudge_snoozed: true }), false)
  assert.equal(canNudge({ claimed: false }), true)                       // a name the board left plain
  // the paper check is for a key whose words the board never had; a board-made one is backed up instead
  assert.equal(wordsCheckDue({ claimed: true, made_here: true }), false)
  assert.equal(wordsCheckDue({ claimed: true }), true)
})

test('Free this name asks first', () => {
  assert.equal(FREE_LABEL, 'Free this name')
  assert.equal(freeAsk('Ann').split('\n\n')[0],
    'Ann’s old games stay with their old ID. Only do this if Ann lost their 12 words.')
  assert.match(freeDone('Ann'), /^Ann is free again, with a new Player ID on this board/)
  assert.equal(givenAwayLine('Ann'), 'The name Ann on this board was given to someone else. Choose a new name.')
})

test('a pass player has no Global switch: pass games stay off Global for now', () => {
  const s = statsGlobalState({ has_id: true, on_pass: true })
  assert.equal(s.globalMuted, true)
  assert.equal(s.globalOn, false)
  assert.equal(s.globalTitle, PASS_GLOBAL)
  assert.equal(PASS_GLOBAL, 'Pass games stay off Global for now')
  assert.equal(statsGlobalState({ has_id: true }).globalMuted, false)
})

test('✕ on a board-made ID drops the row and keeps the ID', () => {
  assert.match(removeFromListAsk('Ann'), /^Remove Ann from the list\?/)
  assert.match(removeFromListAsk('Ann'), /add Ann again/)
})

test('a backed-up board-made ID: the board says plainly it no longer keeps the 12 words', () => {
  assert.equal(WORDS_GONE_LINE,
    'This board made this Player ID. It no longer keeps its 12 words: they are on your paper.')
  assert.equal(needsBackup({ claimed: true, made_here: true, backed_up: true }), false)
})

test('I wrote them down that the board refused says so and asks to show the words again', () => {
  assert.equal(BACKUP_NOT_DONE,
    'Not backed up yet: this showing ran out. Tap Show my 12 words again, then I wrote them down.')
})

test('once after the update, Settings asks for one key backup of the players’ IDs', () => {
  assert.equal(IDS_NUDGE_TITLE, 'Back up your players’ IDs once')
  assert.match(IDS_NUDGE_TEXT, /the daily backup never holds player keys/i)
  assert.match(IDS_NUDGE_TEXT, /Export now/)
  assert.doesNotMatch(IDS_NUDGE_TITLE + IDS_NUDGE_TEXT, /dart-room|Amber|Nostr/i)
  assert.equal(idsNudgeShown({ ids_nudge: true }), true)
  assert.equal(idsNudgeShown({ ids_nudge: false }), false)
  assert.equal(idsNudgeShown({}), false, 'an older board says nothing: no line')
})

test('the daily backup is said plainly to hold no player keys, and a restore says who came back', () => {
  assert.match(DAILY_NO_KEYS, /^The daily backup never holds player keys/)
  assert.match(importAsk(null), /This backup holds no player keys\./)
  assert.doesNotMatch(importAsk('It also puts back the player keys. '), /holds no player keys/)
  assert.equal(importIdsLine({ continued: [] }), '')
  assert.equal(importIdsLine(undefined), '')
  assert.equal(importIdsLine({ continued: ['Ann'] }),
    ' Ann gets a new Player ID on this board. It never left the old card, so their games stay theirs here.')
  assert.equal(importIdsLine({ continued: ['Ann', 'Bob'] }),
    ' Ann and Bob get a new Player ID on this board. Theirs never left the old card, so their games stay theirs here.')
  assert.match(importIdsLine({ continued: ['<x>', 'B', 'C'] }), /^ <x>, B and C get/)
  assert.equal(importIdsLine({ continued: [], newer_key_backup: true }),
    ' A newer key backup is in this folder: import it too, to bring the players’ own IDs back.')
})

test('a key backup older than a name’s newer ID says the name keeps it', () => {
  assert.equal(importIdsLine({ continued: [], kept_newer: ['Ann'] }),
    ' Ann keeps the newer Player ID this board gave them. The older key in this file is kept aside, unused.')
  assert.equal(importIdsLine({ continued: [], kept_newer: ['Ann', 'Bob'] }),
    ' Ann and Bob keep the newer Player IDs this board gave them. The older keys in this file are kept aside, unused.')
  assert.equal(importIdsLine({ continued: [], kept_newer: [] }), '')
  assert.equal(importIdsLine({ continued: [] }), '', 'an older board says nothing: no line')
})
