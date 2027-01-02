/** One session: what it is asking (with its choices) first, then Anthropic's turn summary and the last
 *  reply, paged. Choosing takes two taps: the first picks an option, the second confirms it, both for
 *  the same request. */
import { BODY_LINES, TEXT_WIDTH } from '@/display/limits'
import type { Screen } from '@/display/screen'
import { columns, pad, width, wrap } from '@/display/text'
import type { PendingQuestion, Session } from '@/hub/types'
import type { Action } from '@/input/gestures'
import { back, findSession, isArmed, naming, placeKey, requestOf, wordsOf } from '@/state/model'
import type { AppState, Armed, Draft, Nav, Outcome, Reading } from '@/state/model'
import { linkLabel } from './chrome'
import { age, failedLine, plain } from './format'
import { limitLine, stateWord } from './limit'
import { answer, draftFor, oneTap, questionLayout, questionsOf } from './questions'
import { DENY, MARK, promptLayout, type Asked, type Choice } from './request'

const READING = 'read'
/** The cursor is on no option yet, or went back up from them: the page shows the request itself (`Nav.reading`). */
const REQUEST = 'request'
const STEP = BODY_LINES - 1 // a page keeps one line of the previous one
const NAME_PX = 380
const FULL_REPLY = '── full reply ──'

interface Layout {
  lines: string[]
  choices: Choice[]
  /** The questions being answered one at a time, when the prompt has them. */
  questions: PendingQuestion[]
  request: Asked | null
  /** Which question is at hand. */
  question: number
}

/** Options are only offered while the session is actually waiting on them. */
const pendingOf = (s: Session) => (s.needs_attention && s.pending?.options?.length ? s.pending : null)

/** `now`: for the day a usage limit lifts on; without it, as on the day of its last activity. */
export function layout(session: Session, draft: Draft | null = null, now = Date.parse(session.updated_at)): Layout {
  const lines: string[] = []
  const questions = questionsOf(session)
  const pending = pendingOf(session)
  let request: Asked | null = null
  let question = 0
  if (questions.length) {
    const asking = questionLayout(questions, draftFor(session, draft), session.pending?.can_deny !== false)
    request = asking
    question = asking.index
  } else if (pending) request = promptLayout(pending, session.state === 'needs_answer')
  if (request) lines.push(...request.lines, '')
  if (session.terminal_closed) lines.push(...wrap('Its terminal is closed, but the agent still runs.', TEXT_WIDTH), '')
  const limit = limitLine(session, now)
  if (limit) lines.push(...wrap(limit, TEXT_WIDTH), '')
  else if (session.state === 'error') lines.push(...wrap(failedLine(session.pending), TEXT_WIDTH), '')
  // A trigger its agent made, waiting for approval: said with its instruction, never approved here (in the app).
  for (const ask of session.trigger_approvals ?? []) {
    lines.push(...wrap(`Trigger approval: ${ask.name}`, TEXT_WIDTH))
    if (ask.instruction) lines.push(...wrap(plain(ask.instruction), TEXT_WIDTH))
    lines.push(...wrap('Approve or reject it in the app.', TEXT_WIDTH), '')
  }
  if (session.pending?.takes_text)
    lines.push(...wrap(session.pending.login ? 'Enter the login code in the app.' : 'Type your answer in the app.', TEXT_WIDTH), '')
  if (session.held_inputs?.some((input) => input.delivery === 'owner'))
    lines.push(...wrap('A held message is waiting for you in the app.', TEXT_WIDTH), '')
  if (session.login_input_notice_id) lines.push(...wrap('A message held during a login was not sent', TEXT_WIDTH), '')
  if (session.held_not_sent)
    lines.push(...wrap(`${session.held_not_sent} held message${session.held_not_sent === 1 ? ' was' : 's were'} not sent`, TEXT_WIDTH), '')
  // Its last turn ended with no reply to the owner's message (an error, or nothing at all): Retry is in the app.
  if (session.unanswered && session.state !== 'error')
    lines.push(...wrap('No reply: the agent ended the turn without answering. Retry in the app.', TEXT_WIDTH), '')
  // Under the question, what led to it. Summary first: what the agent needs (its platform's turn summary),
  // then the hub's short version of the reply (or the platform's one-liner); the full reply follows for
  // whoever pages on.
  const turn = session.summary
  const short = session.reply_summary ?? turn?.recent ?? turn?.detail
  const said = [turn?.needs && `Needs: ${turn.needs}`, short].filter(Boolean)
  for (const text of said) lines.push(...wrap(String(text), TEXT_WIDTH))
  const reply = plain(session.last_message ?? '')
  if (said.length && reply) lines.push('', session.reply_summary ? FULL_REPLY : '')
  lines.push(...wrap(reply, TEXT_WIDTH))
  if (!lines.some((l) => l.trim())) lines.push('Nothing to show yet.')
  return { lines, choices: request?.choices ?? [], questions, request, question }
}

