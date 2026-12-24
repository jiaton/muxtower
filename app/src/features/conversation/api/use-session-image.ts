import { useQuery, useQueryClient } from '@tanstack/react-query'
import { unwrap } from '@/lib/api/client'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'
import { keptIfSame } from './media-blob'

/** An image the session's conversation shows (`ConversationItem.images`), fetched with the daemon's
 *  token (an <img> could not send it). Kept until a newer reply asks again (`useRefreshFileMedia`): the agent
 *  may have written it again. */
export function useSessionImage(daemonId: string, sessionId: string, path: string, enabled = true) {
  const client = useDaemonClient(daemonId)
  const cache = useQueryClient()
  const queryKey = daemonKey(daemonId, 'image', sessionId, path)
  return useQuery<Blob>({
    queryKey,
    enabled: enabled && client !== null,
    staleTime: Infinity,
    retry: false,
    queryFn: async () =>
      keptIfSame(
        cache.getQueryData<Blob>(queryKey),
        unwrap(
          await client!.GET('/v1/sessions/{session_id}/image', {
            params: { path: { session_id: sessionId }, query: { path } },
            parseAs: 'blob',
            cache: 'no-cache', // ask the daemon each time; an older one lets the browser keep it a day
          }),
        ),
      ),
  })
}
