import { renderHook } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { usePhoneStrip, useTabRoom, useTabsShown } from './tabs-room'
import { useSessionTabs } from './tabs-store'

/** A window of `width` on a screen of `screen`, a finger its main pointer or not. */
function device(width: number, screen: [number, number], touch: boolean) {
  const px = (query: string, name: string) => {
    const at = new RegExp(`\\(${name}: ([\\d.]+)(rem|px)\\)`).exec(query)
    return at ? Number(at[1]) * (at[2] === 'rem' ? 16 : 1) : 0
  }
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches:
      (!query.includes('pointer: coarse') || touch) &&
      width >= px(query, 'min-width') &&
      screen[0] >= px(query, 'min-device-width') &&
      screen[1] >= px(query, 'min-device-height'),
    addEventListener() {},
    removeEventListener() {},
  }))
}
afterEach(() => vi.unstubAllGlobals())

it.each<[string, number, [number, number], boolean, boolean]>([
  ['a phone upright', 390, [390, 844], true, false],
  ['a phone sideways', 844, [844, 390], true, false],
  ['a large phone sideways', 956, [440, 956], true, false],
  ['a phone sideways with everything set small', 1067, [1067, 480], true, false],
  ['a tablet sideways', 1180, [820, 1180], true, true],
  ['a tablet upright', 820, [820, 1180], true, true],
  ['the largest tablet upright', 1024, [1024, 1366], true, true],
  ['a tablet sideways, its screen split', 590, [820, 1180], true, false],
  ['a tablet sideways, its screen split a little wider', 600, [820, 1180], true, true],
  ['a foldable unfolded', 692, [692, 717], true, true],
  ['a foldable folded', 411, [411, 914], true, false],
  ['a foldable folded, sideways', 914, [914, 411], true, false],
  ['a desktop', 1440, [1440, 900], false, true],
  ['a desktop with a low screen', 1366, [1366, 560], false, true],
  ['a desktop window made narrow', 900, [1440, 900], false, false],
])('%s: a window %d wide on a screen of %j', (_, width, screen, touch, room) => {
  useSessionTabs.setState({ enabled: true })
  device(width, screen, touch)
  expect(renderHook(() => useTabRoom()).result.current).toBe(room)
  expect(renderHook(() => useTabsShown()).result.current).toBe(room)
})

it('a tablet’s on-screen keyboard, which makes the window low, takes no tabs away', () => {
  useSessionTabs.setState({ enabled: true })
  device(1180, [820, 1180], true)
  vi.stubGlobal('innerHeight', 330)
  expect(renderHook(() => useTabsShown()).result.current).toBe(true)
})

it.each<[string, number, [number, number], boolean, boolean]>([
  ['a phone upright', 390, [390, 844], true, true],
  ['a foldable folded', 411, [411, 914], true, true],
  ['a small phone sideways', 740, [740, 360], true, true],
  ['a desktop window as narrow as a phone', 600, [1440, 900], false, true],
  ['a phone sideways, the list beside the session', 844, [844, 390], true, false],
  ['a desktop window made narrow', 900, [1440, 900], false, false],
  ['a foldable unfolded', 692, [692, 717], true, false],
  ['a tablet upright', 820, [820, 1180], true, false],
  ['a desktop', 1440, [1440, 900], false, false],
])('%s: whether the list has the strip', (_, width, screen, touch, strip) => {
  device(width, screen, touch)
  useSessionTabs.setState({ enabled: true })
  expect(renderHook(() => usePhoneStrip()).result.current).toBe(strip)
  expect(renderHook(() => [usePhoneStrip(), useTabsShown()]).result.current).not.toEqual([true, true])
  useSessionTabs.setState({ enabled: false })
  expect(renderHook(() => usePhoneStrip()).result.current).toBe(false)
})

it('switched off, there are none however wide', () => {
  device(1440, [1440, 900], false)
  useSessionTabs.setState({ enabled: false })
  expect(renderHook(() => useTabsShown()).result.current).toBe(false)
})
