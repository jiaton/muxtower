import type { PendingAction } from '@/lib/api/types'
import { refusalKey } from '../model/refusal'
import { usePromptReady } from '../hooks/use-prompt-ready'
import { QuickApproval } from './quick-approval'
import { RefusalNote } from './refusal-note'

/** Under a list's row: the quick answer to what it waits on, and for a while that the last one was refused, also when
 *  nothing waits any more (`pending` null). */
export function RowAnswer({
  daemonId,
  sessionId,
  pending,
  replace,
}: {
  daemonId: string
  sessionId: string
  pending: PendingAction | null
  replace?: boolean
}) {
  const ready = usePromptReady(refusalKey(daemonId, sessionId), pending)
  return (
    <div data-session-answer className="flex flex-col gap-2">
      <RefusalNote daemonId={daemonId} sessionId={sessionId} pending={pending} place="row" />
      {pending ? <QuickApproval daemonId={daemonId} sessionId={sessionId} pending={pending} ready={ready} replace={replace} /> : null}
    </div>
  )
}
