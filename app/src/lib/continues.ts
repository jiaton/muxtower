import type { AgentState, Continues, PendingAction, Session } from '@/lib/api/types'
import { stateLabel, type MarkState } from './agent-state'
import { needsYou } from './needs-you'
import { clockAt } from './time'

type Limited = Pick<Session, 'continues'>
type Tap = NonNullable<Continues['taps']>[number]

/** What is known here of who makes it go on, and how far that is. */
const KNOWN: Record<Continues['by'], readonly Continues['state'][]> = {
  agent: ['waits', 'over'],
  muxtower: ['offered', 'waits', 'typing', 'blocked', 'not_known', 'over'],
}

/** A session stopped at a usage limit, and how it goes on from it: by itself, or by muxtower once the owner taps. Only the
 *  hub says it, never the agent's name or its error. Null for any other, from an older hub, and where a newer one says a
 *  state, or who continues it, that is not known here. */
export function continuesOf({ continues }: Limited): Continues | null {
  return continues && KNOWN[continues.by]?.includes(continues.state) ? continues : null
}

/** It goes on without the owner: nobody is asked anything. */
export const isQuiet = (c: Continues) => c.state === 'waits' || c.state === 'typing'

/** What its marks show. The hub says `error` still, but one that goes on by itself is at rest, and one that does not needs
 *  the owner: no error either. */
export function markState(session: Limited & Pick<Session, 'state'>): MarkState {
  const c = continuesOf(session)
  if (c && isQuiet(c)) return 'idle'
  return c && session.state === 'error' ? 'attention' : session.state
}

/** A failed turn of which nothing more is known. */
const FAILED: PendingAction = { state: 'error', tool_name: null, detail: null, recommended: null, questions: [], options: [] }

/** What its agent waits on the owner for, if anything. Not its failed turn while it goes on without them, though
 *  `needs_attention` stays. Once it has not gone on it is, by the hub's `continues` alone: `needs_attention` is false for a
 *  session whose computer is offline. */
export function promptOf(session: Limited & Pick<Session, 'needs_attention' | 'pending'>): PendingAction | null {
  const c = continuesOf(session)
  if (c && isQuiet(c)) return null
  if (session.needs_attention && session.pending) return session.pending
  if (!c || (c.state === 'offered' && !session.needs_attention)) return null
  return session.pending?.state === 'error' ? session.pending : FAILED
}

/** When it goes on, or its limit resets: "15:45", "tomorrow 09:00". */
const timeOf = ({ at }: Continues, now: number) => clockAt(Date.parse(at), now)
/** In a sentence: "at 15:45", "tomorrow 09:00". */
const atTime = (c: Continues, now: number) => timeOf(c, now).replace(/^(?=\d)/, 'at ')

/** Over the message box, while nobody is needed; null: the owner is (`cardOf`). */
export function quietLine(c: Continues, now: number): string | null {
  if (c.state === 'typing') return 'Continuing…'
  if (c.state !== 'waits') return null
  return `Usage limit. Continues ${c.by === 'agent' ? 'by itself ' : ''}${atTime(c, now)}.`
}

/** What stands in the way: on its card, in a list's row, and in a narrow one. */
const BLOCKED = {
  draft: ['There is unsent text in the terminal: send or clear it, then it continues.', 'unsent text in the terminal', 'unsent text'],
  menu: [
    'A menu is open in the terminal. Answer what it asks there, then it continues.',
    'a menu is open in the terminal',
    'a menu is open',
  ],
  unseen: [
    'The terminal’s input box is not showing. Open the terminal to see why; it continues once the box is back.',
    'its input box is not showing',
    'no input box',
  ],
  held: [
    'A message of yours waits to be sent. Send it, or drop it and the session continues by itself.',
    'a message of yours waits to be sent',
    'your message waits',
  ],
} as const
const NO_REASON = ['It has not continued yet. Open the terminal to see why.', 'not continued', 'not continued'] as const
/** A reason not known here is none. */
const blockedBy = ({ why }: Continues) => BLOCKED[why as keyof typeof BLOCKED] ?? NO_REASON

