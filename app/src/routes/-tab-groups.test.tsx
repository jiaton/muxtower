import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest'
import { useKeptChipGroups } from '@/features/sessions/api/kept-chip-groups'
import { useListFollow } from '@/features/sessions/follow-store'
import type { ChipGroup } from '@/features/sessions/model/chip-groups'
import { parseListSearch, type ListSearch } from '@/features/sessions/model/search'
import { useChipMemory, useListPrefs } from '@/features/sessions/store'
import { useSessionTabs } from '@/features/sessions/tabs-store'
import { wholeSession } from '@/fixtures/session'
import type { Session } from '@/lib/api/types'
import { SIDEBAR_QUERY, SPLIT_QUERY } from '@/lib/use-media-query'
import { addDaemon, preloadRoute, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { Route } from './_sessions'

// A chosen tab chooses the group of projects its session is in, and stays in the chosen one if that holds it.

beforeAll(() => preloadRoute(Route), 60_000)

const session = (id: string, project: string, over: Partial<Session> = {}) =>
  wholeSession({ id, name: id, cwd: `/home/me/${project}`, project, project_source: 'set', state: 'idle', pinned: true, ...over })
const SESSIONS = [
  session('leaf', 'garden'),
  session('root', 'garden'),
  session('oven', 'kitchen'),
  session('planner', 'kitchen', { team_role: 'pm' }),
  session('alone', 'attic'),
]
const group = (id: string, over: Partial<ChipGroup>): ChipGroup => ({
  id,
  name: `Group ${id}`,
  projects: [],
  sessions: [],
  roles: [],
  ...over,
})
const ONE = group('one', { projects: ['garden'] })
const TWO = group('two', { projects: ['kitchen'] })
let answer: () => Response | Promise<Response>

beforeEach(() => {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: [SPLIT_QUERY, SIDEBAR_QUERY].includes(query),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json(SESSIONS)),
    http.get(`${DAEMON_URL}/v1/chip-groups`, () => answer()),
    http.get(`${DAEMON_URL}/v1/project-order`, () => HttpResponse.json({ projects: [] })),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({ hues: {} })),
    http.get(`${DAEMON_URL}/v1/usage`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
  )
  useSessionTabs.setState({ enabled: true, order: [] })
  useKeptChipGroups.setState({ byDaemon: {}, orders: {} })
  useListFollow.setState({ to: null, aside: null })
  useListPrefs.setState({ group: null, collapsed: [] })
  useChipMemory.setState({ last: {} })
})
afterEach(() => {
  vi.unstubAllGlobals()
  useListPrefs.setState({ group: null, collapsed: [] })
})

async function page(at: string, groups: ChipGroup[] | null, kept?: ChipGroup[]) {
  let come = (_: ChipGroup[]) => {}
  const late = new Promise<ChipGroup[]>((done) => (come = done))
  answer = async () => HttpResponse.json({ groups: groups ?? (await late) })
  const { id } = addDaemon()
  if (kept) useKeptChipGroups.setState({ byDaemon: { [id]: kept } })
  const root = createRootRoute()
  const layout = createRoute({
    getParentRoute: () => root,
    id: '_sessions',
    validateSearch: parseListSearch,
    component: Route.options.component,
  })
  const under = (path: string) => createRoute({ getParentRoute: () => layout, path, component: () => null })
  const other = (path: string) => createRoute({ getParentRoute: () => root, path, component: () => null })
  const router = createRouter({
    routeTree: root.addChildren([
      layout.addChildren([under('/'), under('/d/$daemonId/s/$sessionId')]),
      other('/inbox'),
      other('/settings'),
    ]),
    history: createMemoryHistory({ initialEntries: [at] }),
  })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router as never} />
    </Wrapper>,
  )
  await waitFor(() => expect(document.querySelectorAll('[data-tab-id]')).toHaveLength(5), { timeout: 10_000 })
  if (groups?.length) await screen.findByRole('link', { name: new RegExp(groups[0]!.name) })
  const search = () => JSON.parse(JSON.stringify(router.state.location.search)) as ListSearch
  const opened = () => router.state.location.pathname.split('/').at(-1)
  return { router, search, opened, come }
}
type Page = Awaited<ReturnType<typeof page>>

