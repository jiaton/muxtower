import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ApiError, unwrap, type DaemonClient } from '@/lib/api/client'
import type { Continues } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

export interface LimitTap {
  tap: 'at' | 'now' | 'cancel'
  /** the failure it is for, as the hub named it (`Continues.failed_since`) */
  failedSince: string
}

// CONTRACT: these two calls are not in the schema yet (the hub adds them last). Once they are, this type goes and the
// client is used as it is.
type Answer = Promise<{ data?: Continues | null; error?: unknown; response: Response }>
interface ResumeCalls {
  POST(
    path: '/v1/sessions/{session_id}/resume-after-limit',
    init: { params: { path: { session_id: string } }; body: { when: 'reset' | 'now'; failed_since: string } },
  ): Answer
  DELETE(
    path: '/v1/sessions/{session_id}/resume-after-limit',
    init: { params: { path: { session_id: string }; query: { failed_since: string } } },
  ): Answer
}
const callsOf = (client: DaemonClient) => client as unknown as ResumeCalls

/** What was tapped is not so any more: another failure, or that tap is not offered now. */
const hasChanged = (error: unknown) => error instanceof ApiError && (error.conflict?.code as string | undefined) === 'limit_changed'

/** Has a session resumed after its usage limit, at the reset or now, or takes that back. What came of it is in the list, which
 *  is read again before this is done: until then the button tapped stays off. A card no longer true is no error: the list
 *  read again shows what is. */
export function useResumeLimit(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ tap, failedSince }: LimitTap) => {
      const calls = callsOf(client!)
      const path = { session_id: sessionId }
      try {
        return unwrap(
          tap === 'cancel'
            ? await calls.DELETE('/v1/sessions/{session_id}/resume-after-limit', { params: { path, query: { failed_since: failedSince } } })
            : await calls.POST('/v1/sessions/{session_id}/resume-after-limit', {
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
