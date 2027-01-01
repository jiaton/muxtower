import { isAssistant } from '@/features/sessions/model/facets'
import type { Session, Trigger } from '@/lib/api/types'

/** Who made it, where that was not the owner. The Concierge's for another session by the hub's word (`concierge`); its
 *  own by the session that made it, which is the one that runs now: the hub hands them on when it is started again. */
export function makerText({ origin }: Pick<Trigger, 'origin'>, sessionOf: (sessionId: string) => Session | undefined): string | null {
  if (origin?.concierge) return 'by the Concierge'
  if (origin?.kind !== 'agent') return null
  const maker = origin.session_id ? sessionOf(origin.session_id) : undefined
  return maker && isAssistant(maker) && !maker.archived_at ? 'by the Concierge' : 'by the agent'
}
