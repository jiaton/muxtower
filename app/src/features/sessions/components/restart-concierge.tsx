import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { useAttachmentDrafts } from '@/lib/attachment-drafts'
import { useRestartConcierge } from '../api/use-restart-concierge'

/** What a restart does, in a line: under its entry in the session's menu and its row in Settings. */
export const RESTART_HELP = 'A new conversation; its timers and the sessions it watches are kept.'

const ASKED =
  'A new conversation starts; the old one stays under Archived. Its timers and the sessions it watches are kept. What it is working on now is cut off.'

/** Restart the Concierge, asked first, wherever it is offered. `sessionId`: the one the owner saw as they asked; another
 *  device may have put a new one in its place meanwhile: the hub starts none then. Its unsent text goes along, pictures and
 *  files do not: said where there are some. */
export function RestartConciergeDialog({ daemonId, sessionId, onClose }: { daemonId: string; sessionId: string; onClose: () => void }) {
  const restart = useRestartConcierge(daemonId)
  const attached = useAttachmentDrafts((all) => {
    const draft = all.get(`${daemonId}/${sessionId}`)
    return !!draft && draft.pictures.length + draft.pending + draft.files.length > 0
  })
  return (
    <ConfirmDialog
      weight="ending"
      title="Restart the Concierge?"
      description={attached ? `${ASKED} The files attached to your unsent message are dropped.` : ASKED}
      action={<>Restart</>}
      progress={restart}
      onConfirm={() => restart.mutate(sessionId, { onSuccess: onClose })}
      onCancel={onClose}
    />
  )
}
