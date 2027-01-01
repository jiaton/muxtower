import type { Trigger } from '@/lib/api/types'

const live = (t: Trigger) => !!t.plan && !t.plan.ended && t.approval.state !== 'rejected'

const intoIt = (t: Trigger, sessionId: string) => t.action.kind === 'deliver' && t.session_id === sessionId

/** What becomes of its timers as the concierge (`sessionId`) is switched off: its own, which go into its own session, end;
 *  those it set for other sessions go on. Empty where it has neither: one it proposed that is only a push, or starts sessions,
 *  does not end with it. */
export function afterConcierge(triggers: readonly Trigger[], sessionId: string | null): string {
  const timers = triggers.filter(live)
  const others = timers.filter((t) => t.origin?.concierge).length
  const own = timers.filter(
    (t) => t.origin?.kind === 'agent' && !t.origin.concierge && !!sessionId && t.origin.session_id === sessionId && intoIt(t, sessionId),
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
