import { act, render } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { addDaemon, answered, testClient, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import type { SessionEntry } from '../model/facets'
import { makeSessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'
import { ForgetRemovedDaemonsTabs, ForgetRemovedNodesTabs } from './use-forget-removed-tabs'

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

it('a computer removed from its hub takes its tabs with it, not one offline, nor one that just joined', async () => {
  const hub = addDaemon()
  server.use(http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([{ name: 'laptop', online: false }])))
  const tab = (id: string) => makeSessionTab(hub.id, id, id)
  useSessionTabs.setState({ tabs: [tab('own'), tab('laptop~a'), tab('gone~b'), tab('joined~c')] })
  const client = testClient()
  const entries = [{ key: `${hub.id}/joined~c`, daemon: hub, session: { id: 'joined~c', name: 'c' } as Session }] as SessionEntry[]
  render(<ForgetRemovedNodesTabs entries={entries} active />, { wrapper: wrapper(client) })
  expect(keys()).toHaveLength(4) // the hub has not answered yet
  await answered(client)
  expect(keys()).toEqual([`${hub.id}/own`, `${hub.id}/laptop~a`, `${hub.id}/joined~c`])
})
