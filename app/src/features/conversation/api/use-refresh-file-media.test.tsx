import { renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import type { ConversationItem } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useRefreshFileMedia, useSessionMedia, useUnshownMedia } from './use-session-media'

const item = (seq: number, kind: 'reply' | 'tool', ...paths: string[]) =>
  ({
    seq,
    kind,
    text: `item ${seq}`,
    media: paths.map((path) => ({ source: 'file', kind: path.endsWith('.mp4') ? 'video' : 'image', path })),
  }) as unknown as ConversationItem

/** A session whose files answer as `files` says (bytes, or a status), counting what each was asked. */
function setup(files: Record<string, number[] | number>, items: ConversationItem[], ...paths: string[]) {
  const daemon = addDaemon()
  const asked: Record<string, number> = {}
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions/s1/media`, ({ request }) => {
      const path = new URL(request.url).searchParams.get('path')!
      asked[path] = (asked[path] ?? 0) + 1
      const file = files[path]!
      if (typeof file === 'number') return HttpResponse.json({ detail: 'no' }, { status: file })
      return new HttpResponse(new Uint8Array(file), { headers: { 'content-type': 'image/png' } })
    }),
  )
  const hook = renderHook(
    ({ items }: { items: ConversationItem[] }) => {
      useRefreshFileMedia(daemon.id, 's1', items)
      // eslint-disable-next-line react-hooks/rules-of-hooks -- the same paths on every render
      const media = paths.map((path) => useSessionMedia(daemon.id, 's1', { from: 'file', path }))
      return { media, unshown: useUnshownMedia(daemon.id, 's1') }
    },
    { wrapper: wrapper(), initialProps: { items } },
  )
  const settle = () => waitFor(() => expect(hook.result.current.media.every((m) => m.fetchStatus === 'idle' && !m.isPending)).toBe(true))
  const show = (items: ConversationItem[]) => hook.rerender({ items })
  return { ...hook, asked, settle, show }
}

it('keeps the blob of a picture whose bytes are the same, and takes a changed one', async () => {
  const files: Record<string, number[]> = { 'a.png': [1, 2], 'b.png': [1, 2] }
  const t = setup(files, [item(1, 'reply', 'a.png', 'b.png')], 'a.png', 'b.png')
  await t.settle()
  const [a, b] = t.result.current.media.map((m) => m.data)
  files['b.png'] = [1, 3] // as long as it was
  t.show([item(1, 'reply', 'a.png', 'b.png'), item(2, 'reply')])
  await waitFor(() => expect(t.result.current.media[1]!.data).not.toBe(b))
  await t.settle()
  expect(t.asked).toEqual({ 'a.png': 2, 'b.png': 2 })
  expect(t.result.current.media[0]!.data).toBe(a)
})

it('keeps a picture shown while its machine is away, asks again at the next reply, and says one deleted is gone', async () => {
  const files: Record<string, number[] | number> = { 'a.png': [1] }
  const items = [item(1, 'reply', 'a.png')]
  const t = setup(files, items, 'a.png')
  await t.settle()
  files['a.png'] = 409
  t.show([...items, item(2, 'reply')])
  await waitFor(() => expect(t.result.current.media[0]!.isError).toBe(true))
  expect(t.result.current.media[0]!.data).toBeDefined()
  expect(t.result.current.unshown.size).toBe(0) // still in the gallery
  files['a.png'] = [2]
  t.show([...items, item(2, 'reply'), item(3, 'reply')])
  await waitFor(() => expect(t.result.current.media[0]!.isError).toBe(false))
  files['a.png'] = 410
  t.show([...items, item(2, 'reply'), item(3, 'reply'), item(4, 'reply')])
  await waitFor(() => expect([...t.result.current.unshown]).toEqual(['file:a.png']))
})

it('asks for nothing when older messages are loaded, or a tool runs that names no file', async () => {
  const t = setup({ 'a.png': [1] }, [item(10, 'reply', 'a.png')], 'a.png')
  await t.settle()
  t.show([item(5, 'reply', 'old.png'), item(6, 'reply', 'a.png'), item(10, 'reply', 'a.png')])
  t.show([item(5, 'reply', 'old.png'), item(6, 'reply', 'a.png'), item(10, 'reply', 'a.png'), item(11, 'tool')])
  await t.settle()
  expect(t.asked['a.png']).toBe(1)
  // The same reply, still being written, names one more file; then the count starts again after a /clear.
  t.show([item(5, 'reply', 'old.png'), item(6, 'reply', 'a.png'), item(10, 'reply', 'a.png'), item(11, 'tool', 'a.png')])
  await waitFor(() => expect(t.asked['a.png']).toBe(2))
  await t.settle()
  t.show([item(1, 'reply')])
  await waitFor(() => expect(t.asked['a.png']).toBe(3))
})

it('asks for one that could not show only when it is named again', async () => {
  const files: Record<string, number[] | number> = { 'late.png': 410 }
  const items = [item(1, 'reply', 'late.png')]
  const t = setup(files, items, 'late.png')
  await t.settle()
  t.show([...items, item(2, 'reply')])
  await t.settle()
  expect(t.asked['late.png']).toBe(1)
  files['late.png'] = [1]
  t.show([...items, item(2, 'reply'), item(3, 'reply', 'late.png')])
  await waitFor(() => expect(t.result.current.media[0]!.data).toBeDefined())
})

it('asks for a video written again only when it is next opened', async () => {
  const files: Record<string, number[]> = { 'clip.mp4': [1] }
  const items = [item(1, 'reply', 'clip.mp4')]
  const t = setup(files, items, 'clip.mp4')
  await t.settle()
  files['clip.mp4'] = [2, 2]
  t.show([...items, item(2, 'reply', 'clip.mp4')])
  await waitFor(() => expect(t.result.current.media[0]!.isStale).toBe(true))
  window.dispatchEvent(new Event('visibilitychange'))
  await t.settle()
  expect(t.asked['clip.mp4']).toBe(1)
})
