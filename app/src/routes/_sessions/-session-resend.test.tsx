import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { QueryClientProvider, type QueryClient } from '@tanstack/react-query'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeAll, expect, it, vi } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import { useJump } from '@/features/conversation/jump'
import { useSessionViews } from '@/features/sessions/store'
import { useDaemonsStore } from '@/lib/daemons/store'
import { GRACE_MS, useOutbox } from '@/lib/outbox'
import { addDaemon, answered, preloadRoute, testClient } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { Route } from './d.$daemonId.s.$sessionId'

vi.mock('@/features/terminal/components/terminal-view', () => ({ TerminalView: () => null }))
beforeAll(() => preloadRoute(Route), 60_000)
afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
  useOutbox.setState({ sent: {} })
})

/** The session's page, with a message that failed, once its route is loaded and all it asks is answered; `read`:
 *  whether its conversation can be (or what is read); `before`: done just before it opens. */
async function open(read: boolean | object = true, before?: (client: QueryClient, key: string) => void) {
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
      read
        ? HttpResponse.json({ session_id: 's1', latest_seq: 0, items: [], ...(read === true ? {} : read) })
        : HttpResponse.json({ detail: 'gone' }, { status: 500 }),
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
  const client = testClient()
  before?.(client, key)
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router as never} />
    </QueryClientProvider>,
  )
  await act(() => router.load())
  await answered(client)
  await answered(client) // what was asked and answered just as the first wait ended is drawn too
  /** Clicked, and what it sends has reached the daemon. */
  const send = async (button: string) => {
    const sent = new Promise((resolve) => typed.mockImplementationOnce(resolve))
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: button }))
      await sent
    })
  }
  const pairAgain = () => useDaemonsStore.getState().update(daemon.id, { token: 'another pairing' })
  return { key, typed, send, pairAgain, client }
}

const png = () => [{ id: 'p1', blob: new Blob(['png'], { type: 'image/png' }), type: 'image/png' as const }]
const filed = { files: ['plan.pdf'], attachments: ['0a1b2c3d'] }

/** Every picture's read waits until `finish`, as a large one's does; that is done once they are read. */
function slowReads() {
  const waiting: (() => Promise<unknown>)[] = []
  const Real = FileReader
  vi.stubGlobal(
    'FileReader',
    class extends Real {
      override readAsDataURL(blob: Blob) {
        waiting.push(() => {
          const read = new Promise((resolve) => this.addEventListener('loadend', resolve))
          super.readAsDataURL(blob)
          return read
        })
      }
    },
  )
  return { waiting, finish: () => Promise.all(waiting.splice(0).map((read) => read())) }
}

it('Retry sends a failed message again with its pictures and files', async () => {
  const { key, typed, send } = await open()
  await send('Retry')
  expect(typed).toHaveBeenCalledWith({
    text: 'look',
    key: null,
    enter: true,
    images: [{ media_type: 'image/png', data: 'cG5n' }],
    attachments: ['0a1b2c3d'],
  })
  expect(useOutbox.getState().sent[key]).toMatchObject([{ text: 'look', files: ['plan.pdf'] }])
  expect(useOutbox.getState().sent[key]![0]!.failed).toBeUndefined()
})

it('offers Send anyway for one the input box was not seen for, and sends it with its pictures and files', async () => {
  const { key, typed, send } = await open()
  expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Send anyway' })).toBeNull()
  const [message] = useOutbox.getState().sent[key]!
  act(() => useOutbox.getState().fail(key, message!.id, 'its input box cannot be seen', true))
  await send('Send anyway')
  expect(typed).toHaveBeenCalledOnce()
  expect(typed.mock.calls[0]![0]).toMatchObject({ text: 'look', attachments: ['0a1b2c3d'], box_unseen_ok: true })
})

it('Retry sends the words alone once the pictures and files are gone', async () => {
  const { key, typed, send } = await open()
  act(() => useOutbox.getState().forget((k) => k === key))
  expect(screen.getByText(/its picture and file are gone: Retry sends only the words/)).toBeInTheDocument()
  await send('Retry')
  expect(typed).toHaveBeenCalledWith({ text: 'look', key: null, enter: true, images: [] })
})

it.each([
  ['a picture', {}, 'its picture is gone: Retry sends only the words'],
  ['a picture and a file', filed, 'its picture and file are gone: Retry sends only the words'],
])('%s of an old pairing never go: paired again before Retry, or while it reads them', async (_, files, gone) => {
  const { key, typed, send, pairAgain } = await open()
  const failed = () => {
    const { add, fail } = useOutbox.getState()
    useOutbox.setState({ sent: {} })
    fail(key, add(key, 'look', -1, false, false, { images: png(), ...files }), 'No answer from the daemon')
  }
  const words = { text: 'look', key: null, enter: true, images: [] }
  const reads = slowReads()

  act(failed)
  expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  act(pairAgain)
  await send('Retry')
  expect(typed.mock.calls).toEqual([[words]])
  expect(reads.waiting).toHaveLength(0)

  typed.mockClear()
  act(() => useDaemonsStore.getState().update(key.split('/')[0]!, { token: 'good' }))
  act(failed)
  await act(async () => void fireEvent.click(screen.getByRole('button', { name: 'Retry' })))
  expect(reads.waiting).toHaveLength(1)
  act(pairAgain)
  await act(() => reads.finish())
  expect(screen.getByText(`Not sent: ${gone}`)).toBeInTheDocument()
  expect(typed).not.toHaveBeenCalled()
  await send('Retry')
  expect(typed.mock.calls).toEqual([[words]])
})

