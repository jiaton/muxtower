import { useMutation, useQueryClient } from '@tanstack/react-query'
import { CornerDownLeft, X } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ink } from '@/components/ui/intents'
import { ApiError, check } from '@/lib/api/client'
import type { Session } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'

interface Props {
  daemonId: string
  session: Session
  writable?: boolean
}

export function UnsentNotice(props: Props) {
  const { daemonId, session } = props
  const unsent = session.unsent
  // A late response belongs to this message alone, even if the next retry is already visible.
  return unsent ? <Notice key={`${daemonId}/${session.id}/${unsent.id}`} {...props} unsent={unsent} /> : null
}

function Notice({ daemonId, session, writable = true, unsent }: Props & { unsent: NonNullable<Session['unsent']> }) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  // Older nodes do not distinguish a linked retry from a message still in the terminal.
  const terminal = unsent.linked_retry === false
  const resolve = useMutation({
    mutationFn: async (send: boolean) => {
      const params = { path: { session_id: session.id, unsent_id: unsent.id } }
      check(
        send
          ? await client!.POST('/v1/sessions/{session_id}/unsent/{unsent_id}/send', { params })
          : await client!.DELETE('/v1/sessions/{session_id}/unsent/{unsent_id}', { params }),
      )
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
  const error =
    !terminal && resolve.error instanceof ApiError && resolve.error.status === 404
      ? 'This message is no longer available to retry.'
      : resolve.error?.message
  const disabled = !client || session.offline || resolve.isPending
  return (
    <Banner
      tone="warning"
      aligned
      data-unsent
      action={
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label={terminal ? 'Leave it in the input box' : 'Dismiss'}
          disabled={disabled}
          onClick={() => resolve.mutate(false)}
        >
          <X aria-hidden />
        </Button>
      }
    >
      <span className="min-w-0 flex-1">
        {terminal
          ? 'Typed but not sent: your message is still in the agent’s input box.'
          : 'This message may already have been sent. Check the conversation before retrying.'}
        {error ? <span className={`block ${ink.quiet}`}>{error}</span> : null}
      </span>
      {writable ? (
        <Button size="xs" variant="ghost" className="h-auto px-0" disabled={disabled} onClick={() => resolve.mutate(true)}>
          <CornerDownLeft aria-hidden /> {terminal ? 'Send' : 'Retry'}
        </Button>
      ) : null}
    </Banner>
  )
}
