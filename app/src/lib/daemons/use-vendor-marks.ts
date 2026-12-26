import { queryOptions, useMutation, useQuery, useQueryClient, type Query } from '@tanstack/react-query'
import { ApiError, unwrap, type DaemonClient } from '@/lib/api/client'
import type { VendorMarks } from '@/lib/api/types'
import { daemonKey } from '@/lib/query'
import { useDaemonClient } from './use-daemon-client'

const FRESH_MS = 60_000

/** Whether a row that mounts may ask (again): after a refusal (4xx) never, after any other failure once it is as old as an
 *  answer may get. Scrolling mounts new rows even while an older or offline hub cannot answer. */
const mayAsk = ({ state: { error, errorUpdatedAt } }: Pick<Query, 'state'>) =>
  !error || (!(error instanceof ApiError && error.status < 500) && Date.now() - errorUpdatedAt >= FRESH_MS)

/** The one definition of a hub's vendor-logo query: every reader of the key (each agent mark, Settings, the
 *  first-visit prompt) takes it from here, so its options (staleTime, `mayAsk`) are the same for every
 *  observer and none of them asks again on mount what another already has, what an old hub refused, or what just failed. */
export function vendorMarksQuery(daemonId: string, client: DaemonClient | null) {
  return queryOptions({
    queryKey: daemonKey(daemonId, 'vendor-marks'),
    enabled: Boolean(daemonId && client),
    staleTime: FRESH_MS,
    retry: false,
    retryOnMount: mayAsk, // nothing loaded yet
    refetchOnMount: mayAsk, // the logos are there: a failure makes them stale at once, however new they are
    refetchOnReconnect: true,
    queryFn: async (): Promise<VendorMarks> => unwrap(await client!.GET('/v1/runtimes/marks')),
  })
}

export function useVendorMarks(daemonId: string) {
  return useQuery(vendorMarksQuery(daemonId, useDaemonClient(daemonId)))
}

export function useSetVendorMarks(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const cache = useQueryClient()
  const { queryKey } = vendorMarksQuery(daemonId, client)
  return useMutation({
    mutationFn: async (enabled: boolean) => unwrap(await client!.PUT('/v1/runtimes/marks', { body: { enabled } })),
    onSuccess: async (data) => {
      await cache.cancelQueries({ queryKey })
      cache.setQueryData(queryKey, data)
    },
  })
}
