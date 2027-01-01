import type { Trigger, TriggerRun } from '@/lib/api/types'

type Plan = NonNullable<Trigger['plan']>

/** A moment on the tests' day, Wednesday 30 December 2026, in the tests' own zone: `at(14, 20)`. */
export const at = (hour: number, minute = 0, day = 30, month = 11, year = 2026) => new Date(year, month, day, hour, minute)
/** The tests' now: 14:20 that day. */
export const NOW = at(14, 20)
const here = Intl.DateTimeFormat().resolvedOptions().timeZone

export const plan = (more: Partial<Plan> = {}): Plan => ({
  when: { kind: 'every', seconds: 600 },
  zone: here,
  ends: { when_done: false },
  tell: 'always',
  fresh: 'off',
  hold_back: true,
  next_at: at(14, 24).toISOString(),
  runs: 0,
  ...more,
})

/** A made-up timer, every 10 minutes into the session `builder`. */
export const timer = (name: string, more: Partial<Trigger> = {}): Trigger => ({
  id: name,
  name,
  enabled: true,
  action: { kind: 'deliver', to: 'builder' },
  content: '',
  rate_per_hour: null,
  origin: { kind: 'owner', concierge: false },
  approval: { state: 'approved' },
  created_at: at(9, 0, 28).toISOString(),
  updated_at: at(9, 0, 28).toISOString(),
  session_id: 'builder',
  plan: plan(),
  ...more,
})

/** One that events from outside set off. */
export const outside = (name: string, more: Partial<Trigger> = {}): Trigger => timer(name, { plan: null, ...more })

export const run = (number: number, planned: Date, more: Partial<TriggerRun> = {}): TriggerRun => ({
  id: number,
  trigger_id: 'check-ci',
  name: 'check-ci',
  number,
  by: 'plan',
  planned_at: planned.toISOString(),
  handed_at: planned.toISOString(),
  ended_at: planned.toISOString(),
  session_id: 'builder',
  state: 'ended',
  result: 'nothing_new',
  late: false,
  times: 1,
  ...more,
})

/** A made-up one that goes by what `writer` does. */
export const byEvents = (name: string, more: Partial<Trigger> = {}, planned: Partial<Plan> = {}): Trigger =>
  timer(name, {
    plan: plan({ when: null, next_at: null, events: { sessions: ['writer'], project: null, on: ['finished'] }, ...planned }),
    watched: { count: 1, first: [{ session_id: 'writer', name: 'writer', gone: false }] },
    runs_24h: 3,
    round_with: [],
    ...more,
  })
