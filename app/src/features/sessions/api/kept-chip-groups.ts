import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { safeJSONStorage } from '@/lib/safe-storage'
import type { ChipGroup } from '../model/chip-groups'

/**
 * The owner's chip groups as their keeper (the hub) last gave them, per daemon, kept in this browser: the
 * row shows them while the hub restarts or the app opens again, instead of none, until it answers. And its owner's order
 * of projects, kept the same way: the list is drawn in it from the first. Written whole by each page: of two of one browser,
 * one may put back what it knew before the other's change, until it hears of it from the hub itself.
 */
interface KeptChipGroups {
  byDaemon: Record<string, ChipGroup[]>
  orders: Record<string, string[]>
  keep: (daemonId: string, groups: ChipGroup[]) => void
  keepOrder: (daemonId: string, order: string[]) => void
}

// Above the store: it reads what is kept as soon as it is made, and a check that is not there yet would throw, unheard.
const isGroup = (g: unknown): g is ChipGroup => {
  const v = g as Partial<ChipGroup> | null
  return typeof v === 'object' && v !== null && typeof v.id === 'string' && typeof v.name === 'string' && Array.isArray(v.projects)
}

/** What an older or broken version kept: only each daemon's list of well-formed groups. */
function readable(byDaemon: unknown): Record<string, ChipGroup[]> {
  if (!byDaemon || typeof byDaemon !== 'object' || Array.isArray(byDaemon)) return {}
  const kept: Record<string, ChipGroup[]> = {}
  for (const [id, groups] of Object.entries(byDaemon))
    if (Array.isArray(groups) && groups.every(isGroup))
      kept[id] = groups.map((g) => ({ ...g, sessions: Array.isArray(g.sessions) ? g.sessions : [] }))
  return kept
}

// What the hub takes for an order.
const MAX_ORDERED = 500
const MAX_NAME = 200
const isOrder = (order: unknown): order is string[] =>
  Array.isArray(order) &&
  order.length <= MAX_ORDERED &&
  order.every((name) => typeof name === 'string' && name.trim() !== '' && name.length <= MAX_NAME)

/** The same for the orders: only each daemon's list the hub could have given, each name once. */
function readableOrders(orders: unknown): Record<string, string[]> {
  if (!orders || typeof orders !== 'object' || Array.isArray(orders)) return {}
  const kept: Record<string, string[]> = {}
  for (const [id, order] of Object.entries(orders)) if (isOrder(order)) kept[id] = [...new Set(order)]
  return kept
}

export const useKeptChipGroups = create<KeptChipGroups>()(
  persist(
    (set) => ({
      byDaemon: {},
      orders: {},
      keep: (daemonId, groups) => set((s) => (s.byDaemon[daemonId] === groups ? s : { byDaemon: { ...s.byDaemon, [daemonId]: groups } })),
      keepOrder: (daemonId, order) => set((s) => (s.orders[daemonId] === order ? s : { orders: { ...s.orders, [daemonId]: order } })),
    }),
    {
      name: 'muxtower.chip-groups',
      version: 1,
      storage: safeJSONStorage(),
      partialize: (s) => ({ byDaemon: s.byDaemon, orders: s.orders }),
      merge: (persisted, current) => {
        const was = persisted as { byDaemon?: unknown; orders?: unknown } | null
        return { ...current, byDaemon: readable(was?.byDaemon), orders: readableOrders(was?.orders) }
      },
    },
  ),
)
