import { useEffect } from 'react'
import { useQueries } from '@tanstack/react-query'
import { createDaemonClient, unwrap } from '@/lib/api/client'
import { hubPlace } from '@/lib/daemons/fallback'
import { useDaemonsStore, usePairedDaemons } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { daemonKey } from '@/lib/query'
import { safeLocalStorage } from '@/lib/safe-storage'
import type { SessionEntry } from '../model/facets'
import type { SessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'

/** Takes these tabs, and the names kept with them, out of the browser; nothing is written when there are none. */
function forget(gone: (tab: SessionTab) => boolean) {
  const { tabs, closeTab } = useSessionTabs.getState()
  for (const tab of tabs) if (gone(tab)) closeTab(tab.key)
}

/** The daemons paired in storage now: another window may have added one, and a tab on it, that this one does not know. */
function storedPaired(): string[] {
  try {
    const { state } = JSON.parse(safeLocalStorage.getItem('muxtower.daemons') as string) as { state: { daemons: Daemon[] } }
    return state.daemons.filter((d) => d.token !== null).map((d) => d.id)
  } catch {
    return [] // nothing kept, or nothing to be read
  }
}

/** Mounted once (root layout): a daemon removed or unpaired takes its sessions' tabs with it, the tabs switched off or
 *  not. A component of its own: the shell is not drawn again for a tab. */
export function ForgetRemovedDaemonsTabs() {
  const paired = useDaemonsStore((s) =>
    s.daemons
      .filter((d) => d.token !== null)
      .map((d) => d.id)
      .join(','),
  )
  const tabs = useSessionTabs((s) => s.tabs)
  useEffect(() => {
    if (!useDaemonsStore.persist.hasHydrated()) return // not yet read back: no daemon is gone
    const ids = new Set(paired.split(','))
    if (useSessionTabs.getState().tabs.every((tab) => ids.has(tab.daemonId))) return
    const stored = new Set(storedPaired())
    forget((tab) => !ids.has(tab.daemonId) && !stored.has(tab.daemonId))
  }, [paired, tabs])
  return null
}

/** The node a hub's session is on (`<node>~<id>`), or null: the hub's own. */
const nodeOf = (sessionId: string) => (sessionId.includes('~') ? sessionId.slice(0, sessionId.indexOf('~')) : null)

/** A computer removed from its hub takes its sessions' tabs with it: the hub lists it no more, not even as offline, nor
 *  any session of it (a computer that just joined may be missing in a list read before). `active`: the tabs show. A component of its own, as above: the list's page is not
 *  drawn again for a tab. */
export function ForgetRemovedNodesTabs({ entries, active }: { entries: SessionEntry[]; active: boolean }) {
  const tabs = useSessionTabs((s) => s.tabs)
  const hubs = usePairedDaemons().filter((d) => active && tabs.some((t) => t.daemonId === d.id && nodeOf(t.sessionId)))
  const listed = useQueries({
    queries: hubs.map((hub) => ({
      queryKey: daemonKey(hub.id, 'nodes'),
      queryFn: async () => unwrap(await createDaemonClient({ url: hub.url, token: hub.token! }).GET('/v1/nodes')),
      refetchInterval: 15_000,
      staleTime: 15_000, // as `useNodes`, whose answer it shares
    })),
    combine: (results) => results.flatMap((r, i) => (r.data ? [JSON.stringify([hubs[i]!.id, r.data.map((n) => n.name)])] : [])).join('\n'),
  })
  useEffect(() => {
    if (!listed) return
    const names = new Map(listed.split('\n').map((line) => JSON.parse(line) as [string, string[]]))
    const shown = new Set(
      entries.map((e) => {
        const at = hubPlace(e.daemon.id, e.session.id)
        return `${at.daemonId}/${nodeOf(at.sessionId)}`
      }),
    )
    forget((tab) => {
      const node = nodeOf(tab.sessionId)
      return Boolean(node && names.has(tab.daemonId) && !names.get(tab.daemonId)!.includes(node) && !shown.has(`${tab.daemonId}/${node}`))
    })
  }, [listed, entries, tabs])
  return null
}
