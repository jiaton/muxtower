import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest'
import { useListFollow } from '@/features/sessions/follow-store'
import { parseListSearch, type ListSearch } from '@/features/sessions/model/search'
import { useSessionTabs } from '@/features/sessions/tabs-store'
import { wholeSession } from '@/fixtures/session'
import { SIDEBAR_QUERY, SPLIT_QUERY } from '@/lib/use-media-query'
import { addDaemon, preloadRoute, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { Route } from './_sessions'

// "Back to …", the way back to what the list showed before a chosen tab moved it, when the chip it was narrowed to is
// deleted meanwhile (here or on another of the reader's devices).

beforeAll(() => preloadRoute(Route), 60_000)

const FOCUS = { id: 'focus', name: 'Focus', projects: ['acme/web'], sessions: [], roles: [] }
let answer: () => Response | Promise<Response>

beforeEach(() => {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: [SPLIT_QUERY, SIDEBAR_QUERY].includes(query),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
  useSessionTabs.setState({ enabled: true })
  answer = () => HttpResponse.json({ groups: [FOCUS] })
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () =>
      HttpResponse.json([wholeSession({ id: 'a', name: 'Plan the launch', cwd: '/home/me/web' })]),
    ),
    http.get(`${DAEMON_URL}/v1/chip-groups`, () => answer()),
    http.get(`${DAEMON_URL}/v1/project-order`, () => HttpResponse.json({ projects: [] })),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({ hues: {} })),
    http.get(`${DAEMON_URL}/v1/usage`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
  )
})
afterEach(() => {
  vi.unstubAllGlobals()
  useSessionTabs.setState({ enabled: false })
  useListFollow.setState({ to: null, aside: null })
})

/** The list at `at`, with `aside` put aside for a tab. */
async function list(at: string, aside: ListSearch) {
  addDaemon()
  useListFollow.setState({ aside })
  const root = createRootRoute()
  const layout = createRoute({
    getParentRoute: () => root,
    id: '_sessions',
    validateSearch: parseListSearch,
    component: Route.options.component,
  })
  const home = createRoute({ getParentRoute: () => layout, path: '/', component: () => null })
  const page = (path: string) => createRoute({ getParentRoute: () => root, path, component: () => null })
  const router = createRouter({
    routeTree: root.addChildren([layout.addChildren([home]), page('/inbox'), page('/settings')]),
    history: createMemoryHistory({ initialEntries: [at] }),
  })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router as never} />
    </Wrapper>,
  )
  await screen.findByText('Plan the launch', undefined, { timeout: 10_000 })
  return () => JSON.parse(JSON.stringify(router.state.location.search)) as ListSearch
}
const known = () => screen.findByRole('link', { name: /Focus/ })
const back = () => screen.queryByRole('button', { name: /^Back to/ })

it('goes back to a chip that is still there', async () => {
  const search = await list('/', { chip: 'focus' })
  await known()
  fireEvent.click(back()!)
  await waitFor(() => expect(search()).toEqual({ chip: 'focus' }))
})

it('goes back without a chip deleted since: it is not left in the address', async () => {
  const search = await list('/', { chip: 'gone', q: 'launch' })
  await known()
  expect(back()).toHaveTextContent('Back to “launch”')
  fireEvent.click(back()!)
  await waitFor(() => expect(search()).toEqual({ q: 'launch' }))
})

it('offers no way back to a deleted chip alone: the list shows that already', async () => {
  await list('/', { chip: 'gone' })
  await known()
  expect(back()).toBeNull()
})

it('goes with a chosen tab though the address still has a deleted chip, which hides nothing', async () => {
  await list('/?chip=gone', {})
  await known()
  act(() => useListFollow.setState({ aside: { q: 'launch' } }))
  expect(back()).toHaveTextContent('Back to “launch”')
})

it('takes no chip for deleted before the groups are known', async () => {
  answer = () => new Promise(() => {})
  const search = await list('/', { chip: 'focus' })
  fireEvent.click(back()!)
  await waitFor(() => expect(search()).toEqual({ chip: 'focus' }))
})

it('keeps the way back to a search within a chip, in whatever order the address names the two', async () => {
  await list('/?chip=p:web&q=web', { q: 'web', chip: 'p:web' })
  await known()
  expect(useListFollow.getState().aside).toEqual({ q: 'web', chip: 'p:web' })
})
