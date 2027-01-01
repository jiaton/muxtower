import { useInfiniteQuery, useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo } from 'react'
import { ApiError, check, createDaemonClient, unwrap, type DaemonClient } from '@/lib/api/client'
import type { Timers, Trigger, TriggerCheck, TriggerPatch, TriggerSpec } from '@/lib/api/types'
import { useOwnDaemons } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'
import { bySession, entriesOf, type TriggerEntry } from '../model/order'
import { hasPlaces } from '../model/places'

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

const ROLE_MS = 5 * 60_000
const ROLE_RETRY_MS = 30_000
/** What a daemon is to triggers. */
interface Role {
  /** It is joined to a hub, which keeps the triggers: the node's lists are the hub's, but what would change one goes
   *  to the node's own store. It is no source of them. */
  node: boolean
  /** it has timers, and the owner's zone; null from one before them (or a node of such a hub) */
  timers: Timers | null
}
/** Asked again now and then: a hub is updated, and a daemon joins one, while the app stays open; sooner while it has
 *  not answered. */
const roleQuery = (daemonId: string, client: DaemonClient | null) => ({
  queryKey: daemonKey(daemonId, 'trigger-role'),
  enabled: client !== null,
  retry: false as const,
  staleTime: ROLE_MS,
  refetchInterval: (query: { state: { data: Role | undefined } }) => (query.state.data ? ROLE_MS : ROLE_RETRY_MS),
  queryFn: async (): Promise<Role> => {
    const [hub, timers] = await Promise.all([client!.GET('/v1/hub'), client!.GET('/v1/triggers/timers')])
    const has = timers.response.status === 404 ? null : unwrap(timers)
    return { node: hub.response.status !== 404 && !!unwrap(hub).url, timers: has?.available ? has : null }
  },
})

/** Whether the hub has timers, and the owner's zone; null without, undefined until it has said. */
export function useTimers(daemonId: string) {
  const { data: role, isPending } = useQuery(roleQuery(daemonId, useDaemonClient(daemonId)))
  return { data: role?.timers, isPending }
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
  /** its timers can do more than go into a session (`hasPlaces`), and its concierge can be restarted */
  places: boolean
  isPending: boolean
  error: Error | null
}

export interface AllTriggers {
  shown: boolean
  /** every daemon said what it is, or could not be asked (its `error`) */
  known: boolean
  /** without the nodes of a hub paired on their own: they are no source of triggers (`Role`) */
  hubs: HubState[]
  entries: TriggerEntry[]
  index: ReadonlyMap<string, TriggerEntry[]>
}

/** Reads every hub's triggers, each once (`entriesOf`); without a hub that has timers, none is asked for. The same objects
 *  until an answer differs. Called once, at the root: everything else looks them up (`useAllTriggers`). */
export function useReadTriggers(): AllTriggers {
  const daemons = useHubs()
  const clients = useMemo(() => daemons.map((d) => createDaemonClient(d)), [daemons])
  const roles = useQueries({
    queries: daemons.map((d, i) => roleQuery(d.id, clients[i]!)),
    combine: useCallback(
      (results: { data?: Role; error: Error | null }[]) => results.map(({ data, error }) => ({ role: data, error: data ? null : error })),
      [],
    ),
  })
  const shown = roles.some(({ role }) => role && !role.node && role.timers)
  const lists = useQueries({
    queries: daemons.map((d, i) => ({ ...triggersQuery(d.id, clients[i]!), enabled: shown && roles[i]?.role?.node === false })),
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
    const hubs = daemons.flatMap((daemon, i) => {
      const { role, error } = roles[i] ?? { role: undefined, error: null }
      if (role?.node) return []
      const list = role && lists[i]
      return [
        {
          daemon,
          timers: !!role?.timers,
          places: hasPlaces(role?.timers),
          isPending: !error && !!(list?.isPending ?? true),
          error: error ?? list?.error ?? null,
          triggers: list?.data ?? [],
        },
      ]
    })
    const entries = shown ? entriesOf(hubs) : []
    return { shown, known: roles.every(({ role, error }) => role || error), hubs, entries, index: bySession(entries) }
  }, [daemons, roles, lists, shown])
}

/** How many runs the history asks for at once. */
export const RUNS_PAGE = 50

