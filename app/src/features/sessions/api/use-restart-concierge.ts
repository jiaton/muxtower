import { useMutation, useQueryClient } from '@tanstack/react-query'
import { carryDraft, draftKey } from '@/features/terminal/store'
import { ApiError, unwrap } from '@/lib/api/client'
import type { Session } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

/** How long the list is waited for once the new one runs: a hub that does not answer then must not hold the question. */
export const LIST_WAIT_MS = 5000

/** One took the place of another. `listed`: the app's list has it, so its page can be shown. */
export interface Restarted {
  daemonId: string
  from: string
  to: string
  listed: boolean
}
const listeners = new Set<(restarted: Restarted) => void>()
/** Told of each restart asked for here as it is done, for the page that is open then: where it was asked (a row of the list)
 *  may be gone by now, its session archived. */
export function onConciergeRestarted(listener: (restarted: Restarted) => void): () => void {
  listeners.add(listener)
  return () => void listeners.delete(listener)
}

/** A new concierge in place of the one the owner saw (`sessionId`). Refused, the one before runs on, and the hub's words
 *  say why. What was typed for the one before and not sent goes along. Under way until the list was read again: a page
 *  shows only a session that is in it. That it could not be read is no failure of the restart. */
export function useRestartConcierge(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (sessionId: string) => {
      const answer = await client!.POST('/v1/concierge/restart', { body: { session_id: sessionId } })
      if (answer.response.status === 404) throw new ApiError(404, 'This hub needs a newer muxtower to restart it.')
      return unwrap(answer)
    },
    // Here, not with the call: these run also when what asked is no longer shown.
    onSuccess: async ({ session_id: to }, from) => {
      if (to === from) return
      carryDraft(draftKey(daemonId, from), draftKey(daemonId, to))
      const queryKey = daemonKey(daemonId, 'sessions')
      await Promise.race([
        queryClient.invalidateQueries({ queryKey, exact: true }).catch(() => {}),
        new Promise((done) => setTimeout(done, LIST_WAIT_MS)),
      ])
      const listed = !!queryClient.getQueryData<Session[]>(queryKey)?.some((s) => s.id === to)
      for (const tell of listeners) tell({ daemonId, from, to, listed })
    },
  })
}
