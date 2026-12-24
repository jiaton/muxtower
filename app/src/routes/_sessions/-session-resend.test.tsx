import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeAll, expect, it, vi } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import { useSessionViews } from '@/features/sessions/store'
import { useDaemonsStore } from '@/lib/daemons/store'
import { useOutbox } from '@/lib/outbox'
import { addDaemon, preloadRoute } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { Route } from './d.$daemonId.s.$sessionId'

vi.mock('@/features/terminal/components/terminal-view', () => ({ TerminalView: () => null }))
beforeAll(() => preloadRoute(Route), 60_000)
afterEach(() => {
  vi.unstubAllGlobals()
  useOutbox.setState({ sent: {} })
})

/** The session's page, with a message that failed; `read`: whether its conversation can be. */
function open(read = true) {
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => undefined }))
  const session = wholeSession({ id: 's1', name: 'Tidy the tests', cwd: '/work', state: 'idle' })
  const typed = vi.fn()
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([session])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({})),
    http.post(`${DAEMON_URL}/v1/sessions/s1/read`, () => new HttpResponse(null, { status: 204 })),
    http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ features: {} })),
    http.get(`${DAEMON_URL}/v1/sessions/s1/conversation`, () =>
      read ? HttpResponse.json({ session_id: 's1', latest_seq: 0, items: [] }) : HttpResponse.json({ detail: 'gone' }, { status: 500 }),
    ),
    http.post(
      `${DAEMON_URL}/v1/sessions/s1/input`,
      async ({ request }) => (typed(await request.json()), new HttpResponse(null, { status: 204 })),
    ),
  )
  const daemon = addDaemon()
  const key = `${daemon.id}/s1`
  useSessionViews.getState().setView(key, 'conversation')
  const { add, fail } = useOutbox.getState()
  const images = [{ id: 'p1', blob: new Blob(['png'], { type: 'image/png' }), type: 'image/png' as const }]
  fail(key, add(key, 'look', -1, false, false, { images, files: ['plan.pdf'], attachments: ['0a1b2c3d'] }), 'No answer from the daemon')

  const root = createRootRoute()
  const layout = createRoute({ getParentRoute: () => root, id: '_sessions' })
  const page = createRoute({ getParentRoute: () => layout, path: 'd/$daemonId/s/$sessionId', component: Route.options.component })
  const router = createRouter({
    routeTree: root.addChildren([layout.addChildren([page])]),
    history: createMemoryHistory({ initialEntries: [`/d/${daemon.id}/s/s1`] }),
  })
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RouterProvider router={router as never} />
    </QueryClientProvider>,
  )
  const pairAgain = () => useDaemonsStore.getState().update(daemon.id, { token: 'another pairing' })
  return { key, typed, pairAgain }
}

const png = () => [{ id: 'p1', blob: new Blob(['png'], { type: 'image/png' }), type: 'image/png' as const }]
const filed = { files: ['plan.pdf'], attachments: ['0a1b2c3d'] }

/** Every picture's read waits until `finish`, as a large one's does. */
function slowReads() {
  const waiting: (() => void)[] = []
  const Real = FileReader
  vi.stubGlobal(
    'FileReader',
    class extends Real {
      override readAsDataURL(blob: Blob) {
        waiting.push(() => super.readAsDataURL(blob))
      }
    },
  )
  return { waiting, finish: () => waiting.splice(0).forEach((read) => read()) }
}

it('Retry sends a failed message again with its pictures and files', async () => {
  const { key, typed } = open()
  const retry = await screen.findByRole('button', { name: 'Retry' }, { timeout: 5000 })
  await act(async () => void fireEvent.click(retry))
  await waitFor(() =>
    expect(typed).toHaveBeenCalledWith({
      text: 'look',
      key: null,
      enter: true,
      images: [{ media_type: 'image/png', data: 'cG5n' }],
      attachments: ['0a1b2c3d'],
    }),
  )
  expect(useOutbox.getState().sent[key]).toMatchObject([{ text: 'look', files: ['plan.pdf'] }])
  expect(useOutbox.getState().sent[key]![0]!.failed).toBeUndefined()
})

