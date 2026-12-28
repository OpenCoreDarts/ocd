/**
 * The two questions a player answers for themselves: may their games leave the board, and then, may
 * their scores be on the Global board. Their words, and how a start waits for them.
 * Pure: the screen is panes/sharing.ts, the answers live on the board (`POST /roster/sharing`,
 * `POST /roster/global`).
 *
 * Yes and No are worded and drawn alike. The wordings are numbered on the board (`WORDING` and
 * `GLOBAL_WORDING` in trainer/send_consent.py): what a yes covers changes there and here together.
*/
import type { BoardResult } from './api.ts'
import { GROUPS_NEED_ID } from './groups.ts'

/** Where a yes sends the games (`sending` in the board's answers).*/
export type Sending = { host?: string; photos?: boolean }

/** A player's answer as the lists carry it. Absent: this board has no server and asks nobody.*/
export type Sharing = 'yes' | 'no' | 'ask'

export type Asked =
  | 'answered'
  | 'cancelled'
  | 'refused'      // the board does not take the answer from this page

export type Question = {
  head: string
  lead: string
  yes: { label: string; lines: string[] }
  no: { label: string; lines: string[] }
  foot: string
}

function place(s: Sending | null | undefined): string {
  return (s && s.host) || 'the stats server'
}

export function question(name: string, sending: Sending | null | undefined, hosted: boolean): Question {
  const to = place(sending)
  return {
    head: name + ', send your games to ' + to + '?',
    lead: 'Only ' + name + ' answers this. Without a yes, ' + name + '’s games stay on this board.',
    yes: {
      label: 'Yes, send my games',
      lines: [
        'Your name, your Player ID, every dart and every score go to ' + to + '.',
        sending && sending.photos === false
          // The yes covers them as soon as somebody switches them on, so it is said now.
          ? 'Dart photos are switched off on this board. If they are switched on later, the camera pictures of '
            + 'your new darts go too. They show the board and can show a bit of the room.'
          : 'So do the camera pictures of your darts. They show the board and can show a bit of the room.',
        'You can join Groups: their members see your name and scores. The Global board and ranked matches ask you again.',
      ],
    },
    no: {
      label: 'No, keep them here',
      lines: [
        'Your games and your stats stay on this board, and every game works.',
        'No Groups, no ranked matches, no Global board.',
        'What still goes out carries no name: the board’s technical log, and your darts in the result of an opponent who said yes.',
      ],
    },
    foot: 'You can change this ' + (hosted ? 'on the board' : 'any time') + ': Players → Settings. A no stops the '
      + 'sending at once. What was sent before stays there until you ask ' + to + ' to delete it.',
  }
}

/** Global is a list strangers read, so a yes to sending does not cover it. Ranked matches are on
 *  such a list too.*/
export function globalQuestion(name: string, sending: Sending | null | undefined): Question {
  const to = place(sending)
  return {
    head: name + ', show your scores on the Global board?',
    lead: 'Only ' + name + ' answers this. The Global board compares the players of all boards. Without a yes, '
      + name + '’s scores stay off it.',
    yes: {
      label: 'Yes, show my scores',
      lines: [
        'Your name and your scores are on a list everyone can see.',
        'You can play ranked matches. Your rating, wins and losses are on the ranking, for everyone to see too.',
      ],
    },
    no: {
      label: 'No, keep me off',
      lines: [
        'Your games are still sent to ' + to + ', and your Groups work.',
        'No Global board and no ranked matches.',
      ],
    },
    foot: 'You can change this any time: Players → Global. Scores already on the list stay there until you ask '
      + to + ' to delete them.',
  }
}

/** Who has to be asked: `players` about sending their games, `global` about the Global board.*/
export type Open = { players: string[]; global: string[]; sending: Sending }

type NeedsAnswer = { code?: string; players?: unknown; global?: unknown; sending?: Sending }

function openQuestions(out: BoardResult): Open | null {
  const b = out.body as NeedsAnswer | undefined
  if (out.status !== 409 || !b || b.code !== 'needs_answer' || !Array.isArray(b.players)) return null
  return { players: b.players.map(String), global: Array.isArray(b.global) ? b.global.map(String) : [],
           sending: b.sending || {} }
}

/** Send a start; when the board asks for answers first, ask and send it again. null = Cancel, and
 *  nothing started. `send(false)` starts without asking: no answer counts as no. It is the
 *  way on when this page may not give the answer, and when the board asks the same player twice.*/
export async function withAnswers<T>(
  send: (canAsk: boolean) => Promise<BoardResult<T>>,
  ask: (open: Open) => Promise<Asked>,
): Promise<BoardResult<T> | null> {
  const asked = new Set<string>()
  let out = await send(true)
  for (;;) {
    const open = openQuestions(out)
    if (!open) return out
    const now = [...open.players.map(p => 'sending ' + p.toLowerCase()),
                 ...open.global.map(p => 'global ' + p.toLowerCase())]
    if (now.every(q => asked.has(q))) return send(false)
    const got = await ask(open)
    if (got === 'cancelled') return null
    if (got === 'refused') return send(false)
    for (const q of now) asked.add(q)
    out = await send(true)
  }
}

/** My settings: where this player's games go, and the button that opens the question.*/
export function settingsLine(sharing: Sharing | null | undefined, sending: Sending | null | undefined):
    { text: string; action: string } | null {
  if (sharing === 'yes') return { text: 'Your games are sent to ' + place(sending) + '.', action: 'Change' }
  if (sharing === 'no') return { text: 'Your games stay on this board.', action: 'Change' }
  if (sharing === 'ask') return { text: 'Your games stay on this board until you answer one question.', action: 'Answer' }
  return null
}

/** A name nobody can play with now, whose waiting games still go out.*/
export function stillSendsLine(name: string, sending: Sending | null | undefined): string {
  return 'Games of ' + name + ' that wait on this board are still sent to ' + place(sending) + '.'
}

/** Why this player can join no group; "" when they can.*/
export function noGroupsWhy(hasId: boolean, sharing: Sharing | null | undefined): string {
  if (!hasId) return GROUPS_NEED_ID
  return sharing === 'no' || sharing === 'ask' ? 'Your games stay on this board, so a group can not see them.' : ''
}

export function answeredLine(name: string, yes: boolean, sending: Sending | null | undefined): string {
  return yes ? name + '’s next game is sent to ' + place(sending) + '.'
             : name + '’s games stay on this board from now on.'
}

export function globalAnsweredLine(name: string, yes: boolean): string {
  return yes ? name + '’s next scores go on the Global board.'
             : name + '’s scores stay off the Global board.'
}

/** "Ann’s games", "The games of Ann, Max and Sam".*/
function theirs(names: string[], what: string): string {
  return names.length === 1 ? names[0] + '’s ' + what
    : 'The ' + what + ' of ' + names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1]
}

/** The result's line for players who were never asked about Global (`unanswered_global`).*/
export function globalWaitingLine(names: string[]): string {
  return theirs(names, 'scores') + ' are not on the Global board. Show the next ones there?'
}

/** The result's line for players of this board who were never asked (`unanswered`).*/
export function waitingLine(names: string[], sending: Sending | null | undefined): string {
  return theirs(names, 'games') + ' stay on this board. Send the next ones to ' + place(sending) + '?'
}
