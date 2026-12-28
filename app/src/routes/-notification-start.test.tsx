import { Outlet, RouterProvider, createBrowserHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest'
import { openLayer } from '@/components/ui/back-stack'
import { useKeptChipGroups } from '@/features/sessions/api/kept-chip-groups'
import { useListFollow } from '@/features/sessions/follow-store'
import { useSayDrawn } from '@/features/sessions/hooks/use-list-after'
import { useLookedAt } from '@/features/sessions/looked-at-store'
import type { ChipGroup } from '@/features/sessions/model/chip-groups'
import { parseListSearch } from '@/features/sessions/model/search'
import { useListPrefs } from '@/features/sessions/store'
import { useSessionTabs } from '@/features/sessions/tabs-store'
import { wholeSession } from '@/fixtures/session'
import { dropNotificationStart, readNotificationStart } from '@/lib/notification-start'
import { SIDEBAR_QUERY, SPLIT_QUERY } from '@/lib/use-media-query'
import { addDaemon, preloadRoute, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { Route } from './_sessions'

// The app started by a tapped notification: the list goes to the session's group once, unless something was done before.

beforeAll(() => preloadRoute(Route), 60_000)

const session = (id: string, project: string) =>
  wholeSession({ id, name: id, cwd: `/home/me/${project}`, project, project_source: 'set', state: 'idle' })
const SESSIONS = [session('leaf', 'garden'), session('oven', 'kitchen'), session('alone', 'attic')]
const group = (id: string, ...projects: string[]): ChipGroup => ({ id, name: `Group ${id}`, projects, sessions: [], roles: [] })
const GROUPS = [group('one', 'garden'), group('two', 'kitchen'), group('both', 'garden', 'kitchen')]
let stop = () => {}

beforeEach(() => {
  dropNotificationStart()
  useSessionTabs.setState({ enabled: true, order: [] })
  useKeptChipGroups.setState({ byDaemon: {}, orders: {} })
  useListFollow.setState({ to: null, aside: null, waits: false })
  useListPrefs.setState({ group: null, collapsed: [] })
  useLookedAt.setState({ chips: {} })
})
afterEach(() => {
  stop()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  window.history.replaceState(null, '', '/')
})

/** The app started on `id`'s address, as the notification opens it (`mark`: or as a plain link). The sessions and the groups
 *  come when they are told to. */
async function start(id: string, { mark = true, room = true, over = '' } = {}) {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: room && [SPLIT_QUERY, SIDEBAR_QUERY].includes(query),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
  let sessionsCome = () => {}
  let groupsCome = (_failed?: boolean) => {}
  const sessions = new Promise<void>((done) => (sessionsCome = done))
  const groups = new Promise<boolean | undefined>((done) => (groupsCome = done))
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, async () => (await sessions, HttpResponse.json(SESSIONS))),
    http.get(`${DAEMON_URL}/v1/chip-groups`, async () =>
      (await groups) ? new HttpResponse(null, { status: 503 }) : HttpResponse.json({ groups: GROUPS }),
    ),
    http.get(`${DAEMON_URL}/v1/project-order`, () => HttpResponse.json({ projects: [] })),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({ hues: {} })),
    http.get(`${DAEMON_URL}/v1/usage`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
  )
  const daemon = addDaemon()
  const query = [over, mark ? 'from=notification' : ''].filter(Boolean).join('&')
  window.history.replaceState(null, '', `/d/${daemon.id}/s/${id}${query ? `?${query}` : ''}`)
  readNotificationStart('/')
  const root = createRootRoute({ component: Outlet })
  const layout = createRoute({
    getParentRoute: () => root,
    id: '_sessions',
    validateSearch: parseListSearch,
    component: Route.options.component,
  })
  const list = createRoute({ getParentRoute: () => layout, path: '/', component: () => null })
  const page = createRoute({
    getParentRoute: () => layout,
    path: '/d/$daemonId/s/$sessionId',
    component: function Session() {
      const { daemonId, sessionId } = page.useParams()
      useSayDrawn(daemonId, sessionId, true)
      return null
    },
  })
  const settings = createRoute({ getParentRoute: () => root, path: '/settings', component: () => <p>settings</p> })
  const history = createBrowserHistory()
  const router = createRouter({ routeTree: root.addChildren([layout.addChildren([list, page]), settings]), history })
  stop = () => history.destroy()
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router as never} />
    </Wrapper>,
  )
  await waitFor(() => expect(document.querySelector('[data-component="session list"]')).not.toBeNull(), { timeout: 10_000 })
  const settle = () => act(() => new Promise((done) => setTimeout(done, 150)))
  const come = async (what: () => void) => {
    act(what)
    await settle()
  }
  return {
    router,
    settle,
    sessions: () => come(sessionsCome),
    groups: (failed?: boolean) => come(() => groupsCome(failed)),
    at: () => location.pathname.split('/').at(-1) + location.search,
  }
}

