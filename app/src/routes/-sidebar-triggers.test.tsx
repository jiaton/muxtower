import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { WithTriggers } from '@/features/triggers/test/follow'
import { fakeHub } from '@/features/triggers/test/hub'
import { outside, timer } from '@/features/triggers/test/timers'
import { useDaemonsStore } from '@/lib/daemons/store'
import { answered, testClient, wrapper } from '@/test/render'
import { Sidebar } from './-sidebar'

vi.mock('@/features/sessions/components/sessions-nav', () => ({ SessionsNav: () => null }))
vi.mock('@/features/plan-usage/components/plan-usage-chip', () => ({ PlanUsageChip: () => null }))
vi.mock('@/features/daemons/components/settings-entry', () => ({ SettingsEntry: () => null }))
vi.mock('@/features/daemons/components/web-usage-mark', () => ({ WebUsageMark: () => null }))

beforeEach(() => useDaemonsStore.setState({ daemons: [] }))

async function openSidebar() {
  const root = createRootRoute({ component: () => <Sidebar /> })
  const page = (path: string) => createRoute({ getParentRoute: () => root, path, component: () => null })
  const router = createRouter({
    routeTree: root.addChildren([page('/'), page('/inbox'), page('/triggers')]),
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  const client = testClient()
  const Wrapper = wrapper(client)
  render(
    <Wrapper>
      <WithTriggers>
        <RouterProvider router={router as never} />
      </WithTriggers>
    </Wrapper>,
  )
  await screen.findByRole('link', { name: 'Todo' })
  await answered(client)
}

const WAITING = outside('watch-reviews', { approval: { state: 'pending' }, needs_owner: 'approval' })
const FAILING = timer('nightly', { enabled: false, paused_by: 'failures', needs_owner: 'failures' })

it('Triggers stands under Todo, counting only what needs the owner', async () => {
  fakeHub('box', { triggers: [timer('check-ci'), WAITING, FAILING, timer('mine', { enabled: false, paused_by: 'owner' })] })
  await openSidebar()
  await waitFor(() => expect(screen.getByRole('link', { name: 'Triggers (2 need you)' })).toHaveAttribute('href', '/triggers'))
  expect(screen.getAllByRole('link').map((l) => l.textContent)).toEqual(['muxtower', 'Todo', 'Triggers2'])
})

it('no count where nothing needs them', async () => {
  fakeHub('box', { triggers: [timer('check-ci')] })
  await openSidebar()
  expect(screen.getByRole('link', { name: 'Triggers' })).toBeInTheDocument()
})

it('a computer paired beside its hub, before it: each trigger counted once', async () => {
  fakeHub('laptop', { triggers: [WAITING], node: true })
  fakeHub('box', { triggers: [WAITING] })
  await openSidebar()
  expect(await screen.findByRole('link', { name: 'Triggers (1 needs you)' })).toBeInTheDocument()
})

it('only a computer of a hub: no entry', async () => {
  const node = fakeHub('laptop', { triggers: [WAITING], node: true })
  await openSidebar()
  expect(screen.queryByRole('link', { name: /Triggers/ })).toBeNull()
  expect(node.reads()).toBe(0)
})

it('no hub with timers: no entry, and the triggers are not asked for', async () => {
  const hub = fakeHub('old', { triggers: [WAITING], timers: false })
  await openSidebar()
  expect(screen.queryByRole('link', { name: /Triggers/ })).toBeNull()
  expect(hub.reads()).toBe(0)
})
