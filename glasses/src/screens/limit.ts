/** A session stopped at a usage limit, and how it goes on from it: by itself, or by muxtower once the owner tapped on their
 *  phone; in the web app's words. The hub alone says it (`Session.continues`); none from an older hub, and where a newer one
 *  says a word not known here. Nothing is tapped on the glasses. */
import { width } from '@/display/text'
import type { Session } from '@/hub/types'
import { stateLabel } from './format'

type Continues = NonNullable<Session['continues']>

const KNOWN: Record<Continues['by'], readonly Continues['state'][]> = {
  agent: ['waits', 'over'],
  muxtower: ['offered', 'waits', 'typing', 'blocked', 'not_known', 'over'],
}
const continuesOf = ({ continues: c }: Session) => (c && KNOWN[c.by]?.includes(c.state) ? c : null)

/** Marked "!" and first in its group: by the hub's `needs_you` for such a session, which is right for one that only waits
 *  and for one whose computer is offline; else while its agent is stopped on something. */
export const isMarked = (session: Session): boolean => (continuesOf(session) ? session.needs_you : session.needs_attention)

const TIME = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' })
const WEEKDAY = new Intl.DateTimeFormat('en-GB', { weekday: 'short' })

/** When it goes on, or its limit resets, in the phone's zone: "15:45", "tomorrow 09:00", "Thu 09:00" (no limit is a week
 *  away). */
function timeOf(iso: string, now: number): string {
  const at = new Date(iso)
  const days = Math.round((new Date(iso).setHours(0, 0, 0, 0) - new Date(now).setHours(0, 0, 0, 0)) / 86_400_000)
  return `${days <= 0 ? '' : days === 1 ? 'tomorrow ' : `${WEEKDAY.format(at)} `}${TIME.format(at)}`
}

/** Its state in a word or two, in at most `px`: a time that does not fit is left out. */
export function stateWord(session: Session, now: number, px: number): string {
  const c = continuesOf(session)
  if (!c) return stateLabel(session.state)
  if (c.state === 'typing' || c.state === 'offered') return 'limit'
  if (c.state !== 'waits') return 'needs you'
  const whole = `limit ${timeOf(c.at, now)}`
  return width(whole) <= px ? whole : 'limit'
}

const BLOCKED = {
  draft: 'There is unsent text in the terminal: send or clear it, then it continues.',
  menu: 'A menu is open in the terminal. Answer what it asks there, then it continues.',
  unseen: "The terminal's input box is not showing. Open the terminal to see why; it continues once the box is back.",
  held: 'A message of yours waits to be sent. Send it, or drop it and the session continues by itself.',
}

/** In the session, in place of why its turn failed; null: nothing of the kind. */
export function limitLine(session: Session, now: number): string | null {
  const c = continuesOf(session)
  switch (c?.state) {
    case undefined:
      return null
    case 'waits':
      return `Usage limit. Continues ${c!.by === 'agent' ? 'by itself ' : ''}at ${timeOf(c!.at, now)}.`
    case 'typing':
      return 'Continuing…'
    case 'offered':
      return c!.taps?.includes('at') ? `Usage limit. Resets at ${timeOf(c!.at, now)}.` : 'Usage limit. It is over.'
    case 'blocked':
      return `The limit is over. ${BLOCKED[c!.why as keyof typeof BLOCKED] ?? BLOCKED.unseen}`
    case 'not_known':
      return 'Usage limit. It may have continued: look.'
    case 'over':
      if (c!.why === 'late') return 'The limit was over long ago, so it did not continue by itself.'
      return `The limit is over. ${c!.unseen ? 'Its computer is offline, so it may have continued or not.' : 'It has not continued. Send a message to go on.'}`
  }
}
