// A hub that is away: the app reaches its computer directly (`lib/daemons/fallback.ts`), and the session page follows.
// The tabs stay the ones there were.
import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it, vi } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import { directPlace, useFallback } from '@/lib/daemons/fallback'
import { useDaemonsStore } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { wrapper } from '@/test/render'
import { server } from '@/test/server'
import type { SessionEntry } from '../model/facets'
import { tabsOf } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'
import { SessionTabBar } from './session-tab-bar'

const hub = { id: 'hub', name: 'hub', url: 'http://hub.test', token: 't' } as Daemon
const direct = { id: 'hub~laptop', name: 'laptop', url: 'http://laptop.test', token: 'd', via: 'hub', node: 'laptop' } as Daemon
const entry = (daemon: Daemon, id: string, pinned: boolean): SessionEntry => ({
  key: `${daemon.id}/${id}`,
  daemon,
  session: wholeSession({ id, name: id.replace('laptop~', ''), cwd: '/home/me/web', pinned }),
})
const HUBS = ['a', 'b', 'c'].map((id) => entry(hub, `laptop~${id}`, true))
const DIRECT = ['a', 'b', 'c'].map((id) => entry(direct, id, false)) // the pins are the hub's: its computer knows none
const NONE: string[] = []

beforeEach(() => {
  useFallback.setState({ down: {} })
  useSessionTabs.setState({ enabled: true, order: ['hub/laptop~c', 'hub/laptop~a', 'hub/laptop~b'] })
})

it('keeps the same tabs in the same order while its hub is away and once it is back, the open one marked', async () => {
  const root = createRootRoute()
  const page = createRoute({
    getParentRoute: () => root,
    path: '/d/$daemonId/s/$sessionId',
    component: function Page() {
      const down = useFallback((f) => f.down)
      const entries = 'hub' in down ? [...HUBS, ...DIRECT] : HUBS // the hub's last list is kept while it is away
      return <SessionTabBar entries={entries} tabs={tabsOf(entries)} open={page.useParams()} projectOrder={NONE} groups={[]} orderKnown />
    },
  })
  const router = createRouter({
    routeTree: root.addChildren([page]),
    history: createMemoryHistory({ initialEntries: ['/d/hub/s/laptop~a'] }),
  })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  await screen.findByRole('navigation', { name: 'Pinned sessions' })
  const tabs = () => within(screen.getByRole('navigation', { name: 'Pinned sessions' })).getAllByRole('link')
  const seen = () => tabs().map((t) => `${t.title[0]}${t.getAttribute('aria-current') ? '*' : ''}`)
  /** As the session's page follows (`useFollowFallback`). */
  const follow = async (daemonId: string, sessionId: string) => {
    const params = directPlace([hub, direct], daemonId, sessionId, useFallback.getState().down)!
    await act(() => router.navigate({ to: '/d/$daemonId/s/$sessionId', params } as never))
  }
  expect(seen()).toEqual(['c', 'a*', 'b'])
  act(() => useFallback.getState().setDown('hub', true))
  await follow('hub', 'laptop~a')
  expect(router.state.location.pathname).toBe('/d/hub~laptop/s/a')
  expect(seen()).toEqual(['c', 'a*', 'b'])
  fireEvent.click(tabs()[2]!)
  await vi.waitFor(() => expect(seen()).toEqual(['c', 'a', 'b*']))
  await follow('hub', 'laptop~b')
  act(() => useFallback.getState().setDown('hub', false))
  await follow('hub~laptop', 'b')
  expect(seen()).toEqual(['c', 'a', 'b*'])
  expect(useSessionTabs.getState().order).toEqual(['hub/laptop~c', 'hub/laptop~a', 'hub/laptop~b'])
})

it('its × asks the hub, never the computer, also when the computer has a pin of its own', async () => {
  const asked: string[] = []
  server.use(
    http.post('*/v1/sessions/:id/pin', ({ request }) => {
      asked.push(request.url)
      return HttpResponse.error()
    }),
  )
  useDaemonsStore.setState({ daemons: [hub, direct] })
  useFallback.setState({ down: { hub: Date.now() } })
  const entries = [...HUBS, entry(direct, 'a', true)]
  const root = createRootRoute({
    component: () => <SessionTabBar entries={entries} tabs={tabsOf(entries)} projectOrder={NONE} groups={[]} orderKnown />,
  })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={createRouter({ routeTree: root, history: createMemoryHistory() }) as never} />
    </Wrapper>,
  )
  fireEvent.click(await screen.findByRole('button', { name: 'Unpin a' }))
  await vi.waitFor(() => expect(asked).toEqual(['http://hub.test/v1/sessions/laptop~a/pin']))
})
