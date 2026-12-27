import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest'
import { useKeptChipGroups } from '@/features/sessions/api/kept-chip-groups'
import { parseListSearch } from '@/features/sessions/model/search'
import { useSessionTabs } from '@/features/sessions/tabs-store'
import { wholeSession } from '@/fixtures/session'
import type { Session } from '@/lib/api/types'
import { SIDEBAR_QUERY, SPLIT_QUERY } from '@/lib/use-media-query'
import { addDaemon, preloadRoute, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { Route } from './_sessions'

// A pinned session has a tab, or a place in the list's Pinned group: never both, never neither.

beforeAll(() => preloadRoute(Route), 60_000)

let wide: boolean
let sessions: Session[]
const session = (id: string, project: string, over: Partial<Session> = {}) =>
  wholeSession({ id, name: id, cwd: `/home/me/${project}`, project, project_source: 'set', state: 'idle', ...over })

beforeEach(() => {
  wide = true
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query === SPLIT_QUERY || (wide && query === SIDEBAR_QUERY),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
  sessions = [session('plan', 'web', { pinned: true }), session('review', 'web'), session('ship', 'api', { pinned: true })]
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json(sessions)),
    http.get(`${DAEMON_URL}/v1/chip-groups`, () => HttpResponse.json({ groups: [] })),
    http.get(`${DAEMON_URL}/v1/project-order`, () => HttpResponse.json({ projects: [] })),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({ hues: {} })),
    http.get(`${DAEMON_URL}/v1/usage`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
  )
  useSessionTabs.setState({ enabled: true, order: [] })
  useKeptChipGroups.setState({ byDaemon: {}, orders: {} })
})
afterEach(() => vi.unstubAllGlobals())

async function page(at = '/', paired: (daemonId: string) => void = () => {}) {
  paired(addDaemon().id)
  const root = createRootRoute()
  const layout = createRoute({
    getParentRoute: () => root,
    id: '_sessions',
    validateSearch: parseListSearch,
    component: Route.options.component,
  })
  const under = (path: string) => createRoute({ getParentRoute: () => layout, path, component: () => null })
  const router = createRouter({
    routeTree: root.addChildren([
      layout.addChildren([under('/'), under('/inbox'), under('/d/$daemonId/s/$sessionId')]),
      createRoute({ getParentRoute: () => root, path: '/settings', component: () => null }),
    ]),
    history: createMemoryHistory({ initialEntries: [at] }),
  })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router as never} />
    </Wrapper>,
  )
  await waitFor(() => expect(document.querySelector('[data-row]')).not.toBeNull(), { timeout: 10_000 })
  return router
}

/** Each group of the list with its sessions, and the tabs. */
const seen = () => ({
  tabs: [...document.querySelectorAll('[data-tab-id]')].map((el) => el.getAttribute('data-tab-id')!.split('/')[1]),
  list: Object.fromEntries(
    [...document.querySelectorAll('[data-component="session list"] section')].map((el) => [
      el.getAttribute('aria-label'),
      [...el.querySelectorAll('[data-row]')].map((row) => row.getAttribute('data-row')!.split('/')[1]),
    ]),
  ),
})
const AS_TABS = { tabs: ['ship', 'plan'], list: { api: ['ship'], web: ['plan', 'review'] } }
const AS_BEFORE = { tabs: [], list: { Pinned: ['plan', 'ship'], web: ['review'] } }

it.each(['/', '/inbox'])('at %s the pinned sessions are tabs, and in the list each stands in its own project', async (at) => {
  await page(at)
  expect(seen()).toEqual(AS_TABS)
})

it('under another grouping they stand in their own group too', async () => {
  await page('/?group=status')
  expect(seen()).toEqual({ tabs: AS_TABS.tabs, list: { Idle: ['plan', 'review', 'ship'] } })
})

it('switched off, or with no room for them, the list has its Pinned group and there is no tab', async () => {
  await page()
  act(() => useSessionTabs.setState({ enabled: false }))
  expect(seen()).toEqual(AS_BEFORE)
  act(() => useSessionTabs.setState({ enabled: true }))
  expect(seen()).toEqual(AS_TABS)
})

it('a narrow window: as before there were tabs', async () => {
  wide = false
  await page()
  expect(seen()).toEqual(AS_BEFORE)
})

it('a pinned session that is hidden has no tab: in the Hidden view it is among the pinned, as before', async () => {
  sessions.push(session('put-away', 'web', { pinned: true, hidden: true, listing: 'hidden' }))
  await page('/?view=hidden')
  expect(seen()).toEqual({ tabs: AS_TABS.tabs, list: { Pinned: ['put-away'] } })
})

