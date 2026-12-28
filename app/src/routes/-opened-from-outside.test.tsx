import { Outlet, RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest'
import { PaletteHost } from '@/features/palette/components/palette-host'
import { usePalette } from '@/features/palette/store'
import { useKeptChipGroups } from '@/features/sessions/api/kept-chip-groups'
import { useListFollow } from '@/features/sessions/follow-store'
import { useSayDrawn } from '@/features/sessions/hooks/use-list-after'
import { useLookedAt } from '@/features/sessions/looked-at-store'
import type { ChipGroup } from '@/features/sessions/model/chip-groups'
import { parseListSearch, type ListSearch } from '@/features/sessions/model/search'
import { useListMemory, useListPrefs } from '@/features/sessions/store'
import { useSessionTabs } from '@/features/sessions/tabs-store'
import { wholeSession } from '@/fixtures/session'
import { useLayoutDrawer } from '@/lib/layout-drawer'
import { SIDEBAR_QUERY, SPLIT_QUERY } from '@/lib/use-media-query'
import { addDaemon, preloadRoute, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { NotificationClicks } from './-notification-clicks'
import { Route } from './_sessions'

// A session opened by a notification or the search: the list goes with it only from a group that does not hold it.

beforeAll(() => preloadRoute(Route), 60_000)

const session = (id: string, project: string) =>
  wholeSession({ id, name: id, cwd: `/home/me/${project}`, project, project_source: 'set', state: 'idle' })
const group = (id: string, ...projects: string[]): ChipGroup => ({ id, name: `Group ${id}`, projects, sessions: [], roles: [] })
const GROUPS = [group('one', 'garden'), group('two', 'kitchen')]
const HIT = {
  session_id: 'oven',
  seq: 5,
  at: null,
  role: 'agent',
  archived: false,
  node: null,
  snippet: [{ text: 'preheat it', match: true }],
}
let sessions: () => Response | Promise<Response>
let worker: ServiceWorkerContainer

beforeEach(() => {
  worker = new EventTarget() as ServiceWorkerContainer
  worker.getRegistrations = async () => []
  Object.defineProperty(navigator, 'serviceWorker', { value: worker, configurable: true })
  sessions = () => HttpResponse.json([session('leaf', 'garden'), session('oven', 'kitchen')])
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () => sessions()),
    http.get(`${DAEMON_URL}/v1/chip-groups`, () => HttpResponse.json({ groups: GROUPS })),
    http.get(`${DAEMON_URL}/v1/project-order`, () => HttpResponse.json({ projects: [] })),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({ hues: {} })),
    http.get(`${DAEMON_URL}/v1/usage`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
    http.post(`${DAEMON_URL}/v1/search`, () => HttpResponse.json({ hits: [HIT], late: [], off: false })),
  )
  useSessionTabs.setState({ enabled: true, order: [] })
  useKeptChipGroups.setState({ byDaemon: {}, orders: {} })
  useListFollow.setState({ to: null, aside: null, waits: false })
  useListPrefs.setState({ group: null, collapsed: [] })
  useListMemory.setState({ lastSearch: {} })
  useLookedAt.setState({ chips: {} })
})
afterEach(() => {
  act(() => usePalette.setState({ open: false, query: '' }))
  Reflect.deleteProperty(navigator, 'serviceWorker')
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

async function page(at: string, { room = true, listed = true } = {}) {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: room && [SPLIT_QUERY, SIDEBAR_QUERY].includes(query),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
  const { id } = addDaemon()
  const root = createRootRoute({
    component: () => (
      <>
        <NotificationClicks />
        <PaletteHost />
        <Outlet />
      </>
    ),
  })
  const layout = createRoute({
    getParentRoute: () => root,
    id: '_sessions',
    validateSearch: parseListSearch,
    component: Route.options.component,
  })
  const list = createRoute({ getParentRoute: () => layout, path: '/', component: () => null })
  const sessionPage = createRoute({
    getParentRoute: () => layout,
    path: '/d/$daemonId/s/$sessionId',
    component: function Session() {
      const { daemonId, sessionId } = sessionPage.useParams()
      useSayDrawn(daemonId, sessionId, true)
      return null
    },
  })
  const todo = createRoute({ getParentRoute: () => layout, path: '/inbox', component: () => null }) // under the list's, as in the app
  const other = (path: string) => createRoute({ getParentRoute: () => root, path, component: () => null })
  const router = createRouter({
    routeTree: root.addChildren([layout.addChildren([list, sessionPage, todo]), other('/settings')]),
    history: createMemoryHistory({ initialEntries: [at] }),
  })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router as never} />
    </Wrapper>,
  )
  if (listed) {
    await screen.findByRole('link', { name: /Group one/ }, { timeout: 10_000 })
    await waitFor(() => expect(document.querySelector('[data-row]')).not.toBeNull())
  }
  const search = () => JSON.parse(JSON.stringify(router.state.location.search)) as ListSearch
  const path = () => router.state.location.pathname
  /** A notification tapped: the service worker's message, and whether it was answered before anything else ran. */
  const tapped = async (url: string) => {
    const answered = vi.fn()
    const e = new MessageEvent('message', { data: { type: 'navigate', url } })
    Object.defineProperty(e, 'ports', { value: [{ postMessage: answered }] })
    let atOnce = false
    await act(async () => {
      worker.dispatchEvent(e)
      atOnce = answered.mock.calls.length === 1
    })
    expect(atOnce).toBe(true)
    await waitFor(() => expect(router.state.location.href.replace(/\?chip.*|\?q.*/, '')).toBe(url))
  }
  return { router, search, path, tapped, notified: (session: string) => tapped(`/d/${id}/s/${session}`) }
}
const back = () => screen.queryByRole('button', { name: /^Back to/ })

