import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import type { Session } from '@/lib/api/types'
import { SIDEBAR_QUERY, SPLIT_QUERY } from '@/lib/use-media-query'
import { useListFollow } from '../follow-store'
import type { ChipGroup } from '../model/chip-groups'
import type { SessionEntry } from '../model/facets'
import { parseListSearch } from '../model/search'
import { useListPrefs } from '../store'
import { useChooseTab } from './use-choose-tab'

// What a chosen tab does to the list on a phone, where one pane shows at a time, and beside the session.

const daemon = { id: 'home', url: 'http://home', name: 'home', token: 't' } as SessionEntry['daemon']
const entry = (id: string, project: string, over: Partial<Session> = {}): SessionEntry => ({
  key: `home/${id}`,
  daemon,
  session: wholeSession({ id, name: id, cwd: `/home/me/${project}`, project, project_source: 'set', state: 'idle', pinned: true, ...over }),
})
const ENTRIES = [entry('leaf', 'garden'), entry('root', 'garden'), entry('oven', 'kitchen')]
const group = (id: string, ...projects: string[]): ChipGroup => ({ id, name: id, projects, sessions: [], roles: [] })
const GROUPS = [group('one', 'garden'), group('two', 'kitchen')]

const screenIs = (...matching: string[]) =>
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: matching.includes(query),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))

beforeEach(() => {
  useListFollow.setState({ to: null, aside: null, waits: false })
  useListPrefs.setState({ group: null })
})
afterEach(() => vi.unstubAllGlobals())

async function at(address: string) {
  let choose: ReturnType<typeof useChooseTab>
  const root = createRootRoute({
    validateSearch: parseListSearch,
    component: function List() {
      choose = useChooseTab(ENTRIES, GROUPS)
      return <p>there</p>
    },
  })
  const under = (path: string) => createRoute({ getParentRoute: () => root, path, component: () => null })
  const router = createRouter({
    routeTree: root.addChildren([under('/'), under('/d/$daemonId/s/$sessionId')]),
    history: createMemoryHistory({ initialEntries: [address] }),
  })
  render(<RouterProvider router={router as never} />)
  await screen.findByText('there')
  return async (id: string) => {
    await act(async () => choose(`home/${id}`))
    await vi.waitFor(() => expect(router.state.location.pathname).toBe(`/d/home/s/${id}`))
    const { q, group, chip } = router.state.location.search as Record<string, string | undefined>
    return { chip, q, group, follows: useListFollow.getState().to }
  }
}

it('a phone: with neither group nor search changed the list is left where it is, as by a row', async () => {
  screenIs()
  expect(await (await at('/?chip=one'))('leaf')).toMatchObject({ chip: 'one', follows: null })
})

it('a phone: nor does it go, later, to a tab chosen before that it never came to', async () => {
  screenIs()
  const choose = await at('/')
  expect(await choose('oven')).toMatchObject({ chip: 'two', follows: 'home/oven' }) // no list here ever goes to it
  await choose('leaf')
  expect(await choose('root')).toMatchObject({ chip: 'one', follows: null })
})

it('a phone: to another group the list follows', async () => {
  screenIs()
  expect(await (await at('/?chip=one'))('oven')).toMatchObject({ chip: 'two', follows: 'home/oven' })
})

it.each([
  ['a search', '?chip=one&q=le', { chip: 'one', q: 'le' }],
  ['another grouping', '?group=status', { group: 'status' }],
])('a phone: a list with %s stays as it is', async (_, search, stays) => {
  screenIs()
  expect(await (await at(`/${search}`))('oven')).toMatchObject({ ...stays, follows: null })
})

it('beside the session the list goes to its row, in the same group too', async () => {
  screenIs(SPLIT_QUERY, SIDEBAR_QUERY)
  expect(await (await at('/?chip=one'))('leaf')).toMatchObject({ chip: 'one', follows: 'home/leaf' })
})
