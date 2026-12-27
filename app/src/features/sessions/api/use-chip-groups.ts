import { useEffect } from 'react'
import { useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, createDaemonClient, unwrap } from '@/lib/api/client'
import { usePairedDaemons } from '@/lib/daemons/store'
import { daemonKey } from '@/lib/query'
import type { ChipGroup } from '../model/chip-groups'
import { useKeptChipGroups } from './kept-chip-groups'

const NONE: ChipGroup[] = []
const CHANGE = ['change-chip-groups']

/** The daemon that keeps the groups: the first one this device talks to (the hub; while it is down, a
 *  node of it, which asks the hub and fails until it is back). */
function useKeeper() {
  return usePairedDaemons()[0] ?? null
}

/**
 * The owner's groups of projects, the same on every device (none from a daemon too old to keep them), and whether they are known: the keeper's answer, or, until it comes (the hub restarting, the
 * app opening again), the ones it last gave (`useKeptChipGroups`). Not known only before this browser ever
 * had an answer: the row shows a placeholder then, not the projects it shows when there are no groups.
 * `answered`: the keeper has, in this page. Only then may they be changed: they are saved whole, and ones made from none, or
 * from what this browser kept, would replace the owner's. A daemon too old to keep them has answered: it has none.
 */
export function useChipGroupsState(): { groups: ChipGroup[]; known: boolean; answered: boolean } {
  const keeper = useKeeper()
  const kept = useKeptChipGroups((s) => (keeper ? s.byDaemon[keeper.id] : undefined))
  const keep = useKeptChipGroups((s) => s.keep)
  const query = useQuery({
    queryKey: daemonKey(keeper?.id ?? '-', 'chip-groups'),
    enabled: keeper !== null,
    // A restarting hub (5xx, no answer) is asked again a few times (the default, `lib/query.ts`); a daemon
    // too old to keep groups (404) is not.
    refetchInterval: 60_000, // another device's change shows within a minute (and when the app comes back)
    queryFn: async (): Promise<ChipGroup[]> => {
      const result = await createDaemonClient(keeper!).GET('/v1/chip-groups')
      try {
        return unwrap(result).groups.map((g) => ({ ...g, sessions: g.sessions ?? [] }))
      } catch (error) {
        if (error instanceof ApiError && error.noSuchAddress) return NONE
        throw error
      }
    },
  })
  const changing = useIsMutating({ mutationKey: CHANGE }) > 0 // shown at once, but the hub may refuse it: kept once it has not
  useEffect(() => {
    if (keeper && query.data && !changing) keep(keeper.id, query.data)
  }, [keeper, query.data, changing, keep])
  if (query.data) return { groups: query.data, known: true, answered: true }
  if (kept) return { groups: kept, known: true, answered: false }
  // Not answered after its retries (a hub still down): none, as known.
  return { groups: NONE, known: keeper === null || query.isError, answered: false }
}

/** Puts the whole ordered list, shown at once. */
export function useSaveChipGroups() {
  const keeper = useKeeper()
  const client = useQueryClient()
  const key = daemonKey(keeper?.id ?? '-', 'chip-groups')
  return useMutation({
    mutationKey: CHANGE,
    mutationFn: async (groups: ChipGroup[]) => {
      if (!keeper) throw new Error('No daemon to keep the groups')
      return unwrap(await createDaemonClient(keeper).PUT('/v1/chip-groups', { body: { groups } })).groups.map((g) => ({
        ...g,
        sessions: g.sessions ?? [],
      }))
    },
    onMutate: async (groups) => {
      await client.cancelQueries({ queryKey: key })
      const before = client.getQueryData<ChipGroup[]>(key)
      client.setQueryData(key, groups)
      return { before }
    },
    onError: (_, __, context) => client.setQueryData(key, context?.before),
    onSuccess: (groups) => client.setQueryData(key, groups),
  })
}

export const newChipId = () => Math.random().toString(36).slice(2, 10)
