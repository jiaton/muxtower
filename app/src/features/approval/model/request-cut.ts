import type { PendingAction } from '@/lib/api/types'

/** A usual choice out of a list read whole: what a list's row approves with (never picked for the owner from a part of it). */
export const offersApprove = (pending: PendingAction) =>
  !pending.more_choices && !!pending.options?.some((o) => o.key === pending.recommended)

/** A text that goes on past here: one "…", never after a dot or a space. Its line breaks stay, so it is as tall as before. */
export const cutShort = (text: string) => `${text.replace(/[ \t.…]+$/, '')}…`

/** What is asked, as it came (its line breaks and spaces with it), without what is blank at its very end. Null: nothing of
 *  it is known, or only the agent's notice that it waits. */
export function requestText({ detail, detail_is_notice }: PendingAction): string | null {
  const text = detail_is_notice ? null : detail?.trimEnd() || null
  return text?.endsWith('…') ? cutShort(text) : text
}

/** How many characters the daemon left out at its end; `some`: one from before it counted them, or that read the text off a
 *  screen, ends it in "…". A text that ends so itself reads the same. */
function leftOut({ detail, detail_left_out }: PendingAction): number | 'some' | null {
  return detail_left_out || (detail?.trimEnd().endsWith('…') ? 'some' : null)
}

/** Whether a request is opened to review rather than approved where the list shows it: a part of it is not there, or does not
 *  fit (`fits`, as drawn), or nothing of it is known. */
export const opensToReview = (pending: PendingAction, fits: boolean) => !fits || leftOut(pending) !== null || requestText(pending) === null

/** What is missing where the opened session shows it: its questions are shown whole there, from what was asked. */
const missingOf = (pending: PendingAction) => (pending.questions?.length ? null : leftOut(pending))

/** Said in the text, right where the rest is missing (it is always the end: the daemon keeps the beginning). */
export function leftOutMark(pending: PendingAction): string | null {
  const left = missingOf(pending)
  if (left === null) return null
  return left === 'some' ? 'the end is not shown' : `${left.toLocaleString('en-US')} ${left === 1 ? 'character' : 'characters'} not shown`
}

/** Said under the text of a request that is not all there; `terminal`: the session has one, which shows the rest. */
export function leftOutWords(pending: PendingAction, terminal: boolean): string | null {
  const left = missingOf(pending)
  if (left === null) return null
  const many = left !== 'some' && left !== 1
  const missing = left === 'some' ? 'The end is' : `${left.toLocaleString('en-US')} ${many ? 'characters are' : 'character is'}`
  return `${missing} not shown.${terminal ? ` Read ${many ? 'them' : 'it'} in the terminal.` : ''}`
}
