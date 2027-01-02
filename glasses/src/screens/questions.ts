/** A multiple-choice prompt (Claude Code's AskUserQuestion) on the glasses: one question at a time, its
 *  answers kept in a draft and sent together once the last one is answered. A single-choice question
 *  takes two taps (choose, confirm); on a multi-choice one a tap ticks an option and "Done" confirms. */
import type { PendingQuestion, Session } from '@/hub/types'
import { requestOf, type Draft } from '@/state/model'
import { asked, type Offer } from './request'

export const DONE = 'done'
const TICKED = '[x] '
const UNTICKED = '[ ] '

/** The session's questions, while it is waiting on them. */
export const questionsOf = (session: Session): PendingQuestion[] => (session.needs_attention ? (session.pending?.questions ?? []) : [])

/** The draft for these questions, or a fresh one (another session's, or older questions', is dropped). */
export function draftFor(session: Session, draft: Draft | null): Draft {
  const asked = requestOf(session) ?? ''
  return draft && draft.session === session.id && draft.asked === asked ? draft : { session: session.id, asked, picked: [], ticked: [] }
}

const optionKey = (index: number) => `q:${index}`
export const optionIndex = (key: string) => (key.startsWith('q:') ? Number(key.slice(2)) : -1)

/** The question at hand, whole, with its options as choices. */
export function questionLayout(questions: PendingQuestion[], draft: Draft, canDeny = true) {
  const index = Math.min(draft.picked.length, questions.length - 1)
  const question = questions[index]
  const head = [`${index + 1}/${questions.length}`, question.header].filter(Boolean).join(' · ')
  const offers: Offer[] = question.options.map(({ label }, i) => {
    const before = question.multi_select ? (draft.ticked.includes(label) ? TICKED : UNTICKED) : ''
    return { key: optionKey(i), label, before }
  })
  if (question.multi_select) offers.push({ key: DONE, label: index === questions.length - 1 ? 'Done: send' : 'Done: next question' })
  return { ...asked(`${head}  ${question.question}`, offers, null, canDeny), question, index }
}

export type Answered =
  | { draft: Draft; send?: undefined } // the next question, or a tick changed
  | { draft: null; send: string[][] } // the last question answered: send them all

/** A confirmed choice on the question at hand: tick (multi-choice), or record the answer and go on. */
export function answer(questions: PendingQuestion[], draft: Draft, key: string): Answered {
  const { question } = questionLayout(questions, draft)
  const option = question.options[optionIndex(key)]
  if (question.multi_select && option) {
    const ticked = draft.ticked.includes(option.label)
      ? draft.ticked.filter((label) => label !== option.label)
      : [...draft.ticked, option.label]
    return { draft: { ...draft, ticked } }
  }
  const picked = [...draft.picked, question.multi_select ? draft.ticked : option ? [option.label] : []]
  if (picked.length >= questions.length) return { draft: null, send: picked }
  return { draft: { ...draft, picked, ticked: [] } }
}

/** Whether a choice confirms at once (ticking an option) or takes the usual second tap. */
export const oneTap = (questions: PendingQuestion[], draft: Draft, key: string) =>
  key !== DONE && !!questionLayout(questions, draft).question.multi_select
