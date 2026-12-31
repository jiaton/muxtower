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

/** A daemon that reads a long transcript from its end, its seqs counted from the line `from`: after a restart, from
 *  another one (`restart`). */
function daemon(lines: number, from: number) {
  useDaemonsStore.setState({ daemons: [] })
  useOutbox.setState({ sent: {} })
  const id = useDaemonsStore.getState().add({ name: 'a', url: 'http://a.test', token: 't' }).id
  const log: Pick<ConversationItem, 'kind' | 'text'>[] = []
  for (let n = 1; n <= lines; n++) log.push({ kind: 'reply', text: `line ${n}` })
  const read = { from, numbering: from ? `from-${from}` : null }
  server.use(
    http.get('http://a.test/v1/sessions/s1/conversation', ({ request }) => {
      const query = new URL(request.url).searchParams
      const after = Number(query.get('after') ?? 0)
      const limit = Number(query.get('limit') ?? 100)
      const items = log.slice(read.from).map((item, n) => ({ ...item, seq: (n + 1) * 16 }))
      const newer = items.filter((i) => i.seq > after)
      return HttpResponse.json({
        session_id: 's1',
        latest_seq: items.at(-1)?.seq ?? 0,
        thread: 'one',
        numbering: read.numbering,
        items: after === 0 ? newer.slice(-limit) : newer.slice(0, limit),
      })
    }),
  )
  setStreamStatus(id, 'open')
  const restart = (at: number) => Object.assign(read, { from: at, numbering: at ? `from-${at}` : null })
  return { id, log, restart }
}

function open(id: string) {
  return renderHook(
    ({ idle }) => {
      const conversation = useConversation(id, 's1', true, idle)
      return { conversation, outgoing: useOutgoing(id, 's1', conversation.data, !idle) }
    },
    { wrapper: wrapper(), initialProps: { idle: false } },
  )
}

it.each([
  ['higher', 1000, 0], // the first update to a daemon that numbers a long transcript by its true lines
])('shows what came after a restart that numbered the conversation %s, and has the message sent', async (_, before, after) => {
  const d = daemon(2500, before)
  const { result, rerender } = open(d.id)
  await waitFor(() => expect(result.current.conversation.data?.at(-1)?.text).toBe('line 2500'))
  act(() => result.current.outgoing.track!('and deploy').sent())
  expect(result.current.outgoing.pending.map((m) => m.text)).toEqual(['and deploy'])

  d.restart(after)
  d.log.push({ kind: 'prompt', text: 'and deploy' }, { kind: 'reply', text: 'deployed' })
  rerender({ idle: true }) // the turn ended
  await waitFor(() => expect(result.current.conversation.data?.at(-1)?.text).toBe('deployed'))
  await waitFor(() => expect(result.current.outgoing.pending).toEqual([]))
  const shown = result.current.conversation.data!.map((i) => i.text)
  expect(new Set(shown).size).toBe(shown.length) // nothing twice
})
