import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import type { ReactNode } from 'react'
import { describe, expect, it } from 'vitest'
import { PendingActionCard } from '@/features/approval/components/pending-action-card'
import { HeldInputControls } from '@/features/terminal/components/held-input-controls'
import type { PendingAction, Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { addDaemon, wrapper } from '@/test/render'
import { server } from '@/test/server'
import { SessionHeader } from './session-header'
import { SessionListRow } from './session-list-row'

// A Claude Code dialog muxtower knows only as one (made-up session): its title is the detail.
const pending: PendingAction = {
  state: 'needs_answer',
  kind: 'dialog',
  sender: null,
  detail: 'Resume this conversation?',
  tool_name: null,
  recommended: null,
  questions: [],
  options: [
    { key: '1', label: 'Resume' },
    { key: '2', label: 'Start a new conversation' },
  ],
}
const daemon = { id: 'd1', name: 'hub', url: 'http://hub.test', token: 't' } as Daemon
const session = {
  id: 's1',
  name: 'Plan the launch',
  runtime: 'claude-code',
  runtime_label: 'Claude Code',
  cwd: '/home/me/projects/web',
  source: 'launched',
  machine: 'hub',
  state: 'needs_answer',
  needs_attention: true,
  pending,
  notify: 'all',
  capabilities: {},
  updated_at: '2026-11-01T10:00:00Z',
} as unknown as Session

function renderRouted(node: ReactNode) {
  const root = createRootRoute({ component: () => node })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
}

describe('a session waiting on a Claude Code dialog', () => {
  it('says so in its row, with the dialog’s title', async () => {
    renderRouted(<SessionListRow entry={{ key: 'd1/s1', daemon, session }} />)
    expect(await screen.findByText('Waiting on a Claude Code dialog: Resume this conversation?')).toBeInTheDocument()
  })

  it('from a daemon too old to send runtime_label, names the runtime instead', async () => {
    const { runtime_label: _, ...older } = session
    renderRouted(<SessionListRow entry={{ key: 'd1/s1', daemon, session: older as Session }} />)
    expect(await screen.findByText('Waiting on a claude-code dialog: Resume this conversation?')).toBeInTheDocument()
  })

  it('says so in its header badge', async () => {
    renderRouted(<SessionHeader daemonId="d1" session={session} />)
    expect(await screen.findByText('In a dialog')).toBeInTheDocument()
    expect(screen.queryByText('Has a question')).toBeNull()
  })

  it('shows the dialog’s title and its choices, and Esc as a key, not as Deny', () => {
    const { id } = addDaemon()
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={pending} agent="Claude Code" />
      </Wrapper>,
    )
    expect(screen.getByText('Waiting on a Claude Code dialog')).toBeInTheDocument()
    expect(screen.getByText('Resume this conversation?')).toBeInTheDocument()
    // Each choice numbered, as on screen (its digit picks it where the prompt is docked).
    expect(screen.getAllByRole('button').map((b) => b.textContent?.trim())).toEqual(['1Resume', '2Start a new conversation', 'Esc'])
    expect(screen.getByRole('button', { name: 'Esc' })).toHaveAccessibleDescription('Sends Esc to the agent')
  })

  it('without choices on screen, points at the screen', () => {
    const { id } = addDaemon()
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={{ ...pending, options: [], detail: null }} agent="Claude Code" />
      </Wrapper>,
    )
    expect(screen.getByText('Waiting on a Claude Code dialog')).toBeInTheDocument()
    expect(screen.getByText('Answer it on the screen, with the keys there.')).toBeInTheDocument()
  })
})

it.each([
  [true, 'Type the code in the message box and send'],
  [false, 'Type your answer in the message box and send'],
])('points a text dialog to the message box (login: %s)', (login, copy) => {
  const { id } = addDaemon()
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <PendingActionCard daemonId={id} sessionId="s1" pending={{ ...pending, options: [], takes_text: true, login }} />
    </Wrapper>,
  )
  expect(screen.getByText(copy)).toBeInTheDocument()
})

