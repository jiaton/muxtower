import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it, vi } from 'vitest'
import type { ConversationItem, MediaRef } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { ConversationView } from './conversation-view'

// An item's media at the HTTP boundary: a file by its path as written (`/media?path=`), an image inside a
// tool's result by its item and place, and what the daemon answers when one cannot show. Made-up paths only.

const reply = (seq: number, media: MediaRef[], images: string[] = []) =>
  ({ seq, kind: 'reply', text: `Reply ${seq}`, images, media }) as unknown as ConversationItem
const file = (path: string, kind: 'image' | 'video' = 'image'): MediaRef => ({ source: 'file', kind, path })
const inline = (index: number): MediaRef => ({ source: 'inline', kind: 'image', index, media_type: 'image/png' })

/** The status each path answers (200 when not named), and every request, as "path" or "seq/index". */
let status: Record<string, number> = {}
/** The `code` a path's 409 carries. */
let code: Record<string, string> = {}
const asked: string[] = []
const answer = (key: string) => {
  asked.push(key)
  const said = status[key] ?? 200
  return said === 200
    ? new HttpResponse(new Uint8Array([1, 2, 3]), { headers: { 'content-type': key.endsWith('.webm') ? 'video/webm' : 'image/png' } })
    : HttpResponse.json({ detail: 'no', code: code[key] }, { status: said })
}

