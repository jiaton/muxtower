import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, expect, it } from 'vitest'
import { wrapper } from '@/test/render'
import { toQuery, parseListSearch } from '../model/search'
import { useListPrefs } from '../store'
import { ListMenu } from './list-controls'

beforeEach(() => useListPrefs.setState({ group: null }))

const FOUR = ['Project', 'Machine', 'Status', 'No grouping']

/** The menu on a device that keeps `saved`, at a list's address (`?group=…`), opened. */
async function open(saved: string | null, address = '/') {
  useListPrefs.setState({ group: saved })
  const root = createRootRoute({
    validateSearch: parseListSearch,
    component: function Header() {
      const search = root.useSearch()
      return (
        <ListMenu
          query={toQuery(
            search,
            useListPrefs((s) => s.group),
          )}
          unread={[]}
          size="sm"
        />
      )
    },
  })
  const router = createRouter({ routeTree: root, history: createMemoryHistory({ initialEntries: [address] }) })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  return { router, menu: await openMenu() }
}

async function openMenu() {
  fireEvent.pointerDown(await screen.findByRole('button', { name: 'List options' }), { button: 0, pointerType: 'mouse' })
  return screen.findByRole('menu')
}

const items = (menu: HTMLElement) => within(menu).getAllByRole('menuitemradio')
const labels = (menu: HTMLElement) => items(menu).map((i) => document.getElementById(i.getAttribute('aria-labelledby') ?? '')?.textContent)
const checked = (menu: HTMLElement) => labels(menu).filter((_, i) => items(menu)[i]!.getAttribute('aria-checked') === 'true')

it('offers four groupings, each with its one line, in the table’s order', async () => {
  const { menu } = await open(null)
  expect(items(menu).map((i) => i.querySelector('[data-detail]') !== null)).toEqual(FOUR.map(() => true))
  // Found by its label; its line is its description.
  expect(within(menu).getByRole('menuitemradio', { name: 'Machine' })).toHaveAccessibleDescription('Each machine, then its folders')
  expect(items(menu).map((i) => i.textContent)).toEqual([
    'ProjectEach project, across all machines',
    'MachineEach machine, then its folders',
    'StatusNeeds you, working, idle and the rest',
    'No groupingOne list: what needs you, then the latest',
  ])
  expect(checked(menu)).toEqual(['Project'])
})

it.each([
  ['role', 'Role'],
  ['agent', 'Agent'],
  ['source', 'Source'],
  ['account', 'Account'],
])('a device that kept %s, offered once, has it as a fifth until another is picked', async (saved, label) => {
  const { menu, router } = await open(saved)
  expect(labels(menu)).toEqual([...FOUR, label])
  expect(checked(menu)).toEqual([label])

  fireEvent.click(within(menu).getByRole('menuitemradio', { name: 'Status' }))
  expect(useListPrefs.getState().group).toBe('status')
  await expect.poll(() => router.state.location.search).toMatchObject({ group: 'status' })
  const after = await openMenu()
  expect(labels(after)).toEqual(FOUR)
  expect(checked(after)).toEqual(['Status'])
})

it('a link grouped by one of them opens so, and changes nothing the device keeps', async () => {
  const { menu } = await open('device', '/?group=role')
  expect(labels(menu)).toEqual([...FOUR, 'Role'])
  expect(checked(menu)).toEqual(['Role'])
  expect(useListPrefs.getState().group).toBe('device')
})

it('a link grouped another way leaves the one a device kept in its menu: nothing was picked', async () => {
  const { menu } = await open('role', '/?group=status')
  expect(labels(menu)).toEqual([...FOUR, 'Role'])
  expect(checked(menu)).toEqual(['Status'])
  expect(useListPrefs.getState().group).toBe('role')
})

it('a pick is kept on the device and put in the URL', async () => {
  const { menu, router } = await open(null)
  fireEvent.click(within(menu).getByRole('menuitemradio', { name: 'Machine' }))
  expect(useListPrefs.getState().group).toBe('device')
  await expect.poll(() => router.state.location.search).toMatchObject({ group: 'device' })
})
