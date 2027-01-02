import { useInfiniteQuery } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import { unwrap } from '@/lib/api/client'
import type { TriggerRun } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { runKey } from '../model/run-key'
import { useHasTimers } from './session-index'
import { triggersKey } from './use-triggers'

const PAGE = 200
const NONE: ReadonlyMap<string, TriggerRun> = new Map()

/** The runs that went into a session, as the hub has them (how each ended, whose doing it tells of), by what their messages say of them (`runKey`), as far back as `since`
 *  (when the oldest one shown came in). Empty without one, and where its hub has no timers. */
export function useRunResults(daemonId: string, sessionId: string, since: string | null) {
  const client = useDaemonClient(daemonId)
  const enabled = useHasTimers(daemonId) && client !== null && since !== null
  const { data, hasNextPage, isFetching, isError, fetchNextPage } = useInfiniteQuery({
    queryKey: [...triggersKey(daemonId), 'session-runs', sessionId],
    enabled,
    retry: false,
    refetchInterval: (query: { state: { data?: { pages: unknown[] } } }) => ((query.state.data?.pages.length ?? 0) > 1 ? false : 15_000),
    initialPageParam: undefined as number | undefined,
    queryFn: async ({ pageParam }) =>
      unwrap(await client!.GET('/v1/triggers/runs', { params: { query: { session_id: sessionId, limit: PAGE, before: pageParam } } })),
    getNextPageParam: (page) => (page.length === PAGE ? page.at(-1)!.id : undefined),
  })
  // A run's message is never older than when it was handed over.
  const oldest = data?.pages.at(-1)?.findLast((r) => r.handed_at)?.handed_at
  const more = enabled && hasNextPage && !isFetching && !isError && (!oldest || Date.parse(oldest) > Date.parse(since))
  useEffect(() => {
    if (more) void fetchNextPage()
  }, [more, fetchNextPage])
  return useMemo(() => {
    const runs = data?.pages.flat() ?? []
    return runs.length ? new Map(runs.flatMap((r) => (r.number ? [[runKey(r.name, r.number), r] as const] : []))) : NONE
  }, [data])
}
