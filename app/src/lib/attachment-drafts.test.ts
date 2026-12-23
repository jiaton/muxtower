import { afterEach, expect, it } from 'vitest'
import type { Session } from './api/types'
import { forgetEndedAttachments } from './attachment-drafts'
import { useDaemonsStore } from './daemons/store'
import { useOutbox } from './outbox'

const hub = { id: 'hub', name: 'Hub', url: 'https://hub.example.com', token: 'one' }
afterEach(() => {
  useOutbox.setState({ sent: {} })
  useDaemonsStore.setState({ daemons: [] })
})

it.each([
  ['the session is interrupted', () => forgetEndedAttachments('hub', [{ id: 's1', interrupted_at: '2026-01-01T00:00:00Z' } as Session])],
  ['the hub is paired again', () => useDaemonsStore.setState({ daemons: [{ ...hub, token: 'two' }] })],
])('the words of a message that failed with a picture stay when %s', (_, happens) => {
  useDaemonsStore.setState({ daemons: [hub] })
  const { add, fail } = useOutbox.getState()
  const images = [{ id: 'p1', blob: new Blob(['png'], { type: 'image/png' }), type: 'image/png' as const }]
  fail('hub/s1', add('hub/s1', 'a long made-up message', 0, false, false, { images }), 'No answer from the daemon')
  fail('hub/s1', add('hub/s1', 'words only', 0), 'No answer from the daemon')
  fail('hub/s1', add('hub/s1', '', 0, false, false, { images }), 'No answer from the daemon')
  happens()
  happens() // each list of sessions says it again
  expect(useOutbox.getState().sent['hub/s1']!.map((m) => [m.text, m.failed, m.images])).toEqual([
    ['a long made-up message', 'its picture is gone: Retry sends only the words', undefined],
    ['words only', 'No answer from the daemon', undefined],
    ['', 'its picture is gone', undefined], // nothing left to send, but never gone unsaid
  ])
})
