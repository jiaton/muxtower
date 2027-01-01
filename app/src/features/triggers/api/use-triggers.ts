import { useInfiniteQuery, useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo } from 'react'
import { ApiError, check, createDaemonClient, unwrap, type DaemonClient } from '@/lib/api/client'
import type { Timers, Trigger, TriggerPatch, TriggerSpec } from '@/lib/api/types'
import { useOwnDaemons } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'
import { bySession, entriesOf, type TriggerEntry } from '../model/order'

/** How many firings the log shows. */
export const LOG_SIZE = 50

export const triggersKey = (daemonId: string) => daemonKey(daemonId, 'triggers')

/** Polled: a firing changes a row's last outcome, and no stream frame says so. */
const triggersQuery = (daemonId: string, client: DaemonClient | null) => ({
  queryKey: triggersKey(daemonId),
  enabled: client !== null,
  retry: false as const,
  refetchInterval: 30_000,
  queryFn: async () => unwrap(await client!.GET('/v1/triggers')),
})

/** The hub's triggers. */
export function useTriggers(daemonId: string) {
  return useQuery(triggersQuery(daemonId, useDaemonClient(daemonId)))
}

const TIMERS_MS = 5 * 60_000
/** Whether the hub has timers, and the owner's zone; null from one before them (it has no such address, or is a node
 *  of a hub before them). Asked again now and then: a hub is updated while the app stays open. */
const timersQuery = (daemonId: string, client: DaemonClient | null) => ({
  queryKey: daemonKey(daemonId, 'trigger-timers'),
  enabled: client !== null,
  staleTime: TIMERS_MS,
  refetchInterval: TIMERS_MS,
  queryFn: async (): Promise<Timers | null> => {
    const result = await client!.GET('/v1/triggers/timers')
    if (result.response.status === 404) return null
    const timers = unwrap(result)
    return timers.available ? timers : null
  },
})

export function useTimers(daemonId: string) {
  return useQuery(timersQuery(daemonId, useDaemonClient(daemonId)))
}

/** The hubs this device paired with itself and can ask. */
function useHubs(): Daemon[] {
  const own = useOwnDaemons()
  return useMemo(() => own.filter((d) => d.token !== null && !d.rejected), [own])
}

/** A hub's own state in the list of all: what it said last stays when it cannot be reached. */
export interface HubState {
  daemon: Daemon
  timers: boolean
  isPending: boolean
  error: Error | null
}

export interface AllTriggers {
  shown: boolean
  /** every hub said whether it has timers */
  known: boolean
  hubs: HubState[]
  entries: TriggerEntry[]
  index: ReadonlyMap<string, TriggerEntry[]>
}

/** Every hub's triggers, each once (`entriesOf`). `shown`: some hub has timers, so the app has its Triggers page
 *  (without one, a hub's triggers stay in its settings, and nothing is asked for here). The same objects until an
 *  answer differs. */
export function useAllTriggers(): AllTriggers {
  const daemons = useHubs()
  const clients = useMemo(() => daemons.map((d) => createDaemonClient(d)), [daemons])
  const has = useQueries({
    queries: daemons.map((d, i) => timersQuery(d.id, clients[i]!)),
    combine: useCallback((results: { data?: Timers | null }[]) => results.map((r) => (r.data === undefined ? null : !!r.data)), []),
  })
  const shown = has.some(Boolean)
  const lists = useQueries({
    queries: daemons.map((d, i) => ({ ...triggersQuery(d.id, clients[i]!), enabled: shown })),
    combine: useCallback(
      (results: { data?: Trigger[]; error: Error | null; isPending: boolean }[]) =>
        // A hub from before triggers has none: no error to show.
        results.map(({ data, error, isPending }) => ({
          data,
          error: error instanceof ApiError && error.status === 404 ? null : error,
          isPending,
        })),
      [],
    ),
  })
  return useMemo(() => {
    const hubs = daemons.map((daemon, i) => ({
      daemon, timers: !!has[i], isPending: !!lists[i]?.isPending, error: lists[i]?.error ?? null, triggers: lists[i]?.data ?? [],
    })) // prettier-ignore
    const entries = shown ? entriesOf(hubs) : []
    return { shown, known: !has.includes(null), hubs, entries, index: bySession(entries) }
  }, [daemons, has, lists, shown])
}

/** How many runs the history asks for at once. */
export const RUNS_PAGE = 50

/** A timer's runs, newest first, skipped ones too; polled while shown, older ones asked for. */
export function useRuns(daemonId: string, triggerId: string) {
  const client = useDaemonClient(daemonId)
  return useInfiniteQuery({
    queryKey: daemonKey(daemonId, 'triggers', triggerId, 'runs'),
    enabled: client !== null,
    refetchInterval: 15_000,
    initialPageParam: undefined as number | undefined,
    queryFn: async ({ pageParam }) =>
      unwrap(
        await client!.GET('/v1/triggers/{trigger_id}/runs', {
          params: { path: { trigger_id: triggerId }, query: { limit: RUNS_PAGE, before: pageParam } },
        }),
      ),
    getNextPageParam: (page) => (page.length === RUNS_PAGE ? page.at(-1)!.id : undefined),
  })
}