/** Unpinned while the server refuses: gone at once, then back where it was. */
async function comesBack(unpin: () => Promise<void> | void) {
  let refuse = () => {}
  server.use(
    http.post(
      `${DAEMON_URL}/v1/sessions/:id/pin`,
      () => new Promise<Response>((done) => (refuse = () => done(HttpResponse.json({ detail: 'busy' }, { status: 503 })))),
    ),
  )
  await unpin()
  await waitFor(() => expect(seen().tabs).toEqual(['plan']))
  expect(seen().list).toEqual(AS_TABS.list) // no row moves for it
  await waitFor(() => {
    refuse()
    expect(seen()).toEqual(AS_TABS)
  })
  expect(useSessionTabs.getState().order.map((key) => key.split('/')[1])).toEqual(AS_TABS.tabs)
}

it('a tab whose unpin by × could not be saved is back at its old place', async () => {
  await page()
  await comesBack(() => void fireEvent.click(screen.getByRole('button', { name: 'Unpin ship' })))
})

it('and so is one unpinned from its row’s menu', async () => {
  await page()
  await comesBack(async () => {
    const row = document.querySelector<HTMLElement>('[data-row$="/ship"]')!
    fireEvent.contextMenu(within(row).getAllByRole('link')[0]!, { clientX: 40, clientY: 12 })
    fireEvent.click(await screen.findByRole('menuitem', { name: /Unpin/ }))
  })
})

/** The hub sends one of the lists it keeps whole late: what changes it is off until then. */
async function onlyOnceAnswered(
  path: string,
  answer: object,
  change: () => HTMLElement,
  off: (el: HTMLElement) => boolean,
  paired?: (daemonId: string) => void,
) {
  let late = () => {}
  const asked = new Promise<void>((done) => (late = done))
  server.use(http.get(`${DAEMON_URL}/v1/${path}`, () => asked.then(() => HttpResponse.json(answer))))
  await page('/', paired)
  await waitFor(() => expect(off(change())).toBe(true))
  late()
  await waitFor(() => expect(off(change())).toBe(false))
}

it('projects are moved only once the hub has sent their order', () =>
  onlyOnceAnswered(
    'project-order',
    { projects: [] },
    () => screen.getByRole('button', { name: 'Move web' }),
    (handle) => handle.getAttribute('aria-disabled') === 'true',
  ))

it('groups kept from last time are changed only once the hub has sent its own', async () => {
  const kept = [{ id: 'g', name: 'Focus', projects: ['web'], sessions: [] }]
  await onlyOnceAnswered(
    'chip-groups',
    { groups: kept },
    () => screen.getByRole('button', { name: 'New group' }),
    (add) => add.hasAttribute('disabled'),
    (id) => useKeptChipGroups.setState({ byDaemon: { [id]: kept } }),
  )
})

it('an order of projects kept from last time is the list’s alone: the tabs go by the hub’s answer', async () => {
  let answer = () => {}
  const asked = new Promise<void>((done) => (answer = done))
  server.use(
    http.get(`${DAEMON_URL}/v1/project-order`, async () => {
      await asked
      return HttpResponse.json({ projects: ['api', 'web'] }) // changed on another device
    }),
  )
  await page('/', (id) => useKeptChipGroups.setState({ orders: { [id]: ['web', 'api'] } }))
  expect(seen().tabs).toEqual(['ship', 'plan']) // by name, as before any answer: not web first, as in the list
  expect(Object.keys(seen().list)).toEqual(['web', 'api'])
  await act(() => new Promise((r) => setTimeout(r, 50)))
  expect(useSessionTabs.getState().order).toEqual([])

  answer()
  await waitFor(() => expect(Object.keys(seen().list)).toEqual(['api', 'web']))
  expect(seen().tabs).toEqual(['ship', 'plan'])
  const kept = useSessionTabs.getState().order.map((key) => key.split('/')[1])
  expect(kept.filter((id) => id === 'ship' || id === 'plan')).toEqual(['ship', 'plan'])
})

it('nor is it kept as the tabs’ own when the hub cannot answer', async () => {
  server.use(http.get(`${DAEMON_URL}/v1/project-order`, () => new HttpResponse(null, { status: 502 })))
  await page('/', (id) => useKeptChipGroups.setState({ orders: { [id]: ['web', 'api'] } }))
  await waitFor(() => expect(useSessionTabs.getState().order.map((key) => key.split('/')[1])).toEqual(['ship', 'plan']))
  expect(seen().tabs).toEqual(['ship', 'plan'])
  expect(Object.keys(seen().list)).toEqual(['web', 'api'])
})
