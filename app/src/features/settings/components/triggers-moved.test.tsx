import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { WithTriggers } from '@/features/triggers/test/follow'
import { fakeHub } from '@/features/triggers/test/hub'
import { NOW, outside, timer } from '@/features/triggers/test/timers'
import { useDaemonsStore } from '@/lib/daemons/store'
import { wrapper } from '@/test/render'
import { server } from '@/test/server'
import { APP_LAYOUT } from '../model/app-layout'
import { CategoryPage } from './category-page'
import { SubPage } from './sub-page'

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} }) // prettier-ignore
  useDaemonsStore.setState({ daemons: [] })
  vi.useFakeTimers({ toFake: ['Date'], now: NOW })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

function open(path: string, hub: Parameters<typeof fakeHub>[1]) {
  fakeHub('box', hub)
  server.use(http.get('http://box.test/v1/settings', () => HttpResponse.json({ machine: 'box', layout: APP_LAYOUT, settings: [] })))
  const root = createRootRoute()
  const routes = [
    createRoute({ getParentRoute: () => root, path: '/settings/teams', component: () => <CategoryPage category="teams" /> }),
    createRoute({ getParentRoute: () => root, path: '/settings/teams/triggers', component: () => <SubPage page="triggers" /> }),
    createRoute({ getParentRoute: () => root, path: '/triggers', component: () => <p>the page of triggers</p> }),
  ]
  const router = createRouter({ routeTree: root.addChildren(routes), history: createMemoryHistory({ initialEntries: [path] }) })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <WithTriggers>
        <RouterProvider router={router as never} />
      </WithTriggers>
    </Wrapper>,
  )
}

const triggers = [timer('check-ci'), outside('watch-reviews', { approval: { state: 'pending' } })]

it('one line: how many, how many need the owner, and the way to their page', async () => {
  open('/settings/teams', { triggers })
  await screen.findByRole('link', { name: 'Triggers' }, { timeout: 10_000 })
  // Its own row until the hub has said that it has timers.
  await waitFor(() => expect(screen.getByRole('link', { name: 'Triggers' })).toHaveAttribute('href', '/triggers'))
  await waitFor(() => expect(screen.getByRole('link', { name: 'Triggers' }).textContent).toBe('Triggers2, 1 needs you'))
})

it('the old address leads to the page', async () => {
  open('/settings/teams/triggers', { triggers })
  expect(await screen.findByText('the page of triggers', {}, { timeout: 10_000 })).toBeInTheDocument()
})

it('a hub from before timers: its triggers stay in its settings', async () => {
  open('/settings/teams/triggers', { triggers: [outside('watch-reviews')], timers: false })
  expect(await screen.findByText('watch-reviews', {}, { timeout: 10_000 })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'New trigger' })).toBeInTheDocument()
})
