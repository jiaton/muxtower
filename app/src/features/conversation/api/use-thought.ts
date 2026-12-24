import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { unwrap } from '@/lib/api/client'
import type { ConversationItem } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

/** The whole of a thought (a `thinking` item has one line of it), asked for once it is opened. One still being
 *  written is read again as its line changes; a finished one never changes. */
export function useThought(source: { daemonId: string; sessionId: string } | undefined, item: ConversationItem, open: boolean) {
  const client = useDaemonClient(source?.daemonId ?? '')
  const thought = item.thought ?? ''
  return useQuery({
    queryKey: daemonKey(source?.daemonId ?? '', 'thinking', source?.sessionId, thought, item.status === 'running' ? item.text : null),
    enabled: open && client !== null && !!source && !!thought,
    staleTime: Infinity,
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