/** The owner's Run now: its plan does not move. */
export function useRunNow(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const refresh = useRefresh(daemonId)
  return useMutation({
    mutationFn: async (id: string) => unwrap(await client!.POST('/v1/triggers/{trigger_id}/run', { params: { path: { trigger_id: id } } })),
    onSettled: refresh,
  })
}

/** The mode a start action's session runs in, per runtime (the hub's `triggers.start_mode`, held to its
 *  launch default unless agents may start sessions above it). Empty from a hub older than the setting. */
export function useStartModes(daemonId: string) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    // Under the settings' key: a change there shows here at once.
    queryKey: daemonKey(daemonId, 'settings', 'trigger-start-modes'),
    enabled: client !== null,
    retry: false,
    queryFn: async () => {
      const result = await client!.GET('/v1/triggers/start-modes')
      if (result.response.status === 404) return [] // a hub from before it: its path reads as a trigger id
      return unwrap(result)
    },
  })
}

/** A trigger's last firings, newest first (at most `LOG_SIZE`), polled while shown. */
export function useFirings(daemonId: string, triggerId: string) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    queryKey: daemonKey(daemonId, 'triggers', triggerId, 'firings'),
    enabled: client !== null,
    refetchInterval: 15_000,
    queryFn: async () => {
      const firings = unwrap(await client!.GET('/v1/triggers/{trigger_id}/firings', { params: { path: { trigger_id: triggerId } } }))
      return [...firings].sort((a, b) => b.at.localeCompare(a.at) || b.id - a.id).slice(0, LOG_SIZE)
    },
  })
}

function useRefresh(daemonId: string) {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: triggersKey(daemonId) })
}

/** Makes one; its secret comes back this once. */
export function useCreateTrigger(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const refresh = useRefresh(daemonId)
  return useMutation({
    mutationFn: async (spec: TriggerSpec) => unwrap(await client!.POST('/v1/triggers', { body: spec })),
    onSuccess: refresh,
  })
}

/** Changes one (pausing is `{enabled}`), shown changed at once. */
export function useUpdateTrigger(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  const refresh = useRefresh(daemonId)
  return useMutation({
    mutationFn: async ({ id, patch }: { id: string; patch: TriggerPatch }) =>
      unwrap(await client!.PATCH('/v1/triggers/{trigger_id}', { params: { path: { trigger_id: id } }, body: patch })),
    onSuccess: (trigger) =>
      queryClient.setQueryData<Trigger[]>(triggersKey(daemonId), (list) => list?.map((t) => (t.id === trigger.id ? trigger : t))),
    onSettled: refresh,
  })
}

/** Approving one that changed since the owner saw it (the hub's 409): the list is read again to show it as it is. */
export class TriggerChangedError extends Error {}

/** The owner's word on an agent's trigger: approved as they saw it (its `content`; changed since, a
 *  `TriggerChangedError` and the list read again) or rejected; shown at once. */
export function useDecideTrigger(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  const refresh = useRefresh(daemonId)
  return useMutation({
    mutationFn: async ({ trigger, decision }: { trigger: Trigger; decision: 'approve' | 'reject' }) => {
      const path = { params: { path: { trigger_id: trigger.id } } }
      if (decision === 'reject') return unwrap(await client!.POST('/v1/triggers/{trigger_id}/reject', path))
      const result = await client!.POST('/v1/triggers/{trigger_id}/approve', { ...path, body: { content: trigger.content ?? '' } })
      if (result.response.status === 409)
        throw new TriggerChangedError(`${trigger.name} changed since you saw it. Check it again before you approve it.`)
      return unwrap(result)
    },
    onSuccess: (trigger) =>
      queryClient.setQueryData<Trigger[]>(triggersKey(daemonId), (list) => list?.map((t) => (t.id === trigger.id ? trigger : t))),
    onSettled: refresh,
  })
}

export function useDeleteTrigger(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const refresh = useRefresh(daemonId)
  return useMutation({
    mutationFn: async (id: string) => check(await client!.DELETE('/v1/triggers/{trigger_id}', { params: { path: { trigger_id: id } } })),
    onSuccess: refresh,
  })
}

/** A new secret, shown this once; the old one stops working. */
export function useRotateSecret(daemonId: string) {
  const client = useDaemonClient(daemonId)
  return useMutation({
    mutationFn: async (id: string) =>
      unwrap(await client!.POST('/v1/triggers/{trigger_id}/secret', { params: { path: { trigger_id: id } } })).secret,
  })
}

/** Fires it with a sample payload, through all its rules and its action; the firing comes back, logged. */
export function useTestFire(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ id, payload, key }: { id: string; payload: unknown; key?: string | null }) =>
      unwrap(await client!.POST('/v1/triggers/{trigger_id}/test', { params: { path: { trigger_id: id } }, body: { payload, key } })),
    onSettled: () => queryClient.invalidateQueries({ queryKey: triggersKey(daemonId) }),
  })
}