it('offers no Retry while its conversation is not read, and keeps the message', async () => {
  const { key } = await open(false)
  expect(screen.getByText('look')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  expect(useOutbox.getState().sent[key]).toMatchObject([{ text: 'look', failed: 'No answer from the daemon' }])
})

it('one not delivered whose pictures and files are gone says so by Resend, which sends the words alone', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  const { key, typed, send } = await open()
  // The wait counts from when the page first saw the session idle, whenever the message was sent.
  vi.setSystemTime(Date.now() + GRACE_MS)
  await act(async () => {
    const { add, settle, forget } = useOutbox.getState()
    useOutbox.setState({ sent: {} })
    const images = [{ id: 'p1', blob: new Blob(['png'], { type: 'image/png' }), type: 'image/png' as const }]
    settle(key, add(key, 'look', -1, false, false, { images, files: ['plan.pdf'], attachments: ['0a1b2c3d'] }))
    settle(key, add(key, '', -1, false, false, { images }))
    forget((k) => k === key)
    const sent = useOutbox.getState().sent[key]!.map((m) => ({ ...m, sentAt: 0 }))
    useOutbox.setState({ sent: { [key]: sent } })
  })
  await act(() => new Promise<void>((resolve) => setTimeout(resolve))) // the page's own timer, due at once
  expect(screen.getByText(/Not delivered · its picture and file are gone: Resend sends only the words/)).toBeInTheDocument()
  expect(screen.getByText(/Not delivered · its picture is gone$/)).toBeInTheDocument()
  expect(screen.getAllByRole('button', { name: 'Resend' })).toHaveLength(1) // nothing is left of the other to send
  await send('Resend')
  expect(typed).toHaveBeenCalledWith({ text: 'look', key: null, enter: true, images: [] })
})

it('sends a message with the numbering of the conversation shown, and takes no prompt of another numbering for one', async () => {
  const { key, send } = await open({ numbering: 'first', items: [{ seq: 16, kind: 'prompt', text: 'continue' }] })
  await send('Retry')
  expect(useOutbox.getState().sent[key]).toMatchObject([{ text: 'look', afterSeq: 16, numbering: 'first' }])
  // Moved to the new numbers a moment before the items that have them are drawn.
  await act(async () => {
    const { add, settle } = useOutbox.getState()
    settle(key, add(key, 'continue', -1, false, false, undefined, 'second'))
  })
  expect(useOutbox.getState().sent[key]!.find((m) => m.text === 'continue')).toMatchObject({ numbering: 'second' })
  expect(useOutbox.getState().sent[key]!.find((m) => m.text === 'continue')!.seq).toBeUndefined()
})

/** The item a search led to, as it is outlined. */
const outlined = () => document.querySelector('[data-seq] [class*="ring-accent"]')?.closest('[data-seq]')?.textContent

it('ends a jump to an item once the conversation is numbered anew: its number is another item then', async () => {
  const said = (from: number, numbering: string) => ({
    numbering,
    items: ['Plan the launch', 'and deploy'].map((text, n) => ({ seq: from + n, kind: 'prompt', text })),
  })
  const { key, client } = await open(said(16, 'first'))
  act(() => useJump.getState().go(key, 17))
  expect(outlined()).toContain('and deploy')
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/s1/conversation`, () =>
      HttpResponse.json({ session_id: 's1', latest_seq: 18, ...said(17, 'second') }),
    ),
  )
  await act(() => client.refetchQueries({ queryKey: ['daemon', key.split('/')[0], 'conversation'] }))
  await answered(client) // and drawn
  expect(document.querySelector('[data-seq="17"]')!.textContent).toContain('Plan the launch') // the jump's number
  expect(outlined()).toBeUndefined()
  expect(useJump.getState().to).toBeNull()
  expect(screen.queryByText(/An earlier part of the conversation/)).toBeNull()
})

it.each([
  ['numbered', 'first'],
  ['never numbered otherwise', null],
])('leads to the item a search found, in a conversation kept here from before (%s) and numbered anew since', async (_, was) => {
  const items = (texts: string[]) => texts.map((text, n) => ({ seq: 16 + n, kind: 'prompt' as const, text }))
  let shown: string[] = []
  let meanwhile: string | undefined
  await open(true, (client, key) => {
    client.setQueryData(['daemon', key.split('/')[0], 'conversation', 's1'], { items: items(['Hello', 'Plan the launch']), numbering: was })
    useJump.getState().go(key, 17)
    server.use(
      http.get(`${DAEMON_URL}/v1/sessions/s1/conversation`, async () => {
        await new Promise((done) => setTimeout(done, 100)) // what is kept is drawn meanwhile
        shown = [...document.querySelectorAll('[data-seq]')].map((e) => e.textContent ?? '')
        meanwhile = outlined()
        return HttpResponse.json({ session_id: 's1', latest_seq: 18, numbering: 'stored', items: items(['Hello again', 'and deploy']) })
      }),
    )
  })
  expect(shown.join()).toContain('Plan the launch')
  if (was) expect(meanwhile).toBeUndefined() // the number is of what is not read yet
  expect(outlined()).toContain('and deploy')
  expect(useJump.getState().to?.seq).toBe(17)
})
