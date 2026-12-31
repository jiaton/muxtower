import { QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import type { ReactNode } from 'react'
import { expect, it, vi } from 'vitest'
import type { StreamStatus } from '@/lib/api/stream-status'
import { useDaemonStreams } from '@/lib/api/streams'
import type { ServerFrame } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { queryClient } from '@/lib/query'
import { server } from '@/test/server'
import { useConversation } from './use-conversation'

type Handlers = { onStatus: (status: StreamStatus) => void; onFrame: (frame: ServerFrame) => void }
const made = vi.hoisted(() => [] as unknown[]) as Handlers[]
const asked = vi.hoisted(() => ({ again: () => {} }))
vi.mock('@/lib/api/stream', () => ({
  DaemonStream: class {
    constructor(_: unknown, handlers: Handlers) {
      made.push(handlers)
    }
    subscribe() {
      return () => {}
    }
    resubscribe() {
      asked.again()
    }
    insteadForNow() {}
    start() {}
    stop() {}
  },
}))

/** A session on a node, open over the hub's stream, its transcript read from the line `from` to `lines`. */
function open({ from, lines, on = true, idle = false }: { from: number; lines: number; on?: boolean; idle?: boolean }) {
  queryClient.clear()
  useDaemonsStore.setState({ daemons: [] })
  const id = useDaemonsStore.getState().add({ name: 'a', url: 'http://a.test', token: 't' }).id
  const read = {
    from,
    lines,
    times: 0,
    thread: 'one' as string | null,
    numbering: undefined as string | undefined,
    answers: Promise.resolve(),
  }
  const items = () =>
    Array.from({ length: read.lines - read.from }, (_, n) => ({
      seq: (n + 1) * 16,
      kind: 'reply' as const,
      text: `line ${read.from + n + 1}`,
    }))
  server.use(
    http.get('http://a.test/v1/sessions/s1/conversation', async ({ request }) => {
      const query = new URL(request.url).searchParams
      const after = Number(query.get('after') ?? 0)
      const limit = Number(query.get('limit') ?? 100)
      if (!after) read.times++
      const newer = items().filter((i) => i.seq > after)
      const { numbering } = read
      await read.answers // as it was when asked
      return HttpResponse.json({
        session_id: 's1',
        latest_seq: 1,
        thread: read.thread,
        ...(numbering ? { numbering } : {}),
        items: after ? newer.slice(0, limit) : newer.slice(-limit),
      })
    }),
  )
  const view = renderHook(
    ({ on }) => {
      useDaemonStreams()
      return useConversation(id, 's1', on, idle)
    },
    {
      wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>,
      initialProps: { on },
    },
  )
  const stream = made.at(-1)!
  const says = (last: number) =>
    stream.onFrame({ type: 'conversation', session_id: 's1', thread: read.thread, numbering: read.numbering, items: items().slice(-last) })
  asked.again = () => says(100)
  act(() => stream.onStatus('open'))
  return {
    read,
    /** Its daemon restarts, the page's connection staying (a node's): the next line comes numbered anew. */
    restarts: (change: Partial<typeof read>) => void Object.assign(read, change),
    /** One more line is written, and comes by the stream. */
    writes: () => {
      read.lines++
      act(() => says(1))
    },
    /** The node goes away (its sessions have no conversation meanwhile) and comes back: subscribed again, which sends
     *  the latest 100. */
    away: (change: Partial<typeof read>) => {
      view.rerender({ on: false })
      Object.assign(read, change)
      view.rerender({ on: true })
      act(() => says(100))
    },
    rerender: view.rerender,
    shown: () => view.result.current.data?.map((i) => i.text) ?? [],
  }
}

const lines = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, n) => `line ${from + n}`)

it.each([
  ['working', false],
  ['idle', true],
])('shows nothing twice once its node is back with the conversation numbered higher, the session %s', async (_, idle) => {
  const s = open({ from: 1000, lines: 2500, idle })
  await waitFor(() => expect(s.shown()).toEqual(lines(2301, 2500)))
  s.away({ from: 0, lines: 2510 })
  await waitFor(() => expect(s.shown()).toEqual(lines(2311, 2510)))
})

it('has no hole once its node is back, however much was written meanwhile', async () => {
  const s = open({ from: 0, lines: 2500 })
  await waitFor(() => expect(s.shown()).toEqual(lines(2301, 2500)))
  s.away({ lines: 2650 })
  await waitFor(() => expect(s.shown()).toEqual(lines(2451, 2650)))
})

it('has no hole where a line came while the conversation, numbered anew, was read again', async () => {
  const s = open({ from: 1000, lines: 2500 })
  s.read.numbering = 'before'
  await waitFor(() => expect(s.shown()).toEqual(lines(2301, 2500)))
  let answer = () => {}
  s.away({ from: 0, lines: 2510, numbering: 'after', answers: new Promise((done) => (answer = done)) })
  await waitFor(() => expect(s.read.times).toBe(2))
  s.writes() // 2511, which that answer has not
  answer()
  await waitFor(() => expect(s.shown()[0]).toBe('line 2311')) // read, and in place of all
  s.writes() // 2512: the newest is right again, so no check would find anything missing
  await waitFor(() => expect(s.shown()).toEqual(lines(2311, 2512)))
})

it.each([
  ['higher', 1000, 0],
  ['lower', 0, 1000],
])('shows the conversation as it is at once, when a line comes numbered %s than what is shown', async (_, from, to) => {
  const s = open({ from, lines: 2500 })
  s.read.numbering = 'before'
  await waitFor(() => expect(s.shown()).toEqual(lines(2301, 2500)))
  s.restarts({ from: to, numbering: 'after' })
  s.writes()
  await waitFor(() => expect(s.shown()).toEqual(lines(2302, 2501)))
  s.writes()
  await waitFor(() => expect(s.shown()).toEqual(lines(2302, 2502)))
  expect(s.read.times).toBe(2) // on opening, and once for the new numbers
})

it.each([
  ['higher', 1000, 0, 'one'],
  ['lower, by a source that names no thread', 0, 1000, null],
])('ends its read though lines keep coming, numbered anew %s: they do not start it over', async (_, from, to, thread) => {
  const s = open({ from, lines: 2500 })
  Object.assign(s.read, { numbering: 'before', thread })
  await waitFor(() => expect(s.shown()).toEqual(lines(2301, 2500)))
  let answer = () => {}
  s.restarts({ from: to, numbering: 'after', answers: new Promise((done) => (answer = done)) })
  for (let n = 0; n < 5; n++) s.writes()
  await waitFor(() => expect(s.read.times).toBe(2))
  answer()
  await waitFor(() => expect(s.shown().at(-1)).toBe('line 2505'))
  expect(s.read.times).toBe(2)
})

it('reads the conversation once on opening, once more when the session is back, and not on other changes', async () => {
  const s = open({ from: 0, lines: 300 })
  await waitFor(() => expect(s.shown()).toHaveLength(200))
  s.rerender({ on: true })
  await new Promise((done) => setTimeout(done, 50))
  expect(s.read.times).toBe(1)
  s.away({})
  await waitFor(() => expect(s.read.times).toBe(2))
  await new Promise((done) => setTimeout(done, 50))
  expect(s.read.times).toBe(2)
})

it('reads it once when the session has a conversation only a moment after the page opened', async () => {
  const s = open({ from: 0, lines: 300, on: false })
  s.rerender({ on: true })
  await waitFor(() => expect(s.shown()).toHaveLength(200))
  await new Promise((done) => setTimeout(done, 50))
  expect(s.read.times).toBe(1)
})
