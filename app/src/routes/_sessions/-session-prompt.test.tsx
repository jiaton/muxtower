import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeAll, expect, it, vi } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import { useSessionViews } from '@/features/sessions/store'
import { useLive } from '@/features/voice/live/engine'
import type { PendingAction, Session } from '@/lib/api/types'
import { daemonKey } from '@/lib/query'
import { promptArmed } from '@/test/prompt-armed'
import { addDaemon, preloadRoute } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { Route } from './d.$daemonId.s.$sessionId'

// The agent's prompt docks in the message box's place, but never over a box in use: one that comes while it
// holds a draft or takes Live's words starts aside, its line over the box; over a focused empty one it opens whole,
// the box kept under it.

vi.mock('@/features/terminal/components/terminal-view', () => ({ TerminalView: () => null }))

beforeAll(() => preloadRoute(Route), 60_000)
afterEach(() => {
  vi.restoreAllMocks()
  useLive.setState({ phase: 'off' })
})

const permission: PendingAction = {
  state: 'needs_permission',
  kind: 'tool',
  tool_name: 'Bash',
  detail: 'npm test',
  request_id: 'r1',
  options: [
    { key: '1', label: 'Yes' },
    { key: '2', label: "Yes, and don't ask again for npm commands" },
    { key: '3', label: 'No' },
  ],
}

/** The session's conversation open, idle; `ask` then brings it the prompt, as the hub's stream would. */
function open(id: string, { bare = false, side = false } = {}) {
  const base = wholeSession({ id, name: 'Tidy the tests', cwd: '/work', state: 'idle' })
  // `bare`: an agent just started, with no conversation yet: only its terminal.
  const idle: Session = {
    ...base,
    capabilities: {
      ...base.capabilities,
      ...(bare ? { screen: true, conversation: false } : {}),
      ...(side ? { side_chat: 'thread' } : {}),
    },
  }
  const approve = vi.fn()
  const typed = vi.fn()
  let now: Session = idle
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([now])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({})),
    http.post(`${DAEMON_URL}/v1/sessions/${id}/read`, () => new HttpResponse(null, { status: 204 })),
    http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ features: {} })),
    http.get(`${DAEMON_URL}/v1/sessions/${id}/conversation`, () => HttpResponse.json({ session_id: id, latest_seq: 0, items: [] })),
    http.post(
      `${DAEMON_URL}/v1/sessions/${id}/input`,
      async ({ request }) => (typed(await request.json()), new HttpResponse(null, { status: 204 })),
    ),
    http.get(`${DAEMON_URL}/v1/sessions/${id}/side-chat`, () =>
      HttpResponse.json({
        session_id: id,
        messages: [{ id: 'a', role: 'assistant', content: 'Use a queue.', created_at: '2026-11-02T09:00:01Z' }],
      }),
    ),
    http.post(`${DAEMON_URL}/v1/sessions/${id}/approve`, () => (approve(), HttpResponse.json({}))),
  )
  const daemon = addDaemon()
  useSessionViews.getState().setView(`${daemon.id}/${id}`, 'conversation')
  const root = createRootRoute()
  const layout = createRoute({ getParentRoute: () => root, id: '_sessions' })
  const page = createRoute({ getParentRoute: () => layout, path: 'd/$daemonId/s/$sessionId', component: Route.options.component })
  const router = createRouter({
    routeTree: root.addChildren([layout.addChildren([page])]),
    history: createMemoryHistory({ initialEntries: [`/d/${daemon.id}/s/${id}`] }),
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router as never} />
    </QueryClientProvider>,
  )
  const ask = (pending: PendingAction = permission, rule: string | null = null) =>
    act(async () => {
      now = { ...idle, state: pending.state, needs_attention: true, needs_you: true, pending, matched_rule: rule }
      client.setQueryData(daemonKey(daemon.id, 'sessions'), [now])
    })
  return { ask, approve, typed }
}

const box = () => screen.getByRole('textbox', { name: 'Message the agent' })
const docked = () => screen.queryByRole('region', { name: 'Needs you' })
const footerOf = (el: HTMLElement) => el.closest('footer')!

it('unused, the box gives way: the prompt docks in its place, and a digit answers it once it has shown', async () => {
  const { ask, approve } = open('calm')
  expect(await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })).toBeInTheDocument()
  await ask()
  expect(docked()).toBeInTheDocument()
  expect(footerOf(box())).toHaveClass('hidden')
  promptArmed()
  fireEvent.keyDown(document.body, { key: '1' })
  await vi.waitFor(() => expect(approve).toHaveBeenCalledTimes(1))
})

it('a prompt that comes while the box has the focus and a draft starts aside: the focus stays, a digit stays text', async () => {
  const { ask, approve } = open('typing')
  const field = await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
  act(() => field.focus())
  fireEvent.change(field, { target: { value: 'I have ' } })
  await ask()
  expect(docked()).toBeNull()
  expect(screen.getByRole('button', { name: /Back to it/ })).toBeInTheDocument()
  expect(footerOf(box())).not.toHaveClass('hidden')
  expect(box()).toHaveFocus()
  promptArmed()
  fireEvent.keyDown(box(), { key: '2' })
  fireEvent.change(box(), { target: { value: 'I have 2' } })
  fireEvent.keyDown(document.body, { key: '2' }) // nor from the page: no prompt is in front to take it
  expect(box()).toHaveValue('I have 2')
  expect(approve).not.toHaveBeenCalled()
})

