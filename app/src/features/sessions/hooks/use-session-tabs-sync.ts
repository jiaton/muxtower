import { useEffect, useRef } from 'react'
import { entryKey, type SessionEntry } from '../model/facets'
import { makeSessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'

/**
 * Keeps the persisted session tab bar synchronized with the active session route and live session names:
 * - Normal navigation replaces the active tab (even after switching folders/scopes in the sidebar);
 *   only explicit new-tab actions (`openTab(..., { mode: 'new' })`) append another tab.
 * - While the tabs do not show (a narrow window, a phone, switched off) opening a session changes none of them. Once
 *   they show, also at the app's start (a link, a reload), the session open then gets a tab of its own if it has
 *   none: it was not opened from a tab, so it takes no tab's place.
 * - Live session renames propagate into cached tab titles without triggering redundant renders.
 */
export function useSessionTabsSync(open: { daemonId: string; sessionId: string } | undefined, entries: SessionEntry[], active: boolean) {
  const namesRef = useRef<Map<string, string>>(new Map())
  const showing = useRef(false)
  const daemonId = open?.daemonId
  const sessionId = open?.sessionId

  useEffect(() => {
    const next = new Map<string, string>()
    for (const entry of entries) next.set(entry.key, entry.session.name)
    namesRef.current = next
    if (active && next.size) useSessionTabs.getState().syncNames(next)
  }, [active, entries])

  useEffect(() => {
    const justShown = active && !showing.current
    showing.current = active
    if (!active || !daemonId || !sessionId) return
    const key = entryKey(daemonId, sessionId)
    const liveName = namesRef.current.get(key)
    useSessionTabs.getState().openTab(makeSessionTab(daemonId, sessionId, liveName), { mode: justShown ? 'new' : 'replace' })
  }, [active, daemonId, sessionId])
}
