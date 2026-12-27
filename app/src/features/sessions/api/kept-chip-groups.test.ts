import { beforeEach, expect, it, vi } from 'vitest'

beforeEach(() => {
  vi.resetModules()
  localStorage.clear()
})

// Loaded anew, as when the app opens: the store reads what is kept while its own file is still being run.
it('has the groups and the order kept from last time as soon as the app opens', async () => {
  const group = { id: 'g1', name: 'Launch', projects: ['acme'], sessions: [] }
  localStorage.setItem(
    'muxtower.chip-groups',
    JSON.stringify({ state: { byDaemon: { d1: [group] }, orders: { d1: ['b', 'a'] } }, version: 1 }),
  )
  const { useKeptChipGroups } = await import('./kept-chip-groups')
  expect(useKeptChipGroups.getState()).toMatchObject({ byDaemon: { d1: [group] }, orders: { d1: ['b', 'a'] } })
})
