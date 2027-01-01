/** Ready-made triggers: each fills in the form, for the owner to change and to make. */
import type { Timers } from '@/lib/api/types'
import { WEEK, type FormDraft } from './form'
import { hasEvents, hasPlaces } from './places'
import { NOTHING_WATCHED } from './watched'

export interface Example {
  id: string
  label: string
  /** when it goes off, in a list of them */
  note: string
  fills: Partial<FormDraft>
}

const at9 = (days: FormDraft['days']) => ({ when: 'repeats', unit: 'days', time: '09:00', days }) as const

const EVENTS: Example[] = [
  {
    id: 'tell-me',
    label: 'Tell me when it is done',
    note: 'one session, a push',
    fills: { when: 'session', watched: NOTHING_WATCHED, kind: 'notify', instruction: 'It is done.' },
  },
  {
    id: 'review',
    label: 'When the worker is done, wake the reviewer',
    note: 'a session wakes another',
    fills: { when: 'session', watched: NOTHING_WATCHED, kind: 'deliver', instruction: 'Review what it changed. Say what must be mended.' },
  },
]
const PLACES: Example[] = [
  {
    id: 'morning',
    label: 'Every morning at 9 in a new session',
    note: 'weekdays 09:00',
    fills: { ...at9(WEEK.slice(0, 5)), kind: 'start' },
  },
  {
    id: 'monday',
    label: 'Every Monday, fresh start first',
    note: 'Mondays 09:00',
    fills: { ...at9(['mon']), kind: 'deliver', fresh: 'quiet' },
  },
]
const ANY: Example[] = [
  {
    id: 'ci',
    label: 'Check the CI until it is green',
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

/** What was typed, as it stays over an example picked now: all but what the example fills in. A text typed stays too. */
export function withExample(typed: Partial<FormDraft>, { fills }: Example): Partial<FormDraft> {
  const kept = Object.entries(typed).filter(([field, value]) => !(field in fills) || (field === 'instruction' && !!String(value).trim()))
  return Object.fromEntries(kept)
}
