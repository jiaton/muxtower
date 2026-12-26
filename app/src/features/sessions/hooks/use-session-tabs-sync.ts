import { useEffect, useRef } from 'react'
import type { SessionEntry } from '../model/facets'
import { makeSessionTab, PLAIN_CLICK, tabKey } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'

/**
 * Keeps the persisted session tab bar synchronized with the active session route and live session names:
 * - A session opened by a plain click, or by any other way in the app, gets a tab as `plain` says (`PLAIN_CLICK`); one
 *   that has a tab goes to it.
 * - While the tabs do not show (a narrow window, a phone, switched off) opening a session changes none of them. Once
 *   they show, also at the app's start (a link, a reload), the session open then gets a tab of its own if it has
 *   none: it was not opened from a tab, so it takes no tab's place.
 * - Live session renames propagate into cached tab titles without triggering redundant renders.
 */
export function useSessionTabsSync(
  open: { daemonId: string; sessionId: string } | undefined,
  entries: SessionEntry[],
  active: boolean,
  plain = PLAIN_CLICK,
) {
  const namesRef = useRef<Map<string, string>>(new Map())
  const showing = useRef(false)
  const daemonId = open?.daemonId
  const sessionId = open?.sessionId

  useEffect(() => {
    const next = new Map<string, string>()
    for (const entry of entries) next.set(tabKey(entry.daemon.id, entry.session.id), entry.session.name)
    namesRef.current = next
    if (active && next.size) useSessionTabs.getState().syncNames(next)
  }, [active, entries])

  useEffect(() => {
    const justShown = active && !showing.current
    showing.current = active
    if (!active || !daemonId || !sessionId) return
    const liveName = namesRef.current.get(tabKey(daemonId, sessionId))
    useSessionTabs.getState().openTab(makeSessionTab(daemonId, sessionId, liveName), { mode: justShown ? 'new' : plain })
  }, [active, daemonId, sessionId, plain])
}
