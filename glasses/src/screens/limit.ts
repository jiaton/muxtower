/** A session stopped at a usage limit that its agent goes on from by itself, in the web app's words. The hub alone says it
 *  (`Session.continues`); none from an older hub, and where a newer one says a word not known here. */
import { width } from '@/display/text'
import type { Session } from '@/hub/types'
import { stateLabel } from './format'

const continuesOf = ({ continues: c }: Session) => (c && ['waits', 'over'].includes(c.state) && c.by === 'agent' ? c : null)

/** Marked "!" and first in its group: by the hub's `needs_you` for such a session, which is right for one that only waits
 *  and for one whose computer is offline; else while its agent is stopped on something. */
export const isMarked = (session: Session): boolean => (continuesOf(session) ? session.needs_you : session.needs_attention)

const TIME = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit' })
const WEEKDAY = new Intl.DateTimeFormat('en-GB', { weekday: 'short' })

/** When it goes on, in the phone's zone: "15:45", "tomorrow 09:00", "Thu 09:00" (no limit is a week away). */
function goesOn(iso: string, now: number): string {
  const at = new Date(iso)
  const days = Math.round((new Date(iso).setHours(0, 0, 0, 0) - new Date(now).setHours(0, 0, 0, 0)) / 86_400_000)
  return `${days <= 0 ? '' : days === 1 ? 'tomorrow ' : `${WEEKDAY.format(at)} `}${TIME.format(at)}`
}

/** Its state in a word or two, in at most `px`: a time that does not fit is left out. */
export function stateWord(session: Session, now: number, px: number): string {
  const c = continuesOf(session)
  if (!c) return stateLabel(session.state)
  if (c.state === 'over') return 'needs you'
  const whole = `limit ${goesOn(c.at, now)}`
  return width(whole) <= px ? whole : 'limit'
}

/** In the session, in place of why its turn failed; null: nothing of the kind. */
export function limitLine(session: Session, now: number): string | null {
  const c = continuesOf(session)
  if (!c) return null
  if (c.state === 'waits') return `Usage limit. Continues by itself at ${goesOn(c.at, now)}.`
  return `The limit is over. ${c.unseen ? 'Its computer is offline, so it may have continued or not.' : 'It has not continued. Send a message to go on.'}`
}
