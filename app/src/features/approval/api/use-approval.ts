import type { Session } from '@/lib/api/types'
import { hashKey, type QueryClient, useMutation, useMutationState, useQueryClient } from '@tanstack/react-query'
import { unwrap } from '@/lib/api/client'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'
import { samePrompt, type Asked } from '../model/prompt-id'

/** Every answer to a session's prompt (a choice, a form's answers, a no) is a mutation under this key, wherever it was
 *  pressed: what is under way, and how the last one ended, are read from there (`useAnswerState`), so a view switched, a
 *  prompt drawn anew or its options gone for a moment never lose it. Its context is the prompt it answers. */
const answerKey = (daemonId: string, sessionId: string) => [...daemonKey(daemonId, 'answer'), sessionId]
/** Only the session feed can say when a prompt ends. A row or card can lag behind it, or disappear
 *  altogether. Follow the attempt from dispatch until its prompt ends or the mutation leaves the cache.
 *  An id may arrive after the options. Remember it even through later updates without one. */
type CurrentPrompt = () => Asked | null

function followPrompt(client: QueryClient, daemonId: string, sessionId: string, prompt: Asked): CurrentPrompt {
  const sessions = client.getQueryCache()
  const key = hashKey(daemonKey(daemonId, 'sessions'))
  let current: Asked | null = prompt
  const read = () => current
  const stop = () => {
    current = null
    stopSessions()
    stopMutation()
  }
  const update = (data: Session[] | undefined) => {
    const session = data?.find((s) => s.id === sessionId)
    const next = session?.needs_attention && session.pending
    if (!next || !samePrompt(current, next)) stop()
    else if (next.request_id) current = next
  }
  const stopSessions = sessions.subscribe((event) => {
    if (event.query.queryHash !== key) return
    if (event.type === 'removed') stop()
    else if (event.type === 'updated' && event.action.type === 'success') update(event.query.state.data as Session[])
  })
  const stopMutation = client.getMutationCache().subscribe((event) => {
    if (event.type === 'removed' && event.mutation.state.context === read) stop()
  })
  const initial = client.getQueryData<Session[]>(daemonKey(daemonId, 'sessions'))
  if (initial) update(initial)
  return read
}

const answering = (client: QueryClient, daemonId: string, sessionId: string, prompt?: Asked | null) => ({
  mutationKey: answerKey(daemonId, sessionId),
  onMutate: () => (prompt ? followPrompt(client, daemonId, sessionId, prompt) : null),
})

/** Pending locks the session even if the prompt changes. Only the current prompt inherits the result.
 *  Key and tap handlers also read the cache synchronously, before React has drawn a change. */
export function useAnswerState(daemonId: string, sessionId: string, prompt: Asked | null) {
  const queryClient = useQueryClient()
  const mutationKey = answerKey(daemonId, sessionId)
  const all = useMutationState({
    filters: { mutationKey },
    select: (m) => ({ status: m.state.status, error: m.state.error, context: m.state.context }),
  })
  const matches = (context: unknown) => samePrompt((context as CurrentPrompt | null | undefined)?.(), prompt)
  const last = all.at(-1)
  const active = matches(last?.context)
  return {
    under: all.some((m) => m.status === 'pending'),
    isUnder: (digit = false) => {
      if (queryClient.isMutating({ mutationKey })) return true
      if (!digit) return false
      const latest = queryClient.getMutationCache().findAll({ mutationKey }).at(-1)?.state
      return latest?.status === 'success' && matches(latest.context)
    },
    went: active && last?.status === 'success',
    error: active && last?.status === 'error' ? last.error : null,
  }
}

/** `prompt`: the one the owner sees; with a `request_id`, answered only while it still waits (else 409). */
export function useApprove(daemonId: string, sessionId: string, prompt?: Asked | null) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    ...answering(queryClient, daemonId, sessionId, prompt),
    mutationFn: async (option?: string) =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/approve', {
          params: { path: { session_id: sessionId } },
          body: { option: option ?? null, expected: prompt?.request_id ?? null },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}

/** An answer to a multiple-choice prompt: the labels picked for each question, in order, and the owner's own words
 *  for those answered so (`typed`, null for the others; none at all: not sent, as an older daemon knows it not). */
export interface Answer {
  answers: string[][]
  typed?: (string | null)[]
}

/** Answers every question of a multiple-choice prompt at once. */
export function useAnswer(daemonId: string, sessionId: string, prompt?: Asked | null) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    ...answering(queryClient, daemonId, sessionId, prompt),
    mutationFn: async ({ answers, typed }: Answer) =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/approve', {
          params: { path: { session_id: sessionId } },
          body: { option: null, answers, ...(typed ? { typed } : {}), expected: prompt?.request_id ?? null },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}

export function useDeny(daemonId: string, sessionId: string, prompt?: Asked | null) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    ...answering(queryClient, daemonId, sessionId, prompt),
    mutationFn: async () =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/deny', {
          params: { path: { session_id: sessionId } },
          body: { expected: prompt?.request_id ?? null },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}

/** Try again on a session whose last turn failed: the first thing held for it goes. `held` false: nothing is. */
export function useRetry(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await client!.POST('/v1/sessions/{session_id}/retry', { params: { path: { session_id: sessionId } } })),
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}