const tab = (id: string) => document.querySelector<HTMLElement>(`[data-tab-id$="/${id}"] a`)!
const rows = () =>
  [...document.querySelectorAll('[data-component="session list"] [data-row]')].map((r) => r.getAttribute('data-row')!.split('/')[1]!)
const back = () => screen.queryByRole('button', { name: /^Back to/ })
async function choose(p: Page, id: string) {
  fireEvent.click(tab(id))
  await waitFor(() => expect(p.opened()).toBe(id))
}

it('from All, and to and fro between two groups: the list shows the tab’s group, and offers no way back', async () => {
  const p = await page('/', [ONE, TWO])
  for (const [id, chip, shown] of [
    ['leaf', 'one', ['leaf', 'root']],
    ['oven', 'two', ['oven', 'planner']],
    ['root', 'one', ['leaf', 'root']],
  ] as const) {
    await choose(p, id)
    expect(p.search()).toEqual({ chip })
    await waitFor(() => expect(rows().sort()).toEqual(shown))
    expect(back()).toBeNull()
  }
})

const BOTH = group('both', { projects: ['garden', 'kitchen'] })
const PMS = group('pms', { roles: ['pm'] })
const PICKED = group('picked', { sessions: ['alone'] })
it.each([
  ['stays in the chosen group that holds it, though another comes first', [ONE, BOTH], 'both', 'leaf', 'both'],
  ['goes to the first of several, the chosen one not among them', [TWO, BOTH, ONE], 'two', 'leaf', 'both'],
  ['goes to the group that holds its role', [ONE, PMS], 'one', 'planner', 'pms'],
  ['of a group by role and one by project, the first in the row', [PMS, TWO], undefined, 'planner', 'pms'],
  ['and the other way round', [TWO, PMS], undefined, 'planner', 'two'],
  ['stays in the group by role when that is chosen', [TWO, PMS], 'pms', 'planner', 'pms'],
  ['goes to the group that holds the session itself', [ONE, PICKED], 'one', 'alone', 'picked'],
  ['goes to All sessions when no group holds it', [ONE, TWO], 'one', 'alone', undefined],
  ['no groups made: stays on the project’s own chip', [], 'p:garden', 'leaf', 'p:garden'],
  ['no groups made: All sessions from another project’s chip', [], 'p:garden', 'oven', undefined],
  ['groups made: a project’s chip left in the address is no group', [ONE], 'p:garden', 'leaf', 'one'],
  ['a group deleted since is no group', [ONE], 'gone', 'leaf', 'one'],
])('%s', async (_, groups, at, id, chip) => {
  const p = await page(at ? `/?chip=${encodeURIComponent(at)}` : '/', groups)
  await choose(p, id)
  expect(p.search()).toEqual(chip ? { chip } : {})
})

it('a group left for All sessions is the way back, until a tab chooses a group', async () => {
  const p = await page('/?chip=one', [ONE, TWO])
  await choose(p, 'alone')
  await waitFor(() => expect(back()).toHaveTextContent('Back to Group one'))
  await choose(p, 'oven')
  expect(back()).toBeNull()
  fireEvent.click(screen.getByRole('link', { name: /Group two/ })) // let go
  await waitFor(() => expect(p.search()).toEqual({}))
  expect(back()).toBeNull()
})

it('a search within a group is put aside, the group kept, and is there again with one click, also after more tabs', async () => {
  const p = await page('/?chip=one&q=leaf', [ONE, TWO])
  await choose(p, 'root')
  expect(p.search()).toEqual({ chip: 'one' })
  await waitFor(() => expect(back()).toHaveTextContent('Back to Group one · “leaf”'))
  await choose(p, 'oven')
  expect(p.search()).toEqual({ chip: 'two' })
  fireEvent.click(back()!)
  await waitFor(() => expect(p.search()).toEqual({ chip: 'one', q: 'leaf' }))
  expect(p.opened()).toBe('oven')
})

