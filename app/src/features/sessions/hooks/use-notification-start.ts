import { useRouter } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'
import { openLayers } from '@/components/ui/back-stack'
import { dropNotificationStart, notificationStart } from '@/lib/notification-start'
import type { ChipGroup } from '../model/chip-groups'
import type { SessionEntry } from '../model/facets'
import { sameSearch, type ListSearch } from '../model/search'
import { tabKey, tabKeyOf } from '../model/tabs'
import { useOpenSession } from './use-open-session'

/** How long after the start the list may still go: later it would move under the reader's eyes. */
const LATE_MS = 10_000
const USES = ['pointerdown', 'wheel', 'touchmove', 'keydown'] as const

/** The app was started by a tapped notification: once its session and the groups are known, the list goes to its group, once and
 *  in place. Not when something was done before: another session or page opened, the list's address changed, its pane used
 *  (`[data-component="session list"]`, a press on what is chosen already too), a drawer or dialog opened. */
export function useNotificationStart(
  open: { daemonId: string; sessionId: string } | undefined,
  search: ListSearch,
  entries: SessionEntry[],
  groups: ChipGroup[] | null,
) {
  const router = useRouter()
  const openSession = useOpenSession(entries, groups)
  const first = useRef(search)
  useEffect(() => {
    if (!notificationStart()) return
    const used = (e: Event) => {
      if (e.target instanceof Element && e.target.closest('[data-component="session list"]')) dropNotificationStart()
    }
    for (const type of USES) document.addEventListener(type, used, { capture: true, passive: true })
    // Any step in the history: a page, a session, and a drawer or dialog, which has an entry of its own (`back-stack.ts`).
    const left = router.history.subscribe(({ action }) => {
      if (action.type !== 'REPLACE') dropNotificationStart()
    })
    return () => {
      for (const type of USES) document.removeEventListener(type, used, { capture: true })
      left()
    }
  }, [router])
  const key = open && tabKey(open.daemonId, open.sessionId)
  useEffect(() => {
    const start = notificationStart()
    if (!start) return
    const at = tabKey(start.daemonId, start.sessionId)
    const late = Date.now() - start.at > LATE_MS
    if (key !== at || !sameSearch(search, first.current) || late || openLayers() > 0) return dropNotificationStart()
    if (!groups || !entries.some((e) => tabKeyOf(e) === at)) return
    dropNotificationStart()
    openSession(start.daemonId, start.sessionId, 'start')
  }, [key, search, entries, groups, openSession])
}
