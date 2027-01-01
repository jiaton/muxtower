import type { Trigger } from '@/lib/api/types'

const live = (t: Trigger) => !!t.plan && !t.plan.ended && t.approval.state !== 'rejected'

/** What becomes of its timers as the concierge (`sessionId`) is switched off: its own end, those it set for other sessions
 *  go on. Empty where it has neither. */
export function afterConcierge(triggers: readonly Trigger[], sessionId: string | null): string {
  const timers = triggers.filter(live)
  const others = timers.filter((t) => t.origin?.concierge).length
  const own = timers.filter(
    (t) => t.origin?.kind === 'agent' && !t.origin.concierge && !!sessionId && t.origin.session_id === sessionId,
  ).length
  return [
    own === 1 ? 'Its own timer ends.' : own ? `Its own ${own} timers end.` : '',
    others === 1
      ? 'The one it set for another session goes on; see Triggers.'
      : others
        ? `The ${others} it set for other sessions go on; see Triggers.`
        : '',
  ]
    .filter(Boolean)
    .join(' ')
}
