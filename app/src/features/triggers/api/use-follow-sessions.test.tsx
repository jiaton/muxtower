import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { daemonKey } from '@/lib/query'
import { answered, testClient, wrapper } from '@/test/render'
import { fakeHub, session } from '../test/hub'
import { timer } from '../test/timers'
import { useFollowSessions } from './use-follow-sessions'

beforeEach(() => useDaemonsStore.setState({ daemons: [] }))

/** A hub with a timer aimed at `builder`, its lists read once; `tell`: its stream sends these sessions. */
async function following(timers = true) {
  const sessions = [session('builder', { state: 'busy', team_role: 'builder' }), session('other', { state: 'busy' })]
  const hub = fakeHub('box', { triggers: [timer('check-ci')], sessions, timers })
  const client = testClient()
  renderHook(() => useFollowSessions(), { wrapper: wrapper(client) })
  await answered(client)
  const tell = (change: (list: Session[]) => Session[]) =>
    act(() => void client.setQueryData<Session[]>(daemonKey(hub.id, 'sessions'), (list) => change(list!)))
  return { hub, tell }
}
const set = (id: string, more: Partial<Session>) => (list: Session[]) => list.map((s) => (s.id === id ? { ...s, ...more } : s))
const settled = () => act(() => new Promise<void>((resolve) => setTimeout(resolve, 700)))

it('reads the triggers again when a role, a project or the sessions change: several at once, one read', async () => {
  const { hub, tell } = await following()
  expect(hub.reads()).toBe(1)
  tell(set('other', { team_role: 'reviewer' }))
  tell(set('other', { project: 'acme/web' }))
  tell((list) => [...list, session('new')])
  await waitFor(() => expect(hub.reads()).toBe(2), { timeout: 3000 })
  await settled()
  expect(hub.reads()).toBe(2)
})

it('when a session a trigger is aimed at ends its turn; not for any other frame', async () => {
  const { hub, tell } = await following()
  tell(set('other', { state: 'idle' })) // no trigger is aimed at it
  tell(set('builder', { last_message: 'still at it', unread: true }))
  await settled()
  expect(hub.reads()).toBe(1)
  tell(set('builder', { state: 'idle' }))
  await waitFor(() => expect(hub.reads()).toBe(2), { timeout: 3000 })
  tell(set('builder', { state: 'busy' }))
  await settled()
  expect(hub.reads()).toBe(2)
})

it('asks a hub from before timers for nothing', async () => {
  const { hub, tell } = await following(false)
  tell(set('other', { team_role: 'reviewer' }))
  await settled()
  expect(hub.reads()).toBe(0)
})
