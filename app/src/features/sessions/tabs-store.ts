import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { mergeWithDefaults } from '@/lib/persist-merge'
import { safeJSONStorage } from '@/lib/safe-storage'

interface SessionTabsState {
  /** Whether the pinned sessions show as tabs where there is room for them (Settings › Sessions › Session list). */
  enabled: boolean
  /** The tabs' order (`tabKey`s), ids alone: which sessions are pinned is the hub's (`orderTabs`). */
  order: string[]
  setEnabled: (enabled: boolean) => void
  setOrder: (order: string[]) => void
}

const KEY = 'muxtower.session-tabs'

/** Per browser. */
export const useSessionTabs = create<SessionTabsState>()(
  persist(
    (set) => ({
      enabled: true,
      order: [],
      setEnabled: (enabled) => set({ enabled }),
      setOrder: (order) => set({ order }),
    }),
    { name: KEY, version: 1, storage: safeJSONStorage(), merge: mergeWithDefaults },
  ),
)

// It is written whole, by every window as pins come and go: a window that never heard of another's change would write the
// old order, or the old switch, over it. By the key's end: the demo keeps it under a prefix.
window.addEventListener('storage', (e) => {
  if (e.key?.endsWith(KEY)) void useSessionTabs.persist.rehydrate()
})
