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

/** Its limit has not reset yet, as the hub offers it. */
const isAhead = (c: Continues) => !!c.taps?.includes('at')

/** muxtower's own line is due: its time has passed, and is not said as one to come. The hub tells that time: where it offers
 *  to resume now, it has passed, whatever this clock says. */
const isDue = (c: Continues, now: number) =>
  c.state === 'waits' && c.by === 'muxtower' && (!!c.taps?.includes('now') || Date.parse(c.at) <= now)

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

/** In a sentence: "at 15:45", "tomorrow 09:00". */
const atTime = (iso: string, now: number) => timeOf(iso, now).replace(/^(?=\d)/, 'at ')

/** Its state in a word or two, in at most `px`: a time that does not fit is left out. */
export function stateWord(session: Session, now: number, px: number): string {
  const c = continuesOf(session)
  if (!c) return stateLabel(session.state)
  if (c.state === 'typing' || (c.state === 'offered' && isAhead(c))) return 'limit'
  if (c.state !== 'waits') return 'needs you'
  const whole = `limit ${isDue(c, now) ? 'soon' : timeOf(c.at, now)}`
  return width(whole) <= px ? whole : 'limit'
}

const RUNNING = 'Something still runs in this session. Look, then resume.'

const BLOCKED = {
  running: RUNNING,
  draft: 'There is unsent text in the terminal: send or clear it, then it continues.',
  menu: 'A menu is open in the terminal. Answer what it asks there, then it continues.',
  unseen: "The terminal's input box is not showing. Open the terminal to see why; it continues once the box is back.",
  held: 'A message of yours waits to be sent. Send it, or drop it and the session continues by itself.',
}

/** The same where there is no terminal to look at. */
const BARE = { ...BLOCKED, unseen: "The terminal's input box is not showing. It continues once the box is back." }

/** In the session, in place of why its turn failed; null: nothing of the kind. */
export function limitLine(session: Session, now: number): string | null {
  const c = continuesOf(session)
  const { screen } = session.capabilities
  const open = (why: string) => (screen ? ` Open the terminal to see${why}.` : '')
  const running = c?.why === 'running' && c.taps?.includes('now') // as its phone says it beside Resume now
  switch (c?.state) {
    case undefined:
      return null
    case 'waits':
      if (isDue(c!, now)) return 'Usage limit. Continues soon.'
      return `Usage limit. Continues ${c!.by === 'agent' ? 'by itself ' : ''}${atTime(c!.at, now)}.`
    case 'typing':
      return 'Continuing…'
    case 'offered':
      if (isAhead(c!)) return `Usage limit. Resets ${atTime(c!.at, now)}.`
      return `The limit is over. ${running ? RUNNING : 'It has not continued.'}`
    case 'blocked':
      return `The limit is over. ${(screen ? BLOCKED : BARE)[c!.why as keyof typeof BLOCKED] ?? `It has not continued yet.${open(' why')}`}`
    case 'not_known':
      return `The limit is over. It may have continued.${open('')}`
    case 'over':
      if (c!.why === 'unsent')
        return "The limit is over. muxtower's line was typed in the terminal but not sent. Send or clear what is in the input box."
      if (running) return `The limit is over. ${RUNNING}`
      if (c!.why === 'late') return 'The limit was over long ago, so it did not continue by itself.'
      return `The limit is over. ${c!.unseen ? 'Its computer is offline, so it may have continued or not.' : 'It has not continued. Send a message to go on.'}`
  }
}
