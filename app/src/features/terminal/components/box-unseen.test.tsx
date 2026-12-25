import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it, vi } from 'vitest'
import { FreshStartDialog } from '@/features/sessions/components/fresh-start-dialog'
import { wholeSession } from '@/fixtures/session'
import type { HeldInput } from '@/lib/api/types'
import { useOutbox } from '@/lib/outbox'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useDrafts } from '../store'
import { HeldInputControls } from './held-input-controls'
import { InputBar } from './input-bar'

// The agent's input box cannot be seen (its transcript view, a long draft): the daemon refuses, and typing all the
// same is a second, deliberate step of the owner's.
const REASON = 'its input box cannot be seen: nothing was typed'
const refuse = (code: string, detail = REASON) => HttpResponse.json({ detail, code }, { status: 409 })

beforeEach(() => {
  useDrafts.setState({ drafts: {}, quotes: {}, filled: {} })
  useOutbox.setState({ sent: {} })
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} })) // a desktop
  return () => vi.unstubAllGlobals()
})

/** The composer of a session whose daemon refuses with `code` until it is told to go ahead. */
function composer(code: string) {
  const sent: Record<string, unknown>[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/input`, async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>
      sent.push(body)
      return body.box_unseen_ok ? new HttpResponse(null, { status: 204 }) : refuse(code)
    }),
  )
  render(<InputBar daemonId={addDaemon().id} sessionId="s1" />, { wrapper: wrapper() })
  const box = screen.getByRole('textbox', { name: 'Message the agent' })
  fireEvent.change(box, { target: { value: 'what broke?' } })
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  return { sent, box }
}

it('a message to a box that cannot be seen stays, with the reason, and goes with Send anyway', async () => {
  const { sent, box } = composer('input_box_not_known')
  const anyway = await screen.findByRole('button', { name: 'Send anyway' })
  expect(screen.getByText(REASON)).toBeInTheDocument()
  expect(box).toHaveValue('what broke?')
  expect(sent[0]).not.toHaveProperty('box_unseen_ok')
  fireEvent.click(anyway)
  await waitFor(() => expect(box).toHaveValue(''))
  expect(sent.map((b) => [b.text, b.box_unseen_ok])).toEqual([
    ['what broke?', undefined],
    ['what broke?', true],
  ])
  expect(screen.queryByText(REASON)).toBeNull()
})

it('offers no Send anyway over a draft', async () => {
  composer('input_box_taken')
  expect(await screen.findByText(REASON)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Send anyway' })).toBeNull()
})

const plan = { id: 's1', name: 'Plan the launch', cwd: '/work' }
const first: HeldInput = {
  id: 'h1',
  kind: 'first',
  delivery: 'auto',
  late: true,
  box_unseen: true,
}

it('a first message says it waits for the box, and the owner can send it all the same', async () => {
  const asked: string[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/held-inputs/h1/type-now`, ({ request }) => {
      const flag = new URL(request.url).searchParams.get('box_unseen_ok')
      asked.push(flag ?? '-')
      return flag ? new HttpResponse(null, { status: 204 }) : refuse('input_box_not_known')
    }),
  )
  const session = wholeSession({ ...plan, state: 'idle', held_inputs: [first] })
  render(<HeldInputControls daemonId={addDaemon().id} session={session} />, { wrapper: wrapper() })
  expect(screen.getByText(/First message waits until the agent’s input box shows/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
  fireEvent.click(await screen.findByRole('button', { name: 'Send anyway' }))
  await waitFor(() => expect(asked).toEqual(['-', 'true']))
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Send anyway' })).toBeNull())
})

it('a message held for a dialog that is gone goes the same way', async () => {
  const asked: string[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/held-inputs/h2/send`, ({ request }) => {
      const flag = new URL(request.url).searchParams.get('box_unseen_ok')
      asked.push(flag ?? '-')
      return flag ? new HttpResponse(null, { status: 204 }) : refuse('input_box_not_known')
    }),
  )
  const held: HeldInput = { id: 'h2', kind: 'dialog', delivery: 'owner', late: false, box_unseen: false, text: 'also do X' }
  const session = wholeSession({ ...plan, state: 'idle', held_inputs: [held] })
  render(<HeldInputControls daemonId={addDaemon().id} session={session} />, { wrapper: wrapper() })
  fireEvent.click(screen.getByRole('button', { name: 'Send now' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Send anyway' }))
  await waitFor(() => expect(asked).toEqual(['-', 'true']))
})

it('a fresh start says why not, and starts once the owner goes ahead', async () => {
  const posted: (string | null)[] = []
  const flag = (request: Request) => new URL(request.url).searchParams.get('box_unseen_ok')
  const words = { session_id: 's1', message: 'Your conversation was cleared.' }
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/s1/fresh-start`, ({ request }) =>
      flag(request) ? HttpResponse.json(words) : refuse('input_box_not_known'),
    ),
    http.post(`${DAEMON_URL}/v1/sessions/s1/fresh-start`, ({ request }) => {
      posted.push(flag(request))
      return HttpResponse.json(words, { status: 202 })
    }),
  )
  const session = wholeSession({ ...plan, state: 'idle' })
  render(<FreshStartDialog daemonId={addDaemon().id} session={session} onClose={() => undefined} />, { wrapper: wrapper() })
  const dialog = await screen.findByRole('alertdialog')
  const go = within(dialog).getByRole('button', { name: /Start fresh/ })
  const ahead = await within(dialog).findByRole('button', { name: 'Go ahead anyway' })
  expect(go).toBeDisabled()
  fireEvent.click(ahead)
  await waitFor(() => expect(go).toBeEnabled())
  expect(posted).toEqual([])
  fireEvent.click(go)
  await waitFor(() => expect(posted).toEqual(['true']))
})

it('picture trouble takes precedence over the input box and distinguishes a retry from a lost picture', () => {
  const held: HeldInput[] = [
    { ...first, delivery: 'owner', picture_trouble: 'missing' },
    { ...first, id: 'h2', kind: 'dialog', picture_trouble: 'unreadable' },
  ]
  const session = wholeSession({ ...plan, state: 'idle', held_inputs: held })
  render(<HeldInputControls daemonId={addDaemon().id} session={session} />, { wrapper: wrapper() })
  expect(screen.getByText(/First message not sent .* gone or damaged: cancel it and send it again/)).toBeInTheDocument()
  expect(screen.getByText(/Message 2 not sent .* cannot be read on its machine now: tried again/)).toBeInTheDocument()
  expect(screen.queryByText(/waits until the agent’s input box shows/)).toBeNull()
})
