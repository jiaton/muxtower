import { useMutation, useQueryClient } from '@tanstack/react-query'
import { X } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ink, look } from '@/components/ui/intents'
import { useAnswerState, useSkipQuestion } from '@/features/approval/api/use-approval'
import { DIALOG_STATES } from '@/lib/agent-state'
import { check, isBoxUnseen } from '@/lib/api/client'
import type { HeldInput, Session } from '@/lib/api/types'
import { continuesOf, waitsForHeld } from '@/lib/continues'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { useDismissedAlerts } from '@/lib/dismissed-alerts'
import { daemonKey } from '@/lib/query'

type Act = 'type-now' | 'send' | 'cancel'

/** A dialog or the agent's own panel is up: what is typed lands in it. A failed turn has its `pending` too, and none. */
const dialogUp = ({ state, pending }: Session) => DIALOG_STATES.has(state) || (!!pending && pending.state !== 'error')

/** What it waits for by itself, when that is an input box that cannot be seen: another view of the agent's, or a
 *  draft taller than its screen. */
const UNSEEN = 'waits until the agent’s input box shows: look at its terminal'

/** Its pictures, when it cannot go because of them: it never goes without. */
const TROUBLE = {
  missing: 'a picture of it is gone or damaged: cancel it and send it again',
  unreadable: 'a picture of it cannot be read on its machine now: tried again',
}

const dialogWords = ({ delivery, box_unseen, picture_trouble }: HeldInput, number: number | null, gone: boolean) => {
  const which = number ? `Message ${number}` : 'Message'
  if (picture_trouble) return `${which} not sent · ${TROUBLE[picture_trouble]}`
  if (box_unseen) return `${which} ${UNSEEN}`
  return `${which} held for a dialog${gone ? ' that is gone' : ''}${delivery === 'owner' ? ' · waiting for you' : ''}`
}

/** A session's first message with pictures, held until its agent has an input box to take it. */
const firstWords = ({ delivery, late, box_unseen, picture_trouble }: HeldInput) =>
  picture_trouble
    ? `First message not sent · ${TROUBLE[picture_trouble]}`
    : delivery === 'owner'
      ? 'First message not sent · waiting for you'
      : late && box_unseen
        ? `First message ${UNSEEN}`
        : late
          ? 'First message still waits: the agent is not ready yet'
          : 'First message waits until the agent is ready'

export function HeldInputControls({ daemonId, session }: { daemonId: string; session: Session }) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  const resolve = useMutation({
    mutationFn: async ({ id, act, boxUnseenOk }: { id: string; act: Act; boxUnseenOk?: boolean }) => {
      const path = { session_id: session.id, input_id: id }
      const params = { path, query: boxUnseenOk ? { box_unseen_ok: true } : {} }
      if (act === 'type-now') check(await client!.POST('/v1/sessions/{session_id}/held-inputs/{input_id}/type-now', { params }))
      else if (act === 'send') check(await client!.POST('/v1/sessions/{session_id}/held-inputs/{input_id}/send', { params }))
      else check(await client!.DELETE('/v1/sessions/{session_id}/held-inputs/{input_id}', { params: { path } }))
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
  const { pending } = session
  const skip = useSkipQuestion(daemonId, session.id, pending)
  const answer = useAnswerState(daemonId, session.id, pending) // the question's card, or this button: one at a time
  const asked = pending?.can_skip ? pending.request_id : null // of the question drawn here, whatever has come up since
  const busy = !client || session.offline || resolve.isPending || skip.isPending
  const act = (variables: NonNullable<typeof resolve.variables>) => {
    skip.reset()
    resolve.mutate(variables)
  }
  const error = resolve.error ?? skip.error
  const held = session.held_inputs ?? []
  const dialog = dialogUp(session)
  const limit = continuesOf(session)
  const holdsUp = !!limit && waitsForHeld(limit) // the resume after a usage limit, whose own card has a Cancel
  const notice = `login-input:${daemonId}/${session.id}/${session.login_input_notice_id ?? ''}`
  const dismissed = useDismissedAlerts((s) => s.keys.includes(notice))
  const showNotice = session.login_input_notice_id && !dismissed
  const notSent = session.held_not_sent ?? 0
  if (!showNotice && !held.length && !notSent && !error) return null
  return (
    <div className={`${look.bar.bottom} flex shrink-0 flex-col gap-2 px-3 py-2`}>
      {showNotice ? (
        <Banner
          tone="info"
          action={
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label="Dismiss login notice"
              onClick={() => useDismissedAlerts.getState().dismiss(notice)}
            >
              <X aria-hidden />
            </Button>
          }
        >
          A message held during a login was not sent
        </Banner>
      ) : null}
      {notSent ? (
        <Banner tone="info">
          {notSent === 1
            ? 'A held message was not sent: the session was archived first'
            : `${notSent} held messages were not sent: the session was archived first`}
        </Banner>
      ) : null}
      {held.map((item, index) => {
        const { id } = item
        const first = item.kind === 'first'
        // Its dialog is gone, and it does not go by itself. A daemon that says nothing of `text` has no such Send.
        const sendable = !first && !dialog && item.delivery === 'owner' && item.text !== undefined
        return (
          <div key={id} className="flex flex-wrap items-center gap-2">
            <p className={ink.hint}>{first ? firstWords(item) : dialogWords(item, held.length > 1 ? index + 1 : null, sendable)}</p>
            {item.text ? <p className={`${ink.quiet} w-full truncate`}>{item.text}</p> : null}
            <Button
              size="sm"
              variant="outline"
              // A first message's Send is the ordinary one: the daemon refuses it while a dialog shows, and says so.
              disabled={busy || (!first && !sendable && (!dialog || pending?.login === true))}
              onClick={() => act({ id, act: sendable ? 'send' : 'type-now' })}
            >
              {first ? 'Send' : sendable ? 'Send now' : 'Type it into the dialog now'}
            </Button>
            {asked && !first && item.delivery === 'owner' ? (
              <Button
                size="sm"
                variant="outline"
                disabled={busy || answer.under}
                onClick={() => {
                  if (answer.isUnder()) return
                  resolve.reset()
                  skip.mutate({ id, asked })
                }}
              >
                Skip question and send
              </Button>
            ) : null}
            <Button
              size="sm"
              variant="ghost"
              disabled={busy}
              aria-label={holdsUp && !first ? ['Drop the message', item.text].filter(Boolean).join(': ') : undefined}
              onClick={() => act({ id, act: 'cancel' })}
            >
              {first ? 'Cancel and delete its text and pictures' : holdsUp ? 'Drop' : 'Cancel'}
            </Button>
          </div>
        )
      })}
      {error ? (
        <Banner
          tone="error"
          action={
            isBoxUnseen(resolve.error) && resolve.variables && held.some((item) => item.id === resolve.variables.id) ? (
              <Button size="xs" variant="outline" onClick={() => act({ ...resolve.variables, boxUnseenOk: true })}>
                Send anyway
              </Button>
            ) : undefined
          }
        >
          {error.message}
        </Banner>
      ) : null}
    </div>
  )
}
