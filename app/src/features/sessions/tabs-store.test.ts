import { expect, it, vi } from 'vitest'
import { makeSessionTab } from './model/tabs'
import { useSessionTabs } from './tabs-store'

const KEY = 'muxtower.session-tabs'

it('takes another window’s tabs, names and on/off, never which one is open, and does not write them back', () => {
  useSessionTabs.setState({ enabled: true, tabs: [makeSessionTab('d1', 's1', 'One')], activeKey: 'd1/s1' })
  const theirs = { enabled: false, tabs: [makeSessionTab('d1', 's1', 'Renamed'), makeSessionTab('d1', 's2', 'Two')], activeKey: 'd1/s2' }
  localStorage.setItem(KEY, JSON.stringify({ state: theirs, version: 1 }))
  const write = vi.spyOn(Storage.prototype, 'setItem')
  window.dispatchEvent(new StorageEvent('storage', { key: 'muxtower.drafts' }))
  expect(useSessionTabs.getState().tabs).toHaveLength(1)
  window.dispatchEvent(new StorageEvent('storage', { key: KEY }))
  expect(useSessionTabs.getState()).toMatchObject({ enabled: false, tabs: theirs.tabs, activeKey: 'd1/s1' })
  expect(write).not.toHaveBeenCalled()
  write.mockRestore()
})