/** The limit has not reset yet, as the hub offers it. */
const isAhead = (c: Continues) => tapsOf(c).includes('at')

/** Where the owner is needed: the card's title and what it says; null: nobody is (`quietLine`). */
export function cardOf(c: Continues, now: number): { title: string; then: string } | null {
  const over = (then: string) => ({ title: 'The limit is over', then })
  switch (c.state) {
    case 'offered':
      return isAhead(c) ? { title: 'Usage limit', then: `Resets ${atTime(c, now)}.` } : over('It has not continued.')
    case 'blocked':
      return over(blockedBy(c)[0])
    case 'not_known':
      return over('It may have continued. Open the terminal to see.')
    case 'over':
      if (c.why === 'late') return over('The limit was over long ago, so it did not continue by itself.')
      if (c.unseen) return over('Its computer is offline, so it may have continued or not.')
      return over('It has not continued. Send a message to go on.')
    default:
      return null
  }
}

/** The same in a list's row, and shorter for a narrow one. */
export function rowLine(c: Continues, now: number): { whole: string; short: string } {
  const one = (whole: string) => ({ whole, short: whole })
  const stopped = one('Limit over, not continued')
  switch (c.state) {
    case 'waits':
      return { whole: `${c.by === 'agent' ? 'Usage limit. ' : ''}Continues ${timeOf(c, now)}`, short: `Limit · ${timeOf(c, now)}` }
    case 'typing':
      return one('Continuing…')
    case 'offered':
      return isAhead(c) ? one(`Usage limit. Resets ${timeOf(c, now)}`) : stopped
    case 'blocked':
      return { whole: `Limit over, ${blockedBy(c)[1]}`, short: `Limit over, ${blockedBy(c)[2]}` }
    case 'not_known':
      return { whole: 'Limit over, may have continued', short: 'It may have continued' }
    case 'over':
      if (!c.unseen || c.why === 'late') return stopped
      return { whole: 'Limit over, its computer is offline', short: 'Limit over, computer offline' }
  }
}

const TAPS: readonly Tap[] = ['at', 'now', 'cancel']
/** What the owner can tap now, as they are drawn: what the hub offers of it, for the failure it names. */
export const tapsOf = ({ taps, failed_since }: Continues): Tap[] => (failed_since ? TAPS.filter((tap) => taps?.includes(tap)) : [])

/** What a tap is called. */
export function tapLabel(tap: Tap, c: Continues, now: number): string {
  if (tap === 'at') return `Resume ${atTime(c, now)}`
  if (tap === 'now') return 'Resume now'
  return c.state === 'blocked' ? 'Don’t continue' : 'Cancel'
}

/** A message of the owner's, held for it, keeps it from going on. */
export const waitsForHeld = (c: Continues) => c.state === 'blocked' && blockedBy(c) === BLOCKED.held

/** What keeps it from going on is ended by keys in its terminal. */
export const asksForKeys = ({ state, why }: Continues) => state === 'blocked' && (why === 'draft' || why === 'menu')

/** Something in its terminal keeps it from going on, or only that shows whether it did. Not a message of the owner's held for
 *  it: that stands on its page, with what sends or drops it. */
export const asksForTerminal = (c: Continues) => c.state === 'not_known' || (c.state === 'blocked' && !waitsForHeld(c))

/** Try again lets what waits through: nothing could go in where its computer is offline. */
export const canTryAgain = ({ holds, unseen }: Continues) => !!holds && !unseen

/** A session's state as its header says it: its name, and the state whose colour it has. At a usage limit it goes on from
 *  the words are by whether the limit still stands, the colour by whether it needs the owner. */
export function shownState(session: Pick<Session, 'state' | 'needs_attention' | 'needs_you' | 'pending' | 'continues'>): {
  label: string
  tone: AgentState
} {
  const c = continuesOf(session)
  if (c) {
    const tone = needsYou(session) ? 'needs_permission' : 'idle'
    return { label: isQuiet(c) || (c.state === 'offered' && isAhead(c)) ? 'Usage limit' : 'Needs you', tone }
  }
  return { label: stateLabel(session.state, session.needs_attention ? session.pending?.kind : null), tone: session.state }
}
