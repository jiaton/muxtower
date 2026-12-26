import { SIDEBAR_QUERY, TOUCH_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { useSessionTabs } from './tabs-store'

/** A touch screen with a shorter side under this (CSS px) is a phone's, whatever way it is held; a tablet's is longer. */
const TABLET_SIDE = 600

/**
 * Whether the window has room for the session tabs: as wide as where the sidebar docks, and not a phone. A phone held
 * sideways can be that wide with its display size set small, so where a finger is the main pointer the screen's own
 * shorter side decides, not the window's height, which the on-screen keyboard takes from.
 */
const isPhone = (touch: boolean) => touch && Math.min(window.screen.width, window.screen.height) < TABLET_SIDE
const roomFor = (wide: boolean, touch: boolean) => wide && !isPhone(touch)

/** A phone never has room for the tabs: nothing about them is offered there. A tablet or a window may, turned or widened. */
export const useNeverTabs = () => isPhone(useMediaQuery(TOUCH_QUERY))

/** Kept current: a rotation, a window resized or a screen split changes the width. */
export function useTabRoom(): boolean {
  const wide = useMediaQuery(SIDEBAR_QUERY)
  const touch = useMediaQuery(TOUCH_QUERY)
  return roomFor(wide, touch)
}

/** The tabs are switched on and there is room for them: only then does anything show, open or replace a tab. */
export function useTabsShown(): boolean {
  const room = useTabRoom()
  return useSessionTabs((s) => s.enabled) && room
}

/** As `useTabsShown`, at one moment (an event handler). */
export function tabsShown(): boolean {
  const matches = (query: string) => Boolean(window.matchMedia?.(query).matches)
  return useSessionTabs.getState().enabled && roomFor(matches(SIDEBAR_QUERY), matches(TOUCH_QUERY))
}
