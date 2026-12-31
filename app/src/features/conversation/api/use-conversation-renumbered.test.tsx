import { act, renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'
import { setStreamStatus } from '@/lib/api/stream-status'
import type { ConversationItem } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { useOutbox } from '@/lib/outbox'
import { useOutgoing } from '@/lib/use-outbox'
import { wrapper } from '@/test/render'
import { server } from '@/test/server'
import { useConversation } from './use-conversation'

const named = (from: number) => (from ? `from-${from}` : null)

/** A daemon that reads a long transcript from its end, its seqs counted from the line `from`: after a restart, from
 *  another one (`restart`), under the numbering it then says (undefined: one that says none). `thread` null: a source
 *  that names no thread. */
function daemon(lines: number, from: number, { thread = 'one', says = true }: { thread?: string | null; says?: boolean } = {}) {
  useDaemonsStore.setState({ daemons: [] })
  useOutbox.setState({ sent: {} })
  const id = useDaemonsStore.getState().add({ name: 'a', url: 'http://a.test', token: 't' }).id
  const log: Pick<ConversationItem, 'kind' | 'text'>[] = []
  for (let n = 1; n <= lines; n++) log.push({ kind: 'reply', text: `line ${n}` })
  const read = { from, numbering: says ? named(from) : undefined, loaded: true, whole: 0, checks: 0 }
  server.use(
    http.get('http://a.test/v1/sessions/s1/conversation', ({ request }) => {
      const query = new URL(request.url).searchParams
      const after = Number(query.get('after') ?? 0)
      const limit = Number(query.get('limit') ?? 100)
      if (after) read.checks++
      else read.whole++
      const items = read.loaded ? log.slice(read.from).map((item, n) => ({ ...item, seq: (n + 1) * 16 })) : []
      const newer = items.filter((i) => i.seq > after)
      return HttpResponse.json({
        session_id: 's1',
        latest_seq: items.at(-1)?.seq ?? 0,
        ...(thread === null ? {} : { thread }),
        ...(read.numbering === undefined ? {} : { numbering: read.numbering }),
        items: after === 0 ? newer.slice(-limit) : newer.slice(0, limit),
      })
    }),
  )
  setStreamStatus(id, 'open')
  const restart = (at: number, numbering: string | null | undefined = says ? named(at) : undefined) =>
    Object.assign(read, { from: at, numbering })
  return { id, log, read, restart }
}

function open(id: string) {
  const view = renderHook(
    ({ idle }) => {
      const conversation = useConversation(id, 's1', true, idle)
      return { conversation, outgoing: useOutgoing(id, 's1', conversation.data, !idle, false, [], false, conversation.numbering) }
    },
    { wrapper: wrapper(), initialProps: { idle: false } },
  )
  return {
    ...view,
    shown: () => view.result.current.conversation.data?.map((i) => i.text) ?? [],
    /** Another turn ends: checked at once. */
    turn: () => {
      view.rerender({ idle: false })
      view.rerender({ idle: true })
    },
  }
}

const lines = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, n) => `line ${from + n}`)

it.each([
  ['higher', 1000, 0, 'one'], // the first update to a daemon that numbers a long transcript by its true lines
  ['lower', 0, 1000, 'one'],
  ['lower, by a source that names no thread', 0, 1000, null],
])('shows what came after a restart that numbered the conversation %s, and has the message sent', async (_, before, after, thread) => {
  const d = daemon(2500, before, { thread })
  const { result, turn, shown } = open(d.id)
  await waitFor(() => expect(shown().at(-1)).toBe('line 2500'))
  act(() => result.current.outgoing.track!('and deploy').sent())
  expect(result.current.outgoing.pending.map((m) => m.text)).toEqual(['and deploy'])

  d.restart(after)
  d.log.push({ kind: 'prompt', text: 'and deploy' }, { kind: 'reply', text: 'deployed' })
  turn()
  await waitFor(() => expect(shown().at(-1)).toBe('deployed'))
  await waitFor(() => expect(result.current.outgoing.pending).toEqual([]))
  expect(shown()).toEqual([...lines(2303, 2500), 'and deploy', 'deployed']) // nothing twice, nothing left of before
})

