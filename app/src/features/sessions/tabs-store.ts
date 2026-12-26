import { create } from 'zustand'
import { createJSONStorage, persist, type StateStorage } from 'zustand/middleware'
import { mergeWithDefaults } from '@/lib/persist-merge'
import { onResume } from '@/lib/resume'
import { safeLocalStorage } from '@/lib/safe-storage'
import { clearAllSessionScroll, clearSessionScroll } from '@/lib/session-scroll'
import {
  closeTabInList,
  makeSessionTab,
  openTabInList,
  parseSessionRoute,
  reorderTabList,
  sanitizeTabs,
  syncTabNames,
  togglePinTabInList,
  type CloseTabResult,
  type OpenTabOptions,
  type SessionTab,
} from './model/tabs'

interface SessionTabsState {
  /** Whether the right-side session pane shows a multi-tab bar on desktop/tablet (Daemons › Session tabs). */
  enabled: boolean
  /** Open session tabs in display order (persisted per browser). */
  tabs: SessionTab[]
  /** Last active tab key: preserved across folder/scope switches so normal clicks replace it instead of adding tabs. */
  activeKey: string | null
  setEnabled: (enabled: boolean) => void
  openTab: (target: SessionTab, opts: OpenTabOptions) => void
  /** `openKey`: the session on screen; without one, closing a tab opens no other. */
  closeTab: (key: string, openKey?: string) => CloseTabResult
  togglePinTab: (key: string, fallback?: SessionTab) => void
  reorderTabs: (fromKey: string, toKey: string) => void
  syncNames: (names: ReadonlyMap<string, string>) => void
}

const KEY = 'muxtower.session-tabs'
/** Read from storage once already: read again, it is another window's change. */
let read = false
/** What this window last read from storage or left there. */
let known: string | null = null
const storage: StateStorage = {
  ...safeLocalStorage,
  getItem: () => (known = safeLocalStorage.getItem(KEY) as string | null),
  setItem: (_, value) => {
    safeLocalStorage.setItem(KEY, value)
    known = safeLocalStorage.getItem(KEY) as string | null // the older text where the browser keeps nothing more
  },
}

/** Per-browser multi-tab state for the right-side session pane. The windows of one browser show the same tabs, names and
 *  on/off; which session is open (`activeKey`) is each window's own. */
export const useSessionTabs = create<SessionTabsState>()(
  persist(
    (set, get) => ({
      enabled: true,
      tabs: [],
      activeKey: null,
      setEnabled: (enabled) => {
        if (!enabled) clearAllSessionScroll()
        set({ enabled })
      },
      openTab: (target, opts) =>
        set((s) => {
          const tabs = openTabInList(s.tabs, target, {
            ...opts,
            activeKey: opts.activeKey ?? s.activeKey ?? undefined,
          })
          if (tabs !== s.tabs) {
            const nextKeys = new Set(tabs.map((t) => t.key))
            for (const prev of s.tabs) if (!nextKeys.has(prev.key)) clearSessionScroll(prev.key)
          }
          if (tabs === s.tabs && s.activeKey === target.key) return s
          return { tabs, activeKey: target.key }
        }),
      closeTab: (key, openKey) => {
        const current = get()
        const result = closeTabInList(current.tabs, key, openKey)
        if (result.tabs !== current.tabs) {
          clearSessionScroll(key)
          const nextActive = result.closedActive
            ? (result.next?.key ?? null)
            : current.activeKey && result.tabs.some((t) => t.key === current.activeKey)
              ? current.activeKey
              : (result.tabs.at(-1)?.key ?? null)
          set({ tabs: result.tabs, activeKey: nextActive })
        }
        return result
      },
      togglePinTab: (key, fallback) =>
        set((s) => {
          const tabs = togglePinTabInList(s.tabs, key, fallback)
          if (tabs === s.tabs) return s
          const activeKey = s.activeKey ?? (fallback ? fallback.key : null)
          return { tabs, activeKey }
        }),
      reorderTabs: (fromKey, toKey) =>
        set((s) => {
          const tabs = reorderTabList(s.tabs, fromKey, toKey)
          return tabs === s.tabs ? s : { tabs }
        }),
      syncNames: (names) =>
        set((s) => {
          const tabs = syncTabNames(s.tabs, names)
          return tabs === s.tabs ? s : { tabs }
        }),
    }),
    {
      name: KEY,
      // Stays 1; a new field is optional. A window still on the older app reads any other version as nothing kept, and its
      // next change then erases the tabs of every window.
      version: 1,
      storage: createJSONStorage(() => storage),
      partialize: (s) => ({ enabled: s.enabled, tabs: s.tabs, activeKey: s.activeKey }),
      merge: (persisted, current) => {
        const out = mergeWithDefaults(persisted, current)
        const raw = persisted && typeof persisted === 'object' ? (persisted as Record<string, unknown>) : {}
        const tabs = sanitizeTabs(raw.tabs)
        const lastOpen =
          typeof raw.activeKey === 'string' && tabs.some((t) => t.key === raw.activeKey) ? raw.activeKey : (tabs.at(-1)?.key ?? null)
        return {
          ...out,
          enabled: typeof raw.enabled === 'boolean' ? raw.enabled : true,
          tabs,
          activeKey: read ? current.activeKey : lastOpen,
        }
      },
    },
  ),
)

read = true

// Written whole at each change, so every window works on the list as it is now, never on the one it started with.
// By its end: the demo keeps it under a prefix. No key: storage was cleared.
window.addEventListener('storage', (e) => {
  if (e.key === null || e.key.endsWith(KEY)) void useSessionTabs.persist.rehydrate()
})
// A page frozen in the background may never get that event. Only when the text is another one: a browser that keeps nothing,
// or nothing more, has the tabs in memory alone.
onResume(() => {
  const now = safeLocalStorage.getItem(KEY)
  if (now !== null && now !== known) void useSessionTabs.persist.rehydrate()
})

/** Opens or activates the session tab matching `url` (e.g. from a tapped notification) without replacing the active tab. */
export function openSessionTabForUrl(url: string, room: boolean, base = import.meta.env.BASE_URL): boolean {
  const state = useSessionTabs.getState()
  if (!room || !state.enabled) return false
  const target = parseSessionRoute(url, base)
  if (!target) return false
  state.openTab(makeSessionTab(target.daemonId, target.sessionId), { mode: 'new' })
  return true
}
