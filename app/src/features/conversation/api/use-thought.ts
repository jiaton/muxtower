import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { ApiError, unwrap } from '@/lib/api/client'
import type { ConversationItem } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

/** How often an open thought still being written is read again. Not at each change of its line: that is up to four a
 *  second, and none at all once the line is cut short while the thought goes on. */
export const WRITTEN_MS = 2_000

/** The daemon said there is none to read: the thought is no longer kept (404), or its machine cannot tell (409). */
const noneToRead = (error: Error | null) => error instanceof ApiError && (error.status === 404 || error.status === 409)

/** The whole of a thought (a `thinking` item has one line of it), asked for once it is opened. One still being
 *  written is read again every `WRITTEN_MS`, and once more when it is finished: from then on it never changes. A read that
 *  fails on its way is tried again at the next one; none follows once there is none to read. */
export function useThought(source: { daemonId: string; sessionId: string } | undefined, item: ConversationItem, open: boolean) {
  const client = useDaemonClient(source?.daemonId ?? '')
  const thought = item.thought ?? ''
  const writing = item.status === 'running'
  return useQuery({
    queryKey: daemonKey(source?.daemonId ?? '', 'thinking', source?.sessionId, thought, writing ? 'writing' : 'whole'),
    enabled: open && client !== null && !!source && !!thought,
    staleTime: writing ? 0 : Infinity,
    refetchInterval: (query) => (writing && !noneToRead(query.state.error) ? WRITTEN_MS : false),
    retry: false,
    placeholderData: keepPreviousData,
    queryFn: async () =>
      unwrap(
        await client!.GET('/v1/sessions/{session_id}/items/{seq}/thinking', {
          params: { path: { session_id: source!.sessionId, seq: item.seq }, query: { thought } },
        }),
      ),
  })
}
