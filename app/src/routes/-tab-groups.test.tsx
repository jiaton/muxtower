import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { useKeptChipGroups } from '@/features/sessions/api/kept-chip-groups'
import { useListFollow } from '@/features/sessions/follow-store'
import { useLookedAt } from '@/features/sessions/looked-at-store'
import { useSayDrawn } from '@/features/sessions/hooks/use-list-after'
import type { ChipGroup } from '@/features/sessions/model/chip-groups'
import { parseListSearch, type ListSearch } from '@/features/sessions/model/search'
import { useChipMemory, useListPrefs } from '@/features/sessions/store'
import { useSessionTabs } from '@/features/sessions/tabs-store'
import { wholeSession } from '@/fixtures/session'
import type { Session } from '@/lib/api/types'
import { SIDEBAR_QUERY, SPLIT_QUERY } from '@/lib/use-media-query'
import { useLayoutDrawer } from '@/lib/layout-drawer'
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
/** Whether a session's page gets to draw its conversation. */
let drawn = true
/** How long a session's page loads before it is there. Infinity: it never is. */
let loads = 0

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
  drawn = true
  loads = 0
  useSessionTabs.setState({ enabled: true, order: [] })
  useKeptChipGroups.setState({ byDaemon: {}, orders: {} })
  useListFollow.setState({ to: null, aside: null })
  useListPrefs.setState({ group: null, collapsed: [] })
  useChipMemory.setState({ last: {} })
  useLookedAt.setState({ chips: {} })
})
afterEach(() => {
  vi.restoreAllMocks()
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
  const sessionPage = createRoute({
    getParentRoute: () => layout,
    path: '/d/$daemonId/s/$sessionId',
    beforeLoad: () => (loads ? new Promise<void>((done) => loads < Infinity && setTimeout(done, loads)) : undefined),
    component: function Session() {
      const { daemonId, sessionId } = sessionPage.useParams()
      useSayDrawn(daemonId, sessionId, drawn)
      return null
    },
  })
  const router = createRouter({
    routeTree: root.addChildren([layout.addChildren([under('/'), sessionPage]), other('/inbox'), other('/settings')]),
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
/** Pressed once the list has changed for the tab, and is painted: a press before is on the old one (`useListAfter`). */
async function press(what: () => HTMLElement | null) {
  await waitFor(() => expect(useListFollow.getState().waits).toBe(false))
  await act(() => new Promise((done) => setTimeout(done, 50)))
  fireEvent.click(what()!)
}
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

const looked = () => Object.fromEntries(Object.entries(useLookedAt.getState().chips).map(([key, chip]) => [key.split('/').at(-1), chip]))
const go = (p: Page, id: string, chip?: string) =>
  act(async () => {
    const daemonId = document.querySelector('[data-tab-id]')!.getAttribute('data-tab-id')!.split('/')[0]!
    await p.router.navigate({ to: '/d/$daemonId/s/$sessionId', params: { daemonId, sessionId: id }, search: { chip } } as never)
  })

it('of several groups, the one it was last looked at in', async () => {
  const p = await page('/', [ONE, BOTH, TWO])
  await go(p, 'leaf', 'both')
  await waitFor(() => expect(looked()).toEqual({ leaf: 'both' }))
  await go(p, 'oven', 'two')
  await choose(p, 'leaf')
  expect(p.search()).toEqual({ chip: 'both' })
})

it('and that is the later one, when another that holds it too is chosen while it is open', async () => {
  const p = await page('/', [ONE, BOTH, TWO])
  await go(p, 'leaf', 'one')
  await waitFor(() => expect(looked()).toEqual({ leaf: 'one' }))
  await press(() => screen.getByRole('link', { name: /Group both/ }))
  await waitFor(() => expect(looked()).toMatchObject({ leaf: 'both' }))
  await go(p, 'oven', 'two')
  await choose(p, 'leaf')
  expect(p.search()).toEqual({ chip: 'both' })
})

it('All sessions, a project’s chip, a deleted group and one that does not hold it are not looked at in', async () => {
  const p = await page('/', [ONE, TWO])
  for (const chip of [undefined, 'p:garden', 'gone', 'two']) {
    await go(p, 'leaf', chip)
    await waitFor(() => expect(p.search()).toEqual(chip ? { chip } : {}))
  }
  await go(p, 'root', 'one')
  await waitFor(() => expect(looked()).toEqual({ root: 'one' }))
})

it('nor is any group before they are known', async () => {
  const p = await page('/', null)
  await go(p, 'leaf', 'one')
  await act(() => new Promise((done) => setTimeout(done, 100)))
  expect(looked()).toEqual({})
  p.come([ONE])
  await waitFor(() => expect(looked()).toEqual({ leaf: 'one' }))
})

it('a group left for All sessions is the way back, until a tab chooses a group', async () => {
  const p = await page('/?chip=one', [ONE, TWO])
  await choose(p, 'alone')
  await waitFor(() => expect(back()).toHaveTextContent('Back to Group one'))
  await choose(p, 'oven')
  expect(back()).toBeNull()
  await press(() => screen.getByRole('link', { name: /Group two/ })) // let go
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
  await press(back)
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
  await press(back)
  await waitFor(() => expect(p.search()).toEqual({ q: 'leaf' }))
})

it('a group chosen by hand forgets the way back, as any narrowing does', async () => {
  const p = await page('/?view=unread', [ONE, TWO])
  await choose(p, 'leaf')
  await waitFor(() => expect(back()).toHaveTextContent('Back to Unread'))
  await press(() => screen.getByRole('link', { name: /Group two/ }))
  await waitFor(() => expect(p.search()).toEqual({ chip: 'two' }))
  expect(back()).toBeNull()
})

it('another grouping of the same group is the way back, and says so', async () => {
  useListPrefs.setState({ group: 'status' })
  const p = await page('/?chip=one', [ONE, TWO])
  await choose(p, 'leaf')
  expect(p.search()).toEqual({ chip: 'one', group: 'project' })
  await waitFor(() => expect(back()).toHaveTextContent('Back to Group one, by status'))
  await press(back)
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
  await press(() => screen.getByRole('link', { name: /Group one/ }))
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

const chosen = () => document.querySelector('nav[aria-label="Projects"] a[data-current="true"]')?.textContent ?? 'none'
const field = () => screen.getByRole<HTMLInputElement>('searchbox', { name: 'Search sessions' })

it('a tab of another group: its session at once, the list as it was until the conversation is drawn, then all of it in one step', async () => {
  drawn = false
  const p = await page('/', [ONE, TWO])
  await choose(p, 'leaf')
  await waitFor(() => expect(rows().sort()).toEqual(['leaf', 'root'])) // not drawn at all: it is not waited for long
  const steps = new Set<string>()
  const watch = new MutationObserver(() => {
    const marked = document.querySelector('[data-component="session list"] [data-row]:has(a[aria-current="page"])')
    steps.add(`${chosen()}: ${rows().sort().join(' ')}, ${marked?.getAttribute('data-row')?.split('/')[1]}`)
  })
  watch.observe(document.body, { subtree: true, childList: true, attributes: true, characterData: true })
  await choose(p, 'oven')
  expect(tab('oven')).toHaveAttribute('aria-current', 'page')
  expect([p.search(), chosen(), rows().sort()]).toEqual([{ chip: 'two' }, 'Group one2', ['leaf', 'root']])
  await waitFor(() => expect(chosen()).toBe('Group two2'))
  watch.disconnect()
  expect([...steps]).toEqual(['Group one2: leaf root, leaf', 'Group two2: oven planner, oven'])
})

it('two tabs in quick succession: only the last one’s list is drawn', async () => {
  const p = await page('/?chip=one', [ONE, TWO, group('three', { projects: ['attic'] })])
  const seen = new Set<string>()
  const watch = new MutationObserver(() => seen.add(rows().sort().join(' ')))
  watch.observe(document.querySelector('[data-component="session list"]')!, { subtree: true, childList: true })
  drawn = false
  await choose(p, 'oven')
  drawn = true
  await choose(p, 'alone')
  await waitFor(() => expect(rows()).toEqual(['alone']))
  watch.disconnect()
  expect(seen).not.toContain('oven planner')
})

it('what is typed or chosen before the list has come goes on from the tab’s group, not from the old one', async () => {
  drawn = false
  const p = await page('/?chip=one', [ONE, TWO])
  await choose(p, 'oven')
  expect(chosen()).toBe('Group one2')
  expect(screen.getByRole('link', { name: /^Unread/ })).toHaveAttribute('href', expect.stringContaining('chip=two'))
  fireEvent.change(field(), { target: { value: 'plan' } })
  await waitFor(() => expect(p.search()).toEqual({ chip: 'two', q: 'plan' }))
  await waitFor(() => expect(rows()).toEqual(['planner']))
  expect([field().value, chosen(), p.opened()]).toEqual(['plan', 'Group two2', 'oven'])
})

/** A tap on `id`'s row that the browser has from `at`, whenever it is taken up. Whether it was dropped. */
const tap = (id: string, at: number, over: PointerEventInit = {}) => {
  const e = new PointerEvent('click', { bubbles: true, cancelable: true, pointerId: 7, pointerType: 'touch', ...over })
  Object.defineProperty(e, 'timeStamp', { value: at })
  let stopped = true
  const heard = () => void (stopped = false)
  const link = document.querySelector<HTMLElement>(`[data-row$="/${id}"] [data-row-link]`)!
  link.addEventListener('click', heard)
  act(() => void link.dispatchEvent(e))
  link.removeEventListener('click', heard)
  return stopped
}

it('a press on the old list, taken up once the new one is there, opens nothing; the next one does, and a key at any time', async () => {
  const p = await page('/', [ONE, TWO])
  await choose(p, 'leaf')
  await press(() => tab('leaf'))
  const before = performance.now()
  await choose(p, 'oven')
  await waitFor(() => expect(rows().sort()).toEqual(['oven', 'planner']))
  expect(tap('planner', before)).toBe(true)
  await act(() => new Promise((done) => setTimeout(done, 100)))
  expect(p.opened()).toBe('oven')
  tap('planner', before, { pointerType: '' }) // Enter on the row, a screen reader
  await waitFor(() => expect(p.opened()).toBe('planner'))
  await choose(p, 'oven')
  tap('planner', performance.now())
  await waitFor(() => expect(p.opened()).toBe('planner'))
})

it('no press is dropped for long: neither one with a clock of its own, nor where the new list’s frame is never told', async () => {
  const p = await page('/?chip=one', [ONE, TWO])
  drawn = false
  await choose(p, 'oven')
  const frames = vi.spyOn(window, 'requestAnimationFrame').mockReturnValue(0)
  await waitFor(() => expect(rows().sort()).toEqual(['oven', 'planner']))
  const now = performance.now()
  expect([tap('planner', 0), tap('planner', now + 1000)]).toEqual([true, true])
  vi.spyOn(performance, 'now').mockReturnValue(now + 3100)
  expect(tap('planner', 0)).toBe(false)
  frames.mockRestore()
  await waitFor(() => expect(p.opened()).toBe('planner'))
})

it('the old list used while the new one is awaited does not keep the new one from going to its session; one used after does', async () => {
  drawn = false
  const p = await page('/?chip=one', [ONE, TWO])
  const goes = () => useListFollow.getState().to !== null // still has to: nothing scrolls here, so it never arrives
  const list = () => document.querySelector('[data-component="session list"] [data-row]')!
  await choose(p, 'oven')
  fireEvent.wheel(list())
  fireEvent.pointerDown(list())
  expect([chosen(), goes()]).toEqual(['Group one2', true])
  await waitFor(() => expect(chosen()).toBe('Group two2'))
  expect(goes()).toBe(true)
  fireEvent.wheel(list())
  expect(goes()).toBe(false)
})

// One pane at a time: the pinned sessions are a strip of tabs at the top of the list, on its page and in its drawer.
describe('on a phone', () => {
  const list = () => document.querySelector<HTMLElement>('[data-component="session list"]')!
  const strips = () => [...document.querySelectorAll<HTMLElement>('[data-component="session tabs"]')]
  const pinnedGroup = () => list().querySelector('section[aria-label="Pinned"]')
  beforeEach(() => {
    vi.stubGlobal('matchMedia', (query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }))
    useLayoutDrawer.setState({ open: false })
  })

  it('the list has them at its top, one strip, and no Pinned group: each stands in its own project', async () => {
    await page('/', [ONE, TWO])
    expect(strips()).toHaveLength(1)
    expect(list().contains(strips()[0]!)).toBe(true)
    expect(strips()[0]!.compareDocumentPosition(list().querySelector('header')!)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
    expect(pinnedGroup()).toBeNull()
    expect(rows().sort()).toEqual(['alone', 'leaf', 'oven', 'planner', 'root'])
  })

  it('switched off: the Pinned group, and no strip', async () => {
    await page('/', [ONE, TWO])
    act(() => useSessionTabs.setState({ enabled: false }))
    expect(strips()).toHaveLength(0)
    expect(pinnedGroup()).not.toBeNull()
  })

  it('from the list a tab opens its session, in its group; Back is the list as it was', async () => {
    const p = await page('/?chip=one', [ONE, TWO])
    await choose(p, 'oven')
    expect(p.search()).toEqual({ chip: 'two' })
    act(() => p.router.history.back())
    await waitFor(() => expect(p.router.state.location.pathname).toBe('/'))
    expect(p.search()).toEqual({ chip: 'one' })
  })

  it('with a session open the strip is in the list’s drawer alone; a tab there takes its place, and closes the drawer', async () => {
    const p = await page('/?chip=one', [ONE, TWO])
    await choose(p, 'leaf')
    act(() => useLayoutDrawer.setState({ open: true }))
    await waitFor(() => expect(strips()).toHaveLength(1))
    expect(strips()[0]!.closest('[data-drawer]')).not.toBeNull()
    await choose(p, 'oven')
    expect(p.search()).toEqual({ chip: 'two' })
    await waitFor(() => expect(useLayoutDrawer.getState().open).toBe(false))
    act(() => p.router.history.back())
    await waitFor(() => expect(p.router.state.location.pathname).toBe('/'))
    expect(p.search()).toEqual({ chip: 'one' })
  })

  it('a list with a search stays as it is', async () => {
    const p = await page('/?chip=one&q=ea', [ONE, TWO])
    await choose(p, 'oven')
    expect(p.search()).toEqual({ chip: 'one', q: 'ea' })
    expect(useListFollow.getState()).toMatchObject({ to: null, aside: null })
  })
})

// A choice is heard before its address is there. A list that is due just then is the one of the tab chosen before.
describe('something else is chosen just as a tab’s list comes: that list never shows', () => {
  const env = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  const real = globalThis.setTimeout
  const wait = (ms: number) => new Promise((done) => real(done, ms))
  afterEach(() => void (env.IS_REACT_ACT_ENVIRONMENT = true))
  const chip = () => document.querySelector('nav[aria-label="Projects"] a[data-current="true"]')?.textContent?.replace(/\d+$/, '') ?? 'All'
  const more = Array.from({ length: 60 }, (_, n) => session(`more-${n}`, 'kitchen', { pinned: false }))

  for (const [when, listed, at] of [
    // The list drawn in pieces is put off all the time, as by sessions that change: its last timer brings it.
    ['its last timer has run, and it is not drawn yet', SESSIONS, { timer: 1000, after: 0, load: 0 }],
    ['it is being drawn in pieces, and the next page still loads', [...SESSIONS, ...more], { timer: 500, after: 25, load: 1500 }],
  ] as const)
    it.each<[string, (p: Page) => void, string]>([
      ['another tab', () => tab('alone').click(), 'All'],
      ['Back', (p) => p.router.history.back(), 'Group one'],
      ['a chip', () => screen.getByRole('link', { name: /Group pms/ }).click(), 'Group pms'],
    ])(
      `${when}: %s`,
      async (_, next, last) => {
        const { timer, after, load } = at
        let then: (() => void) | undefined
        vi.spyOn(globalThis, 'setTimeout').mockImplementation(((run: () => void, ms?: number) =>
          real(() => {
            const its = then && /setDue|startTransition/.test(String(run)) // of `useListAfter`
            if (its && ms !== timer) return
            run()
            if (!its) return
            if (after) real(then!, after)
            else then!() // in the same turn: before React's next one
            then = undefined
          }, ms)) as typeof setTimeout)
        server.use(http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json(listed)))
        const p = await page('/', [ONE, TWO, PMS])
        await choose(p, 'leaf')
        await waitFor(() => expect(useListFollow.getState().waits).toBe(false))
        await act(() => wait(100))
        drawn = false
        env.IS_REACT_ACT_ENVIRONMENT = false // React in its own time, as in the browser
        const shown: string[] = []
        const watch = new MutationObserver(() => shown.at(-1) !== chip() && shown.push(chip()))
        let heard = ''
        then = () => {
          heard = chip()
          loads = load
          watch.observe(document.body, { subtree: true, childList: true, attributes: true })
          next(p)
        }
        tab('oven').click()
        await vi.waitFor(() => expect(heard).toBe('Group one'), { timeout: 3000 })
        await wait(load + 1200)
        await vi.waitFor(() => expect(chip()).toBe(last), { timeout: 8000 })
        watch.disconnect()
        expect(shown).not.toContain('Group two')
      },
      20_000,
    )

  it('it comes after all, once, if the page of the next choice never does', async () => {
    let left = 0
    vi.spyOn(globalThis, 'setTimeout').mockImplementation(((run: () => void, ms?: number) =>
      real(() => {
        const its = !left && /setDue|startTransition/.test(String(run)) // of `useListAfter`: its last one, as above
        if (its && ms !== 1000) return
        run()
        if (!its) return
        left = performance.now()
        loads = Infinity
        tab('alone').click()
      }, ms)) as typeof setTimeout)
    const p = await page('/', [ONE, TWO, PMS])
    await choose(p, 'leaf')
    await waitFor(() => expect(useListFollow.getState().waits).toBe(false))
    await act(() => wait(100))
    drawn = false
    env.IS_REACT_ACT_ENVIRONMENT = false
    const shown: { list: string; at: number }[] = [{ list: chip(), at: 0 }]
    const watch = new MutationObserver(() => shown.at(-1)!.list !== chip() && shown.push({ list: chip(), at: performance.now() }))
    watch.observe(document.body, { subtree: true, childList: true, attributes: true })
    tab('oven').click()
    await vi.waitFor(() => expect(left).not.toBe(0), { timeout: 3000 })
    await vi.waitFor(() => expect(chip()).toBe('Group two'), { timeout: 12_000 })
    await wait(1200)
    expect(shown.map(({ list }) => list)).toEqual(['Group one', 'Group two'])
    expect(shown[1]!.at - left).toBeGreaterThan(4900)

    loads = 0
    tab('oven').click()
    await wait(1200)
    expect(chip()).toBe('Group two')
    tab('leaf').click()
    await vi.waitFor(() => expect(chip()).toBe('Group one'), { timeout: 8000 })
    watch.disconnect()
  }, 40_000)
})
