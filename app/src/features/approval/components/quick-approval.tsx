import { Check, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import type { PendingAction } from '@/lib/api/types'
import { useAnswerState, useApprove, useDeny } from '../api/use-approval'
import { ink } from '@/components/ui/intents'

/** For a list row: approve with the usual choice, or deny, without opening the session. Only when there
 *  is a usual choice (permission prompts); a question needs the session open. `ready`: `usePromptReady`. */
export function QuickApproval({
  daemonId,
  sessionId,
  pending,
  ready = true,
}: {
  daemonId: string
  sessionId: string
  pending: PendingAction
  ready?: boolean
}) {
  const approve = useApprove(daemonId, sessionId, pending)
  const deny = useDeny(daemonId, sessionId, pending)
  const { under: busy, isUnder, error } = useAnswerState(daemonId, sessionId, pending)
  const choice = pending.options?.find((o) => o.key === pending.recommended)
  if (!choice || pending.more_choices) return null // never picked for the owner from a part of the list
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button
        size="sm"
        variant="approve"
        disabled={busy || !ready}
        onClick={() => !isUnder() && approve.mutate(choice.key)}
        className="max-w-full"
      >
        <Check /> <span className="truncate">{choice.label}</span>
      </Button>
      {pending.can_deny === false ? null : (
        <Button size="sm" variant="outline" disabled={busy || !ready} onClick={() => !isUnder() && deny.mutate()}>
          <X /> Deny
        </Button>
      )}
      {error ? <span className={ink.noteDanger}>{error.message}</span> : null}
    </div>
  )
}
