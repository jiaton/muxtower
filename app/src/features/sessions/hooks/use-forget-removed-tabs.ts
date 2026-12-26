import { useEffect } from 'react'
import { useQueries, useQueryClient } from '@tanstack/react-query'
import { createDaemonClient, unwrap } from '@/lib/api/client'
import type { NodeInfo, Session } from '@/lib/api/types'
import { useDaemonsStore, usePairedDaemons } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { daemonKey } from '@/lib/query'
import { safeLocalStorage } from '@/lib/safe-storage'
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

/** A computer the owner just removed from its hub here: its sessions' tabs go at once. */
export const forgetNodeTabs = (daemonId: string, node: string) =>
  forget((tab) => tab.daemonId === daemonId && nodeOf(tab.sessionId) === node)

/** How old a hub's list of computers may be for a change of its sessions to be judged by it: a little more than the time
 *  between two of them (`NodesOfTabs`). */
const NODES_FRESH_MS = 20_000

/** Mounted once (root layout): a computer removed from its hub takes its sessions' tabs with it, whether the tabs show, are
 *  switched off or have no room. It only reads the hub's list of computers when the app has it, and asks for nothing
 *  (`NodesOfTabs` does, while the tabs show). Gone means a list that came whole and names others: an empty one, an
 *  error or a hub still to answer says nothing, nor does a list older than a computer whose sessions are there. A window
 *  back from the background may hold two old lists: new sessions alone are not judged by an old list of computers. */
export function ForgetRemovedNodesTabs() {
  const client = useQueryClient()
  useEffect(() => {
    const look = (daemonId: string, what: 'nodes' | 'sessions') => {
      const { data: nodes, dataUpdatedAt = 0 } = client.getQueryState<NodeInfo[]>(daemonKey(daemonId, 'nodes')) ?? {}
      if (what === 'sessions' && Date.now() - dataUpdatedAt > NODES_FRESH_MS) return
      const sessions = client.getQueryData<Session[]>(daemonKey(daemonId, 'sessions'))
      if (!nodes?.length || !sessions) return
      const names = new Set(nodes.map((n) => n.name))
      const missing = (tab: SessionTab) => {
        const node = tab.daemonId === daemonId ? nodeOf(tab.sessionId) : null
        return node !== null && !names.has(node)
      }
      if (!useSessionTabs.getState().tabs.some(missing)) return
      const listed = new Set(sessions.map((s) => nodeOf(s.id)))
      forget((tab) => missing(tab) && !listed.has(nodeOf(tab.sessionId)))
    }
    return client.getQueryCache().subscribe((event) => {
      if (event.type !== 'updated' || event.action.type !== 'success') return
      const [scope, daemonId, what] = event.query.queryKey
      if (scope === 'daemon' && typeof daemonId === 'string' && (what === 'nodes' || what === 'sessions')) look(daemonId, what)
    })
  }, [client])
  return null
}

/** While the tabs show (`active`): the computers of the hubs whose tabs are on one, kept fresh. A component of its own, as
 *  the others here: the list's page is not drawn again for a tab. */
export function NodesOfTabs({ active }: { active: boolean }) {
  const ids = useSessionTabs((s) =>
    active ? [...new Set(s.tabs.filter((t) => nodeOf(t.sessionId)).map((t) => t.daemonId))].sort().join('\n') : '',
  )
  const hubs = usePairedDaemons().filter((d) => ids.split('\n').includes(d.id))
  useQueries({
    queries: hubs.map((hub) => ({
      queryKey: daemonKey(hub.id, 'nodes'),
      queryFn: async () => unwrap(await createDaemonClient({ url: hub.url, token: hub.token! }).GET('/v1/nodes')),
      refetchInterval: 15_000,
      staleTime: 15_000, // as `useNodes`, whose answer it shares
    })),
    combine: NOTHING, // read by `ForgetRemovedNodesTabs`; here nothing is drawn from it
  })
  return null
}
const NOTHING = () => null