const armedFor = (session: Session, option: string): Armed => ({ session: session.id, option, request: requestOf(session) ?? '' })

const keyOf = (id: string) => placeKey({ screen: 'session', id })

/** How far the request at hand was read: nothing of it, where what was read was another's. */
function readingOf(nav: Nav, session: Session, question: number): Reading {
  const words = wordsOf(session) ?? ''
  const at = nav.reading
  if (at && at.session === session.id && at.words === words && at.question === question) return at
  return { session: session.id, words, question, offset: 0, read: false }
}

/** The chosen option, READING, or REQUEST: before a long one is read to its end no option can be it, whatever was remembered.
 *  With choices on offer and nothing remembered, the first choice. */
function cursorOf(nav: Nav, id: string, { choices, request }: Layout, read: boolean): string {
  const saved = nav.cursors[keyOf(id)]
  const long = !!request?.long && choices.length > 0
  if (long && (!read || saved === REQUEST)) return REQUEST
  if (saved === READING && choices.length) return READING
  return choices.find((c) => c.key === saved)?.key ?? choices[0]?.key ?? READING
}

/** The first line shown where the cursor is on this choice: all of its lines are. */
const offsetAt = (choice: Choice | undefined) => Math.max(0, (choice?.end ?? 0) - BODY_LINES + 1)

/** Where the last page of a request of so many lines starts. */
const lastPage = (length: number) => Math.ceil(Math.max(0, length - BODY_LINES) / STEP) * STEP

export function sessionView(state: AppState, id: string, now: number): Screen {
  const session = findSession(state, id)
  if (!session) return { header: 'Session ended', body: ['This session is gone.'], footer: '2× back' }
  const laid = layout(session, state.nav.draft, now)
  const { lines, choices, request } = laid
  const reading = readingOf(state.nav, session, laid.question)
  const cursor = cursorOf(state.nav, id, laid, reading.read)
  const chosen = choices.find((c) => c.key === cursor)
  // While choosing, the page holds the cursor; while reading, it starts at the reading position.
  const offset = chosen
    ? offsetAt(chosen)
    : cursor === REQUEST
      ? reading.offset
      : Math.min(state.nav.offset, Math.max(0, lines.length - BODY_LINES))
  const marked = lines.map((line, i) => {
    const choice = choices.find((c) => c.line <= i && i <= c.end)
    return choice ? pad(choice.key === cursor && choice.line === i ? '>' : '', MARK) + line : line
  })
  const body = marked.slice(offset, offset + BODY_LINES)
  const paged = (last: number, then: string) =>
    `${last > 0 ? `${Math.ceil(offset / STEP) + 1}/${Math.ceil(last / STEP) + 1} · ` : ''}${then}`
  const end = lastPage(request?.length ?? 0)
  const does =
    cursor === REQUEST
      ? paged(end, request?.cut ? 'tap: deny · 2× back' : offset < end ? 'scroll to the end' : 'swipe down to choose')
      : chosen
        ? 'tap choose · 2× back'
        : paged(Math.max(0, lines.length - BODY_LINES), 'tap: talk · 2× back')
  const armed = choices.find((c) => isArmed(state.nav, session, c.key))
  const footer = armed ? `tap again: ${armed.label}` : (state.notice ?? does)
  const since = ` ${age(session.updated_at, now)}`
  const status = linkLabel(state) ?? stateWord(session, now, TEXT_WIDTH - NAME_PX - width(since)) + since
  return { header: columns([session.name, status], [NAME_PX], TEXT_WIDTH), body, footer }
}