it('a draft alone (the box not focused) keeps the box too', async () => {
  const { ask } = open('drafted')
  const field = await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
  fireEvent.change(field, { target: { value: 'later: the docs' } })
  act(() => field.blur())
  await ask()
  expect(docked()).toBeNull()
  expect(footerOf(box())).not.toHaveClass('hidden')
})

it('with Live on, the box stays in sight (its chip, what it hears): the prompt starts aside', async () => {
  const { ask } = open('live')
  await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
  act(() => useLive.setState({ phase: 'listening' }))
  await ask()
  expect(docked()).toBeNull()
  expect(screen.getByRole('button', { name: /Back to it/ })).toBeInTheDocument()
  expect(footerOf(box())).not.toHaveClass('hidden')
})

it('the box focused but empty: the prompt opens whole over it, and the box keeps the focus and the digits', async () => {
  const { ask, approve } = open('focused')
  const field = await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
  act(() => field.focus())
  await ask()
  expect(docked()).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Back to it/ })).toBeNull()
  expect(footerOf(box())).not.toHaveClass('hidden')
  expect(box()).toHaveFocus()
  promptArmed()
  fireEvent.keyDown(box(), { key: '2' })
  expect(approve).not.toHaveBeenCalled()
  act(() => box().blur()) // the box stays: a tap on an option never finds it moved
  expect(footerOf(box())).not.toHaveClass('hidden')
  fireEvent.click(screen.getByRole('button', { name: 'Yes' }))
  await vi.waitFor(() => expect(approve).toHaveBeenCalledTimes(1))
})

it('"Back to it" brings the prompt over the box, as asked', async () => {
  const { ask } = open('back')
  const field = await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
  fireEvent.change(field, { target: { value: 'later' } })
  await ask()
  expect(screen.getByText('· 3 options')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /Back to it/ }))
  expect(docked()).toBeInTheDocument()
})

const trust: PendingAction = {
  state: 'needs_trust',
  detail: '/srv/made-up/a-folder-with-a-long-name/shop-api',
  options: [
    { key: '1', label: 'Yes, I trust this folder' },
    { key: '2', label: 'No, exit' },
  ],
}
const code: PendingAction = { state: 'needs_answer', kind: 'dialog', takes_text: true, login: true, options: [] }

it("a side chat's answer put in the box puts the prompt over it aside, unanswered", async () => {
  const { ask, approve, typed } = open('side', { side: true })
  await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
  await ask()
  expect(footerOf(box())).toHaveClass('hidden')
  fireEvent.click(screen.getByRole('button', { name: /^Open side chat/ }))
  fireEvent.click(await screen.findByRole('button', { name: 'Send to session' }))
  fireEvent.click(screen.getByRole('button', { name: 'Close side chat' }))
  await vi.waitFor(() => expect(box()).toHaveValue('From side chat:\nUse a queue.'))
  expect(footerOf(box())).not.toHaveClass('hidden')
  expect(docked()).toBeNull()
  expect(screen.getByRole('button', { name: /Back to it/ })).toBeInTheDocument()
  expect(approve).not.toHaveBeenCalled()
  expect(typed).not.toHaveBeenCalled()
})

it.each([
  ['whose options come late', { ...trust, options: [] }, null],
  ['after a text dialog', code, null],
  ['after a login code its rule names', code, 'login-code'],
] as const)('a bar %s shuts the key pad: Enter in the empty box answers nothing', async (_, before, rule) => {
  const { ask, approve, typed } = open(`bare-${rule ?? before.state}`, { bare: true })
  await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
  await ask(before as PendingAction, rule)
  expect(docked()).toBeNull()
  expect(screen.getByRole('toolbar', { name: 'Keys' })).toBeInTheDocument() // the terminal's keys, as ever
  await ask(trust)
  expect(await screen.findByRole('region', { name: 'Needs you' })).toBeInTheDocument()
  expect(screen.queryByRole('toolbar', { name: 'Keys' })).toBeNull()
  act(() => screen.getByRole('textbox', { name: 'Message the agent' }).focus())
  promptArmed()
  for (const key of ['Enter', 'ArrowDown', 'Escape', '1'])
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Message the agent' }), { key })
  fireEvent.click(screen.getByRole('button', { name: /^Show keys/ })) // the owner's own doing: it opens, and its keys go
  fireEvent.keyDown(screen.getByRole('textbox', { name: 'Message the agent' }), { key: 'ArrowDown' })
  await vi.waitFor(() => expect(typed.mock.calls.map(([body]) => body.key)).toEqual(['Down']))
  expect(approve).not.toHaveBeenCalled()
  // Gone from the screen for a moment and back: shut again.
  await ask({ ...trust, options: [] })
  await vi.waitFor(() => expect(docked()).toBeNull())
  await ask(trust)
  await screen.findByRole('region', { name: 'Needs you' })
  expect(screen.queryByRole('toolbar', { name: 'Keys' })).toBeNull()
})

it("a trust prompt's bar names the whole folder it asks about", async () => {
  const { ask } = open('bare-path', { bare: true })
  await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
  await ask(trust)
  expect(docked()).toHaveTextContent('Trust prompt')
  expect(screen.getByText(trust.detail!)).toHaveClass('break-all')
  expect(screen.getAllByText(/a-folder-with-a-long-name/)).toHaveLength(1) // said once
})
