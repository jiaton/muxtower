import { create } from 'zustand'
import { samePrompt, type Asked } from './prompt-id'

/** How an answer was given: a choice, a no, or a form's answers. */
export type AnswerKind = 'approve' | 'deny' | 'form'

/** An answer the daemon refused, as the request it named is not the one waiting: nothing was pressed. */
export interface Refusal {
  asked: Asked
  answer: AnswerKind
}

const REFUSAL_MS = 10_000

const NOT_DONE: Record<AnswerKind, string> = {
  approve: 'Nothing was approved.',
  deny: 'Nothing was declined.',
  form: 'Nothing was sent.',
}

/** What the owner is told, beside what waits now (`waiting`; null: nothing does). */
export function refusalWords({ asked, answer }: Refusal, waiting: Asked | null): string {
  if (!waiting) return 'Already answered. Nothing was sent.'
  const changed = `The request changed. ${NOT_DONE[answer]}`
  return samePrompt(asked, waiting) ? changed : `${changed} This is the new one.`
}

interface Refusals {
  /** Of a session (`daemon/session`), never of its request: the new one is drawn anew, and the words stay beside it. */
  of: Record<string, Refusal>
  /** Kept until the next answer there, or for a while. */
  tell: (session: string, refusal: Refusal) => void
  clear: (session: string, only?: Refusal) => void
}

export const refusalKey = (daemonId: string, sessionId: string) => `${daemonId}/${sessionId}`

export const useRefusals = create<Refusals>()((set, get) => ({
  of: {},
  tell: (session, refusal) => {
    set((s) => ({ of: { ...s.of, [session]: refusal } }))
    setTimeout(() => get().clear(session, refusal), REFUSAL_MS)
  },
  clear: (session, only) =>
    set((s) => {
      if (!s.of[session] || (only && s.of[session] !== only)) return s
      return { of: Object.fromEntries(Object.entries(s.of).filter(([key]) => key !== session)) }
    }),
}))
