import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { shrink } from '@/features/terminal/images'
import { useAttachmentDrafts } from '@/lib/attachment-drafts'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useNewSessionPrefs } from '../store'
import { NewSessionDialog } from './new-session-dialog'

vi.mock('@/features/terminal/images', async (actual) => ({
  ...(await actual<typeof import('@/features/terminal/images')>()),
  shrink: vi.fn(),
}))

const picture = (name = 'made-up.png') => new File([name], name, { type: 'image/png' })
const sentAs = (name = 'made-up.png') => ({ media_type: 'image/png', data: btoa(name) })

beforeEach(() => {
  useNewSessionPrefs.setState({ runtime: 'claude-code' }) // not the one the test before started
  let n = 0
  URL.createObjectURL = vi.fn(() => `blob:made-up-${++n}`)
  URL.revokeObjectURL = vi.fn()
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  ) // the Headless switch's
  vi.mocked(shrink).mockImplementation(async (file) => ({ blob: file, type: 'image/png' }))
})
afterEach(() => {
  vi.mocked(shrink).mockReset()
  vi.unstubAllGlobals()
})

/** The dialog on a daemon with one agent that takes pictures and one that takes none; `answer` is what Start gets.
 *  Back once the daemon has said which agents it has, which every control for pictures waits for: a file's first answer
 *  can take over a second on a busy machine, longer than a `findBy` waits. */
async function show(answer: () => Response = () => HttpResponse.json({ id: 'new1', name: 'new1' })) {
  const sent: Record<string, unknown>[] = []
  let said = () => {}
  const agents = new Promise<void>((resolve) => (said = resolve))
  const agent = { binary: 'x', available: true, has_hooks: true, headless: false }
  server.use(
    http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ token_name: 'phone', daemon_name: 'box', default_folder: '~/projects' })),
    http.get(`${DAEMON_URL}/v1/runtimes`, () => {
      said()
      return HttpResponse.json([
        { ...agent, name: 'claude-code', label: 'Claude Code', first_images: true },
        { ...agent, name: 'plain', label: 'Plain Agent' }, // as an older daemon says it: nothing of pictures
        { ...agent, name: 'both', label: 'Both Ways', headless: true, first_images: false, first_images_headless: true },
      ])
    }),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
    http.post(`${DAEMON_URL}/v1/sessions`, async ({ request }) => {
      sent.push((await request.json()) as Record<string, unknown>)
      return answer()
    }),
  )
  const daemon = addDaemon()
  const root = createRootRoute({
    component: () => <NewSessionDialog open preset={{ daemonId: daemon.id, node: null, cwd: '/home/me/code/shop' }} trigger={<span />} />,
  })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  const Wrapper = wrapper()
  const view = render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  await agents
  return { sent, ...view }
}

const message = () => screen.getByRole('textbox', { name: /First message/ })
const paste = (...files: File[]) => act(async () => void fireEvent.paste(message(), { clipboardData: { files } }))
const start = () => fireEvent.click(screen.getByRole('button', { name: 'Start' }))

it('a pasted and a picked picture go with the first message, but for the one removed', async () => {
  const { sent } = await show()
  await screen.findByRole('button', { name: 'Add photos' })
  await paste(picture('one.png'))
  const picker = document.querySelector<HTMLInputElement>('input[data-picker="photos"]')!
  fireEvent.change(picker, { target: { files: [picture('two.png')] } })
  await screen.findByRole('img', { name: 'Picture 2' })
  fireEvent.click(screen.getByRole('button', { name: 'Remove picture 1' }))
  fireEvent.change(message(), { target: { value: 'Match this' } })
  start()
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ prompt: 'Match this', images: [sentAs('two.png')] })
  await waitFor(() => expect(useAttachmentDrafts.getState().size).toBe(0)) // started: nothing kept
})

it('a start that fails keeps the text and the pictures, and starting again sends them', async () => {
  let fail = true
  const { sent } = await show(() =>
    fail ? HttpResponse.json({ detail: 'no room on this machine' }, { status: 409 }) : HttpResponse.json({ id: 'new1', name: 'new1' }),
  )
  await screen.findByRole('button', { name: 'Add photos' })
  fireEvent.change(message(), { target: { value: 'Match this' } })
  await paste(picture())
  await screen.findByRole('img', { name: 'Picture 1' })
  start()
  expect(await screen.findByText('no room on this machine')).toBeInTheDocument()
  expect(message()).toHaveValue('Match this')
  expect(screen.getByRole('img', { name: 'Picture 1' })).toBeInTheDocument()
  fail = false
  start()
  await waitFor(() => expect(sent).toHaveLength(2))
  expect(sent[1]).toEqual(sent[0])
  expect(sent[1]).toMatchObject({ images: [sentAs()] })
})

