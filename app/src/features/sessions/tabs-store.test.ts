import { beforeEach, expect, it, vi } from 'vitest'
import { resetResume } from '@/lib/resume'
import { makeSessionTab } from './model/tabs'
import { useSessionTabs } from './tabs-store'

const KEY = 'muxtower.session-tabs'
beforeEach(resetResume)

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

it('back from the background, takes what another window kept meanwhile', () => {
  useSessionTabs.setState({ enabled: true, tabs: [makeSessionTab('d1', 's1', 'One')], activeKey: 'd1/s1' })
  const theirs = { enabled: true, tabs: [makeSessionTab('d1', 's1', 'One'), makeSessionTab('d1', 's2', 'Two')], activeKey: 'd1/s2' }
  localStorage.setItem(KEY, JSON.stringify({ state: theirs, version: 1 })) // no event: this page was frozen
  window.dispatchEvent(new Event('focus'))
  expect(useSessionTabs.getState()).toMatchObject({ tabs: theirs.tabs, activeKey: 'd1/s1' })
})

it('back from the background, keeps its tabs in a browser that keeps nothing, or nothing more', () => {
  const one = makeSessionTab('d1', 's1', 'One')
  useSessionTabs.setState({ enabled: true, tabs: [one], activeKey: one.key })
  const full = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new Error('full')
  })
  const two = makeSessionTab('d1', 's2', 'Two')
  useSessionTabs.setState({ tabs: [one, two] })
  window.dispatchEvent(new Event('focus'))
  expect(useSessionTabs.getState().tabs).toEqual([one, two])
  resetResume()
  localStorage.clear()
  window.dispatchEvent(new Event('focus'))
  expect(useSessionTabs.getState().tabs).toEqual([one, two])
  full.mockRestore()
})
