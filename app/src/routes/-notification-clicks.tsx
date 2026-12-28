import { useRouter } from '@tanstack/react-router'
import { useNotificationClicks } from '@/features/push/hooks/use-notifications'
import { useChipGroupsState } from '@/features/sessions/api/use-chip-groups'
import { useOpenSession } from '@/features/sessions/hooks/use-open-session'
import { useSessionEntries } from '@/features/sessions/hooks/use-session-entries'
import { sessionAt } from '@/features/sessions/model/tabs'

/** Goes where a tapped notification points: with a session the list goes too, by the rule of `useOpenSession`; anywhere else
 *  as the address says. On its own, so only it draws again as the sessions come. */
export function NotificationClicks() {
  const router = useRouter()
  const { entries } = useSessionEntries()
  const { groups, known } = useChipGroupsState()
  const openSession = useOpenSession(entries, known ? groups : null)
  useNotificationClicks((url) => {
    const { pathname, search, hash } = new URL(url, location.origin)
    const base = import.meta.env.BASE_URL.replace(/\/$/, '')
    const at = search || hash || !pathname.startsWith(base) ? undefined : sessionAt(pathname.slice(base.length))
    if (at) openSession(at.daemonId, at.sessionId)
    else router.history.push(url)
  })
  return null
}