for (const enabled of [true, false]) {
  const tabs = `tabs switched ${enabled ? 'on' : 'off'}`
  it(`a notification, ${tabs}, on a phone: a search stays`, async () => {
    useSessionTabs.setState({ enabled })
    const p = await page('/?q=ea', { room: false })
    await p.notified('oven')
    expect(p.search()).toEqual({ q: 'ea' })
    expect(useListFollow.getState()).toMatchObject({ to: null, aside: null })
  })

  it(`a notification, ${tabs}, with room: a search stays with All sessions or a group that holds it`, async () => {
    useSessionTabs.setState({ enabled })
    const p = await page('/?q=ea')
    await p.notified('oven')
    expect(p.search()).toEqual({ q: 'ea' })
    await act(() => p.router.navigate({ to: '/', search: { chip: 'one', q: 'ea' } } as never))
    await p.notified('leaf')
    expect(p.search()).toEqual({ chip: 'one', q: 'ea' })
    expect(back()).toBeNull()
  })

  it(`a notification, ${tabs}, with room: from another group its own, and one click brings group and search back`, async () => {
    useSessionTabs.setState({ enabled })
    const p = await page('/?chip=one&q=ea')
    await p.notified('oven')
    expect(p.search()).toEqual({ chip: 'two' })
    await waitFor(() => expect(back()).not.toBeNull())
    // Once the list has changed, and is painted: a press before is on the old one (`useListAfter`).
    await waitFor(() => expect(useListFollow.getState().waits).toBe(false))
    await act(() => new Promise((done) => setTimeout(done, 50)))
    fireEvent.click(back()!)
    await waitFor(() => expect(p.search()).toEqual({ chip: 'one', q: 'ea' }))
    expect(p.path()).toMatch(/\/oven$/)
    expect(back()).toBeNull()
  })
}

const chosen = () => document.querySelector('nav[aria-label="Projects"] a[data-current="true"]')?.textContent ?? 'none'

it('from Todo on a phone, a page of its own: by the group chosen before it', async () => {
  const p = await page('/?chip=one', { room: false })
  await act(() => p.router.navigate({ to: '/inbox' } as never))
  await p.notified('leaf')
  expect(p.search()).toEqual({ chip: 'one' })
  await act(() => p.router.navigate({ to: '/inbox' } as never))
  await p.notified('oven')
  expect(p.search()).toEqual({ chip: 'two' })
})

