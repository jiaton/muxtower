import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  lazyRouteComponent,
  Outlet,
  RouterProvider,
} from '@tanstack/react-router'
import { act, render, screen } from '@testing-library/react'
import { Profiler, type ReactNode } from 'react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { GIVE_UP_MS, NavigationBar } from './navigation-bar'
import { SHOW_AFTER_MS } from './skeleton'

beforeEach(() => void vi.useFakeTimers())
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))
const bar = () => screen.queryByRole('progressbar', { name: 'Loading page' })

/** A page whose chunk comes, or fails, when told. */
function heldPage(words: string) {
  let come!: (module: { Page: () => ReactNode }) => void
  let fail!: (error: Error) => void
  const chunk = new Promise<{ Page: () => ReactNode }>((resolve, reject) => {
    come = resolve
    fail = reject
  })
  return {
    component: lazyRouteComponent(() => chunk, 'Page'),
    come: () => act(async () => come({ Page: () => <p>{words}</p> })),
    fail: () => act(async () => fail(new Error('no chunk'))),
  }
}

/** The bar in a shell, at `/`, with a page already there (`/quick`) and two whose chunks are held. */
async function shell() {
  const [slow, slower] = [heldPage('slow page'), heldPage('slower page')]
  const drawn = vi.fn()
  const root = createRootRoute({
    component: () => (
      <>
        <Profiler id="bar" onRender={drawn}>
          <NavigationBar />
        </Profiler>
        <Outlet />
      </>
    ),
  })
  const at = (path: string, component: () => ReactNode) => createRoute({ getParentRoute: () => root, path, component })
  const router = createRouter({
    routeTree: root.addChildren([
      at('/', () => <p>home</p>),
      at('/quick', () => <p>quick page</p>),
      createRoute({ getParentRoute: () => root, path: '/slow', component: slow.component }),
      createRoute({ getParentRoute: () => root, path: '/slower', component: slower.component }),
    ]),
    history: createMemoryHistory({ initialEntries: ['/'] }),
    defaultErrorComponent: () => <p>failed page</p>,
  })
  render(<RouterProvider router={router as never} />)
  await pass(1000)
  expect(screen.getByText('home')).toBeInTheDocument()
  expect(bar()).toBeNull()
  drawn.mockClear()
  const go = async (to: string) => {
    act(() => router.history.push(to))
    await pass(0)
  }
  return { slow, slower, drawn, go, back: () => act(() => router.history.back()) }
}

test('it comes once a page is late, over the one before it, and goes when that page is there', async () => {
  const { slow, go } = await shell()
  await go('/slow')
  await pass(SHOW_AFTER_MS - 1)
  expect(bar()).toBeNull()
  await pass(1)
  expect(bar()).toBeInTheDocument()
  expect(screen.getByText('home')).toBeInTheDocument()
  await slow.come()
  await pass(0)
  expect(screen.getByText('slow page')).toBeInTheDocument()
  expect(bar()).toBeNull()
  await pass(GIVE_UP_MS)
  expect(bar()).toBeNull()
})

test('a quick navigation draws nothing of it: a page already there, and a chunk that comes in time', async () => {
  const { slow, drawn, go } = await shell()
  await go('/quick')
  expect(screen.getByText('quick page')).toBeInTheDocument()
  await go('/slow')
  await pass(SHOW_AFTER_MS - 1)
  await slow.come()
  await pass(GIVE_UP_MS)
  expect(screen.getByText('slow page')).toBeInTheDocument()
  expect(drawn).not.toHaveBeenCalled()
})

test('a chunk that fails takes it away', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => {})
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  const { slow, go } = await shell()
  await go('/slow')
  await pass(SHOW_AFTER_MS)
  expect(bar()).toBeInTheDocument()
  await slow.fail()
  await pass(0)
  expect(screen.getByText('failed page')).toBeInTheDocument()
  expect(bar()).toBeNull()
})

test.each(['a page already there', 'the one before it'])('replaced by %s, it goes, and the late chunk brings nothing back', async (by) => {
  const { slow, go, back } = await shell()
  await go('/slow')
  await pass(SHOW_AFTER_MS)
  expect(bar()).toBeInTheDocument()
  if (by === 'the one before it') back()
  else await go('/quick')
  await pass(0)
  expect(bar()).toBeNull()
  await slow.come()
  await pass(GIVE_UP_MS)
  expect(screen.queryByText('slow page')).toBeNull()
  expect(bar()).toBeNull()
})

test('replaced by another late page, it stays until that one is there', async () => {
  const { slow, slower, go } = await shell()
  await go('/slow')
  await pass(SHOW_AFTER_MS)
  await go('/slower')
  expect(bar()).toBeInTheDocument()
  await slow.come()
  await pass(SHOW_AFTER_MS)
  expect(bar()).toBeInTheDocument()
  await slower.come()
  await pass(0)
  expect(screen.getByText('slower page')).toBeInTheDocument()
  expect(bar()).toBeNull()
})

test('it never stays for good: a page that never comes loses it, and the next late one has it again', async () => {
  const { go } = await shell()
  await go('/slow')
  await pass(GIVE_UP_MS - 1)
  expect(bar()).toBeInTheDocument()
  await pass(1)
  expect(bar()).toBeNull()
  await go('/slower')
  await pass(SHOW_AFTER_MS)
  expect(bar()).toBeInTheDocument()
})
