/** The demo's triggers that go by what sessions do: whom they mean, whom they go round with, and the states a look asks
 *  for (`?events=states`, `?events=round`). Nothing sets one off while the demo is open. */
import type { Session, SessionEvents, Trigger, TriggerAction, TriggerRun } from '@/lib/api/types'

/** Which are shown: `states`, one of each; `round`, one that a new one from the form can go round with. */
const SHOWN = typeof location === 'undefined' ? null : new URLSearchParams(location.search).get('events')

interface Aimed {
  action: TriggerAction
  session_id?: string | null
}
const targetOf = ({ action, session_id }: Aimed) => (action.kind === 'deliver' ? (session_id ?? action.to) : null)

/** The sessions whose doing counts, without the one it goes to. */
export function watchedBy(events: SessionEvents, aimed: Aimed, sessions: readonly Session[]): Session[] {
  const target = targetOf(aimed)
  const there = sessions.filter((s) => s.id !== target)
  if (!events.project) return (events.sessions ?? []).flatMap((id) => there.find((s) => s.id === id) ?? [])
  return there.filter((s) => s.project === events.project && !s.archived_at && !s.hidden)
}

/** The other whose work sets this one off and is set off by it: the shortest way round, which is all the demo looks for. */
export function roundWith(
  events: SessionEvents,
  aimed: Aimed,
  id: string | null,
  triggers: readonly Trigger[],
  sessions: readonly Session[],
): string[] {
  const target = targetOf(aimed)
  const mine = watchedBy(events, aimed, sessions).map((s) => s.id)
  const other = triggers.find(
    (t) =>
      t.id !== id && t.enabled && t.plan?.events && !t.plan.ended && t.approval.state !== 'pending' &&
      mine.includes(targetOf(t) ?? '') && watchedBy(t.plan.events, t, sessions).some((s) => s.id === target),
  ) // prettier-ignore
  return other ? [other.name] : []
}

/** What the hub says of one beside its plan, as things are now. */
export function tellOf(t: Trigger, triggers: readonly Trigger[], sessions: readonly Session[]) {
  const events = t.plan?.events
  if (!events) return
  const all = watchedBy(events, t, sessions)
  t.watched = { count: all.length, first: all.slice(0, 3).map((s) => ({ session_id: s.id, name: s.name, gone: !!s.archived_at })) }
  t.round_with = roundWith(events, t, t.id, triggers, sessions)
  t.runs_24h ??= 0
}

type Make = (name: string, action: TriggerAction, more: Partial<Trigger>) => Trigger
type Plan = (when: null, next: null, more: Partial<NonNullable<Trigger['plan']>>) => NonNullable<Trigger['plan']>

/** The ones a look asks for; none in the demo as it is. */
export function eventTriggers(make: Make, plan: Plan, minutes: (n: number) => number): Trigger[] {
  const builder = 'laptop~shop-api-ui'
  const to = (id: string): TriggerAction => ({ kind: 'deliver', to: id })
  const when = (events: Partial<SessionEvents>, more: Partial<NonNullable<Trigger['plan']>> = {}) =>
    plan(null, null, { events: { sessions: [], project: null, on: ['finished'], ...events }, ...more })
  const reviewIt = make('review-it', to(builder), {
    instruction: 'Review what it changed. Say what must be mended.', plan: when({ sessions: ['docs-site'] }), rate_per_hour: null,
  }) // prettier-ignore
  if (SHOWN === 'round') return [reviewIt]
  if (SHOWN !== 'states') return []
  return [
    reviewIt,
    make('next-piece', to('web-app'), {
      instruction: 'Look at what it says and give it the next piece.', rate_per_hour: null, runs_24h: 96,
      plan: when({ sessions: [builder], on: ['finished', 'failed'] }),
    }),
    make('tell-planner', to('web-app'), {
      instruction: 'Look at what it says and give it the next piece.', rate_per_hour: null, enabled: false, paused_by: 'rounds', needs_owner: 'rounds',
      plan: when({ sessions: [builder] }),
    }),
    make('note-it', to('docs-site'), {
      instruction: 'Note what changed.', rate_per_hour: null, runs_24h: 61,
      slowed: { gap: 600, runs: 50, next_from: new Date(minutes(6)).toISOString() },
      plan: when({ sessions: [builder, 'web-app', 'pm', 'shop-api', 'old-1'] }), // the last one is archived: gone, past the first three
    }),
    make('have-a-look', { kind: 'notify' }, {
      instruction: 'Have a look.', rate_per_hour: null, plan: when({ project: 'acme/shop-api', on: ['needs_owner', 'failed'] }, { hold_back: false }),
    }),
    make('whole-shop', to('web-app'), {
      instruction: 'Look at what it says and give it the next piece.', rate_per_hour: null, needs_owner: 'approval',
      origin: { kind: 'agent', session_id: 'web-app', concierge: false }, approval: { state: 'pending', by: null, at: null },
      plan: when({ project: 'acme/shop-api', on: ['finished', 'failed'] }, { ends: { when_done: false, runs: 50 } }),
    }),
  ] // prettier-ignore
}

/** Runs of one that was paused after ten rounds, and one that was stopped: newest last, minutes ago. */
export const eventRuns = (t: Trigger): [number, Partial<TriggerRun>][] =>
  t.name === 'tell-planner'
    ? [[28, 7], [22, 8], [17, 9], [11, 10]].map(([ago, round]) => [ago!, { by: 'event', result: 'finished', round }])
    : t.name === 'next-piece'
      ? [
          [40, { by: 'event', result: 'skipped', stopped: 'round' }],
          [31, { by: 'event', result: 'finished', told: { count: 3, what: 'finished', first: [{ session_id: 'docs-site', name: 'docs-site' }] } }],
        ]
      : [] // prettier-ignore
