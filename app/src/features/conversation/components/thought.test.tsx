import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ConversationItem } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { wrapper } from '@/test/render'
import { server } from '@/test/server'
import { ConversationView } from './conversation-view'
import { WRITTEN_MS } from '../api/use-thought'

const URL_OF = 'http://a.test/v1/sessions/s1/items/15/thinking'
const thought: ConversationItem = { seq: 15, kind: 'thinking', text: 'Look at the build first', status: 'done', thought: 'abc' }
const items: ConversationItem[] = [thought, { seq: 16, kind: 'reply', text: 'Fixed.' }]
let daemonId = ''

beforeEach(() => {
  useDaemonsStore.setState({ daemons: [] })
  useDaemonsStore.getState().add({ name: 'a', url: 'http://a.test', token: 't' })
  daemonId = useDaemonsStore.getState().daemons[0]!.id
})
const show = () => render(<ConversationView items={items} source={{ daemonId, sessionId: 's1' }} />, { wrapper: wrapper() })
const line = () => screen.getByRole('button', { name: 'Thought · Look at the build first' })

it('shows one line of a thought, asks for all of it on a tap, and closes on another', async () => {
  const asked: string[] = []
  server.use(
    http.get(URL_OF, ({ request }) => {
      asked.push(new URL(request.url).search)
      return HttpResponse.json({ text: 'Look at the build first\n\nThe log names one file.', cut: true })
    }),
  )
  show()
  expect(line()).toHaveAttribute('aria-expanded', 'false')
  expect(asked).toEqual([])
  fireEvent.click(line())
  expect(await screen.findByText('The log names one file.')).toBeInTheDocument()
  expect(screen.getByText(/only its beginning is kept/)).toBeInTheDocument()
  fireEvent.click(line())
  expect(screen.queryByText('The log names one file.')).toBeNull()
  fireEvent.click(line())
  expect(screen.getByText('The log names one file.')).toBeInTheDocument()
  expect(asked).toEqual(['?thought=abc']) // kept: not asked for again
})

it('says when a thought is no longer kept, or why it cannot be read', async () => {
  server.use(http.get(URL_OF, () => HttpResponse.json({ detail: 'gone' }, { status: 404 })))
  const { unmount } = show()
  fireEvent.click(line())
  expect(await screen.findByText('This thought is no longer kept.')).toBeInTheDocument()
  unmount()
  server.use(http.get(URL_OF, () => HttpResponse.json({ detail: 'build-box cannot do this yet: update muxtower there' }, { status: 409 })))
  show()
  fireEvent.click(line())
  await waitFor(() => expect(screen.getByText(/update muxtower there/)).toBeInTheDocument())
})

afterEach(() => void vi.useRealTimers())

/** An open thought on a daemon that has `now.text` of it, and how often it was asked. */
async function openWhileWritten() {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const now = { text: 'A long paragraph', asked: 0 }
  server.use(
    http.get(URL_OF, () => {
      now.asked++
      return HttpResponse.json({ text: now.text, cut: false })
    }),
  )
  const view = (line: string, status: 'running' | 'done') => (
    <ConversationView items={[{ ...thought, text: line, status }]} source={{ daemonId, sessionId: 's1' }} />
  )
  const { rerender } = render(view('line 0', 'running'), { wrapper: wrapper() })
  fireEvent.click(screen.getByRole('button', { name: 'Thought · line 0' }))
  expect(await screen.findByText('A long paragraph')).toBeInTheDocument()
  return { now, change: (line: string, status: 'running' | 'done' = 'running') => rerender(view(line, status)) }
}
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))

it('an open thought still being written shows more of it though its line stays the same, and all of it once finished', async () => {
  const { now, change } = await openWhileWritten()
  now.text = 'A long paragraph that goes on'
  await pass(WRITTEN_MS + 100)
  expect(await screen.findByText('A long paragraph that goes on')).toBeInTheDocument()
  now.text = 'A long paragraph that goes on and ends'
  change('line 0', 'done')
  expect(await screen.findByText('A long paragraph that goes on and ends')).toBeInTheDocument()
  const last = now.asked
  await pass(5 * WRITTEN_MS)
  expect(now.asked).toBe(last)
})

it('its line changing asks for nothing more', async () => {
  const { now, change } = await openWhileWritten()
  const before = now.asked
  for (let n = 1; n <= 20; n++) {
    change(`line ${n}`)
    await pass(50)
  }
  expect(screen.getByRole('button', { name: 'Thought · line 20' })).toBeInTheDocument()
  expect(now.asked - before).toBeLessThanOrEqual(1) // the read every WRITTEN_MS, if it fell in this second
})

it('goes on reading a thought being written after a read that failed on its way', async () => {
  const { now } = await openWhileWritten()
  server.use(http.get(URL_OF, () => HttpResponse.error(), { once: true }))
  await pass(WRITTEN_MS + 100)
  expect(await screen.findByText(/^Could not be read/)).toBeInTheDocument()
  expect(screen.getByText('A long paragraph')).toBeInTheDocument()
  now.text = 'A long paragraph that goes on'
  await pass(WRITTEN_MS + 100)
  expect(await screen.findByText('A long paragraph that goes on')).toBeInTheDocument()
  expect(screen.queryByText(/^Could not be read/)).toBeNull()
})

it.each([404, 409])('stops reading a thought being written once the daemon answers %i', async (status) => {
  await openWhileWritten()
  let refused = 0
  server.use(
    http.get(URL_OF, () => {
      refused++
      return HttpResponse.json({ detail: 'no' }, { status })
    }),
  )
  await pass(5 * WRITTEN_MS)
  expect(refused).toBe(1)
})