beforeEach(() => {
  status = {}
  code = {}
  asked.length = 0
  let n = 0
  URL.createObjectURL = vi.fn(() => `blob:u${++n}`)
  URL.revokeObjectURL = vi.fn()
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/s1/media`, ({ request }) => answer(new URL(request.url).searchParams.get('path') ?? '')),
    http.get(`${DAEMON_URL}/v1/sessions/s1/items/:seq/media/:index`, ({ params }) =>
      answer(`${String(params.seq)}/${String(params.index)}`),
    ),
    http.get(`${DAEMON_URL}/v1/sessions/s1/image`, ({ request }) => answer(`old:${new URL(request.url).searchParams.get('path') ?? ''}`)),
  )
})

function show(items: ConversationItem[]) {
  const daemon = addDaemon()
  return render(<ConversationView items={items} source={{ daemonId: daemon.id, sessionId: 's1' }} />, { wrapper: wrapper() })
}

it('shows a file by its path as written, an inline image and a video under their item, in one gallery', async () => {
  show([reply(3, [file('~/shots/home.png'), inline(0)]), reply(4, [file('demo/flow.webm', 'video')])])
  expect(await screen.findByRole('img', { name: 'home.png' })).toBeInTheDocument()
  expect(await screen.findByRole('img', { name: "Image 1 of a tool's result" })).toBeInTheDocument()
  const play = await screen.findByRole('button', { name: 'Play flow.webm' })
  expect(play).toHaveTextContent('flow.webmVideo')
  expect(asked.sort()).toEqual(['3/0', '~/shots/home.png']) // a video loads only when opened
  fireEvent.click(play)
  expect(screen.getByText('3 / 3')).toBeInTheDocument()
  expect(await screen.findByLabelText('flow.webm', { selector: 'video' })).toBeInTheDocument()
  expect(asked).toContain('demo/flow.webm')
})

it('says a file deleted since, too large or not media quietly, and counts only what shows', async () => {
  status = { 'gone.png': 410, 'huge.png': 413, 'notes.png': 415 }
  show([reply(1, [file('ok.png'), file('gone.png'), file('huge.png'), file('notes.png'), file('also-ok.png')])])
  expect(await screen.findByText('File no longer there')).toBeInTheDocument()
  expect(await screen.findByText('Too large to show')).toBeInTheDocument()
  expect(await screen.findByText('Not a picture or video')).toBeInTheDocument()
  await screen.findByRole('img', { name: 'also-ok.png' })
  fireEvent.click(await screen.findByRole('img', { name: 'ok.png' }))
  expect(screen.getByText('1 / 2')).toBeInTheDocument() // of five: the other three cannot show
})

it('says why a video cannot show once it is opened, in the viewer and on its tile, and counts it until then', async () => {
  status = { 'huge.mp4': 413 }
  show([reply(1, [file('a.png'), file('huge.mp4', 'video')])])
  await screen.findByRole('img', { name: 'a.png' })
  fireEvent.click(await screen.findByRole('button', { name: 'Play huge.mp4' }))
  expect(screen.getByText('2 / 2')).toBeInTheDocument() // counted until it failed
  expect(await screen.findAllByText('Too large to show')).not.toHaveLength(0)
})

it('offers to try again when the machine cannot be reached, and shows it once it can', async () => {
  status = { 'away.png': 409 }
  show([reply(1, [file('away.png')])])
  const retry = await screen.findByRole('button', { name: 'Retry' })
  expect(screen.getByText("Its machine can't be reached")).toBeInTheDocument()
  status = {}
  fireEvent.click(retry)
  expect(await screen.findByRole('img', { name: 'away.png' })).toBeInTheDocument()
})

it('says that the files are on another machine, with nothing to try again', async () => {
  status = { 'there.png': 409 }
  code = { 'there.png': 'files_elsewhere' }
  show([reply(1, [file('there.png')])])
  expect(await screen.findByText('Its files are on another machine')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
})

it('shows nothing for a file the daemon does not show (404)', async () => {
  status = { 'elsewhere.png': 404 }
  show([reply(1, [file('elsewhere.png')])])
  await waitFor(() => expect(asked).toEqual(['elsewhere.png']))
  await waitFor(() => expect(screen.queryByText(/elsewhere|no longer|not available/)).toBeNull())
})

it("shows an older daemon's images by path when an item has no media", async () => {
  show([reply(1, [], ['/tmp/old.png'])])
  expect(await screen.findByRole('img', { name: 'old.png' })).toBeInTheDocument()
  expect(asked).toEqual(['old:/tmp/old.png'])
})

it("says why an older daemon's image cannot show, and asks for it again", async () => {
  status = { 'old:/tmp/a.png': 415, 'old:/tmp/b.png': 404, 'old:/tmp/c.png': 409 }
  show([reply(1, [], ['/tmp/a.png', '/tmp/b.png', '/tmp/c.png'])])
  expect(await screen.findByText('Not a picture or video')).toBeInTheDocument()
  expect(await screen.findByText('b.png not available')).toBeInTheDocument()
  const retry = await screen.findByRole('button', { name: 'Retry' })
  status = {}
  fireEvent.click(retry)
  expect(await screen.findByRole('img', { name: 'c.png' })).toBeInTheDocument()
})

it('keeps image-only prompts and gives blank prompts a short fallback without filtering ordinary JSON', async () => {
  const json = '{"outcome":"example"}'
  show([
    { seq: 1, kind: 'prompt', text: ' \u200b\n'.repeat(200) },
    { seq: 2, kind: 'prompt', media: [file('demo/example.png')] },
    { seq: 3, kind: 'reply', text: json },
  ])
  expect(await screen.findByRole('img', { name: 'example.png' })).toBeInTheDocument()
  expect(screen.getByText('(no text)')).toBeInTheDocument()
  expect(screen.getByText(json)).toBeInTheDocument()
})

it('leaves repeated tool files to the next reply, retaining snapshots and gallery order', async () => {
  const path = '/work/docs/slide.png'
  const items: ConversationItem[] = [
    { seq: 1, kind: 'tool', media: [file(path), file('out/chart.png')] },
    { seq: 2, kind: 'tool', tool_name: 'Read', text: path, media: [file(path), inline(0)] },
    { seq: 3, kind: 'tool', media: [file('out/only_in_tool.png')] },
    reply(4, [file('docs/slide.png'), file(path), file('./out/chart.png'), file('out/chart.png')]),
  ]
  show(items)
  await waitFor(() => expect(screen.getAllByRole('img')).toHaveLength(5))
  expect(asked.sort()).toEqual(['2/0', 'out/only_in_tool.png', 'docs/slide.png', path, './out/chart.png'].sort())
  expect(screen.getByRole('img', { name: "Image 1 of a tool's result" })).toBeInTheDocument()
  const slides = screen.getAllByRole('img', { name: 'slide.png' })
  expect(slides).toHaveLength(2)
  fireEvent.click(slides[1]!)
  expect(screen.getByText('4 / 5')).toBeInTheDocument()
})

it('keeps a tool thumbnail across an intervening prompt', async () => {
  show([{ seq: 1, kind: 'tool', media: [file('out/a.png')] }, { seq: 2, kind: 'prompt', text: 'Again' }, reply(3, [file('out/a.png')])])
  await waitFor(() => expect(screen.getAllByRole('img', { name: 'a.png' })).toHaveLength(2))
})

it('opens an identified prompt image with the same authenticated request as its thumbnail', async () => {
  server.use(http.get(`${DAEMON_URL}/v1/sessions/s1/items/7/media/0/identified/:id`, ({ params }) => answer(String(params.id))))
  show([{ seq: 7, kind: 'prompt', media: [{ ...inline(0), inline_id: 'tail' }] }])
  const thumb = await screen.findByRole('img', { name: 'Image 1' })
  fireEvent.click(thumb)
  expect(await screen.findByRole('dialog')).toBeInTheDocument()
  await waitFor(() => expect(screen.getAllByAltText('Image 1')).toHaveLength(2))
  expect(asked).toEqual(['tail'])
})

it('asks for nothing again when a search shows an older part and back, only for a reply that came meanwhile', async () => {
  const source = { daemonId: addDaemon().id, sessionId: 's1' }
  const plan = [file('out/plan.png')]
  const latest = [reply(300, plan), reply(301, [])]
  const older = [reply(10, plan), reply(11, [])]
  const { rerender } = render(<ConversationView items={latest} source={source} />, { wrapper: wrapper() })
  const picture = () => screen.findByRole('img', { name: 'plan.png' })
  const jump = async () => {
    rerender(<ConversationView items={older} source={source} focus={10} earlier={() => {}} />)
    await screen.findByText('Reply 11')
    await picture()
  }
  await picture()
  await jump()
  rerender(<ConversationView items={latest} source={source} />)
  await screen.findByText('Reply 301')
  await jump()
  await new Promise((done) => setTimeout(done, 50)) // a request would have been made by now
  expect(asked).toEqual(['out/plan.png'])
  rerender(<ConversationView items={[...latest, reply(302, [])]} source={source} />)
  await waitFor(() => expect(asked).toEqual(['out/plan.png', 'out/plan.png']))
})

const says = (seq: number, text: string, media: MediaRef[], images: string[] = []) => ({ ...reply(seq, media, images), text })
/** The paragraph a reply's words are in, and what of its pictures is in it. */
const beside = (words: RegExp) => within(screen.getByText(words))

it('shows a picture where the reply puts it, not again below, and opens it in the same gallery', async () => {
  show([
    says(1, 'Before: ![the old page](out/old.png) as it was.\n\nMore in out/new.png.', [file('out/old.png'), file('out/new.png')]),
    says(2, 'Then ![](/work/last.png)', [file('/work/last.png')]),
  ])
  expect(await beside(/Before:/).findByRole('img', { name: 'old.png' })).toBeInTheDocument()
  expect(await screen.findByRole('img', { name: 'new.png' })).toBeInTheDocument()
  expect(beside(/More in/).queryByRole('img')).toBeNull() // named in the text only: below, as ever
  expect(await beside(/Then/).findByRole('img', { name: 'last.png' })).toBeInTheDocument()
  expect(screen.getAllByRole('img')).toHaveLength(3)
  expect(asked.sort()).toEqual(['/work/last.png', 'out/new.png', 'out/old.png'])
  fireEvent.click(beside(/Then/).getByRole('img', { name: 'last.png' }))
  expect(screen.getByText('3 / 3')).toBeInTheDocument()
})

it('knows a picture by its path as written, however Markdown spells it, and never by a path like it', async () => {
  show([
    says(1, 'One ![a](out/图.png) here', [file('out/图.png')]),
    says(2, 'Two ![b](./out/b%20c.png) here', [file('./out/b%20c.png')]),
    says(3, 'Three ![c](./out/c.png) here, out/c.png', [file('out/c.png'), file('./out/c.png')]),
    says(4, 'Four ![d](/tmp/old.png) here', [], ['/tmp/old.png']),
    says(5, 'Five ![other](d.png) here', [file('/work/d.png')]),
    says(6, 'Six ![e](file:///work/e%20f.png) here', [file('/work/e f.png')]),
  ])
  for (const [words, name] of [
    [/One/, '图.png'],
    [/Two/, 'b%20c.png'],
    [/Three/, 'c.png'],
    [/Four/, 'old.png'],
    [/Six/, 'e f.png'],
  ] as const)
    expect(await beside(words).findByRole('img', { name })).toBeInTheDocument()
  expect(beside(/Five/).queryByRole('img')).toBeNull()
  expect(beside(/Five/).getByText('other')).toBeInTheDocument()
  expect(await screen.findByRole('img', { name: 'd.png' })).toBeInTheDocument() // below the reply
  expect(screen.getAllByRole('img')).toHaveLength(6)
})

it('keeps a picture below the reply when its Markdown is only quoted as code', async () => {
  show([says(1, 'Write `![chart](out/chart.png)` in the page.', [file('out/chart.png')])])
  expect(await screen.findByRole('img', { name: 'chart.png' })).toBeInTheDocument()
  expect(beside(/Write/).queryByRole('img')).toBeNull()
})

it('says quietly what cannot show in place, and never loads the path itself', async () => {
  status = { 'out/drawing.svg': 415, 'out/away.png': 409, 'out/gone.png': 410 }
  const { container } = show([
    says(1, 'Not one: ![a drawing](out/drawing.svg)', [file('out/drawing.svg')]), // refused by its content
    says(2, 'Away: ![a](out/away.png)', [file('out/away.png')]),
    says(3, 'Gone: ![b](out/gone.png)', [file('out/gone.png')]),
    says(4, 'Unlisted: ![](/etc/logo.svg)', []),
  ])
  expect(await beside(/Not one:/).findByText('Not a picture or video')).toBeInTheDocument()
  expect(await beside(/Away:/).findByRole('button', { name: 'Retry' })).toBeInTheDocument()
  expect(await beside(/Gone:/).findByText('File no longer there')).toBeInTheDocument()
  expect(beside(/Unlisted:/).getByText('logo.svg')).toBeInTheDocument()
  expect(container.querySelector('img')).toBeNull()
  expect(asked).not.toContain('/etc/logo.svg')
})

it('plays a video put in a reply as a tile there, and a picture inside a link opens the picture', async () => {
  show([
    says(1, 'See ![run](out/run.webm) and [![shot](out/shot.png)](https://example.com)', [
      file('out/run.webm', 'video'),
      file('out/shot.png'),
    ]),
  ])
  expect(beside(/See/).getByRole('button', { name: 'Play run.webm' })).toBeInTheDocument()
  const shot = await beside(/See/).findByRole('img', { name: 'shot.png' })
  expect(fireEvent.click(shot)).toBe(false) // the link is not followed as well
  expect(screen.getByText('2 / 2')).toBeInTheDocument()
})
