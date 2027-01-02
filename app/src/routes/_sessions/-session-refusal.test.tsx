import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeAll, expect, it, vi } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import { refusalKey, useRefusals } from '@/features/approval/model/refusal'
import { useSessionViews } from '@/features/sessions/store'
import type { PendingAction, Session } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { daemonKey } from '@/lib/query'
import { SIDEBAR_QUERY, SPLIT_QUERY } from '@/lib/use-media-query'
import { addDaemon, preloadRoute } from '@/test/render'
import { drawRowRequests } from '@/test/row-requests'
import { DAEMON_URL, server } from '@/test/server'
import { Route as Layout } from '../_sessions'
import { Route } from './d.$daemonId.s.$sessionId'

// An answer whose request is not the one waiting is refused, and the owner sees that, and the new one, where they tapped.

vi.mock('@/features/terminal/components/terminal-view', () => ({ TerminalView: () => null }))

beforeAll(async () => {
  await preloadRoute(Route)
  await preloadRoute(Layout)
}, 60_000)
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  useRefusals.setState({ of: {} })
})

const asks = (request_id: string, detail: string): PendingAction => ({
  state: 'needs_permission',
  tool_name: 'Bash',
  detail,
  request_id,
  recommended: '1',
  options: [
    { key: '1', label: 'Yes' },
    { key: '3', label: 'No' },
  ],
})
const FIRST = asks('r1', 'make build')
const SECOND = asks('r2', 'make test')
const CHANGED = 'The request changed. Nothing was approved. This is the new one.'
const GONE = 'Already answered. Nothing was sent.'

/** The session open, or beside its list (`list`), with FIRST asked; the daemon answers only what waits there. */
async function open(name: string, { terminal = false, list = false } = {}) {
  if (list) {
    drawRowRequests()
    const wide = [SPLIT_QUERY, SIDEBAR_QUERY]
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: wide.includes(query),
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }))
  }
  const base = wholeSession({ id: name, name: 'Tidy the tests', cwd: '/work', state: 'idle' })
  const idle: Session = { ...base, capabilities: { ...base.capabilities, screen: terminal, conversation: true } }
  const waiting = (pending: PendingAction | null): Session =>
    pending ? { ...idle, state: pending.state, needs_attention: true, needs_you: true, pending } : idle
  let there: PendingAction | null = FIRST
  const answered: unknown[] = []
  const answer = (way: string) =>
    http.post(`${DAEMON_URL}/v1/sessions/${name}/${way}`, async ({ request }) => {
      const body = (await request.json()) as { expected?: string }
      if (body.expected !== there?.request_id)
        return HttpResponse.json({ detail: 'that request is not the one waiting now', code: 'request_changed' }, { status: 409 })
      answered.push({ way, ...body })
      return HttpResponse.json({ session_id: name, state: 'busy', option: null })
    })
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([waiting(there)])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({})),
    http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ features: {} })),
    http.post(`${DAEMON_URL}/v1/sessions/${name}/read`, () => new HttpResponse(null, { status: 204 })),
    http.get(`${DAEMON_URL}/v1/sessions/${name}/conversation`, () => HttpResponse.json({ session_id: name, latest_seq: 0, items: [] })),
    answer('approve'),
    answer('deny'),
  )
  const daemon = addDaemon()
  useSessionViews.getState().setView(`${daemon.id}/${name}`, terminal ? 'terminal' : 'conversation')
  const root = createRootRoute()
  const layout = createRoute({ getParentRoute: () => root, id: '_sessions', component: list ? Layout.options.component : undefined })
  const page = createRoute({ getParentRoute: () => layout, path: 'd/$daemonId/s/$sessionId', component: Route.options.component })
  const router = createRouter({
    routeTree: root.addChildren([layout.addChildren([page])]),
    history: createMemoryHistory({ initialEntries: [`/d/${daemon.id}/s/${name}`] }),
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router as never} />
    </QueryClientProvider>,
  )
  const docked = await screen.findByRole('region', { name: 'Needs you' }, { timeout: 10_000 })
  /** Answered elsewhere: the daemon knows, this list not yet. */
  const becomes = (next: PendingAction | null) => void (there = next)
  const told = (next: PendingAction | null) =>
    act(async () => {
      there = next
      client.setQueryData(daemonKey(daemon.id, 'sessions'), [waiting(next)])
      await new Promise((done) => setTimeout(done))
    })
  const row = () => docked.ownerDocument.querySelector<HTMLElement>('[data-session-answer]')!
  return { becomes, told, answered, row }
}

