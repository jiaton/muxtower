import { useMutation } from '@tanstack/react-query'
import { ApiError, unwrap } from '@/lib/api/client'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'

/** A new concierge in place of the one the owner saw (`sessionId`). Refused, the one before runs on, and the hub's words
 *  say why. */
export function useRestartConcierge(daemonId: string) {
  const client = useDaemonClient(daemonId)
  return useMutation({
    mutationFn: async (sessionId: string) => {
      const answer = await client!.POST('/v1/concierge/restart', { body: { session_id: sessionId } })
      if (answer.response.status === 404) throw new ApiError(404, 'This hub needs a newer muxtower to restart it.')
      return unwrap(answer)
    },
  })
}
