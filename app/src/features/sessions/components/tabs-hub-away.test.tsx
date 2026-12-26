// A hub that is away: the app reaches its computer directly (`lib/daemons/fallback.ts`), and the session page follows.
// The tabs stay the ones there were.
import {
  Outlet,
  RouterProvider,
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  useNavigate,
  useParams,
} from '@tanstack/react-router'
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { useEffect } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import { directPlace, useFallback } from '@/lib/daemons/fallback'
import { useDaemonsStore } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useSessionTabsSync } from '../hooks/use-session-tabs-sync'
import type { SessionEntry } from '../model/facets'
import { makeSessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'
import { SessionActions } from './session-actions'
import { SessionTabBar } from './session-tab-bar'

const hub = { id: 'hub', name: 'hub', url: 'http://hub.test', token: 't' } as Daemon
const direct = { id: 'hub~laptop', name: 'laptop', url: DAEMON_URL, token: 'd', via: 'hub', node: 'laptop' } as Daemon
const session = (id: string, name: string) =>
  ({
    id,
    name,
    runtime: 'claude-code',
    source: 'adopted',
    cwd: '/home/me/web',
    machine: 'laptop',
    state: 'idle',
    unread: false,
    needs_attention: false,
    notify: 'all',
    capabilities: {},
    archived_at: '2026-10-26T10:00:00Z',
    updated_at: '2026-10-25T10:00:00Z',
  }) as unknown as Session
const entry = (daemon: Daemon, id: string, name: string): SessionEntry => ({
  key: `${daemon.id}/${id}`,
  daemon,
  session: session(id, name),
})
const HUBS = ['a', 'b', 'c'].map((id) => entry(hub, `laptop~${id}`, `Hub ${id}`))
const DIRECT = ['a', 'b', 'c'].map((id) => entry(direct, id, `Live ${id}`))

const keys = () => useSessionTabs.getState().tabs.map((t) => t.key)
const tabs = () => within(screen.getByRole('navigation', { name: 'Open sessions' })).getAllByRole('link')
const marked = () => tabs().findIndex((t) => t.getAttribute('aria-current') === 'page')

async function app() {
  const root = createRootRoute()
  const layout = createRoute({
    getParentRoute: () => root,
    id: '_sessions',
    component: function Layout() {
      const params = useParams({ strict: false }) as { daemonId?: string; sessionId?: string }
      const open = params.daemonId && params.sessionId ? { daemonId: params.daemonId, sessionId: params.sessionId } : undefined
      const down = useFallback((f) => f.down)
      const entries = 'hub' in down ? [...HUBS, ...DIRECT] : HUBS // the hub's last list is kept while it is away
      useSessionTabsSync(open, entries, true)
      return (
        <>
          <SessionTabBar entries={entries} open={open} />
          <Outlet />
        </>
      )
    },
  })
  const list = createRoute({ getParentRoute: () => layout, path: '/' })
  const page = createRoute({
    getParentRoute: () => layout,
    path: 'd/$daemonId/s/$sessionId',
    // As the session's page follows (`useFollowFallback`), and its menu.
    component: function Page() {
      const { daemonId, sessionId } = page.useParams()
      const navigate = useNavigate()
      const down = useFallback((f) => f.down)
      useEffect(() => {
        const to = directPlace([hub, direct], daemonId, sessionId, down)
        if (to) void navigate({ to: '/d/$daemonId/s/$sessionId', params: to, replace: true })
      }, [daemonId, sessionId, down, navigate])
      return (
        <SessionActions daemonId={daemonId} session={session(sessionId, 'Live')} open>
          {(actions) => <button onClick={() => actions.find((a) => a.id === 'delete')!.run()}>Menu’s delete</button>}
        </SessionActions>
      )
    },
  })
  const router = createRouter({
    routeTree: root.addChildren([layout.addChildren([list, page])]),
    history: createMemoryHistory({ initialEntries: ['/d/hub/s/laptop~a'] }),
  })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  await screen.findByRole('navigation', { name: 'Open sessions' })
  const at = (path: string) => vi.waitFor(() => expect(router.state.location.pathname).toBe(path))
  return { at }
}

beforeEach(() => {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query.startsWith('(min-width'),
    addEventListener() {},
    removeEventListener() {},
  }))
  useDaemonsStore.setState({ daemons: [hub, direct] })
  useFallback.setState({ down: {} })
  useSessionTabs.setState({ enabled: true, tabs: HUBS.map((e) => makeSessionTab('hub', e.session.id, e.session.name)), activeKey: null })
})

it('keeps the same tabs in the same order while its hub is away and once it is back, the open one marked, their names live', async () => {
  const { at } = await app()
  const before = keys()
  act(() => useFallback.getState().setDown('hub', true))
  await at('/d/hub~laptop/s/a')
  expect(marked()).toBe(0)
  expect(tabs().map((t) => t.textContent)).toEqual(['Live a', 'Live b', 'Live c'])
  for (const [i, id] of [
    [2, 'c'],
    [1, 'b'],
  ] as const) {
    fireEvent.click(tabs()[i]!)
    await at(`/d/hub~laptop/s/${id}`)
    expect(marked()).toBe(i)
  }
  expect(keys()).toEqual(before)
  act(() => useFallback.getState().setDown('hub', false))
  await at('/d/hub/s/laptop~b')
  expect(keys()).toEqual(before)
  expect(marked()).toBe(1)
})

it('closes the open tab by its × while the hub is away', async () => {
  const { at } = await app()
  act(() => useFallback.getState().setDown('hub', true))
  await at('/d/hub~laptop/s/a')
  fireEvent.click(screen.getByRole('button', { name: 'Close Live a' }))
  await at('/d/hub~laptop/s/b')
  expect(keys()).toEqual(['hub/laptop~b', 'hub/laptop~c'])
  expect(marked()).toBe(0)
})

it('a session deleted while the hub is away takes its tab with it', async () => {
  server.use(http.delete(`${DAEMON_URL}/v1/sessions/a`, () => new HttpResponse(null, { status: 204 })))
  const { at } = await app()
  act(() => useFallback.getState().setDown('hub', true))
  await at('/d/hub~laptop/s/a')
  fireEvent.click(screen.getByRole('button', { name: 'Menu’s delete' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Delete' }))
  await at('/d/hub~laptop/s/b')
  expect(keys()).toEqual(['hub/laptop~b', 'hub/laptop~c'])
})
