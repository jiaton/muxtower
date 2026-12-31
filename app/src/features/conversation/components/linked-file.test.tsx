import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it, vi } from 'vitest'
import { CodeActionContext } from '@/components/ui/code-block'
import type { ConversationItem, LinkedFile } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { ConversationView } from './conversation-view'
import { ASK_OVER_BYTES } from './linked-file'

const TAG = 'a'.repeat(32)
const file = (name: string, fields: Partial<LinkedFile> = {}): LinkedFile => ({
  path: `/home/dev/shop/${name}`,
  name,
  size: 7,
  max_size: 25_000_000,
  kind: 'text',
  media_type: null,
  tag: TAG,
  ...fields,
})
const reply = (text: string, fields = {}) => ({ seq: 4, kind: 'reply', text, images: [], ...fields }) as unknown as ConversationItem

/** What was asked of the daemon, in order, with what was sent. */
const asked: [string, unknown][] = []
let info: () => Response
let content: () => Response | Promise<Response>
const saved: string[] = []

beforeEach(() => {
  asked.length = 0
  saved.length = 0
  let n = 0
  URL.createObjectURL = vi.fn(() => `blob:u${++n}`)
  URL.revokeObjectURL = vi.fn()
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    saved.push(this.download)
  })
  info = () => HttpResponse.json(file('notes.txt'))
  content = () => new HttpResponse('content')
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/items/4/file`, async ({ request }) => {
      asked.push(['file', await request.json()])
      return info()
    }),
    http.post(`${DAEMON_URL}/v1/sessions/s1/items/4/file/content`, async ({ request }) => {
      asked.push(['content', await request.json()])
      return content()
    }),
  )
})

function show(text = 'Done: [the notes](notes.txt)', fields = {}, linkedFiles = true) {
  const daemon = addDaemon()
  render(<ConversationView items={[reply(text, fields)]} source={{ daemonId: daemon.id, sessionId: 's1', linkedFiles }} />, {
    wrapper: wrapper(),
  })
}
const tap = (name = 'the notes') => {
  const link = screen.getByRole('button', { name })
  link.focus()
  fireEvent.click(link)
  return link
}

it('one tap shows the file, its real path and size above it; nothing is asked for before', async () => {
  info = () => HttpResponse.json(file('real.txt', { size: 1200 }))
  show()
  expect(asked).toEqual([])
  const link = tap()
  expect(await screen.findByText('content')).toBeInTheDocument()
  const sheet = screen.getByRole('dialog', { name: 'real.txt' })
  expect(sheet).toHaveTextContent('/home/dev/shop/real.txt')
  expect(sheet).toHaveTextContent('1 KB')
  expect(asked).toEqual([
    ['file', { link: 'notes.txt' }],
    ['content', { link: 'notes.txt', tag: TAG }],
  ])
  fireEvent.click(within(sheet).getByRole('button', { name: 'Close' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  await waitFor(() => expect(link).toHaveFocus())
  tap() // nothing of it was kept
  await screen.findByText('content')
  expect(asked).toHaveLength(4)
})

it('a page is shown as its source, a Markdown file drawn, without what it has on the web', async () => {
  content = () => new HttpResponse('<script>alert(1)</script>')
  show('[page](page.html) [plan](plan.md)')
  tap('page')
  expect((await screen.findByText('<script>alert(1)</script>')).closest('pre')).not.toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))
  info = () => HttpResponse.json(file('plan.md', { kind: 'markdown' }))
  content = () => new HttpResponse('# Plan\n\n![Chart](https://example.com/c.png) [next](other.md)')
  tap('plan')
  expect(await screen.findByRole('heading', { name: 'Plan', level: 3 })).toBeInTheDocument()
  expect(screen.queryByRole('img')).toBeNull()
  expect(screen.queryByRole('button', { name: 'next' })).toBeNull()
})

it('code in a file is not offered to be run, as the conversation’s own is', async () => {
  info = () => HttpResponse.json(file('plan.md', { kind: 'markdown' }))
  content = () => new HttpResponse('```\nmake deploy\n```')
  const daemon = addDaemon()
  render(
    <CodeActionContext value={{ label: 'Run it', icon: () => null, onAction: vi.fn() }}>
      <ConversationView
        items={[reply('[the plan](plan.md)\n\n```\nls\n```')]}
        source={{ daemonId: daemon.id, sessionId: 's1', linkedFiles: true }}
      />
    </CodeActionContext>,
    { wrapper: wrapper() },
  )
  expect(screen.getByRole('button', { name: 'Run it' })).toBeInTheDocument()
  tap('the plan')
  const sheet = await screen.findByRole('dialog', { name: 'plan.md' })
  expect(await within(sheet).findByText('make deploy')).toBeInTheDocument()
  expect(within(sheet).queryByRole('button', { name: 'Run it' })).toBeNull()
})

it('a picture opens in the viewer, under its real path', async () => {
  info = () => HttpResponse.json(file('chart.png', { kind: 'image', media_type: 'image/png' }))
  show()
  const link = tap()
  expect(await screen.findByRole('img', { name: 'chart.png' })).toHaveAttribute('src', 'blob:u1')
  expect((vi.mocked(URL.createObjectURL).mock.calls[0]![0] as Blob).type).toBe('image/png')
  expect(screen.getByRole('dialog', { name: 'chart.png' })).toHaveTextContent('/home/dev/shop/chart.png')
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))
  await waitFor(() => expect(link).toHaveFocus())
})

it('a large one asks first: nothing of it is loaded until Show', async () => {
  info = () => HttpResponse.json(file('tour.webm', { kind: 'video', media_type: 'video/webm', size: ASK_OVER_BYTES + 1 }))
  show()
  tap()
  const button = await screen.findByRole('button', { name: 'Show (5 MB)' })
  expect(screen.getByRole('dialog')).toHaveTextContent('/home/dev/shop/tour.webm')
  expect(screen.getByRole('button', { name: 'Download tour.webm' })).toBeInTheDocument()
  expect(asked.map(([what]) => what)).toEqual(['file'])
  fireEvent.click(button)
  expect(await screen.findByLabelText('tour.webm', { selector: 'video' })).toBeInTheDocument()
})

it('one just as large as that opens at once', async () => {
  info = () => HttpResponse.json(file('big.png', { kind: 'image', media_type: 'image/png', size: ASK_OVER_BYTES }))
  show()
  tap()
  expect(await screen.findByRole('img', { name: 'big.png' })).toBeInTheDocument()
})

it('a file that is only to download is loaded by Download, and saved under its real name', async () => {
  info = () => HttpResponse.json(file('plan.pdf', { kind: 'other' }))
  show()
  tap()
  const button = await screen.findByRole('button', { name: 'Download plan.pdf' })
  expect(asked.map(([what]) => what)).toEqual(['file'])
  expect(screen.queryByRole('button', { name: /^Show/ })).toBeNull()
  fireEvent.click(button)
  await waitFor(() => expect(saved).toEqual(['plan.pdf']))
})

it('one its machine does not send says so and offers nothing', async () => {
  info = () => HttpResponse.json(file('disk.img', { kind: 'other', size: 30_000_000 }))
  show()
  tap()
  expect(await screen.findByText(/Too large.*25 MB/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Download|Show/ })).toBeNull()
})

it('says why one does not open, in the daemon’s words, and offers Retry only where it may help', async () => {
  info = () => HttpResponse.json({ detail: 'File no longer there (looked in /home/dev/shop)' }, { status: 410 })
  show()
  tap()
  expect(await screen.findByRole('alert')).toHaveTextContent('File no longer there (looked in /home/dev/shop)')
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))
  const later = "muxtower can't tell yet whether this reply is the agent's own"
  info = () => HttpResponse.json({ detail: later }, { status: 409 })
  tap()
  expect(await screen.findByRole('alert')).toHaveTextContent(later)
  info = () => HttpResponse.json(file('notes.txt'))
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('content')).toBeInTheDocument()
})

it('one that did not arrive whole is not shown', async () => {
  content = () => new HttpResponse('cont', { headers: { 'Content-Length': '7' } })
  show()
  tap()
  expect(await screen.findByRole('alert')).toHaveTextContent('did not arrive whole')
  expect(screen.queryByText('cont')).toBeNull()
})

it('closing stops the loading', async () => {
  let signal: AbortSignal | undefined
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/items/4/file/content`, ({ request }) => {
      signal = request.signal
      return new Promise<Response>(() => undefined)
    }),
  )
  show()
  tap()
  await waitFor(() => expect(signal).toBeDefined())
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))
  await waitFor(() => expect(signal!.aborted).toBe(true))
})

it.each([
  ['a helper’s words', { helper: true }, true],
  ['a daemon that cannot', {}, false],
])('in %s a link is plain text', (_, fields, linkedFiles) => {
  show(undefined, fields, linkedFiles)
  expect(screen.getByText(/the notes/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'the notes' })).toBeNull()
})
