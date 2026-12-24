import { useEffect } from 'react'
import type { Session } from '@/lib/api/types'
import { TOUCH_QUERY } from '@/lib/use-media-query'
import { useSendRead } from '../api/use-session-marks'

const HEARTBEAT_MS = 30_000 // under the daemon's 45 s "someone is watching" window

/** On a touch device, what is visible is what the owner looks at: iOS says a page has the focus only once it is tapped,
 *  not as it is opened from a notification and scrolled. */
const isActiveView = () =>
  document.visibilityState === 'visible' && ((window.matchMedia?.(TOUCH_QUERY).matches ?? false) || document.hasFocus())

/** While a session is focused on screen it is read: on opening, when it has news, and every half minute.
 *  Nothing is sent while the page is hidden or, on a desktop, unfocused (a window behind or beside another app), nor
 *  for an archived session (nothing happens in it any more). */
export function useSeenWhileOpen(daemonId: string, session: Session) {
  const mutate = useSendRead()
  const { id, unread } = session
  const archived = Boolean(session.archived_at)

  useEffect(() => {
    if (archived) return
    const seen = () => {
      if (isActiveView()) mutate({ daemonId, sessionId: id, read: true })
    }
    seen()
    const timer = setInterval(seen, HEARTBEAT_MS)
    document.addEventListener('visibilitychange', seen)
    window.addEventListener('focus', seen)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', seen)
      window.removeEventListener('focus', seen)
    }
  }, [daemonId, id, archived, mutate])

  useEffect(() => {
    if (unread && isActiveView()) mutate({ daemonId, sessionId: id, read: true })
  }, [daemonId, id, unread, mutate])
}
