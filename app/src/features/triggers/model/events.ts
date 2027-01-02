/** What a trigger set off by sessions says of itself in a few words: by whom, how often, and what its runs were for. The
 *  hub tells all of it; nothing is worked out here. */
import type { SessionEvent, SessionEvents, Trigger, TriggerRun } from '@/lib/api/types'
import { dayTime } from './timing'

const list = (words: readonly string[], last: 'and' | 'or') =>
  words.length < 2 ? (words[0] ?? '') : `${words.slice(0, -1).join(', ')} ${last} ${words.at(-1)}`

const DOES: Record<SessionEvent, string> = { finished: 'finishes', needs_owner: 'needs you', failed: 'fails' }
/** A session named one by one can also be archived or gone: that is told, but nothing one could choose. */
const DID: Record<NonNullable<NonNullable<TriggerRun['told']>['what']>, string> = {
  finished: 'finished',
  needs_owner: 'needed you',
  failed: 'failed',
  ended: 'ended',
}

/** "when writer finishes", "when builder or writer needs you or fails", "when any session of shop finishes". More than
 *  three named ones are counted: their names are behind it. */
export const eventsText = (events: SessionEvents, watched: Trigger['watched']) => `when ${doingText(events, watched)}`

/** The same without its "when", beside a label that says it. */
export function doingText({ project, on }: SessionEvents, watched: Trigger['watched']): string {
  const { count = 0, first = [] } = watched ?? {}
  const who = project
    ? `any session of ${project.split('/').at(-1)}`
    : count > first.length || !count
      ? `one of ${count || 'its'} sessions`
      : list(
          first.map((s) => s.name),
          'or',
        )
  return doesText(who, on)
}

/** "writer finishes", "writer needs you or fails". */
export const doesText = (who: string, on: readonly SessionEvent[]) =>
  `${who} ${list(
    on.map((one) => DOES[one]),
    'or',
  )}`

/** From here on the line says how often it ran. */
const OFTEN = 24
/** The hub keeps so many runs of a trigger, and counts no further. */
const COUNTED = 500

/** "96 runs in 24 hours"; empty below `OFTEN`. */
export const paceText = (runs: number | null | undefined) =>
  (runs ?? 0) < OFTEN ? '' : `${runs! >= COUNTED ? `${COUNTED} or more` : runs} runs in 24 hours`

/** Why it is slowed, and how: "slowed down: 50 runs without you", "next from 05:10", "at most one in 10 minutes". A time
 *  that has passed is left out, also where the hub has not said so yet. */
export function slowedSaid(
  { gap, runs, next_from: from }: NonNullable<Trigger['slowed']>,
  now: number,
): { why: string; next: string; pace: string } {
  return {
    why: `slowed down: ${runs} runs without you`,
    next: from && Date.parse(from) > now ? `next from ${dayTime(from, now)}` : '',
    pace: gap === 3600 ? 'at most one an hour' : 'at most one in 10 minutes',
  }
}

/** The same on one line, in a list and in a session's sheet; empty for one that is not slowed. */
export function slowedLine(t: Trigger, now: number): string {
  if (!t.enabled || t.plan?.ended || !t.slowed) return ''
  const { why, next } = slowedSaid(t.slowed, now)
  return [why, next].filter(Boolean).join(' · ')
}

/** Paused by itself because nobody was there: short in the list, whole where it is opened. */
export const HELD_BACK = {
  rounds: { short: 'paused: 10 rounds', whole: 'Paused: 10 rounds in an hour without you' },
  away: { short: 'paused: 14 days', whole: 'Paused: 14 days without you' },
} as const

/** What set a run off: "3 sessions finished", "5 sessions" where they differ; one by its name, "builder finished". */
export function toldText(told: TriggerRun['told']): string {
  if (!told?.count) return ''
  const who = told.count === 1 ? (told.first[0]?.name ?? '1 session') : `${told.count} sessions`
  return told.what ? `${who} ${DID[told.what]}` : who
}

/** The triggers it goes round with, above Save and where it is opened; empty for none. */
export const circleText = (names: readonly string[] | undefined) =>
  names?.length ? `Goes round with ${list(names, 'and')}: one round, then it stops.` : ''