it.each([
  ['the first in the row', 'leaf', undefined, 'leaf?chip=one'],
  ['the one last looked at in', 'leaf', 'both', 'leaf?chip=both'],
  ['none holds it: All sessions', 'alone', undefined, 'alone'],
])('the list goes to the session’s group, without a step for Back: %s', async (_, id, looked, at) => {
  const steps = window.history.length
  const p = await start(id)
  const { daemonId } = p.router.state.matches.at(-1)!.params as { daemonId: string }
  if (looked) useLookedAt.setState({ chips: { [`${daemonId}/${id}`]: looked } })
  expect(p.at()).toBe(id) // the mark is gone before anything is known
  await p.sessions()
  expect(p.at()).toBe(id)
  await p.groups()
  expect(p.at()).toBe(at)
  expect(window.history.length).toBe(steps)
})

it('the groups before the sessions, on a phone too', async () => {
  const p = await start('oven', { room: false })
  await p.groups()
  expect(p.at()).toBe('oven')
  await p.sessions()
  expect(p.at()).toBe('oven?chip=two')
})

it('a plain link stays as in the address; so does one with a group', async () => {
  const p = await start('leaf', { mark: false })
  await p.sessions()
  await p.groups()
  expect(p.at()).toBe('leaf')
})

it('an address with a group of its own keeps it', async () => {
  const p = await start('leaf', { over: 'chip=two' })
  await p.sessions()
  await p.groups()
  expect(p.at()).toBe('leaf?chip=two')
})

it('only once: All sessions chosen afterwards stays', async () => {
  const p = await start('leaf')
  await p.sessions()
  await p.groups()
  await act(() => p.router.navigate({ to: '.', search: {} } as never))
  await p.settle()
  expect(p.at()).toBe('leaf')
})

const pane = () => document.querySelector('[data-component="session list"]')!
type Started = Awaited<ReturnType<typeof start>>
const to = (p: Started, id: string, more = {}) =>
  act(async () => {
    const { daemonId } = p.router.state.matches.at(-1)!.params as { daemonId: string }
    await p.router.navigate({ to: '/d/$daemonId/s/$sessionId', params: { daemonId, sessionId: id }, ...more } as never)
  })
it.each<[string, (p: Started) => unknown, string]>([
  ['another session opened', (p) => to(p, 'oven'), 'oven'],
  ['another opened in its place, and back', async (p) => (await to(p, 'oven', { replace: true }), await to(p, 'leaf')), 'leaf'],
  ['another page, and back', async (p) => {
    await act(() => p.router.navigate({ to: '/settings' } as never))
    await screen.findByText('settings')
    act(() => p.router.history.back())
    await p.settle()
  }, 'leaf'],
  ['a search', (p) => act(() => p.router.navigate({ to: '.', search: { q: 'ea' }, replace: true } as never)), 'leaf?q=ea'],
  ['the list’s pane pressed, anywhere on it', () => void fireEvent.pointerDown(pane().querySelector('header')!), 'leaf'],
  ['the list scrolled', () => void fireEvent.wheel(pane()), 'leaf'],
  ['a key in the list', () => void fireEvent.keyDown(pane(), { key: 'j' }), 'leaf'],
  ['a drawer or dialog opened', () => void act(() => void openLayer(() => {})), 'leaf'],
  ['one opened and closed', async (p) => {
    act(() => openLayer(() => {})())
    await p.settle()
  }, 'leaf'],
  ['ten seconds gone', () => void vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 10_001), 'leaf'],
])('before the groups are known, %s: the list stays, for good', async (_, does, at) => {
  const p = await start('leaf')
  await p.sessions()
  await does(p)
  await p.groups()
  expect(p.at()).toBe(at)
}) // prettier-ignore

it('the conversation pressed meanwhile: the list still goes', async () => {
  const p = await start('leaf')
  await p.sessions()
  fireEvent.pointerDown(document.body)
  await p.groups()
  expect(p.at()).toBe('leaf?chip=one')
})

it('the groups’ request failed: the address stays, also when they come after all', async () => {
  const p = await start('leaf')
  await p.sessions()
  await p.groups(true)
  expect(p.at()).toBe('leaf')
  server.use(http.get(`${DAEMON_URL}/v1/chip-groups`, () => HttpResponse.json({ groups: GROUPS })))
  act(() => useKeptChipGroups.setState({ byDaemon: Object.fromEntries([[p.router.state.location.pathname.split('/')[2], GROUPS]]) }))
  await p.settle()
  expect(p.at()).toBe('leaf')
})

it('another grouping of the reader’s own, on a phone: as it is', async () => {
  useListPrefs.setState({ group: 'status' })
  const p = await start('leaf', { room: false })
  await p.sessions()
  await p.groups()
  expect(p.at()).toBe('leaf')
})

it('another grouping of the reader’s own, with room for tabs: put aside for “Back to”', async () => {
  useListPrefs.setState({ group: 'status' })
  const p = await start('leaf')
  await p.sessions()
  await p.groups()
  expect(p.at()).toBe('leaf?chip=one&group=project')
  expect(await screen.findByRole('button', { name: /^Back to/ })).toBeInTheDocument()
})
