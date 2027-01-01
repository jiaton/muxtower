import { expect, it } from 'vitest'
import type { Session, Trigger } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { needingYouWith } from './counts'

const hub = (id: string) => ({ id, name: id, url: `http://${id}.test`, token: 't' }) as Daemon
const entry = (id: string, over: Partial<Session> = {}, daemon = hub('d1')) => ({
  key: `${daemon.id}/${id}`,
  daemon,
  session: { id, name: id, state: 'idle', needs_attention: false, needs_you: false, trigger_approvals: [], ...over } as Session,
})
const asks = (...ids: string[]): Partial<Session> => ({
  needs_you: true,
  trigger_approvals: ids.map((id) => ({ id, name: id, instruction: null })),
})
const needing = (...ids: string[]) => ids.map((id) => ({ daemon: hub('d1'), trigger: { id } as Trigger }))

it.each([
  ['two waiting of one session', [entry('a', asks('t1', 't2'))], needing('t1', 't2'), 1],
  ['a prompt and a waiting one', [entry('a', { ...asks('t1'), needs_attention: true })], needing('t1'), 1],
  ['one waiting, one paused by failures', [entry('a', asks('t1'))], needing('t1', 't2'), 2],
  ['one that is both', [entry('a', asks('t1'))], needing('t1'), 1],
  ['made by a hidden session', [entry('a', { ...asks('t1'), hidden: true })], needing('t1'), 1],
  ['made by an interrupted session', [entry('a', { ...asks('t1'), interrupted_at: '2026-12-30T10:00:00Z' })], needing('t1'), 1],
  ['made by the assistant', [entry('a', { ...asks('t1'), role: 'concierge' })], needing('t1'), 1],
  ['made by a session continued in a terminal, which names none', [entry('a')], needing('t1'), 1],
  ['the same id on another hub', [entry('a', asks('t1'))], [...needing('t1'), { daemon: hub('d2'), trigger: { id: 't1' } as Trigger }], 2],
  ['a session that needs you, no trigger', [entry('a', { needs_you: true })], [], 1],
  ['nothing', [entry('a')], [], 0],
] as const)('each thing that needs the owner is counted once: %s', (_, entries, triggers, count) => {
  expect(needingYouWith(entries as never, triggers as never)).toBe(count)
})