it('offers Send anyway for one the input box was not seen for, and sends it with its pictures and files', async () => {
  const { key, typed } = open()
  await screen.findByRole('button', { name: 'Retry' }, { timeout: 5000 })
  expect(screen.queryByRole('button', { name: 'Send anyway' })).toBeNull()
  const [message] = useOutbox.getState().sent[key]!
  act(() => useOutbox.getState().fail(key, message!.id, 'its input box cannot be seen', true))
  await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'Send anyway' })))
  await waitFor(() => expect(typed).toHaveBeenCalledOnce())
  expect(typed.mock.calls[0]![0]).toMatchObject({ text: 'look', attachments: ['0a1b2c3d'], box_unseen_ok: true })
})

it('Retry sends the words alone once the pictures and files are gone', async () => {
  const { key, typed } = open()
  act(() => useOutbox.getState().forget((k) => k === key))
  expect(
    await screen.findByText(/its picture and file are gone: Retry sends only the words/, undefined, { timeout: 5000 }),
  ).toBeInTheDocument()
  await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'Retry' })))
  await waitFor(() => expect(typed).toHaveBeenCalledWith({ text: 'look', key: null, enter: true, images: [] }))
})

it.each([
  ['a picture', {}, 'its picture is gone: Retry sends only the words'],
  ['a picture and a file', filed, 'its picture and file are gone: Retry sends only the words'],
])('%s of an old pairing never go: paired again before Retry, or while it reads them', async (_, files, gone) => {
  const { key, typed, pairAgain } = open()
  const failed = () => {
    const { add, fail } = useOutbox.getState()
    useOutbox.setState({ sent: {} })
    fail(key, add(key, 'look', -1, false, false, { images: png(), ...files }), 'No answer from the daemon')
  }
  const retry = async () => {
    const button = await screen.findByRole('button', { name: 'Retry' }, { timeout: 5000 })
    await act(async () => void fireEvent.click(button))
  }
  const words = { text: 'look', key: null, enter: true, images: [] }
  const reads = slowReads()

  act(failed)
  await screen.findByRole('button', { name: 'Retry' }, { timeout: 5000 })
  act(pairAgain)
  await retry()
  await waitFor(() => expect(typed.mock.calls).toEqual([[words]]))
  expect(reads.waiting).toHaveLength(0)

  typed.mockClear()
  act(() => useDaemonsStore.getState().update(key.split('/')[0]!, { token: 'good' }))
  act(failed)
  await retry()
  await waitFor(() => expect(reads.waiting).toHaveLength(1))
  act(pairAgain)
  await act(async () => reads.finish())
  expect(await screen.findByText(`Not sent: ${gone}`, undefined, { timeout: 5000 })).toBeInTheDocument()
  expect(typed).not.toHaveBeenCalled()
  await retry()
  await waitFor(() => expect(typed.mock.calls).toEqual([[words]]))
})

it('offers no Retry while its conversation is not read, and keeps the message', async () => {
  const { key } = open(false)
  expect(await screen.findByText('look', undefined, { timeout: 5000 })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  expect(useOutbox.getState().sent[key]).toMatchObject([{ text: 'look', failed: 'No answer from the daemon' }])
})

it('one not delivered whose pictures and files are gone says so by Resend, which sends the words alone', async () => {
  const { key, typed } = open()
  act(() => {
    const { add, settle, forget } = useOutbox.getState()
    useOutbox.setState({ sent: {} })
    const images = [{ id: 'p1', blob: new Blob(['png'], { type: 'image/png' }), type: 'image/png' as const }]
    settle(key, add(key, 'look', -1, false, false, { images, files: ['plan.pdf'], attachments: ['0a1b2c3d'] }))
    settle(key, add(key, '', -1, false, false, { images }))
    forget((k) => k === key)
    const sent = useOutbox.getState().sent[key]!.map((m) => ({ ...m, sentAt: 0 }))
    useOutbox.setState({ sent: { [key]: sent } })
  })
  expect(
    await screen.findByText(/Not delivered · its picture and file are gone: Resend sends only the words/, undefined, { timeout: 14_000 }),
  ).toBeInTheDocument()
  expect(screen.getByText(/Not delivered · its picture is gone$/)).toBeInTheDocument()
  const resend = screen.getAllByRole('button', { name: 'Resend' })
  expect(resend).toHaveLength(1) // nothing is left of the other to send
  await act(async () => void fireEvent.click(resend[0]!))
  await waitFor(() => expect(typed).toHaveBeenCalledWith({ text: 'look', key: null, enter: true, images: [] }))
}, 20_000)
