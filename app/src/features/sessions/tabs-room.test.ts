import { renderHook } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { tabsShown, useTabRoom, useTabsShown } from './tabs-room'
import { useSessionTabs } from './tabs-store'

/** A window of `width` on a screen of `screen`, a finger its main pointer or not. */
function device(width: number, screen: [number, number], touch: boolean) {
  vi.stubGlobal('screen', { width: screen[0], height: screen[1] })
  vi.stubGlobal('matchMedia', (query: string) => {
    const from = /min-width: ([\d.]+)rem/.exec(query)
    const matches = query.includes('pointer: coarse') ? touch : from ? width >= Number(from[1]) * 16 : false
    return { matches, addEventListener() {}, removeEventListener() {} }
  })
}
afterEach(() => vi.unstubAllGlobals())

it.each<[string, number, [number, number], boolean, boolean]>([
  ['a phone upright', 390, [390, 844], true, false],
  ['a phone sideways', 844, [844, 390], true, false],
  ['a large phone sideways', 956, [440, 956], true, false],
  ['a phone sideways with everything set small', 1067, [1067, 480], true, false],
  ['a tablet sideways', 1180, [820, 1180], true, true],
  ['a tablet upright', 820, [820, 1180], true, false],
  ['the largest tablet upright', 1024, [1024, 1366], true, true],
  ['a tablet sideways, its screen split', 590, [820, 1180], true, false],
  ['a desktop', 1440, [1440, 900], false, true],
  ['a desktop with a low screen', 1366, [1366, 560], false, true],
  ['a desktop window made narrow', 900, [1440, 900], false, false],
])('%s: a window %d wide on a screen of %j', (_, width, screen, touch, room) => {
  useSessionTabs.setState({ enabled: true })
  device(width, screen, touch)
  expect(renderHook(() => useTabRoom()).result.current).toBe(room)
  expect(renderHook(() => useTabsShown()).result.current).toBe(room)
  expect(tabsShown()).toBe(room)
})

it('a tablet’s on-screen keyboard, which makes the window low, takes no tabs away', () => {
  useSessionTabs.setState({ enabled: true })
  device(1180, [820, 1180], true)
  vi.stubGlobal('innerHeight', 330)
  expect(tabsShown()).toBe(true)
})

it('switched off, there are none however wide', () => {
  device(1440, [1440, 900], false)
  useSessionTabs.setState({ enabled: false })
  expect(tabsShown()).toBe(false)
  expect(renderHook(() => useTabsShown()).result.current).toBe(false)
})
