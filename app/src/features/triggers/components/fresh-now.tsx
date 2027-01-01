import { Eraser } from 'lucide-react'
import { ConfirmDialog, type ConfirmProgress } from '@/components/ui/confirm-dialog'
import { useSession } from '@/features/sessions/api/use-sessions'
import { useNow } from '@/lib/use-now'
import { wroteAgo } from '../model/timing'

/**
 * Asked before Run now starts a session fresh in which the owner wrote a short while ago. The hub says so (`wroteAt`, as
 * it answered), never this page's own reckoning: the page may be old. Nothing is cleared until it is confirmed.
 */
export function FreshNow({
  trigger,
  daemonId,
  sessionId,
  wroteAt,
  onlyActive,
  progress,
  onConfirm,
  onCancel,
}: {
  /** its name */
  trigger: string
  daemonId: string
  sessionId: string
  wroteAt: string
  /** its machine does not keep when the owner wrote: then it is when the session was last active */
  onlyActive: boolean
  progress: ConfirmProgress
  onConfirm: () => void
  onCancel: () => void
}) {
  const now = useNow()
  const { session } = useSession(daemonId, sessionId)
  const name = session?.name ?? 'its session'
  const ago = wroteAgo(wroteAt, now)
  return (
    <ConfirmDialog
      weight="ending"
      title={`Run ${trigger} now?`}
      description={`${onlyActive ? `${name} was last active ${ago}` : `You wrote to ${name} ${ago}`}. Start it fresh now?`}
      action={
        <>
          <Eraser /> Start fresh
        </>
      }
      progress={progress}
      onConfirm={onConfirm}
      onCancel={onCancel}
    />
  )
}