export function sessionAct(state: AppState, id: string, action: Action, now?: number): Outcome {
  const { nav } = state
  const session = findSession(state, id)
  if (action === 'back' || !session) return { nav: action === 'back' ? back(nav) : nav, notice: null }
  const laid = layout(session, nav.draft, now)
  const { lines, choices, questions, request } = laid
  const reading = readingOf(nav, session, laid.question)
  const cursor = cursorOf(nav, id, laid, reading.read)
  const at = choices.findIndex((c) => c.key === cursor)
  const set = (patch: Partial<Nav>, to = cursor): Outcome => ({
    nav: { ...nav, cursors: { ...nav.cursors, [keyOf(id)]: to }, armed: null, ...patch },
    notice: null,
  })
  const lastOffset = Math.max(0, lines.length - BODY_LINES)
  const under = offsetAt(choices[choices.length - 1]) // where the page stands on the last choice: below it, it goes on from there
  const end = lastPage(request?.length ?? 0)

  switch (action) {
    case 'down':
      if (cursor === REQUEST) {
        if (reading.offset >= end) return set({ reading: { ...reading, read: true } }, choices[0].key)
        const offset = reading.offset + STEP
        return set({ reading: { ...reading, offset, read: reading.read || offset >= end } }, REQUEST)
      }
      if (at >= 0 && at < choices.length - 1) return set({}, choices[at + 1].key)
      if (at === choices.length - 1 && at >= 0) return set({ offset: Math.min(under + STEP, lastOffset) }, READING)
      return set({ offset: Math.min(lastOffset, nav.offset + STEP) })
    case 'up':
      if (cursor === REQUEST) return set({ reading: { ...reading, offset: Math.max(0, reading.offset - STEP) } }, REQUEST)
      if (at > 0) return set({}, choices[at - 1].key)
      if (at === 0) return request?.long ? set({ reading: { ...reading, offset: end } }, REQUEST) : set({})
      if (nav.offset > under) return set({ offset: Math.max(under, nav.offset - STEP) })
      return choices.length ? set({ offset: 0 }, choices[choices.length - 1].key) : set({})
    case 'select': {
      if (cursor === REQUEST && !request?.cut)
        return {
          nav: { ...nav, armed: null },
          notice: reading.read || reading.offset >= end ? 'Swipe down to choose' : 'Scroll to the end first',
        }
      if (request?.cut && (cursor === REQUEST || at >= 0)) {
        if (!isArmed(nav, session, DENY)) return { nav: { ...nav, armed: armedFor(session, DENY) }, notice: null }
        return { nav: { ...nav, armed: null, reading: null }, notice: 'Denying…', command: { type: 'deny', id, ...naming(session) } }
      }
      if (at < 0) return { nav, listen: 'start' } // reading: a tap answers by voice
      if (questions.length) return answerAct(nav, session, questions, cursor)
      if (isArmed(nav, session, cursor))
        return {
          nav: { ...nav, armed: null },
          notice: 'Sending…',
          command: { type: 'approve', id, option: cursor, ...naming(session) },
        }
      return { nav: { ...nav, cursors: { ...nav.cursors, [keyOf(id)]: cursor }, armed: armedFor(session, cursor) }, notice: null }
    }
    default:
      return { nav }
  }
}

/** A tap on a question's choice: tick it, arm it, or (armed) answer and go on to the next question. */
function answerAct(nav: Nav, session: Session, questions: PendingQuestion[], cursor: string): Outcome {
  const draft = draftFor(session, nav.draft)
  const cursors = (to: string) => ({ ...nav.cursors, [keyOf(session.id)]: to })
  if (!oneTap(questions, draft, cursor) && !isArmed(nav, session, cursor))
    return { nav: { ...nav, cursors: cursors(cursor), armed: armedFor(session, cursor), draft }, notice: null }
  const answered = answer(questions, draft, cursor)
  if (answered.send)
    return {
      nav: { ...nav, armed: null, draft: null },
      notice: 'Sending…',
      command: { type: 'answer', id: session.id, answers: answered.send, ...naming(session) },
    }
  const next = answered.draft.picked.length > draft.picked.length
  const first = questionLayout(questions, answered.draft).choices[0]?.key ?? READING
  return { nav: { ...nav, cursors: cursors(next ? first : cursor), armed: null, draft: answered.draft, offset: 0 }, notice: null }
}