const sheet = () => screen.getByRole('region', { name: 'Needs you' })
const button = (within_: HTMLElement, name: string | RegExp) => within(within_).getByRole('button', { name })

it.each([
  ['the conversation', false],
  ['the terminal', true],
])('over %s: the words, and the new request in the place of the old, its buttons ready a moment later', async (_, terminal) => {
  const { becomes, answered } = await open(terminal ? 'bar' : 'sheet', { terminal })
  becomes(SECOND)
  fireEvent.click(button(sheet(), /Yes/))
  expect(await screen.findByText(CHANGED)).toBeVisible()
  expect(within(sheet()).getByText(CHANGED)).toBeVisible()
  if (!terminal) expect(within(sheet()).getByText('make test')).toBeVisible()
  expect(button(sheet(), /Yes/)).toBeDisabled()
  expect(button(sheet(), /Deny/)).toBeDisabled()
  fireEvent.click(button(sheet(), /Yes/))
  await waitFor(() => expect(button(sheet(), /Yes/)).toBeEnabled())
  expect(answered).toEqual([])
  fireEvent.click(button(sheet(), /Yes/))
  await waitFor(() => expect(answered).toEqual([{ way: 'approve', option: '1', expected: 'r2' }]))
  expect(screen.queryByText(CHANGED)).toBeNull() // the next answer ends them
})

it('a digit takes nothing of the new one at first', async () => {
  const { told, answered } = await open('digit')
  await told(SECOND)
  fireEvent.keyDown(document.body, { key: '1' })
  await waitFor(() => expect(button(sheet(), /Yes/)).toBeEnabled())
  expect(answered).toEqual([])
})

it('a no says that nothing was declined; with nothing waiting any more it says so over the message box', async () => {
  const { becomes, told } = await open('deny')
  becomes(SECOND)
  fireEvent.click(button(sheet(), /Deny/))
  expect(await screen.findByText('The request changed. Nothing was declined. This is the new one.')).toBeVisible()
  await waitFor(() => expect(button(sheet(), /Deny/)).toBeEnabled())
  await told(null)
  expect(screen.queryByRole('region', { name: 'Needs you' })).toBeNull()
  expect(screen.getByText(GONE)).toBeVisible()
  await told(FIRST)
  expect(button(sheet(), /Yes/)).toBeEnabled() // it comes where none was
})

it('in the list, in the row it was tapped in', async () => {
  const { becomes, told, answered, row } = await open('row', { list: true })
  await waitFor(() => expect(row()).toBeTruthy())
  becomes(SECOND)
  fireEvent.click(button(row(), /Yes/))
  expect(await within(row()).findByText(CHANGED)).toBeVisible()
  expect(button(row(), /Yes/)).toBeDisabled()
  await waitFor(() => expect(button(row(), /Yes/)).toBeEnabled())
  await told({ ...SECOND, request_id: 'r3', recommended: null }) // one with nothing to tap in the row
  expect(within(row()).getByText(CHANGED)).toBeVisible()
  await told(null)
  expect(within(row()).getByText(GONE)).toBeVisible()
  expect(answered).toEqual([])
  act(() => useRefusals.setState({ of: {} }))
  expect(row()).toBeNull() // nothing left under it
})

it('in the list, also where the row lost its request before the refusal came', async () => {
  const { told, row } = await open('late', { list: true })
  await told(null)
  expect(row()).toBeNull()
  const refusal = { asked: FIRST, answer: 'approve' } as const
  act(() => useRefusals.getState().tell(refusalKey(useDaemonsStore.getState().daemons[0]!.id, 'late'), refusal))
  expect(within(row()).getByText(GONE)).toBeVisible()
})
