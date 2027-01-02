import type { Session } from '@/lib/api/types'
import { hashKey, type QueryClient, useMutation, type UseMutationResult, useMutationState, useQueryClient } from '@tanstack/react-query'
import { check, isRequestChanged, unwrap } from '@/lib/api/client'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'
import { samePrompt, type Asked } from '../model/prompt-id'
import { refusalKey, useRefusals, type AnswerKind } from '../model/refusal'

/** Every answer to a session's prompt (a choice, a form's answers, a no) is a mutation under this key, wherever it was
 *  pressed: what is under way, and how the last one ended, are read from there (`useAnswerState`), so a view switched, a
 *  prompt drawn anew or its options gone for a moment never lose it. Its context is the prompt it answers. */
const answerKey = (daemonId: string, sessionId: string) => [...daemonKey(daemonId, 'answer'), sessionId]

/** One record per answered prompt in the session feed. Acceptance outlives the mutation (collected
 *  after a view switch) and a later refusal of another tap. A row or card can lag behind the feed,
 *  so only a change in the feed itself can retire the record. */
type Attempt = { prompt: Asked; accepted: boolean; error: Error | null }
const attempts = new WeakMap<QueryClient, Map<string, Attempt>>()

function followPrompt(client: QueryClient, daemonId: string, sessionId: string, prompt: Asked) {
  const key = hashKey(answerKey(daemonId, sessionId))
  const active = attempts.get(client) ?? new Map<string, Attempt>()
  const previous = active.get(key)
  if (previous) return samePrompt(previous.prompt, prompt) ? previous : null

  const sessions = client.getQueryCache().find<Session[]>({ queryKey: daemonKey(daemonId, 'sessions') })
  const pending = () => {
    const session = sessions?.state.data?.find((s) => s.id === sessionId)
    return session?.needs_attention ? session.pending : null
  }
  const first = pending()
  if (!sessions || !first || !samePrompt(prompt, first)) return null
  const attempt: Attempt = { prompt: first.request_id ? first : prompt, accepted: false, error: null }
  attempts.set(client, active)
  active.set(key, attempt)
  const stop = client.getQueryCache().subscribe((event) => {
    if (event.query !== sessions) return
    if (event.type !== 'removed' && !(event.type === 'updated' && event.action.type === 'success')) return
    const next = event.type === 'removed' ? null : pending()
    if (!next || !samePrompt(attempt.prompt, next)) {
      active.delete(key)
      stop()
    } else if (next.request_id) {
      // An id may arrive after the options. Remember it even through later updates without one.
      attempt.prompt = next
    }
  })
  return attempt
}

function begin(client: QueryClient, daemonId: string, sessionId: string, prompt?: Asked | null): Attempt | null {
  useRefusals.getState().clear(refusalKey(daemonId, sessionId))
  const attempt = prompt ? followPrompt(client, daemonId, sessionId, prompt) : null
  if (attempt) attempt.error = null
  return attempt
}

const accepted = (_data: unknown, _variables: unknown, attempt: Attempt | null) => {
  if (attempt) attempt.accepted = true
}

/** An answer, and the request it was tapped on. It goes with the answer: drawn anew with another request in that moment, a
 *  mutation under way goes on with the functions of the newest render (TanStack Query), and would name that one. */
interface Tapped<T> {
  answer: T
  asked: Asked | null
}

const answering = (client: QueryClient, daemonId: string, sessionId: string, kind: AnswerKind) => ({
  mutationKey: answerKey(daemonId, sessionId),
  onMutate: ({ asked }: Tapped<unknown>) => begin(client, daemonId, sessionId, asked),
  onError: (error: Error, { asked }: Tapped<unknown>, attempt: Attempt | null | undefined) => {
    // Said of the session, beside the request that took its place: words kept with the old one would go with it.
    if (asked && isRequestChanged(error)) useRefusals.getState().tell(refusalKey(daemonId, sessionId), { asked, answer: kind })
    else if (attempt) attempt.error = error
  },
  onSuccess: accepted,
})

/** The mutation, tapped on `prompt`: its caller gives the answer alone. */
function tappedOn<T, R>(mutation: UseMutationResult<R, Error, Tapped<T>, Attempt | null>, prompt?: Asked | null) {
  const asked = prompt ?? null
  return {
    error: mutation.error,
    isPending: mutation.isPending,
    mutate: (answer: T) => mutation.mutate({ answer, asked }),
    mutateAsync: (answer: T) => mutation.mutateAsync({ answer, asked }),
  }
}

/** Pending locks the session even if the prompt changes. Only the current prompt inherits the result.
 *  Key and tap handlers also read the cache synchronously, before React has drawn a change. */
export function useAnswerState(daemonId: string, sessionId: string, prompt: Asked | null) {
  const queryClient = useQueryClient()
  const mutationKey = answerKey(daemonId, sessionId)
  const all = useMutationState({
    filters: { mutationKey },
    select: (m) => m.state.status,
  })
  const current = () => {
    const attempt = attempts.get(queryClient)?.get(hashKey(mutationKey))
    return attempt && samePrompt(attempt.prompt, prompt) ? attempt : null
  }
  const active = current()
  return {
    under: all.includes('pending'),
    isUnder: (digit = false) => queryClient.isMutating({ mutationKey }) > 0 || (digit && !!current()?.accepted),
    went: !!active?.accepted,
    error: active?.error ?? null,
  }
}

/** `prompt`: the one the owner sees; with a `request_id`, answered only while it still waits (else 409). */
export function useApprove(daemonId: string, sessionId: string, prompt?: Asked | null) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  const mutation = useMutation({
    ...answering(queryClient, daemonId, sessionId, 'approve'),
    mutationFn: async ({ answer: option, asked }: Tapped<string | void>) =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/approve', {
          params: { path: { session_id: sessionId } },
          body: { option: option ?? null, expected: asked?.request_id ?? null },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
  return tappedOn(mutation, prompt)
}

/** The question the owner sees (`asked`, its `request_id`) skipped, and a held message sent in its place. An answer to it
 *  too: never under way together with one from its card. A refusal is said by the held message, not by the card. */
export function useSkipQuestion(daemonId: string, sessionId: string, prompt?: Asked | null) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: answerKey(daemonId, sessionId),
    onMutate: () => begin(queryClient, daemonId, sessionId, prompt),
    onSuccess: accepted,
    mutationFn: async ({ id, asked }: { id: string; asked: string }) =>
      check(
        await client!.POST('/v1/sessions/{session_id}/held-inputs/{input_id}/send', {
          params: { path: { session_id: sessionId, input_id: id }, query: { skip_question: asked } },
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
  const mutation = useMutation({
    ...answering(queryClient, daemonId, sessionId, 'form'),
    mutationFn: async ({ answer: { answers, typed }, asked }: Tapped<Answer>) =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/approve', {
          params: { path: { session_id: sessionId } },
          body: { option: null, answers, ...(typed ? { typed } : {}), expected: asked?.request_id ?? null },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
  return tappedOn(mutation, prompt)
}

export function useDeny(daemonId: string, sessionId: string, prompt?: Asked | null) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  const mutation = useMutation({
    ...answering(queryClient, daemonId, sessionId, 'deny'),
    mutationFn: async ({ asked }: Tapped<void>) =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/deny', {
          params: { path: { session_id: sessionId } },
          body: { expected: asked?.request_id ?? null },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
  return tappedOn(mutation, prompt)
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