it.each([
  ['higher', 1000, 0],
  ['lower', 0, 1000],
])('does not say a message went in for an older one with its words, the conversation numbered %s', async (_, before, after) => {
  const d = daemon(2500, before)
  d.log.push({ kind: 'prompt', text: 'continue' }, { kind: 'reply', text: 'went on' })
  const { result, turn, shown } = open(d.id)
  await waitFor(() => expect(shown().at(-1)).toBe('went on'))
  act(() => result.current.outgoing.track!('continue').sent())
  const waiting = () => result.current.outgoing.pending.map((m) => m.text)

  d.restart(after)
  d.log.push({ kind: 'reply', text: 'back again' })
  turn()
  await waitFor(() => expect(shown().at(-1)).toBe('back again'))
  expect(waiting()).toEqual(['continue']) // the only one there is the older one
  d.log.push({ kind: 'prompt', text: 'continue' })
  turn()
  await waitFor(() => expect(waiting()).toEqual([]))
  expect(shown().filter((text) => text === 'continue')).toHaveLength(2)
})

it('puts items numbered anew in place of all shown, also with nothing newer among them', async () => {
  const d = daemon(300, 0)
  const { turn, shown, result } = open(d.id)
  await waitFor(() => expect(shown()).toEqual(lines(101, 300)))
  expect(result.current.conversation.numbering).toBeNull()
  d.restart(250) // fifty items, each seq below the newest shown
  turn()
  await waitFor(() => expect(shown()).toEqual(lines(251, 300)))
  expect(result.current.conversation.numbering).toBe('from-250')
})

// OpenCode's is numbered anew before its messages are loaded: an empty answer says nothing yet. Not to be remembered as
// the numbering of what is shown, or the items would never be asked for again.
it('keeps what it shows while a conversation numbered anew is still empty, and asks again until its items come', async () => {
  const d = daemon(20, 0)
  const { turn, shown, result } = open(d.id)
  await waitFor(() => expect(shown()).toEqual(lines(1, 20)))
  d.restart(5)
  d.read.loaded = false
  for (const whole of [2, 3]) {
    turn()
    await waitFor(() => expect(d.read.whole).toBe(whole)) // each check finds the other numbering, and reads again
    await waitFor(() => expect(result.current.conversation.fetchStatus).toBe('idle'))
    expect(shown()).toEqual(lines(1, 20))
    expect(result.current.conversation.numbering).toBeNull() // the shown items' own
  }
  d.read.loaded = true
  turn()
  await waitFor(() => expect(shown()).toEqual(lines(6, 20)))
  expect(result.current.conversation.numbering).toBe('from-5')
})

it('reads nothing again while the numbering stays, or when the daemon says none', async () => {
  for (const says of [true, false]) {
    const d = daemon(20, 0, { says })
    const { turn, shown, unmount } = open(d.id)
    await waitFor(() => expect(shown()).toEqual(lines(1, 20)))
    turn()
    await waitFor(() => expect(d.read.checks).toBe(1))
    await new Promise((done) => setTimeout(done, 50))
    expect(d.read.whole).toBe(1)
    unmount()
  }
})

it('takes a numbering first said after an update for no change: the items stay as they are', async () => {
  const d = daemon(20, 0, { says: false })
  const { turn, shown, result } = open(d.id)
  await waitFor(() => expect(shown()).toEqual(lines(1, 20)))
  d.restart(0, 'first')
  turn()
  await waitFor(() => expect(d.read.checks).toBe(1))
  d.log.push({ kind: 'reply', text: 'line 21' })
  turn()
  await waitFor(() => expect(shown()).toEqual(lines(1, 21)))
  expect(result.current.conversation.numbering).toBe('first')
})

// Its agent has not begun yet, or its daemon restarted before it did: the first message is what brings the items.
it.each([
  ['had none yet', null],
  ['had another', 'before'],
])('has the first message of a conversation confirmed, whose numbering %s when it was sent', async (_, before) => {
  const d = daemon(0, 0, { thread: null })
  d.restart(0, before)
  const { result, turn, shown } = open(d.id)
  await waitFor(() => expect(result.current.conversation.data).toEqual([]))
  act(() => result.current.outgoing.track!('and deploy').sent())
  expect(result.current.outgoing.pending).toHaveLength(1)

  d.restart(0, 'after')
  await act(() => result.current.conversation.refetch()) // numbered, and still empty
  expect(result.current.outgoing.pending).toHaveLength(1)
  d.log.push({ kind: 'prompt', text: 'and deploy' }, { kind: 'reply', text: 'deployed' })
  await act(() => result.current.conversation.refetch())
  turn()
  await waitFor(() => expect(shown()).toEqual(['and deploy', 'deployed']))
  await waitFor(() => expect(result.current.outgoing.pending).toEqual([]))
})
