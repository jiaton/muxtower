// The session tabs switched off: the list and its rows as they were before there were tabs.
import { Outlet, RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import type { SessionEntry } from '../model/facets'
import type { RowNode } from '../model/list'
import { makeSessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'
import { RowView } from './session-tree'
import { SessionListRow } from './session-list-row'

const KEY = 'muxtower.session-tabs'
const session = {
  id: 's1',
  name: 'Round two',
  runtime: 'claude-code',
  cwd: '/home/me/web',
  source: 'adopted',
  machine: 'hub',
  state: 'idle',
  needs_attention: false,
  notify: 'all',
  capabilities: {},
  updated_at: '2026-10-25T10:00:00Z',
} as unknown as Session

let written: ReturnType<typeof vi.spyOn>
beforeEach(() => {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query.startsWith('(min-width'),
    addEventListener() {},
    removeEventListener() {},
  }))
  useSessionTabs.setState({ enabled: false, tabs: [makeSessionTab('d9', 'kept', 'Kept')], activeKey: null })
  written = vi.spyOn(Storage.prototype, 'setItem')
})
afterEach(() => {
  written.mockRestore()
  vi.unstubAllGlobals()
})
const tabWrites = () => written.mock.calls.filter(([key]: unknown[]) => key === KEY)

async function renderAt(path: string, row: React.ReactNode) {
  const root = createRootRoute()
  const sessions = createRoute({
    getParentRoute: () => root,
    id: '_sessions',
    component: () => (
      <>
        {row}
        <Outlet />
      </>
    ),
  })
  const list = createRoute({ getParentRoute: () => sessions, path: '/' })
  const page = createRoute({ getParentRoute: () => sessions, path: 'd/$daemonId/s/$sessionId' })
  const router = createRouter({
    routeTree: root.addChildren([sessions.addChildren([list, page])]),
    history: createMemoryHistory({ initialEntries: [path] }),
  })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  await router.load()
  return router
}

it('a side chat opened from the drawer’s list is a page of its own, with a way back', async () => {
  const hub = addDaemon()
  const entry = (id: string, over: Partial<Session> = {}): SessionEntry => ({
    key: `${hub.id}/${id}`,
    daemon: hub,
    session: { ...session, id, ...over },
  })
  const node = {
    key: `${hub.id}/s1`,
    entry: entry('s1'),
    depth: 0,
    rails: [],
    last: true,
    forks: [],
    forkCount: 0,
    sideChats: [entry('chat', { side_chat: true, last_message: 'About the colours' })],
  } as unknown as RowNode
  const router = await renderAt(`/d/${hub.id}/s/s1`, <RowView node={node} context={{ replace: true }} />)
  fireEvent.click(await screen.findByRole('button', { name: /1 side chat/ }))
  const before = router.history.length
  fireEvent.click(screen.getByRole('link', { name: /About the colours/ }))
  await vi.waitFor(() => expect(router.state.location.pathname).toBe(`/d/${hub.id}/s/chat`))
  expect(router.history.length).toBe(before + 1)
  expect(tabWrites()).toEqual([])
})

it.each(['the open one', 'another'])('an archived session deleted (%s) writes nothing to the tabs', async (which) => {
  const hub = addDaemon()
  const deleted = vi.fn()
  server.use(
    http.delete(`${DAEMON_URL}/v1/sessions/s1`, () => {
      deleted()
      return new HttpResponse(null, { status: 204 })
    }),
  )
  useSessionTabs.setState({ tabs: [makeSessionTab(hub.id, 's1', 'Round two'), makeSessionTab(hub.id, 's2', 'Two')] })
  written.mockClear()
  const archived = { ...session, archived_at: '2026-10-26T10:00:00Z' } as Session
  const path = which === 'another' ? '/' : `/d/${hub.id}/s/s1`
  const router = await renderAt(path, <SessionListRow entry={{ key: `${hub.id}/s1`, daemon: hub, session: archived }} />)
  fireEvent.contextMenu(await screen.findByRole('link'), { clientX: 40, clientY: 12 })
  fireEvent.click(await screen.findByRole('menuitem', { name: /Delete/ }))
  fireEvent.click(await screen.findByRole('button', { name: /Delete/ }))
  await vi.waitFor(() => expect(deleted).toHaveBeenCalled())
  await vi.waitFor(() => expect(router.state.location.pathname).toBe('/'))
  await vi.waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
  expect(tabWrites()).toEqual([])
  expect(useSessionTabs.getState().tabs).toHaveLength(2)
})
