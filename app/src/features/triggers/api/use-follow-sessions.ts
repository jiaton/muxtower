import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { placeOf } from '@/features/sessions/model/facets'
import type { Session } from '@/lib/api/types'
import { daemonKey } from '@/lib/query'
import { setAllTriggers } from './session-index'
import { triggersKey, useReadTriggers } from './use-triggers'

/** Several changes at once (a project renamed, a team started) make one read. */
const SETTLE_MS = 500

/** Whether a trigger may be aimed elsewhere now: a session came, went, or changed its role or project. `ended`: the
 *  sessions whose turn is over. A session's object is the same until something of it changes, so most cost one look. */
function differs(before: readonly Session[], now: readonly Session[]): { moved: boolean; ended: string[] } {
  const were = new Map(before.map((s) => [s.id, s]))
  const ended: string[] = []
  let moved = before.length !== now.length
  for (const s of now) {
    const was = were.get(s.id)
    if (was === s) continue
    if (!was || was.team_role !== s.team_role || was.project !== s.project || placeOf(was) !== placeOf(s)) moved = true
    if (was?.state === 'busy' && s.state !== 'busy') ended.push(s.id)
  }
  return { moved, ended }
}

/**
 * The one place that reads the triggers and watches the sessions for them: keeps them for the rest of the app
 * (`session-index.ts`), and reads a hub's again when its sessions say they may have changed: a session appeared, went, or
 * changed its role or project (a trigger may mean another one now), or one a trigger is aimed at ended its turn (a run may
 * have its result). Not on every session's frame; between those the list is polled (`useTriggers`). Without a hub that has
 * timers, the sessions are not watched at all; and with one, their frames draw nothing here.
 */
export function useFollowSessions() {
  const all = useReadTriggers()
  const client = useQueryClient()
  useEffect(() => setAllTriggers(all), [all])
  useEffect(() => () => setAllTriggers(null), [])
  const { shown, hubs, index } = all
  useEffect(() => {
    if (!shown) return
    const due = new Map<string, ReturnType<typeof setTimeout>>()
    const ids = new Map(hubs.map((h) => [JSON.stringify(daemonKey(h.daemon.id, 'sessions')), h.daemon.id]))
    const seen = new Map<string, readonly Session[] | undefined>()
    const cache = client.getQueryCache()
    for (const id of ids.values()) seen.set(id, client.getQueryData<Session[]>(daemonKey(id, 'sessions')))
    const stop = cache.subscribe((event) => {
      if (event.type !== 'updated' || event.action.type !== 'success') return
      const id = ids.get(event.query.queryHash)
      if (id === undefined) return
      const [before, now] = [seen.get(id), event.query.state.data as Session[]]
      if (before === now) return
      seen.set(id, now)
      if (!before || due.has(id)) return
      const { moved, ended } = differs(before, now)
      if (!moved && !ended.some((session) => index.has(`${id}/${session}`))) return
      due.set(
        id,
        setTimeout(() => {
          due.delete(id)
          void client.invalidateQueries({ queryKey: triggersKey(id) })
        }, SETTLE_MS),
      )
    })
    return () => {
      stop()
      // What was still to come is not lost as the triggers themselves change.
      for (const [id, timer] of due) {
        clearTimeout(timer)
        void client.invalidateQueries({ queryKey: triggersKey(id) })
      }
    }
  }, [shown, hubs, index, client])
}
