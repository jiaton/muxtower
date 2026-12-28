import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import type { Session } from '@/lib/api/types'
import { SIDEBAR_QUERY, SPLIT_QUERY } from '@/lib/use-media-query'
import { useListFollow } from '../follow-store'
import { useLookedAt } from '../looked-at-store'
import type { ChipGroup } from '../model/chip-groups'
import type { SessionEntry } from '../model/facets'
import { parseListSearch, type ListSearch } from '../model/search'
import { useListMemory, useListPrefs } from '../store'
import { useSessionTabs } from '../tabs-store'
import { useOpenSession } from './use-open-session'

// Where the list goes with a session opened by a notification or the search.

const daemon = { id: 'home', url: 'http://home', name: 'home', token: 't' } as SessionEntry['daemon']
const entry = (id: string, project: string, over: Partial<Session> = {}): SessionEntry => ({
  key: `home/${id}`,
  daemon,
  session: wholeSession({ id, name: id, cwd: `/home/me/${project}`, project, project_source: 'set', state: 'idle', ...over }),
})
const ENTRIES = [
  entry('leaf', 'garden'),
  entry('oven', 'kitchen'),
  entry('alone', 'attic'),
  entry('old', 'kitchen', { archived_at: '2026-01-01T00:00:00Z' }),
]
const group = (id: string, ...projects: string[]): ChipGroup => ({ id, name: id, projects, sessions: [], roles: [] })
const GROUPS = [group('one', 'garden'), group('two', 'kitchen'), group('both', 'garden', 'kitchen')]
const ROOM = [SPLIT_QUERY, SIDEBAR_QUERY]

beforeEach(() => {
  useListFollow.setState({ to: null, aside: null, waits: false })
  useListPrefs.setState({ group: null })
  useLookedAt.setState({ chips: {} })
  useListMemory.setState({ lastSearch: {} })
  useSessionTabs.setState({ enabled: true })
})
afterEach(() => vi.unstubAllGlobals())

async function at(address: string, matching: string[] = ROOM, groups: ChipGroup[] | null = GROUPS) {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: matching.includes(query),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
  let open: ReturnType<typeof useOpenSession>
  const root = createRootRoute({
    component: function Shell() {
      open = useOpenSession(ENTRIES, groups)
      return <p>there</p>
    },
  })
  const list = createRoute({ getParentRoute: () => root, id: '_sessions', validateSearch: parseListSearch })
  const under = (path: string) => createRoute({ getParentRoute: () => list, path, component: () => null })
  const settings = createRoute({ getParentRoute: () => root, path: '/settings', component: () => null })
  const router = createRouter({
    routeTree: root.addChildren([list.addChildren([under('/'), under('/d/$daemonId/s/$sessionId')]), settings]),
    history: createMemoryHistory({ initialEntries: [address] }),
  })
  render(<RouterProvider router={router as never} />)
  await screen.findByText('there')
  return async (id: string, made?: SessionEntry) => {
    await act(async () => open('home', id, made))
    await vi.waitFor(() => expect(router.state.location.pathname).toBe(`/d/home/s/${id}`))
    const { to, aside } = useListFollow.getState()
    return { search: JSON.parse(JSON.stringify(router.state.location.search)) as ListSearch, to, aside }
  }
}
const still = (search: ListSearch) => ({ search, to: null, aside: null })

it.each([
  ['All sessions chosen', '/', 'leaf', {}],
  ['the chosen group holds it', '/?chip=both', 'leaf', { chip: 'both' }],
  ['All sessions, with a search', '/?q=roof', 'leaf', { q: 'roof' }],
  ['the chosen group holds it, with a search', '/?chip=both&q=roof', 'leaf', { chip: 'both', q: 'roof' }],
  ['by status', '/?group=status', 'leaf', { group: 'status' }],
  ['the session is archived', '/?chip=one', 'old', { chip: 'one' }],
  ['the session is not known here', '/?chip=one&q=roof', 'new', { chip: 'one', q: 'roof' }],
  ['it is the one already open', '/d/home/s/oven?chip=one', 'oven', { chip: 'one' }],
] as const)('nothing of the list changes: %s', async (_, address, id, search) => {
  expect(await (await at(address))(id)).toEqual(still(search))
})

it('nor while the groups are not known', async () => {
  expect(await (await at('/?chip=one', ROOM, null))('oven')).toEqual(still({ chip: 'one' }))
})

it('from a group that does not hold it: to its group, the first or the one last looked at in; to All when none has it', async () => {
  const open = await at('/?chip=one')
  expect(await open('oven')).toEqual({ search: { chip: 'two' }, to: 'home/oven', aside: null })
  useLookedAt.setState({ chips: { 'home/leaf': 'both' } })
  expect((await open('leaf')).search).toEqual({ chip: 'both' })
  expect(await open('alone')).toEqual({ search: {}, to: 'home/alone', aside: { chip: 'both' } })
})

for (const enabled of [true, false])
  it(`a search in a group that does not hold it, tabs ${enabled ? 'on' : 'off'}: put aside where tabs have room, kept where not`, async () => {
    useSessionTabs.setState({ enabled })
    expect(await (await at('/?chip=one&q=roof'))('oven')).toEqual({
      search: { chip: 'two' },
      to: 'home/oven',
      aside: { chip: 'one', q: 'roof' },
    })
    useListFollow.setState({ to: null, aside: null })
    document.body.innerHTML = ''
    expect(await (await at('/?chip=one&q=roof', []))('oven')).toEqual(still({ chip: 'one', q: 'roof' }))
  })

it('one just made: from a group that does not hold it to its own; the list as it is while no group holds it', async () => {
  const make = (id: string, project: string) => entry(id, project)
  const open = await at('/?chip=one')
  expect(await open('new1', make('new1', 'garden'))).toEqual(still({ chip: 'one' }))
  expect(await open('new2', make('new2', 'attic'))).toEqual(still({ chip: 'one' }))
  expect(await open('new3', make('new3', 'kitchen'))).toEqual({ search: { chip: 'two' }, to: 'home/new3', aside: null })
})

it('from a page without the list: by what the list last showed', async () => {
  useListMemory.setState({ lastSearch: { chip: 'one' } })
  const open = await at('/settings')
  expect((await open('oven')).search).toEqual({ chip: 'two' })
})

it('from there, one that changes nothing: the list as it last was', async () => {
  useListMemory.setState({ lastSearch: { chip: 'both', q: 'roof' } })
  expect(await (await at('/settings'))('oven')).toEqual(still({ chip: 'both', q: 'roof' }))
})
