import { useEffect } from 'react'
import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { mergeWithDefaults } from '@/lib/persist-merge'
import { safeJSONStorage } from '@/lib/safe-storage'
import type { Belongings } from './model/belongs'
import { inChip, type ChipGroup } from './model/chip-groups'
import type { SessionEntry } from './model/facets'
import { tabKeyOf } from './model/tabs'

interface LookedAt {
  /** Per session (`tabKey`): the group of projects chosen while it was last the open one. The oldest first. */
  chips: Record<string, string>
  look: (key: string, chip: string) => void
}

const KEY = 'muxtower.looked-at'
const KEPT = 300

/** Per browser: of the groups that hold a session, the one its tab goes back to (`listGoesTo`, which asks whether there
 *  still is such a group, and whether it holds the session still). */
export const useLookedAt = create<LookedAt>()(
  persist(
    (set) => ({
      chips: {},
      look: (key, chip) =>
        set((s) => {
          const all = Object.entries(s.chips)
          if (all.at(-1)?.[0] === key && s.chips[key] === chip) return s
          return { chips: Object.fromEntries([...all.filter(([k]) => k !== key), [key, chip]].slice(-KEPT)) }
        }),
    }),
    { name: KEY, version: 1, storage: safeJSONStorage(), merge: mergeWithDefaults },
  ),
)

// Written whole by every window, as the tabs' order is (`tabs-store.ts`).
window.addEventListener('storage', (e) => {
  if (e.key?.endsWith(KEY)) void useLookedAt.persist.rehydrate()
})

/** Keeps the group the open session is looked at in: one the owner made (All sessions and a project's own chip are none),
 *  that holds the session. `groups`: null while not known. */
export function useKeepLookedAt(open: SessionEntry | undefined, chip: string | undefined, groups: ChipGroup[] | null, places: Belongings) {
  const group = open && groups?.find((g) => g.id === chip)
  const key = group && inChip(open, group, places) ? tabKeyOf(open) : undefined
  useEffect(() => {
    if (key && chip) useLookedAt.getState().look(key, chip)
  }, [key, chip])
}