/** A timer's runs, newest first, skipped ones too; polled while its first page is all that is shown, older ones asked for. */
export function useRuns(daemonId: string, triggerId: string) {
  const client = useDaemonClient(daemonId)
  return useInfiniteQuery({
    queryKey: daemonKey(daemonId, 'triggers', triggerId, 'runs'),
    enabled: client !== null,
    // Only while one page is shown: each reading again takes every page loaded.
    refetchInterval: (query: { state: { data?: { pages: unknown[] } } }) => ((query.state.data?.pages.length ?? 0) > 1 ? false : 15_000),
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

/** The owner wrote in the session a short while ago that Run now would start fresh, and the hub has done nothing yet. */
export interface WroteThere {
  sessionId: string
  /** when, as the hub wrote it: sent back as that very text to confirm */
  wroteAt: string
  /** its machine does not keep when the owner wrote: this is when the session was last active */
  onlyActive: boolean
}

/** What the hub said of it, where that is why Run now was refused. */
export function wroteThere(error: unknown): WroteThere | null {
  const told = error instanceof ApiError ? error.conflict : undefined
  if (told?.code !== 'owner_wrote' || !told.session_id || !told.owner_wrote_at) return null
  return { sessionId: told.session_id, wroteAt: told.owner_wrote_at, onlyActive: !!told.only_activity }
}

/** The owner's Run now: its plan does not move. `seen`: what the hub said of the owner's writing there (`wroteThere`), and
 *  the owner goes on; written again since, it is refused once more with the newer time. */
export function useRunNow(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const refresh = useRefresh(daemonId)
  return useMutation({
    mutationFn: async ({ id, seen }: { id: string; seen?: string }) =>
      unwrap(
        await client!.POST('/v1/triggers/{trigger_id}/run', {
          params: { path: { trigger_id: id } },
          ...(seen === undefined ? {} : { body: { owner_wrote_at: seen } }),
        }),
      ),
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

/** Back to its full pace; the hub answers with the trigger. */
export function useFullPace(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  const refresh = useRefresh(daemonId)
  return useMutation({
    mutationFn: async (id: string) =>
      unwrap(await client!.POST('/v1/triggers/{trigger_id}/full-pace', { params: { path: { trigger_id: id } } })),
    onSuccess: (trigger) =>
      queryClient.setQueryData<Trigger[]>(triggersKey(daemonId), (list) => list?.map((t) => (t.id === trigger.id ? trigger : t))),
    onSettled: refresh,
  })
}

/** Every session it goes by now; asked for only once the few the trigger came with are not enough (`open`). */
export function useWatched(daemonId: string, triggerId: string, open: boolean) {
  const client = useDaemonClient(daemonId)
  return useQuery({
    queryKey: [...triggersKey(daemonId), triggerId, 'watched'],
    enabled: client !== null && open,
    retry: false,
    queryFn: async () => unwrap(await client!.GET('/v1/triggers/{trigger_id}/watched', { params: { path: { trigger_id: triggerId } } })),
  })
}

/** Whom a trigger in its form would go round with. Null: not asked yet, something is missing, or the hub cannot say. */
export function useCheck(daemonId: string, asked: TriggerCheck | null) {
  const client = useDaemonClient(daemonId)
  const { data } = useQuery({
    queryKey: daemonKey(daemonId, 'trigger-check', JSON.stringify(asked)),
    enabled: client !== null && asked !== null,
    retry: false,
    queryFn: async () => unwrap(await client!.POST('/v1/triggers/check', { body: asked! })),
  })
  return asked ? (data ?? null) : null
}

/** The hub did not take the approval (409), in its words: it changed since the owner saw it, or its time passed while it
 *  waited. It waits on, and the list is read again to show it as it is. */
export const stillWaits = (error: unknown) => error instanceof ApiError && error.status === 409

/** The owner's word on an agent's trigger: approved as they saw it (its `content`; refused: `stillWaits`)
 *  or rejected; shown at once. */
export function useDecideTrigger(daemonId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  const refresh = useRefresh(daemonId)
  return useMutation({
    mutationFn: async ({ trigger, decision }: { trigger: Trigger; decision: 'approve' | 'reject' }) => {
      const path = { params: { path: { trigger_id: trigger.id } } }
      if (decision === 'reject') return unwrap(await client!.POST('/v1/triggers/{trigger_id}/reject', path))
      const body = { content: trigger.content ?? '', events_shown: !!trigger.plan?.events } // its card shows them, and whom they mean now
      return unwrap(await client!.POST('/v1/triggers/{trigger_id}/approve', { ...path, body }))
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
