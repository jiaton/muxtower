import type { AgentState, Continues, PendingAction, Session } from '@/lib/api/types'
import { stateLabel, type MarkState } from './agent-state'
import { needsYou } from './needs-you'
import { clockAt } from './time'

type Limited = Pick<Session, 'continues'>

/** A session stopped at a usage limit that its agent goes on from by itself: it waits for that, and nobody is needed, or
 *  that is over and it has not gone on. Only the hub says it, never the agent's name or its error. Null for any other, from
 *  an older hub, and where a newer one says a state, or who continues it, that is not known here. */
export function continuesOf({ continues }: Limited): Continues | null {
  return continues && ['waits', 'over'].includes(continues.state) && continues.by === 'agent' ? continues : null
}

/** What its marks show. The hub says `error` still, but one that waits for its limit to lift is at rest, and one that has
 *  not gone on since needs the owner: no error either. */
export function markState(session: Limited & Pick<Session, 'state'>): MarkState {
  const goesOn = continuesOf(session)?.state
  if (goesOn === 'waits') return 'idle'
  return goesOn === 'over' && session.state === 'error' ? 'attention' : session.state
}

/** A failed turn of which nothing more is known. */
const FAILED: PendingAction = { state: 'error', tool_name: null, detail: null, recommended: null, questions: [], options: [] }

/** What its agent waits on the owner for, if anything. Not its failed turn while it waits for the limit to lift, though
 *  `needs_attention` stays. Once that is over it is, by the hub's `continues` alone: `needs_attention` is false for a
 *  session whose computer is offline. */
export function promptOf(session: Limited & Pick<Session, 'needs_attention' | 'pending'>): PendingAction | null {
  const goesOn = continuesOf(session)?.state
  if (goesOn === 'waits') return null
  if (session.needs_attention && session.pending) return session.pending
  if (goesOn !== 'over') return null
  return session.pending?.state === 'error' ? session.pending : FAILED
}

/** When it goes on: "15:45", "tomorrow 09:00". */
const goesOn = ({ at }: Continues, now: number) => clockAt(Date.parse(at), now)

/** Over the message box, while it waits. */
export const waitsText = (c: Continues, now: number) => `Usage limit. Continues by itself at ${goesOn(c, now)}.`

/** The same in a list's row, and shorter for a narrow one. */
export const waitsLine = (c: Continues, now: number) => ({
  whole: `Usage limit. Continues ${goesOn(c, now)}`,
  short: `Limit · ${goesOn(c, now)}`,
})

/** The limit is over, and it has not gone on: the card's title, what to do, and the list's line. */
export const overWords = ({ unseen }: Continues) => ({
  title: 'The limit is over',
  then: unseen ? 'Its computer is offline, so it may have continued or not.' : 'It has not continued. Send a message to go on.',
  line: unseen ? 'Limit over, its computer is offline' : 'Limit over, not continued',
})

/** Try again lets what waits through: nothing could go in where its computer is offline. */
export const canTryAgain = ({ holds, unseen }: Continues) => !!holds && !unseen

/** A session's state as its header says it: its name, and the state whose colour it has. At a usage limit it goes on from
 *  by itself the words are by how far that is, the colour by whether it needs the owner. */
export function shownState(session: Pick<Session, 'state' | 'needs_attention' | 'needs_you' | 'pending' | 'continues'>): {
  label: string
  tone: AgentState
} {
  const continues = continuesOf(session)
  if (continues) {
    const tone = needsYou(session) ? 'needs_permission' : 'idle'
    return { label: continues.state === 'over' ? 'Needs you' : 'Usage limit', tone }
  }
  return { label: stateLabel(session.state, session.needs_attention ? session.pending?.kind : null), tone: session.state }
}
