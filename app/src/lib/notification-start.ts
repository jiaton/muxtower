import { STARTED_BY } from './push-click'

/** The session whose tapped notification started the app: for this visit only. */
export interface NotificationStart {
  daemonId: string
  sessionId: string
  /** When the app started (epoch ms). */
  at: number
}
let start: NotificationStart | null = null

export const notificationStart = (): NotificationStart | null => start
/** For good: nothing is done for it any more. */
export const dropNotificationStart = (): void => void (start = null)

/** Reads the notification worker's mark (`push-click.ts`) and takes it out of the address, all else there as it was: before the
 *  router reads it, which would carry it on. `base`: the app's base path. */
export function readNotificationStart(base: string): void {
  const { pathname, search, hash } = location
  const at = pathname.startsWith(base) ? /^d\/([^/]+)\/s\/([^/]+)\/?$/.exec(pathname.slice(base.length)) : null
  const parts = search.slice(1).split('&')
  if (!at || !parts.includes(STARTED_BY)) return
  try {
    start = { daemonId: decodeURIComponent(at[1]!), sessionId: decodeURIComponent(at[2]!), at: Date.now() }
  } catch {
    return // no address of ours
  }
  const rest = parts.filter((p) => p !== STARTED_BY).join('&')
  history.replaceState(history.state, '', `${pathname}${rest ? `?${rest}` : ''}${hash}`)
}
