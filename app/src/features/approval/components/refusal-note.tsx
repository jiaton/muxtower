import { Banner } from '@/components/ui/banner'
import { ink, look } from '@/components/ui/intents'
import type { PendingAction } from '@/lib/api/types'
import { refusalKey, refusalWords, useRefusals } from '../model/refusal'

/** That the last answer was for a request no longer waiting, beside what waits now (`pending`; null: nothing): a line in
 *  a list's row, a notice in the prompt's sheet, or one of its own over the message box where no sheet is open. */
export function RefusalNote({
  daemonId,
  sessionId,
  pending,
  place,
}: {
  daemonId: string
  sessionId: string
  pending: PendingAction | null
  place: 'row' | 'sheet' | 'footer'
}) {
  const refusal = useRefusals((s) => s.of[refusalKey(daemonId, sessionId)])
  if (!refusal) return null
  const words = refusalWords(refusal, pending?.state === 'error' ? null : pending) // a failed turn asks nothing
  if (place === 'row')
    return (
      <p role="status" className={ink.noteWarning}>
        {words}
      </p>
    )
  const notice = <Banner tone="warning">{words}</Banner>
  return place === 'sheet' ? <div className="pb-3">{notice}</div> : <div className={`${look.rule.top} px-3 py-2 sm:px-4`}>{notice}</div>
}
