import { SIDEBAR_QUERY, SPLIT_QUERY, TOUCH_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { useSessionTabs } from './tabs-store'

/** A touch screen of 600 px or more both ways: a tablet's, or a foldable's unfolded; a phone's is lower one way, however
 *  it is held, a foldable's folded too. Asked as a query, not read from `window.screen`: it follows a foldable that is
 *  folded or unfolded. The screen's and not the window's height, which the on-screen keyboard takes from. */
const LARGE_SCREEN = '(min-device-width: 600px) and (min-device-height: 600px)'
/** With a finger: a split screen may leave less. */
const TOUCH_WIDTH = '(min-width: 600px)'

/** Whether the window has room for the session tabs. With a mouse: as wide as where the sidebar docks. With a finger: a
 *  large screen (`LARGE_SCREEN`), and most of it. */
export function useTabRoom(): boolean {
  const touch = useMediaQuery(TOUCH_QUERY)
  const large = useMediaQuery(LARGE_SCREEN)
  const touchWide = useMediaQuery(TOUCH_WIDTH)
  const wide = useMediaQuery(SIDEBAR_QUERY)
  return touch ? touchWide && large : wide
}

/** The tabs are switched on and there is room for them, over the open session. */
export function useTabsShown(): boolean {
  const room = useTabRoom()
  return useSessionTabs((s) => s.enabled) && room
}

/** They are switched on, there is no such room, and one pane shows at a time (a phone, a foldable folded, a window as
 *  narrow): then they are a strip at the top of the list, on its page and in its drawer. Never both; and where it is
 *  neither (768 px or more without that room: many phones sideways, a middle-sized window), a pinned session stands in the
 *  list's Pinned group. */
export function usePhoneStrip(): boolean {
  const room = useTabRoom()
  const split = useMediaQuery(SPLIT_QUERY)
  return useSessionTabs((s) => s.enabled) && !room && !split
}
