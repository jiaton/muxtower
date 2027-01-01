import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { useSessionEntries } from '@/features/sessions/hooks/use-session-entries'
import { placeOf, type SessionEntry } from '@/features/sessions/model/facets'
import { triggersKey, useAllTriggers } from './use-triggers'

/** Several changes at once (a project renamed, a team started) make one read. */
const SETTLE_MS = 500

/** What of a hub's sessions decides whom a trigger is aimed at: which there are, their roles and projects. */
const castOf = (sessions: SessionEntry[]) =>
  sessions
    .map(({ session: s }) => JSON.stringify([s.id, s.team_role ?? null, s.project ?? null, placeOf(s)]))
    .sort()
    .join()

interface Seen {
  cast: string
  busy: Set<string>
}

/**
 * Reads a hub's triggers again when its sessions say they may have changed: a session appeared, went, or changed its
 * role or project (a trigger may mean another one now), or one a trigger is aimed at ended its turn (a run may have
 * its result). Not on every session's frame; between those the list is polled (`useTriggers`).
 */
export function useFollowSessions() {
  const { daemons } = useSessionEntries()
  const { shown, index } = useAllTriggers()
  const client = useQueryClient()
  const seen = useRef(new Map<string, Seen>())
  const due = useRef(new Map<string, ReturnType<typeof setTimeout>>())
  useEffect(() => {
    for (const { daemon, sessions, isPending } of daemons) {
      if (isPending) continue
      const entries = sessions.map((session) => ({ key: `${daemon.id}/${session.id}`, daemon, session }))
      const now: Seen = {
        cast: castOf(entries),
        busy: new Set(entries.filter((e) => e.session.state === 'busy').map((e) => e.key)),
      }
      const before = seen.current.get(daemon.id)
      seen.current.set(daemon.id, now)
      if (!shown || !before || due.current.has(daemon.id)) continue
      if (before.cast === now.cast && ![...before.busy].some((key) => !now.busy.has(key) && index.has(key))) continue
      due.current.set(
        daemon.id,
        setTimeout(() => {
          due.current.delete(daemon.id)
          void client.invalidateQueries({ queryKey: triggersKey(daemon.id) })
        }, SETTLE_MS),
      )
    }
  }, [daemons, shown, index, client])
  useEffect(() => {
    const waiting = due.current
    return () => {
      for (const timer of waiting.values()) clearTimeout(timer)
      waiting.clear()
    }
  }, [])
}
