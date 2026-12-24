import { useQuery } from '@tanstack/react-query'
import { unwrap } from '@/lib/api/client'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'
import { useDebounced } from '@/lib/use-debounced'

export const FOLDERS_DEBOUNCE_MS = 250

/** The folders on that computer matching a path being typed (`/…`, `~/…`), asked once typing pauses. `typing`: only
 *  then is anything asked. None where the hub or the computer cannot tell (an older one, a drive that hangs): the
 *  field works without them, so nothing is said. */
export function useFolders(daemonId: string, node: string | null, typed: string, typing: boolean): string[] {
  const client = useDaemonClient(daemonId)
  const settled = useDebounced(typed, FOLDERS_DEBOUNCE_MS)
  const query = useQuery<string[]>({
    queryKey: daemonKey(daemonId, 'folders', node ?? '', settled),
    enabled: typing && client !== null && settled === typed && /^[~/]/.test(typed),
    retry: false,
    staleTime: 10_000,
    // Until the answer to a longer path comes, the last one's folders on the same computer, never another's.
    placeholderData: (last, asked) => (asked?.queryKey[1] === daemonId && asked.queryKey[3] === (node ?? '') ? last : undefined),
    queryFn: async ({ signal }) =>
      unwrap(await client!.GET('/v1/folders', { params: { query: { typed: settled, ...(node ? { node } : {}) } }, signal })).folders,
  })
  return typing ? (query.data ?? []) : []
}
