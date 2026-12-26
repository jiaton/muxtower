import { act, render, renderHook } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it, vi } from 'vitest'
import { useRemoveNode } from '@/features/daemons/api/use-nodes'
import { useDaemonsStore } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { addDaemon, answered, testClient, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { makeSessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'
import { ForgetRemovedDaemonsTabs, ForgetRemovedNodesTabs, NodesOfTabs } from './use-forget-removed-tabs'

const keys = () => useSessionTabs.getState().tabs.map((t) => t.key)
const stored = () => localStorage.getItem('muxtower.session-tabs') ?? ''
const daemon = (id: string, token: string | null = 't') => ({ id, name: id, url: `http://${id}.test`, token }) as Daemon

beforeEach(() => {
  localStorage.clear()
  useSessionTabs.setState({ enabled: true, tabs: [], activeKey: null })
})

it.each([true, false])('a daemon removed takes its tabs and their names out of the browser (tabs on: %s)', (enabled) => {
  useDaemonsStore.setState({ daemons: [daemon('home'), daemon('office')] })
  useSessionTabs.setState({ enabled, tabs: [makeSessionTab('home', 's1', 'Garden'), makeSessionTab('office', 's2', 'Quarterly plan')] })
  render(<ForgetRemovedDaemonsTabs />)
  expect(keys()).toEqual(['home/s1', 'office/s2'])
  expect(stored()).toContain('Quarterly plan')
  act(() => useDaemonsStore.getState().remove('office'))
  expect(keys()).toEqual(['home/s1'])
  expect(stored()).not.toContain('Quarterly plan')
})

it('so does one unpaired, and one removed while the app was closed', () => {
  useDaemonsStore.setState({ daemons: [daemon('home', null)] })
  useSessionTabs.setState({ tabs: [makeSessionTab('home', 's1', 'Garden'), makeSessionTab('office', 's2', 'Quarterly plan')] })
  render(<ForgetRemovedDaemonsTabs />)
  expect(keys()).toEqual([])
  expect(stored()).not.toMatch(/Garden|Quarterly plan/)
})

it('keeps the tab of a daemon another window just paired', () => {
  useDaemonsStore.setState({ daemons: [daemon('home')] })
  render(<ForgetRemovedDaemonsTabs />)
  localStorage.setItem('muxtower.daemons', JSON.stringify({ state: { daemons: [daemon('home'), daemon('new')] }, version: 1 }))
  act(() => useSessionTabs.setState({ tabs: [makeSessionTab('home', 's1'), makeSessionTab('new', 's2')] }))
  expect(keys()).toEqual(['home/s1', 'new/s2'])
})

it('writes nothing while every tab’s daemon is there', () => {
  useDaemonsStore.setState({ daemons: [daemon('home')] })
  useSessionTabs.setState({ enabled: false, tabs: [makeSessionTab('home', 's1', 'Garden')] })
  const write = vi.spyOn(Storage.prototype, 'setItem')
  render(<ForgetRemovedDaemonsTabs />)
  act(() => useDaemonsStore.getState().add({ name: 'new', url: 'http://new.test', token: 't' }))
  expect(write.mock.calls.filter(([key]) => key === 'muxtower.session-tabs')).toEqual([])
  write.mockRestore()
})

const tab = (hub: Daemon, id: string) => makeSessionTab(hub.id, id, `Name of ${id}`)
const nodesKey = (hub: Daemon) => ['daemon', hub.id, 'nodes']

/** The root's part, beside a hub whose computers and sessions the app has or gets. */
function mounted(ids: string[], enabled: boolean) {
  const hub = addDaemon()
  const client = testClient()
  useSessionTabs.setState({ enabled, tabs: ids.map((id) => tab(hub, id)) })
  render(<ForgetRemovedNodesTabs />, { wrapper: wrapper(client) })
  const comes = (what: string, data: unknown) => act(() => void client.setQueryData(['daemon', hub.id, what], data))
  return { hub, client, comes }
}

it.each([true, false])(
  'a computer removed from its hub takes its tabs with it, not one offline, nor one that just joined (tabs on: %s)',
  (on) => {
    const asked = vi.spyOn(globalThis, 'fetch')
    const { hub, comes } = mounted(['own', 'laptop~a', 'gone~b', 'joined~c'], on)
    comes('nodes', [{ name: 'laptop', online: false }])
    expect(keys()).toHaveLength(4) // its sessions are not here yet: one of them may be on a computer that just joined
    comes('sessions', [{ id: 'joined~c', name: 'c' }])
    expect(keys()).toEqual([`${hub.id}/own`, `${hub.id}/laptop~a`, `${hub.id}/joined~c`])
    expect(stored()).not.toContain('Name of gone~b')
    expect(asked).not.toHaveBeenCalled()
    asked.mockRestore()
  },
)

it('new sessions alone close no tab by an old list of computers; a new list does', () => {
  const { hub, client, comes } = mounted([], true)
  act(() => void client.setQueryData(nodesKey(hub), [{ name: 'laptop' }], { updatedAt: Date.now() - 60_000 }))
  comes('sessions', [])
  act(() => useSessionTabs.setState({ tabs: [tab(hub, 'joined~a')] })) // by another window, meanwhile
  comes('sessions', [{ id: 'own', name: 'own' }])
  expect(keys()).toEqual([`${hub.id}/joined~a`])
  comes('nodes', [{ name: 'laptop' }])
  expect(keys()).toEqual([])
})

it('a hub that answers late, with nothing or with an error clears no tab', async () => {
  const { hub, client, comes } = mounted(['laptop~a'], true)
  comes('sessions', [])
  expect(keys()).toHaveLength(1) // no answer yet
  comes('nodes', [])
  expect(keys()).toHaveLength(1)
  server.use(http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json({ detail: 'starting' }, { status: 503 })))
  render(<NodesOfTabs active />, { wrapper: wrapper(client) })
  await act(() => client.refetchQueries({ queryKey: nodesKey(hub) }))
  expect(client.getQueryState(nodesKey(hub))?.status).toBe('error')
  expect(keys()).toHaveLength(1)
})

it('asks for the computers only while the tabs show, and only the hubs that have a tab on one', async () => {
  const asked = vi.fn()
  server.use(
    http.get(`${DAEMON_URL}/v1/nodes`, () => {
      asked()
      return HttpResponse.json([{ name: 'laptop', online: true }])
    }),
  )
  const hub = addDaemon()
  const client = testClient()
  useSessionTabs.setState({ tabs: [tab(hub, 'own')] })
  const { rerender } = render(<NodesOfTabs active />, { wrapper: wrapper(client) })
  await answered(client)
  expect(asked).not.toHaveBeenCalled()
  rerender(<NodesOfTabs active={false} />)
  act(() => useSessionTabs.setState({ tabs: [tab(hub, 'laptop~a')] }))
  await answered(client)
  expect(asked).not.toHaveBeenCalled()
  rerender(<NodesOfTabs active />)
  await answered(client)
  expect(asked).toHaveBeenCalledTimes(1)
})

it('the last computer of a hub, removed here, takes its tabs with it', async () => {
  const hub = addDaemon()
  server.use(http.delete(`${DAEMON_URL}/v1/nodes/laptop`, () => new HttpResponse(null, { status: 204 })))
  useSessionTabs.setState({ enabled: false, tabs: [tab(hub, 'own'), tab(hub, 'laptop~a')] })
  const { result } = renderHook(() => useRemoveNode(hub.id), { wrapper: wrapper() })
  await act(() => result.current.mutateAsync('laptop'))
  expect(keys()).toEqual([`${hub.id}/own`])
})
