import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { delay, http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import { PendingActionCard } from '@/features/approval/components/pending-action-card'
import { wholeSession } from '@/fixtures/session'
import type { HeldInput, PendingAction, Session } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { HeldInputControls } from './held-input-controls'

const SKIP = 'Skip question and send'
const asks = (id: string, question: string): PendingAction => ({
  state: 'needs_answer',
  detail: null,
  tool_name: 'AskUserQuestion',
  recommended: null,
  options: [],
  request_id: id,
  can_skip: true,
  questions: [
    {
      header: null,
      question,
      multi_select: false,
      free_text: true,
      options: [
        { label: 'SQLite', description: null, preview: null },
        { label: 'Postgres', description: null, preview: null },
      ],
    },
  ],
})
const DB = asks('q-db', 'Which database should I use?')
const held: HeldInput = { id: 'h1', kind: 'dialog', delivery: 'owner', late: false, box_unseen: false, text: 'also do X' }
const waiting = (over: Partial<Session> = {}) =>
  wholeSession({
    id: 's1',
    name: 'Plan the launch',
    cwd: '/work',
    state: 'needs_answer',
    needs_attention: true,
    pending: DB,
    held_inputs: [held],
    ...over,
  })

function draw(session: Session, card = false) {
  const { id } = addDaemon()
  const Wrapper = wrapper()
  const view = (s: Session) => (
    <Wrapper>
      <HeldInputControls daemonId={id} session={s} />
      {card && s.pending ? <PendingActionCard daemonId={id} sessionId="s1" pending={s.pending} /> : null}
    </Wrapper>
  )
  const { rerender } = render(view(session))
  return (next: Session) => rerender(view(next))
}

/** The question's own Cancel, after the held message's. */
const cancelQuestion = () => screen.getAllByRole('button', { name: 'Cancel' }).at(-1)!

/** What was sent, each as "id of the message, id of the question"; answered by `answer`. */
function sends(answer: () => Response | Promise<Response> = () => new HttpResponse(null, { status: 204 })) {
  const sent: string[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/held-inputs/:id/send`, ({ params, request }) => {
      sent.push(`${params.id} ${new URL(request.url).searchParams.get('skip_question')}`)
      return answer()
    }),
  )
  return sent
}

it('sends the message in place of the question that is drawn, beside what the line had', async () => {
  const sent = sends()
  const redraw = draw(waiting())
  expect(screen.getByRole('button', { name: 'Type it into the dialog now' })).toBeEnabled()
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled()
  fireEvent.click(screen.getByRole('button', { name: SKIP }))
  await waitFor(() => expect(sent).toEqual(['h1 q-db']))
  redraw(waiting({ pending: asks('q-theme', 'Which colour theme?') }))
  await waitFor(() => expect(screen.getByRole('button', { name: SKIP })).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: SKIP }))
  await waitFor(() => expect(sent).toEqual(['h1 q-db', 'h1 q-theme']))
})

it.each<[string, Partial<Session>]>([
  ['the daemon does not say it can be', { pending: { ...DB, can_skip: null } }],
  ['the daemon is older than the word', { pending: { ...DB, can_skip: undefined } }],
  ['it has no id', { pending: { ...DB, request_id: null } }],
  ['the message goes by itself', { held_inputs: [{ ...held, delivery: 'auto' }] }],
  ['it is a first message', { held_inputs: [{ ...held, kind: 'first' }] }],
  ['the question is gone', { state: 'idle', needs_attention: false, pending: null }],
])('is not offered when %s', (_, over) => {
  draw(waiting(over))
  expect(screen.getAllByRole('button').length).toBeGreaterThan(0)
  expect(screen.queryByRole('button', { name: SKIP })).toBeNull()
})

it('says on the held line why it did not go, and not on the question', async () => {
  const why = 'The question was skipped; the message still waits for you.'
  sends(() => HttpResponse.json({ detail: why }, { status: 409 }))
  draw(waiting(), true)
  fireEvent.click(screen.getByRole('button', { name: SKIP }))
  expect(await screen.findAllByText(why)).toHaveLength(1)
  expect(screen.getByText('also do X')).toBeInTheDocument()
  // The next thing done to the message takes the words away.
  server.use(http.delete(`${DAEMON_URL}/v1/sessions/s1/held-inputs/h1`, () => new HttpResponse(null, { status: 204 })))
  fireEvent.click(screen.getAllByRole('button', { name: 'Cancel' })[0]!)
  await waitFor(() => expect(screen.queryByText(why)).toBeNull())
})

it('and the question itself are never both pressed', async () => {
  const sent = sends(async () => {
    await delay('infinite')
    return new HttpResponse(null, { status: 204 })
  })
  draw(waiting(), true)
  const button = screen.getByRole('button', { name: SKIP })
  fireEvent.click(button)
  fireEvent.click(button) // before anything is drawn anew
  await waitFor(() => expect(button).toBeDisabled())
  expect(cancelQuestion()).toBeDisabled()
  await waitFor(() => expect(sent).toEqual(['h1 q-db']))
})

it('waits while an answer from the question is under way', async () => {
  const sent = sends()
  server.use(http.post(`${DAEMON_URL}/v1/sessions/s1/deny`, () => delay('infinite')))
  draw(waiting(), true)
  fireEvent.click(cancelQuestion())
  fireEvent.click(screen.getByRole('button', { name: SKIP }))
  await waitFor(() => expect(screen.getByRole('button', { name: SKIP })).toBeDisabled())
  expect(sent).toEqual([])
})
