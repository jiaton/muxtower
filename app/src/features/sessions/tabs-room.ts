import { SIDEBAR_QUERY, TOUCH_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { useSessionTabs } from './tabs-store'

/** A touch screen of 600 px or more both ways: a tablet's, or a foldable's unfolded; a phone's is lower one way, however
 *  it is held, a foldable's folded too. Asked as a query, not read from `window.screen`: it follows a foldable that is
 *  folded or unfolded. The screen's and not the window's height, which the on-screen keyboard takes from. */
const LARGE_SCREEN = '(min-device-width: 600px) and (min-device-height: 600px)'
/** With a finger: a split screen may leave less. */
const TOUCH_WIDTH = '(min-width: 600px)'

/** Where nothing about the tabs is offered, as they never show: a phone, a foldable while it is folded (it cannot be
 *  told from one). A tablet or a window may have room, turned or widened. */
export function useNeverTabs(): boolean {
  const touch = useMediaQuery(TOUCH_QUERY)
  const large = useMediaQuery(LARGE_SCREEN)
  return touch && !large
}

/** Whether the window has room for the session tabs. With a mouse: as wide as where the sidebar docks. With a finger: a
 *  large screen (`LARGE_SCREEN`), and most of it. */
export function useTabRoom(): boolean {
  const never = useNeverTabs()
  const touch = useMediaQuery(TOUCH_QUERY)
  const touchWide = useMediaQuery(TOUCH_WIDTH)
  const wide = useMediaQuery(SIDEBAR_QUERY)
  return touch ? touchWide && !never : wide
}

/** The tabs are switched on and there is room for them: the one thing that decides, with what is pinned (`tabsOf`), whether a
 *  pinned session has a tab or stands in the list's Pinned group. */
export function useTabsShown(): boolean {
  const room = useTabRoom()
  return useSessionTabs((s) => s.enabled) && room
}