it('without pictures the request says nothing of them: an older daemon refuses a field it does not know', async () => {
  const { sent } = await show()
  await screen.findByRole('button', { name: 'Add photos' })
  start()
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).not.toHaveProperty('images')
})

it('an agent that takes none: not offered, and the text never goes without pictures already added', async () => {
  const { sent } = await show()
  await screen.findByRole('button', { name: 'Add photos' })
  fireEvent.change(message(), { target: { value: 'Match this' } })
  await paste(picture())
  await screen.findByRole('img', { name: 'Picture 1' })
  fireEvent.click(screen.getByRole('button', { name: 'Plain Agent' }))
  expect(screen.queryByRole('button', { name: 'Add photos' })).toBeNull()
  expect(screen.getByText(/Plain Agent takes no pictures here/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Start' })).toBeDisabled()
  fireEvent.keyDown(message(), { key: 'Enter' })
  expect(sent).toHaveLength(0)
  fireEvent.click(screen.getByRole('button', { name: 'Remove the picture' }))
  start()
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ runtime: 'plain', prompt: 'Match this' })
  expect(sent[0]).not.toHaveProperty('images')
})

it('waits for a picture still being made small; one that cannot be read, or another file, says so', async () => {
  const { sent } = await show()
  await screen.findByRole('button', { name: 'Add photos' })
  let done!: (value: { blob: Blob; type: 'image/png' }) => void
  vi.mocked(shrink).mockReturnValueOnce(new Promise((resolve) => (done = resolve)))
  await paste(picture())
  expect(await screen.findByLabelText('Adding a picture')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Start' })).toBeDisabled()
  fireEvent.keyDown(message(), { key: 'Enter' })
  expect(sent).toHaveLength(0)
  await waitFor(() => expect(shrink).toHaveBeenCalled())
  await act(async () => done({ blob: picture(), type: 'image/png' }))
  expect(await screen.findByRole('img', { name: 'Picture 1' })).toBeInTheDocument()
  vi.mocked(shrink).mockRejectedValueOnce(new Error('not a picture'))
  await paste(picture('broken.png'))
  expect(await screen.findByText('Could not read that picture.')).toBeInTheDocument()
  await paste(new File(['a,b'], 'made-up.csv', { type: 'text/csv' }))
  expect(screen.queryAllByRole('img', { name: /^Picture/ })).toHaveLength(1)
})

it('offered for the way it runs: an agent that takes them only headless', async () => {
  const { sent } = await show()
  fireEvent.click(await screen.findByRole('button', { name: 'Both Ways' }))
  expect(screen.queryByRole('button', { name: 'Add photos' })).toBeNull()
  fireEvent.click(screen.getByRole('switch', { name: 'Headless' }))
  await screen.findByRole('button', { name: 'Add photos' })
  await paste(picture())
  await screen.findByRole('img', { name: 'Picture 1' })
  start()
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ runtime: 'both', headless: true, images: [sentAs()] })
})

it('the dialog gone, its pictures are let go', async () => {
  const { unmount } = await show()
  await screen.findByRole('button', { name: 'Add photos' })
  await paste(picture())
  await screen.findByRole('img', { name: 'Picture 1' })
  unmount()
  expect(useAttachmentDrafts.getState().size).toBe(0)
  expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:made-up-1')
})

it('a folder to create first: held back as Start is, then created and started with the pictures', async () => {
  let made = false
  const { sent } = await show(() =>
    made
      ? HttpResponse.json({ id: 'new1', name: 'new1' })
      : HttpResponse.json({ detail: 'the folder does not exist', code: 'directory_missing' }, { status: 409 }),
  )
  await screen.findByRole('button', { name: 'Add photos' })
  await paste(picture())
  await screen.findByRole('img', { name: 'Picture 1' })
  start()
  const create = await screen.findByRole('button', { name: 'Create and start' })
  expect(create).toBeEnabled()
  fireEvent.click(screen.getByRole('button', { name: 'Plain Agent' })) // takes no pictures: nothing can start
  expect(screen.getByRole('button', { name: 'Start' })).toBeDisabled()
  expect(create).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled()
  fireEvent.click(screen.getByRole('button', { name: 'Claude Code' }))
  expect(create).toBeEnabled()
  made = true
  fireEvent.click(create)
  await waitFor(() => expect(sent).toHaveLength(2))
  expect(sent[1]).toEqual({ ...sent[0], create_cwd: true })
  expect(sent[1]).toMatchObject({ images: [sentAs()] })
})