for (const way of ['a notification', 'the search'] as const)
  it(`from Todo on a phone by ${way}, then Back: the group is still the one chosen, on the list and in its drawer`, async () => {
    const p = await page('/', { room: false })
    await act(() => p.router.navigate({ to: '/', search: { chip: 'one' } } as never))
    await waitFor(() => expect(chosen()).toMatch(/^Group one/))
    await act(() => p.router.navigate({ to: '/inbox' } as never))
    if (way === 'a notification') await p.notified('leaf')
    else {
      act(() => usePalette.getState().setOpen(true))
      fireEvent.change(await screen.findByRole('combobox'), { target: { value: 'leaf' } })
      fireEvent.click(await screen.findByRole('option', { name: /^leaf/ }))
      await waitFor(() => expect(p.path()).toMatch(/\/leaf$/))
    }
    act(() => useLayoutDrawer.getState().setOpen(true))
    await waitFor(() => expect(chosen()).toMatch(/^Group one/))
    act(() => useLayoutDrawer.getState().setOpen(false))
    const seen: string[] = []
    for (let i = 0; i < 2; i++) {
      act(() => p.router.history.back())
      await act(() => new Promise((done) => setTimeout(done, 200)))
      seen.push(`${p.path()} ${JSON.stringify(p.search())} ${chosen()}`)
    }
    // Todo first, a sheet over a list its address says nothing of; then the list as it was left.
    expect(seen).toEqual(['/inbox {} none', '/ {"chip":"one"} Group one1'])
  })

it('from Todo beside the list, which shows All sessions there: it stays', async () => {
  const shows = () => [
    document.querySelector('[data-component="session list"] h1')!.textContent,
    chosen(),
    document.querySelectorAll('[data-row]').length,
  ]
  const p = await page('/?chip=one')
  expect(chosen()).toMatch(/^Group one/)
  await act(() => p.router.navigate({ to: '/inbox' } as never))
  await waitFor(() => expect(shows()).toEqual(['All sessions', 'none', 2])) // no group marked, every session there
  await p.notified('oven')
  expect(p.search()).toEqual({})
  expect(shows()).toEqual(['All sessions', 'none', 2])
})

it('a notification before the sessions have come: opened and answered at once, the list’s address left alone', async () => {
  sessions = () => new Promise<Response>(() => {})
  const p = await page('/?chip=one', { listed: false })
  await waitFor(() => expect(p.path()).toBe('/'))
  await p.notified('oven')
  expect(p.search()).toEqual({ chip: 'one' })
})

it('a notification of anything but a session goes where it points, as it is; and one listener hears them all', async () => {
  const listen = vi.spyOn(worker, 'addEventListener')
  const p = await page('/?chip=one')
  await p.tapped('/inbox?item=3')
  await act(() => p.router.navigate({ to: '/', search: { chip: 'one' } } as never))
  expect(listen.mock.calls.filter(([type]) => type === 'message')).toHaveLength(1)
})

for (const way of ['a notification', 'the search'] as const)
  it(`the concierge, by ${way}: in the list of the chosen group already, which stays`, async () => {
    sessions = () => HttpResponse.json([session('leaf', 'garden'), { ...session('desk', 'attic'), role: 'concierge' }])
    const p = await page('/?chip=one')
    await waitFor(() => expect(document.querySelectorAll('[data-row]')).toHaveLength(2))
    if (way === 'a notification') await p.notified('desk')
    else {
      act(() => usePalette.getState().setOpen(true))
      fireEvent.change(await screen.findByRole('combobox'), { target: { value: 'desk' } })
      fireEvent.click(await screen.findByRole('option', { name: /^desk/ }))
      await waitFor(() => expect(p.path()).toMatch(/\/desk$/))
    }
    expect(p.search()).toEqual({ chip: 'one' })
    expect(back()).toBeNull()
  })

it('the search: a session, and words found in one, take the list to its group like a notification', async () => {
  const p = await page('/?chip=one&q=ea')
  const find = async (words: string, option: RegExp) => {
    act(() => usePalette.getState().setOpen(true))
    fireEvent.change(await screen.findByRole('combobox'), { target: { value: words } })
    fireEvent.click(await screen.findByRole('option', { name: option }, { timeout: 5000 }))
  }
  await find('oven', /^oven/)
  await waitFor(() => expect(p.path()).toMatch(/\/oven$/))
  expect(p.search()).toEqual({ chip: 'two' })
  await act(() => p.router.navigate({ to: '/', search: { chip: 'one' } } as never))
  await find('preheat', /preheat it/)
  await waitFor(() => expect(p.path()).toMatch(/\/oven$/))
  expect(p.search()).toEqual({ chip: 'two' })
})
