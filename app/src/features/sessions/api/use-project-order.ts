import { useEffect } from 'react'
import { useIsMutating, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, createDaemonClient, unwrap } from '@/lib/api/client'
import { usePairedDaemons } from '@/lib/daemons/store'
import { daemonKey } from '@/lib/query'
import { useKeptChipGroups } from './kept-chip-groups'

const NONE: string[] = []
const MOVE = ['move-project']

/** The daemon that keeps the order: the first one this device talks to (the hub; while it is down, a node of
 *  it, which asks the hub and fails until it is back), as for the chip groups. */
function useKeeper() {
  return usePairedDaemons()[0] ?? null
}

const keyOf = (id: string) => daemonKey(id, 'project-order')

/** The owner's order of projects in the list grouped by project, the same on every device; none from a
 *  daemon too old to keep it (the list then goes by name). */
export const useProjectOrder = (): string[] => useProjectOrderState().shown

/** The order, and whether it is known: the keeper has answered, or cannot. `answered`: it has, in this page. Only then may
 *  the order be changed: it is saved whole, and one made from none would replace the owner's. A daemon too old to keep one
 *  has answered: it has none. `shown`: the order to draw projects in; until the keeper answers, and while it cannot, the one
 *  it last gave (`useKeptChipGroups`), as old as it may be. Nothing is saved or settled by it: `order` is the keeper's alone. */
export function useProjectOrderState(): { order: string[]; shown: string[]; known: boolean; answered: boolean } {
  const keeper = useKeeper()
  const kept = useKeptChipGroups((s) => (keeper ? s.orders[keeper.id] : undefined))
  const keep = useKeptChipGroups((s) => s.keepOrder)
  const query = useQuery({
    queryKey: keyOf(keeper?.id ?? '-'),
    enabled: keeper !== null,
    retry: false,
    refetchInterval: 60_000, // another device's change shows within a minute (and when the app comes back)
    queryFn: async (): Promise<string[]> => {
      const result = await createDaemonClient(keeper!).GET('/v1/project-order')
      try {
        return unwrap(result).projects
      } catch (error) {
        if (error instanceof ApiError && error.noSuchAddress) return NONE
        throw error
      }
    },
  })
  const moving = useIsMutating({ mutationKey: MOVE }) > 0 // shown at once, but the hub may refuse it: kept once it has not
  useEffect(() => {
    if (keeper && query.data && !moving) keep(keeper.id, query.data)
  }, [keeper, query.data, moving, keep])
  return {
    order: query.data ?? NONE,
    shown: query.data ?? kept ?? NONE,
    known: keeper === null || !query.isPending,
    answered: query.data !== undefined,
  }
}

/** Puts the whole order, shown at once (and put back if the hub refuses it). */
export function useSaveProjectOrder() {
  const keeper = useKeeper()
  const client = useQueryClient()
  const key = keyOf(keeper?.id ?? '-')
  return useMutation({
    mutationKey: MOVE,
    mutationFn: async (projects: string[]) => {
      if (!keeper) throw new Error('No daemon to keep the order')
      return unwrap(await createDaemonClient(keeper).PUT('/v1/project-order', { body: { projects } })).projects
    },
    onMutate: async (projects) => {
      await client.cancelQueries({ queryKey: key })
      const before = client.getQueryData<string[]>(key)
      client.setQueryData(key, projects)
      return { before }
    },
    onError: (_, __, context) => client.setQueryData(key, context?.before),
    onSuccess: (projects) => client.setQueryData(key, projects),
  })
}
