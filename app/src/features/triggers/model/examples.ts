/** Ready-made triggers: each fills in the form, for the owner to change and to make. */
import type { Timers } from '@/lib/api/types'
import { WEEK, type FormDraft } from './form'
import { hasEvents, hasPlaces } from './places'
import { NOTHING_WATCHED, picked } from './watched'

export interface Example {
  id: string
  label: string
  /** in the form's row, where two or three stand beside each other */
  short: string
  /** when it goes off, in a list of them */
  note: string
  fills: Partial<FormDraft>
}

const at9 = (days: FormDraft['days']) => ({ when: 'repeats', unit: 'days', time: '09:00', days }) as const

const EVENTS: Example[] = [
  {
    id: 'tell-me',
    label: 'Tell me when it is done',
    short: 'Tell me when done',
    note: 'one session, a push',
    fills: { when: 'session', watched: NOTHING_WATCHED, kind: 'notify', instruction: 'It is done.' },
  },
  {
    id: 'review',
    label: 'When the worker is done, wake the reviewer',
    short: 'Wake the reviewer',
    note: 'a session wakes another',
    fills: { when: 'session', watched: NOTHING_WATCHED, kind: 'deliver', instruction: 'Review what it changed. Say what must be mended.' },
  },
]
const PLACES: Example[] = [
  {
    id: 'morning',
    label: 'Every morning at 9 in a new session',
    short: 'Every morning at 9',
    note: 'weekdays 09:00',
    fills: { ...at9(WEEK.slice(0, 5)), kind: 'start' },
  },
  {
    id: 'monday',
    label: 'Every Monday, fresh start first',
    short: 'Every Monday, fresh',
    note: 'Mondays 09:00',
    fills: { ...at9(['mon']), kind: 'deliver', fresh: 'quiet' },
  },
]
const ANY: Example[] = [
  {
    id: 'ci',
    label: 'Check the CI until it is green',
    short: 'Check CI until green',
    note: 'every 10 min, until done',
    fills: {
      when: 'repeats',
      unit: 'minutes',
      every: '10',
      kind: 'deliver',
      ends: 'done',
      instruction: 'Look at CI. Done when it is green.',
    },
  },
]

/** Those a hub's timers can do; none on a hub without them. */
export const examplesFor = (timers: Pick<Timers, 'level'> | null | undefined): Example[] =>
  timers ? [...(hasEvents(timers) ? EVENTS : []), ...(hasPlaces(timers) ? PLACES : []), ...ANY] : []

/** What it fills in. It names no session of its own: those are the owner's to choose. `from`: the session whose sheet the
 *  form was opened in. That is the one an example by the clock goes to; of one by what a session does it is the one that
 *  does it, and where that goes is still open. */
export const filledBy = ({ fills }: Example, from = ''): Partial<FormDraft> =>
  from && fills.when === 'session' ? { ...fills, watched: { ...NOTHING_WATCHED, sessions: [from] }, to: '' } : fills

/** What was typed, as it stays over an example picked now: all but what the example fills in. A text typed stays too, and
 *  so do the sessions chosen. */
export function withExample(typed: Partial<FormDraft>, { fills }: Example): Partial<FormDraft> {
  const { instruction, watched } = typed
  const chosen = { instruction: !!instruction?.trim(), watched: !!watched && (watched.project !== null || picked(watched).length > 0) }
  const stays = (field: string) => !(field in fills) || (field in chosen && chosen[field as keyof typeof chosen])
  return Object.fromEntries(Object.entries(typed).filter(([field]) => stays(field)))
}
