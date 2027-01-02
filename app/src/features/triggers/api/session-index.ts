import { create } from 'zustand'
import { entryKey } from '@/features/sessions/model/facets'
import { countOf, hasActiveTimer, type TriggerEntry } from '../model/order'
import type { AllTriggers } from './use-triggers'

const NOTHING: AllTriggers = { shown: false, known: false, hubs: [], entries: [], index: new Map() }

/** What every hub's triggers are, for the whole app: read in one place (`useFollowSessions`, at the root) and only looked
 *  up everywhere else. So the sidebar, the list's button and hundreds of rows ask nothing themselves, and each draws again
 *  only as what it takes from here changes. */
const useStore = create<AllTriggers>(() => NOTHING)

export const setAllTriggers = (all: AllTriggers | null) => useStore.setState(all ?? NOTHING, true)

/** Every hub's triggers. `shown`: some hub has timers, so the app has its Triggers page (without one, a hub's triggers
 *  stay in its settings). */
export const useAllTriggers = (): AllTriggers => useStore()

const NONE: readonly TriggerEntry[] = []
const of = (s: AllTriggers, daemonId: string, sessionId: string) => s.index.get(entryKey(daemonId, sessionId)) ?? NONE

/** The triggers aimed at a session, the ended too. */
export const useSessionTriggers = (daemonId: string, sessionId: string): readonly TriggerEntry[] =>
  useStore((s) => of(s, daemonId, sessionId))

/** Every hub's, to look for those a session sets off elsewhere (`setOffBy`). */
export const useTriggerEntries = (): readonly TriggerEntry[] => useStore((s) => s.entries)

/** A session has a timer that will go off: its row's clock. */
export const useHasActiveTimer = (daemonId: string, sessionId: string) => useStore((s) => hasActiveTimer(of(s, daemonId, sessionId)))

/** How many a session has, as its menu says it; null where its hub has no timers, so that the menu has no line for them. */
export const useTriggerCount = (daemonId: string, sessionId: string) =>
  useStore((s) => (hasTimers(s, daemonId) ? countOf(of(s, daemonId, sessionId)) : null))

const hasTimers = (s: AllTriggers, daemonId: string) => s.shown && s.hubs.some((h) => h.timers && h.daemon.id === daemonId)
export const useHasTimers = (daemonId: string) => useStore((s) => hasTimers(s, daemonId))

/** Its hub can restart its concierge: as Settings offers it, by what its timers can do. */
export const useCanRestartConcierge = (daemonId: string) =>
  useStore((s) => s.shown && s.hubs.some((h) => h.places && h.daemon.id === daemonId))
