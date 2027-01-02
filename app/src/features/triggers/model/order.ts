/** The triggers of every hub as the app lists them: each once, in the page's order, and by the session they are
 *  aimed at. */
import { listingOf } from '@/lib/api/listing'
import type { Session, SessionEvent, Trigger } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { pausedItself } from './timing'

/** A trigger and the hub that keeps it. */
export interface TriggerEntry {
  /** unique across hubs: a trigger's id is its hub's own */
  key: string
  daemon: Daemon
  trigger: Trigger
  /** its hub has timers (else it is from before them: today's fields alone) */
  timers: boolean
}

export interface HubTriggers {
  daemon: Daemon
  triggers: readonly Trigger[]
  timers: boolean
}

/** Every hub's. The same trigger from two daemons (one hub paired at two addresses; a node that did not say it is
 *  one) counts once, as the first of the two has it. */
export function entriesOf(hubs: readonly HubTriggers[]): TriggerEntry[] {
  const seen = new Set<string>()
  const entries: TriggerEntry[] = []
  for (const { daemon, triggers, timers } of hubs)
    for (const trigger of triggers) {
      const same = `${trigger.id} ${trigger.created_at}`
      if (seen.has(same)) continue
      seen.add(same)
      entries.push({ key: `${daemon.id}/${trigger.id}`, daemon, trigger, timers })
    }
  return entries
}

export const isEnded = (t: Trigger) => !!t.plan?.ended

export const isRejected = (t: Trigger) => t.approval.state === 'rejected'

/** It waits for the owner: for their approval (all a hub from before timers can say), or paused itself
 *  (`pausedItself`). */
export const needsOwner = (t: Trigger) => !isEnded(t) && !isRejected(t) && (!!t.needs_owner || t.approval.state === 'pending')

/** By the clock: one that goes by what sessions do has no next time to show. */
const isActiveTimer = (t: Trigger) => !!t.plan && !t.plan.events && t.enabled && !isEnded(t) && !isRejected(t)

/** A group of the page, in its order. */
function groupOf(t: Trigger): number {
  if (needsOwner(t)) return t.approval.state === 'pending' ? 0 : 1
  if (!t.enabled || isRejected(t)) return 4
  return t.plan ? 2 : 3
}

/** When it goes off next; one that waits or runs is there already. */
function nextOf(t: Trigger): number {
  const at = t.run?.planned_at ?? t.plan?.next_at
  return at ? Date.parse(at) : Infinity
}

const byName = (a: TriggerEntry, b: TriggerEntry) => a.trigger.name.localeCompare(b.trigger.name) || a.key.localeCompare(b.key)
/** The sooner first; equal (also where neither has a time) are. */
const compare = (a: number, b: number) => (a === b ? 0 : a < b ? -1 : 1)

/** The page's order: what needs the owner, timers by their next time, those from outside, paused ones; the ended
 *  apart, the last to end first. */
export function ordered(entries: readonly TriggerEntry[]): { open: TriggerEntry[]; ended: TriggerEntry[] } {
  const endedAt = (e: TriggerEntry) => Date.parse(e.trigger.plan!.ended!.at)
  return {
    open: entries
      .filter((e) => !isEnded(e.trigger))
      .sort((a, b) => {
        const group = groupOf(a.trigger)
        return group - groupOf(b.trigger) || (group === 2 ? compare(nextOf(a.trigger), nextOf(b.trigger)) : 0) || byName(a, b)
      }),
    ended: entries.filter((e) => isEnded(e.trigger)).sort((a, b) => endedAt(b) - endedAt(a) || byName(a, b)),
  }
}

/** The triggers aimed at each session (`entryKey`), by the session their hub says they mean now: the one index the
 *  header's clock, the list's, the menu's number and the sheet read. */
export function bySession(entries: readonly TriggerEntry[]): ReadonlyMap<string, TriggerEntry[]> {
  const index = new Map<string, TriggerEntry[]>()
  for (const entry of entries) {
    if (!entry.trigger.session_id) continue
    const key = `${entry.daemon.id}/${entry.trigger.session_id}`
    const held = index.get(key)
    if (held) held.push(entry)
    else index.set(key, [entry])
  }
  return index
}

/** A project's name as the hub compares it: without regard to case, runs of spaces as one. */
const projectKey = (name: string | null | undefined) => (name ?? '').trim().replace(/\s+/g, ' ').toLowerCase()

/** The triggers a session sets off elsewhere by what it does, by what that is, each group in the page's order: those that
 *  name it, or any session of its project (a hidden or archived one and the Concierge are none of those, by the hub's rule). One that goes to the session itself
 *  stands among its own; of the ended and the rejected nothing comes. */
export function setOffBy(
  entries: readonly TriggerEntry[],
  daemonId: string,
  session: Pick<Session, 'id' | 'project' | 'role' | 'hidden' | 'archived_at'>,
): { on: readonly SessionEvent[]; entries: TriggerEntry[] }[] {
  const groups = new Map<string, { on: readonly SessionEvent[]; entries: TriggerEntry[] }>()
  const ofProjects = listingOf(session) === 'listed' && session.role !== 'concierge'
  for (const entry of ordered(entries).open) {
    const { trigger: t } = entry
    const events = t.plan?.events
    if (!events || entry.daemon.id !== daemonId || isRejected(t) || t.session_id === session.id) continue
    const means = events.project
      ? ofProjects && projectKey(events.project) === projectKey(session.project)
      : events.sessions?.includes(session.id)
    if (!means) continue
    const key = events.on.join()
    const group = groups.get(key) ?? { on: events.on, entries: [] }
    group.entries.push(entry)
    groups.set(key, group)
  }
  return [...groups.values()]
}

/** How many of a session's triggers the menu says: all but the ended and the rejected, of which nothing comes. */
export const countOf = (entries: readonly TriggerEntry[] | undefined) =>
  entries?.filter((e) => !isEnded(e.trigger) && !isRejected(e.trigger)).length ?? 0

/** A session's header has the clock: a timer will go off, or paused itself and waits for the owner. */
export const hasClock = (entries: readonly TriggerEntry[]) =>
  entries.some(({ trigger: t }) => isActiveTimer(t) || (!!t.plan && !isEnded(t) && !!pausedItself(t)))

/** A session's row has the clock: it has a timer that will go off. */
export const hasActiveTimer = (entries: readonly TriggerEntry[] | undefined) => !!entries?.some((e) => isActiveTimer(e.trigger))
