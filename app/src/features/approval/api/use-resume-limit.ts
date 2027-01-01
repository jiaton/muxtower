import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ApiError, unwrap } from '@/lib/api/client'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

export interface LimitTap {
  tap: 'at' | 'now' | 'cancel'
  /** the failure it is for, as the hub named it (`Continues.failed_since`) */
  failedSince: string
}

/** What was tapped is not so any more: another failure, or that tap is not offered now. */
const hasChanged = (error: unknown) => error instanceof ApiError && error.conflict?.code === 'limit_changed'

/** Has a session resumed after its usage limit, at the reset or now, or takes that back. What came of it is in the list, which
 *  is read again before this is done: until then the button tapped stays off. A card no longer true is no error: the list
 *  read again shows what is. */
export function useResumeLimit(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ tap, failedSince }: LimitTap) => {
      const path = { session_id: sessionId }
      try {
        return unwrap(
          tap === 'cancel'
            ? await client!.DELETE('/v1/sessions/{session_id}/resume-after-limit', {
                params: { path, query: { failed_since: failedSince } },
              })
            : await client!.POST('/v1/sessions/{session_id}/resume-after-limit', {
                params: { path },
                body: { when: tap === 'at' ? 'reset' : 'now', failed_since: failedSince },
              }),
        )
      } catch (error) {
        if (hasChanged(error)) return null
        throw error
      }
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}
