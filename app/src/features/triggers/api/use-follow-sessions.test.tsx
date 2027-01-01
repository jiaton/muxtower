import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { useAllSessions } from '@/features/sessions/api/use-sessions'
import type { Session, Trigger } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { daemonKey } from '@/lib/query'
import { answered, testClient, wrapper } from '@/test/render'
import { fakeHub, session } from '../test/hub'
import { at, run, timer } from '../test/timers'
import { useHasActiveTimer } from './session-index'
import { useFollowSessions } from './use-follow-sessions'
import { triggersKey } from './use-triggers'

beforeEach(() => useDaemonsStore.setState({ daemons: [] }))

/** A hub with a timer aimed at `builder`, its lists read once; `tell`: its stream sends these sessions. */
async function following(timers = true) {
  const sessions = [session('builder', { state: 'busy', team_role: 'builder' }), session('other', { state: 'busy' })]
  const hub = fakeHub('box', { triggers: [timer('check-ci')], sessions, timers })
  const client = testClient()
  renderHook(() => (useFollowSessions(), useAllSessions()), { wrapper: wrapper(client) }) // the list reads the sessions
  await answered(client)
  const tell = (change: (list: Session[]) => Session[]) =>
    act(() => void client.setQueryData<Session[]>(daemonKey(hub.id, 'sessions'), (list) => change(list!)))
  return { hub, tell }
}
const set = (id: string, more: Partial<Session>) => (list: Session[]) => list.map((s) => (s.id === id ? { ...s, ...more } : s))
/** What the cache tells comes a moment after it. */
const told = () => act(() => new Promise<void>((resolve) => setTimeout(resolve, 20)))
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

it('a hub without timers: its sessions are not watched; with one, their frames draw nothing', async () => {
  for (const timers of [false, true]) {
    useDaemonsStore.setState({ daemons: [] })
    const hub = fakeHub('box', { triggers: [timer('check-ci')], timers })
    const client = testClient()
    const before = vi.spyOn(client.getQueryCache(), 'subscribe')
    let drawn = 0
    const { unmount } = renderHook(() => (drawn++, useFollowSessions()), { wrapper: wrapper(client) })
    await answered(client)
    expect(before.mock.calls.length > 1).toBe(timers) // one is `answered`'s own
    await told()
    drawn = 0
    for (let n = 0; n < 5; n++)
      act(() => void client.setQueryData<Session[]>(daemonKey(hub.id, 'sessions'), [session('builder', { last_message: `${n}` })]))
    await told()
    expect(drawn).toBe(0)
    unmount()
  }
})

it('a row takes its own clock alone: another session’s timer draws nothing in it', async () => {
  const hub = fakeHub('box', { triggers: [timer('check-ci')] })
  const client = testClient()
  let drawn = 0
  renderHook(() => useFollowSessions(), { wrapper: wrapper(client) })
  const { result } = renderHook(() => (drawn++, useHasActiveTimer(hub.id, 'builder')))
  await answered(client)
  await waitFor(() => expect(result.current).toBe(true))
  drawn = 0
  const tell = (list: Trigger[]) => {
    client.setQueryData<Trigger[]>(triggersKey(hub.id), list)
    return told()
  }
  await tell([timer('check-ci', { last_run: run(7, at(14, 14)) }), timer('b', { session_id: 'other' })])
  expect(drawn).toBe(0)
  await tell([timer('check-ci', { enabled: false, paused_by: 'owner' })])
  expect([drawn, result.current]).toEqual([1, false])
})