it('a search put aside stays the way back when the tabs go on to a group, and from there to a session in none', async () => {
  const p = await page('/?q=leaf', [ONE, TWO])
  await choose(p, 'oven')
  expect(p.search()).toEqual({ chip: 'two' })
  await choose(p, 'alone')
  expect(p.search()).toEqual({})
  await waitFor(() => expect(back()?.textContent).toBe('Back to “leaf”'))
  fireEvent.click(back()!)
  await waitFor(() => expect(p.search()).toEqual({ q: 'leaf' }))
})

it('a group chosen by hand forgets the way back, as any narrowing does', async () => {
  const p = await page('/?view=unread', [ONE, TWO])
  await choose(p, 'leaf')
  await waitFor(() => expect(back()).toHaveTextContent('Back to Unread'))
  fireEvent.click(screen.getByRole('link', { name: /Group two/ }))
  await waitFor(() => expect(p.search()).toEqual({ chip: 'two' }))
  expect(back()).toBeNull()
})

it('another grouping of the same group is the way back, and says so', async () => {
  useListPrefs.setState({ group: 'status' })
  const p = await page('/?chip=one', [ONE, TWO])
  await choose(p, 'leaf')
  expect(p.search()).toEqual({ chip: 'one', group: 'project' })
  await waitFor(() => expect(back()).toHaveTextContent('Back to Group one, by status'))
  fireEvent.click(back()!)
  await waitFor(() => expect(p.search()).toEqual({ chip: 'one' }))
})

it('Back and Forward bring the session and its group together', async () => {
  const p = await page('/', [ONE, TWO])
  await choose(p, 'leaf')
  await choose(p, 'oven')
  act(() => p.router.history.back())
  await waitFor(() => expect([p.opened(), p.search()]).toEqual(['leaf', { chip: 'one' }]))
  act(() => p.router.history.forward())
  await waitFor(() => expect([p.opened(), p.search()]).toEqual(['oven', { chip: 'two' }]))
})

it('a chip’s click after tabs opens what was last open there, and nothing is remembered under another chip', async () => {
  const p = await page('/', [ONE, TWO])
  await choose(p, 'root')
  await choose(p, 'oven')
  await waitFor(() => expect(useChipMemory.getState().last).toMatchObject({ one: { sessionId: 'root' }, two: { sessionId: 'oven' } }))
  expect(useChipMemory.getState().last['']).toBeUndefined()
  fireEvent.click(screen.getByRole('link', { name: /Group one/ }))
  await waitFor(() => expect([p.opened(), p.search()]).toEqual(['root', { chip: 'one' }]))
  await choose(p, 'planner')
  expect(p.search()).toEqual({ chip: 'two' })
})

it('groups not known yet: All sessions, and no jump when they come', async () => {
  const p = await page('/', null)
  await choose(p, 'leaf')
  expect(p.search()).toEqual({})
  await act(async () => p.come([ONE, TWO]))
  await screen.findByRole('link', { name: /Group one/ })
  expect([p.opened(), p.search()]).toEqual(['leaf', {}])
  fireEvent.click(tab('leaf')) // the open one again
  await waitFor(() => expect(p.search()).toEqual({ chip: 'one' }))
})

it('until the hub answers it goes by the groups kept from last time, and stays when the answer differs', async () => {
  const p = await page('/', null, [ONE, TWO])
  await choose(p, 'leaf')
  expect(p.search()).toEqual({ chip: 'one' })
  await act(async () => p.come([TWO, group('one', { projects: ['attic'] })]))
  await waitFor(() => expect(rows()).toEqual(['alone']))
  expect([p.opened(), p.search()]).toEqual(['leaf', { chip: 'one' }])
})