it('shows held inputs, types one into the dialog, and cancels the other', async () => {
  const { id, url } = addDaemon()
  const resolved: string[] = []
  server.use(
    http.post(`${url}/v1/sessions/s1/held-inputs/:id/type-now`, ({ params }) => {
      resolved.push(`typed ${params.id}`)
      return new HttpResponse(null, { status: 204 })
    }),
    http.delete(`${url}/v1/sessions/s1/held-inputs/:id`, ({ params }) => {
      resolved.push(`cancelled ${params.id}`)
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const Wrapper = wrapper()
  const view = (held_inputs: Session['held_inputs'], login_input_notice_id: string | null = null) => (
    <Wrapper>
      <HeldInputControls daemonId={id} session={{ ...session, held_inputs, login_input_notice_id }} />
    </Wrapper>
  )
  const { rerender } = render(
    view([
      { id: 'first', delivery: 'auto', kind: 'dialog', late: false, box_unseen: false },
      { id: 'second', delivery: 'owner', kind: 'dialog', late: false, box_unseen: false },
    ]),
  )
  expect(screen.getByText('Message 1 held for a dialog')).toBeInTheDocument()
  expect(screen.getByText('Message 2 held for a dialog · waiting for you')).toBeInTheDocument()
  fireEvent.click(screen.getAllByRole('button', { name: 'Type it into the dialog now' })[0]!)
  await waitFor(() => expect(resolved).toEqual(['typed first']))
  rerender(view([{ id: 'second', delivery: 'owner', kind: 'dialog', late: false, box_unseen: false }]))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  await waitFor(() => expect(resolved).toEqual(['typed first', 'cancelled second']))
  rerender(view([], 'discard'))
  expect(screen.getByText('A message held during a login was not sent')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Type it into the dialog now' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss login notice' }))
  expect(screen.queryByText('A message held during a login was not sent')).toBeNull()
  rerender(view([], 'another-discard'))
  expect(screen.getByText('A message held during a login was not sent')).toBeInTheDocument()
  rerender(
    <Wrapper>
      <HeldInputControls daemonId={id} session={{ ...session, held_inputs: [], held_not_sent: 2 }} />
    </Wrapper>,
  )
  expect(screen.getByText('2 held messages were not sent: the session was archived first')).toBeInTheDocument()
})

it('one whose picture is gone or cannot be read says so, and never that it only waits', () => {
  const { id } = addDaemon()
  const Wrapper = wrapper()
  const view = (kind: 'dialog' | 'first', picture_trouble: 'missing' | 'unreadable') => (
    <Wrapper>
      <HeldInputControls
        daemonId={id}
        session={{ ...session, held_inputs: [{ id: 'm1', delivery: 'owner', kind, late: false, box_unseen: false, picture_trouble }] }}
      />
    </Wrapper>
  )
  const { rerender } = render(view('dialog', 'missing'))
  expect(screen.getByText('Message not sent · a picture of it is gone or damaged: cancel it and send it again')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeInTheDocument()
  rerender(view('first', 'unreadable'))
  expect(screen.getByText('First message not sent · a picture of it cannot be read on its machine now: tried again')).toBeInTheDocument()
})

it('a first message held for its agent says so, is sent as any message, and its cancel says what goes', async () => {
  const { id, url } = addDaemon()
  server.use(
    http.post(`${url}/v1/sessions/s1/held-inputs/m1/type-now`, () =>
      HttpResponse.json({ detail: 'a dialog shows: answer it first' }, { status: 409 }),
    ),
  )
  const Wrapper = wrapper()
  const view = (delivery: 'auto' | 'owner', late: boolean) => (
    <Wrapper>
      <HeldInputControls
        daemonId={id}
        session={{ ...session, pending: null, held_inputs: [{ id: 'm1', kind: 'first', delivery, late, box_unseen: false }] }}
      />
    </Wrapper>
  )
  const { rerender } = render(view('auto', false))
  expect(screen.getByText('First message waits until the agent is ready')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Cancel and delete its text and pictures' })).toBeEnabled()
  rerender(view('auto', true))
  expect(screen.getByText('First message still waits: the agent is not ready yet')).toBeInTheDocument()
  rerender(view('owner', false))
  expect(screen.getByText('First message not sent · waiting for you')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Send' })) // no dialog needed; the daemon's refusal shows
  expect(await screen.findByText('a dialog shows: answer it first')).toBeInTheDocument()
})

it('offers Send now for a held message once its dialog is gone, only where it waits for the owner', async () => {
  const { id, url } = addDaemon()
  const asked: string[] = []
  server.use(
    http.post(`${url}/v1/sessions/s1/held-inputs/m1/:act`, ({ params }) => {
      asked.push(`${params.act}`)
      return HttpResponse.json({ detail: 'it shows a dialog: answer that first' }, { status: 409 })
    }),
  )
  const Wrapper = wrapper()
  const view = (over: Partial<Session>, delivery: 'auto' | 'owner', text?: string | null) => (
    <Wrapper>
      <HeldInputControls
        daemonId={id}
        session={{ ...session, ...over, held_inputs: [{ id: 'm1', kind: 'dialog', delivery, late: false, box_unseen: false, text }] }}
      />
    </Wrapper>
  )
  const idle: Partial<Session> = { state: 'idle', needs_attention: false, pending: null }
  const typeIt = () => screen.queryByRole('button', { name: 'Type it into the dialog now' })
  const sendNow = () => screen.queryByRole('button', { name: 'Send now' })

  const { rerender } = render(view({}, 'owner', 'also do X'))
  expect([typeIt(), sendNow()]).toEqual([expect.anything(), null]) // the dialog is up
  expect(typeIt()).toBeEnabled()
  expect(screen.getByText('also do X')).toBeInTheDocument()

  rerender(view(idle, 'auto', 'also do X')) // goes in by itself
  expect(sendNow()).toBeNull()
  rerender(view(idle, 'owner')) // a daemon from before the Send
  expect(sendNow()).toBeNull()
  expect(typeIt()).toBeDisabled()

  // A failed turn is no dialog, though it has its `pending`.
  rerender(view({ state: 'error', pending: { ...pending, state: 'error', options: [] } }, 'owner', null))
  expect(sendNow()).toBeEnabled()

  rerender(view(idle, 'owner', 'also do X'))
  expect(screen.getByText('Message held for a dialog that is gone · waiting for you')).toBeInTheDocument()
  expect(typeIt()).toBeNull()
  fireEvent.click(sendNow()!)
  expect(await screen.findByText('it shows a dialog: answer that first')).toBeInTheDocument()
  expect(asked).toEqual(['send'])
})
