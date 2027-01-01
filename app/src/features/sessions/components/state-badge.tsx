import { Badge } from '@/components/ui/badge'
import { STATE_TONE } from '@/lib/agent-state'
import type { Session } from '@/lib/api/types'
import { shownState } from '@/lib/continues'

/** A session's state (`shownState`), in its colour. */
export function StateBadge({ session }: { session: Session }) {
  const { label, tone } = shownState(session)
  return <Badge tone={STATE_TONE[tone]}>{label}</Badge>
}
