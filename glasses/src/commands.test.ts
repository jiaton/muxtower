import { expect, it } from 'vitest'
import { runCommand } from './commands'
import { TEXT_WIDTH } from './display/limits'
import { width } from './display/text'
import type { HubClient } from './hub/client'
import type { Session } from './hub/types'
import { session, waiting } from './test/fixtures'

const response = (status: number) => new Response(null, { status })

/** A hub where `waits` is the session now, which refuses an answer that names another request. */
function hub(waits: Session) {
  const sent: unknown[] = []
  const client = {
    POST: (path: string, { body }: { body?: { expected?: string } }) => {
      sent.push([path.split('/').at(-1), body])
      const named = body?.expected
      if (named && named !== waits.pending?.request_id)
        return Promise.resolve({ error: { detail: 'not the one', code: 'request_changed' }, response: response(409) })
      return Promise.resolve({ data: { option: 'allow' }, response: response(200) })
    },
    GET: () => Promise.resolve({ data: [waits], response: response(200) }),
  } as unknown as HubClient
  const lists: Session[][] = []
  const none = () => undefined
  const effects = { sessions: (list: Session[]) => void lists.push(list), reconnect: none, exit: () => Promise.resolve(), rejected: none }
  return { sent, lists, run: (command: Parameters<typeof runCommand>[1]) => runCommand(client, command, effects) }
}

const asked = (request_id: string) => {
  const s = waiting('a', '2026-10-18T11:00:00Z')
  return { ...s, pending: { ...s.pending!, request_id } }
}

it('sends the request an answer is for', async () => {
  const { run, sent } = hub(asked('c-1'))
  expect(await run({ type: 'approve', id: 'a', option: 'allow', expected: 'c-1' })).toBe('Sent')
  await run({ type: 'answer', id: 'a', answers: [['SQLite']], expected: 'c-1' })
  await run({ type: 'deny', id: 'a', expected: 'c-1' })
  await run({ type: 'deny', id: 'a' })
  expect(sent).toEqual([
    ['approve', { option: 'allow', expected: 'c-1' }],
    ['approve', { answers: [['SQLite']], expected: 'c-1' }],
    ['deny', { expected: 'c-1' }],
    ['deny', {}],
  ])
})

it('says that the request changed, with the new one on screen', async () => {
  const { run, lists } = hub(asked('c-2'))
  const words = [
    await run({ type: 'approve', id: 'a', option: 'allow', expected: 'c-1' }),
    await run({ type: 'deny', id: 'a', expected: 'c-1' }),
    await run({ type: 'answer', id: 'a', answers: [['SQLite']], expected: 'c-1' }),
  ]
  expect(words).toEqual([
    'The request changed. Nothing was approved. This is the new one.',
    'The request changed. Nothing was declined. This is the new one.',
    'The request changed. Nothing was sent. This is the new one.',
  ])
  expect(lists).toHaveLength(3)
  for (const line of words) expect(width(line!)).toBeLessThanOrEqual(TEXT_WIDTH)
})

it('calls nothing new while the hub still tells of the old one', async () => {
  const s = asked('c-1')
  const { run } = hub(s)
  const late = run({ type: 'approve', id: 'a', option: 'allow', expected: 'c-0' })
  s.pending.request_id = 'c-0' // what the list read for the refusal says
  expect(await late).toBe('The request changed. Nothing was approved.')
})

it('says that it was answered where nothing waits any more', async () => {
  const { run } = hub(session('a'))
  const words = await run({ type: 'approve', id: 'a', option: 'allow', expected: 'c-1' })
  expect(words).toBe('Already answered. Nothing was sent.')
  expect(width(words!)).toBeLessThanOrEqual(TEXT_WIDTH)
})
